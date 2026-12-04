"""The real robot, through ROS 2: Nav2 for driving to goals, SLAM's /map, TF for the pose.

Written against interfaces that are the same on Humble, Jazzy and Lyrical
(nav2_msgs/NavigateToPose, nav_msgs/OccupancyGrid, nav_msgs/Path, tf2). The one thing
that differs, Twist or TwistStamped on /cmd_vel, is found out at run time.
"""
import math
import os
import threading
import time

import rclpy
from action_msgs.msg import GoalStatus
from geometry_msgs.msg import Twist, TwistStamped
from nav2_msgs.action import NavigateToPose
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from rclpy.action import ActionClient
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import (DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy,
                       qos_profile_sensor_data)
from sensor_msgs.msg import LaserScan
from tf2_ros import Buffer, TransformListener

from .gridmap import GridMap, occupancy_bytes

TWIST = 'geometry_msgs/msg/Twist'
TWIST_STAMPED = 'geometry_msgs/msg/TwistStamped'


def _yaw(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def _secs(duration):
    return duration.sec + duration.nanosec * 1e-9


class RosDriver:
    def __init__(self, cfg, log=print):
        self.cfg = cfg
        self.log = log
        if not rclpy.ok():
            rclpy.init()
        self.node = Node('dvx_delivery')
        if cfg.get('use_sim_time'):
            self.node.set_parameters([Parameter('use_sim_time', Parameter.Type.BOOL, True)])
        self.cb = ReentrantCallbackGroup()
        self.lock = threading.RLock()

        self._map = None
        self._map_version = 0
        self._map_stamp = 0.0
        self._scan_stamp = 0.0
        self._odom_stamp = 0.0
        self._path = []
        self._goals = {}
        self._current = None
        self._next_token = 1
        self._cmd_pub = None
        self._cmd_type = None
        self._cmd_checked = 0.0
        self._teleop = (0.0, 0.0, 0.0)
        self._teleop_sent_zero = True
        self._pose_frame = None

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self.node, spin_thread=False)

        durability = (DurabilityPolicy.TRANSIENT_LOCAL if cfg.get('map_qos', 'transient_local')
                      == 'transient_local' else DurabilityPolicy.VOLATILE)
        map_qos = QoSProfile(depth=1, history=HistoryPolicy.KEEP_LAST,
                             reliability=ReliabilityPolicy.RELIABLE, durability=durability)
        n = self.node
        n.create_subscription(OccupancyGrid, cfg['map_topic'], self._on_map, map_qos,
                              callback_group=self.cb)
        n.create_subscription(LaserScan, cfg['scan_topic'], self._on_scan,
                              qos_profile_sensor_data, callback_group=self.cb)
        n.create_subscription(Odometry, cfg['odom_topic'], self._on_odom,
                              qos_profile_sensor_data, callback_group=self.cb)
        n.create_subscription(Path, cfg['plan_topic'], self._on_plan, 10, callback_group=self.cb)
        # Optional: battery (sensor_msgs/BatteryState) and a cargo bay lock (std_srvs/SetBool).
        self._battery = None
        if cfg.get('battery_topic'):
            from sensor_msgs.msg import BatteryState
            n.create_subscription(BatteryState, cfg['battery_topic'], self._on_battery,
                                  qos_profile_sensor_data, callback_group=self.cb)
        # Nav2 on Humble sends Twist; a Jazzy robot wants TwistStamped. When nav_twist_topic is
        # set, Nav2's output is renamed to it (launch/nav_twist_relay.launch.py) and relayed here.
        self.block_nav = False
        if cfg.get('nav_twist_topic'):
            n.create_subscription(Twist, cfg['nav_twist_topic'], self._on_nav_twist, 10,
                                  callback_group=self.cb)
        self._lock_client = None
        if cfg.get('cargo_lock_service'):
            try:
                from std_srvs.srv import SetBool
                self._lock_client = n.create_client(SetBool, cfg['cargo_lock_service'],
                                                    callback_group=self.cb)
                self._SetBool = SetBool
            except ImportError:
                self.log('std_srvs is not installed: no cargo bay lock')
        self.nav = ActionClient(n, NavigateToPose, cfg['nav_action'], callback_group=self.cb)
        n.create_timer(0.05, self._teleop_tick, callback_group=self.cb)

        self.executor = MultiThreadedExecutor(num_threads=4)
        self.executor.add_node(n)
        self._spin_thread = threading.Thread(target=self._spin, daemon=True)
        self._spin_thread.start()

    def _spin(self):
        # Keep spinning if a callback raises: one error must not cut off the robot.
        while rclpy.ok():
            try:
                self.executor.spin()
                return
            except Exception as e:
                if not rclpy.ok():
                    return
                self.log('ROS callback error (still running): %s' % e)
                time.sleep(0.2)

    # ---- subscriptions
    def _on_nav_twist(self, msg):
        try:
            if self.block_nav or time.time() - self._teleop[2] < 0.4:
                return                  # STOP, or the joystick is in use: it wins
            self._publish_cmd(msg.linear.x, msg.angular.z)
        except Exception as e:
            self.log('Nav2 relay error: %s' % e)

    def _on_battery(self, msg):
        v = msg.voltage if math.isfinite(msg.voltage) and msg.voltage > 0 else None
        p = msg.percentage
        pct = (p * 100.0 if p <= 1.0 else p) if math.isfinite(p) and p >= 0 else None
        with self.lock:
            self._battery = {'voltage': v, 'percent': pct, 'stamp': time.time()}

    def battery(self):
        """{'voltage', 'percent', 'age'} or None when the robot does not report one."""
        with self.lock:
            b = self._battery
        if not b or time.time() - b['stamp'] > 30:
            return None
        return {'voltage': b['voltage'], 'percent': b['percent'], 'age': time.time() - b['stamp']}

    def set_lock(self, locked):
        """(ok, message). ok is None when no lock is fitted (no service configured)."""
        if self._lock_client is None:
            return None, 'no lock fitted'
        if not self._lock_client.wait_for_service(timeout_sec=1.0):
            return False, '%s not available' % self.cfg['cargo_lock_service']
        req = self._SetBool.Request()
        req.data = bool(locked)
        fut = self._lock_client.call_async(req)
        t0 = time.time()
        while not fut.done() and time.time() - t0 < 3.0:
            time.sleep(0.05)
        if not fut.done():
            return False, 'lock did not answer'
        res = fut.result()
        return bool(res.success), res.message

    def _on_map(self, msg):
        info = msg.info
        q = info.origin.orientation
        if abs(_yaw(q)) > 1e-3:
            self.log('Map origin is rotated; the app assumes it is not')
        with self.lock:
            self._map_version += 1
            self._map = GridMap(info.width, info.height, info.resolution,
                                info.origin.position.x, info.origin.position.y,
                                occupancy_bytes(msg.data), self._map_version)
            self._map_stamp = time.time()

    def _on_scan(self, msg):
        self._scan_stamp = time.time()

    def _on_odom(self, msg):
        self._odom_stamp = time.time()

    def _on_plan(self, msg):
        poses = msg.poses
        stepn = max(1, len(poses) // 150)
        pts = [[round(p.pose.position.x, 2), round(p.pose.position.y, 2)] for p in poses[::stepn]]
        with self.lock:
            self._path = pts

    # ---- pose
    def pose(self):
        frames = (self.cfg['map_frame'], self.cfg['odom_frame'])
        for frame in frames:
            try:
                t = self.tf_buffer.lookup_transform(frame, self.cfg['base_frame'], rclpy.time.Time())
            except Exception:
                continue
            self._pose_frame = frame
            tr = t.transform.translation
            return (tr.x, tr.y, _yaw(t.transform.rotation))
        self._pose_frame = None
        return None

    def map(self):
        with self.lock:
            return self._map

    def path(self):
        with self.lock:
            if self._current is None:
                return []
            return list(self._path)

    # ---- goals
    def send_goal(self, x, y, yaw):
        with self.lock:
            token = self._next_token
            self._next_token += 1
            rec = {'state': 'pending', 'handle': None, 'distance': None, 'eta': None}
            self._goals[token] = rec
            self._current = token
            self._path = []
        if not self.nav.server_is_ready():
            rec['state'] = 'failed'
            self.log('Nav2 is not ready (no %s action server)' % self.cfg['nav_action'])
            return token
        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = self.cfg['map_frame']
        # A zero stamp means "the latest transform", which avoids TF timing errors over Wi-Fi.
        goal.pose.pose.position.x = float(x)
        goal.pose.pose.position.y = float(y)
        goal.pose.pose.orientation.z = math.sin(yaw / 2.0)
        goal.pose.pose.orientation.w = math.cos(yaw / 2.0)

        def on_feedback(fb_msg):
            fb = fb_msg.feedback
            rec['distance'] = float(fb.distance_remaining)
            rec['eta'] = _secs(fb.estimated_time_remaining)

        def on_result(fut):
            try:
                status = fut.result().status
            except Exception:
                status = GoalStatus.STATUS_ABORTED
            if status == GoalStatus.STATUS_SUCCEEDED:
                rec['state'] = 'succeeded'
            elif status == GoalStatus.STATUS_CANCELED:
                rec['state'] = 'canceled'
            else:
                rec['state'] = 'failed'

        def on_accept(fut):
            try:
                handle = fut.result()
            except Exception as e:
                self.log('Sending the goal failed: %s' % e)
                rec['state'] = 'failed'
                return
            if not handle.accepted:
                self.log('Nav2 rejected the goal')
                rec['state'] = 'failed'
                return
            rec['handle'] = handle
            if rec['state'] == 'pending':
                rec['state'] = 'active'
            if rec.get('cancel_requested'):
                handle.cancel_goal_async()
            handle.get_result_async().add_done_callback(on_result)

        self.nav.send_goal_async(goal, feedback_callback=on_feedback).add_done_callback(on_accept)
        return token

    def goal_state(self, token):
        rec = self._goals.get(token)
        return rec['state'] if rec else 'failed'

    def goal_feedback(self, token):
        rec = self._goals.get(token) or {}
        return {'distance': rec.get('distance'), 'eta': rec.get('eta')}

    def cancel(self):
        with self.lock:
            token = self._current
            self._current = None
            self._path = []
        if token is None:
            return
        rec = self._goals.get(token)
        if not rec or rec['state'] in ('succeeded', 'failed', 'canceled'):
            return
        rec['cancel_requested'] = True
        if rec['handle'] is not None:
            rec['handle'].cancel_goal_async()

    # ---- manual driving
    def _cmd_publisher(self):
        """Publisher of the type the robot listens for. Chosen once, then never changed:
        switching the type of a topic in a running node fails (and a robot that briefly drops
        off the network must not make it switch). None until the robot is seen listening."""
        if self._cmd_pub is not None:
            return self._cmd_pub
        now = time.time()
        if now - self._cmd_checked < 1.0:
            return None
        self._cmd_checked = now
        want = self.cfg.get('cmd_vel_type', 'auto')
        if want in ('Twist', 'TwistStamped'):
            kind = TWIST if want == 'Twist' else TWIST_STAMPED
        else:
            kinds = set()
            try:
                for info in self.node.get_subscriptions_info_by_topic(self.cfg['cmd_vel_topic']):
                    kinds.add(info.topic_type)
            except Exception:
                pass
            if TWIST_STAMPED in kinds:
                kind = TWIST_STAMPED
            elif TWIST in kinds:
                kind = TWIST
            else:
                if not getattr(self, '_warned_no_listener', False):
                    self._warned_no_listener = True
                    self.log('Nothing listens on %s yet: is the robot software running?' %
                             self.cfg['cmd_vel_topic'])
                return None
        msg_type = TwistStamped if kind == TWIST_STAMPED else Twist
        self._cmd_pub = self.node.create_publisher(msg_type, self.cfg['cmd_vel_topic'], 10)
        self._cmd_type = kind
        self.log('Driving commands go out as %s on %s' % (kind, self.cfg['cmd_vel_topic']))
        return self._cmd_pub

    def _publish_cmd(self, v, w):
        pub = self._cmd_publisher()
        if pub is None:
            return
        if self._cmd_type == TWIST_STAMPED:
            msg = TwistStamped()
            msg.header.stamp = self.node.get_clock().now().to_msg()
            msg.header.frame_id = self.cfg['base_frame']
            msg.twist.linear.x = float(v)
            msg.twist.angular.z = float(w)
        else:
            msg = Twist()
            msg.linear.x = float(v)
            msg.angular.z = float(w)
        pub.publish(msg)

    def _teleop_tick(self):
        try:
            self._teleop_step()
        except Exception as e:      # never let one bad tick stop all of ROS
            self.log('Manual driving error: %s' % e)

    def _teleop_step(self):
        v, w, stamp = self._teleop
        if time.time() - stamp < 0.4:
            self._publish_cmd(v, w)
            self._teleop_sent_zero = False
        elif not self._teleop_sent_zero:
            # Joystick let go: one stop, then stay quiet so Nav2 can drive.
            for _ in range(3):
                self._publish_cmd(0.0, 0.0)
            self._teleop_sent_zero = True

    def teleop(self, v, w):
        self._teleop = (float(v), float(w), time.time())

    def stop_motion(self):
        self._teleop = (0.0, 0.0, 0.0)
        self.cancel()
        for _ in range(5):
            self._publish_cmd(0.0, 0.0)
        self._teleop_sent_zero = True

    # ---- status
    def health(self):
        now = time.time()

        def age(stamp):
            return None if not stamp else now - stamp

        def fresh(stamp, limit):
            a = age(stamp)
            return a is not None and a < limit

        def detail(stamp):
            a = age(stamp)
            return 'never' if a is None else ('%.1f s ago' % a)

        pose = self.pose()
        nav_ready = self.nav.server_is_ready()
        return {
            'backend': 'ros',
            'distro': os.environ.get('ROS_DISTRO', '?'),
            'checks': [
                {'name': 'Lidar (%s)' % self.cfg['scan_topic'], 'ok': fresh(self._scan_stamp, 2.0),
                 'detail': detail(self._scan_stamp)},
                {'name': 'Wheels (%s)' % self.cfg['odom_topic'], 'ok': fresh(self._odom_stamp, 2.0),
                 'detail': detail(self._odom_stamp)},
                {'name': 'Map (%s)' % self.cfg['map_topic'], 'ok': self._map is not None,
                 'detail': detail(self._map_stamp)},
                {'name': 'Position on map', 'ok': pose is not None and
                 self._pose_frame == self.cfg['map_frame'],
                 'detail': self._pose_frame or 'no transform'},
                {'name': 'Nav2', 'ok': nav_ready, 'detail': 'ready' if nav_ready else 'not running'},
            ] + ([self._battery_check()] if self.cfg.get('battery_topic') else []),
            'cmd_vel_type': self._cmd_type or 'not used yet',
        }

    def _battery_check(self):
        b = self.battery()
        if b is None:
            return {'name': 'Battery (%s)' % self.cfg['battery_topic'], 'ok': False,
                    'detail': 'no reading'}
        parts = []
        if b['voltage'] is not None:
            parts.append('%.2f V' % b['voltage'])
        if b['percent'] is not None:
            parts.append('%.0f%%' % b['percent'])
        return {'name': 'Battery', 'ok': True, 'detail': ', '.join(parts) or 'reading'}

    def save_map(self, path):
        """Save through slam_toolbox: an image map (.pgm/.yaml) and a pose graph to reload."""
        try:
            from slam_toolbox.srv import SaveMap, SerializePoseGraph
        except ImportError:
            return False, 'slam_toolbox is not installed on this computer'
        results = []
        for name, srv_type, fill in (
                ('/slam_toolbox/save_map', SaveMap, lambda r: setattr(r.name, 'data', path)),
                ('/slam_toolbox/serialize_map', SerializePoseGraph,
                 lambda r: setattr(r, 'filename', path))):
            client = self.node.create_client(srv_type, name, callback_group=self.cb)
            try:
                if not client.wait_for_service(timeout_sec=3.0):
                    results.append('%s not available' % name)
                    continue
                req = srv_type.Request()
                fill(req)
                fut = client.call_async(req)
                t0 = time.time()
                while not fut.done() and time.time() - t0 < 15:
                    time.sleep(0.1)
                results.append('%s %s' % (name, 'done' if fut.done() else 'timed out'))
            finally:
                self.node.destroy_client(client)
        ok = all(r.endswith('done') for r in results)
        return ok, '; '.join(results) + (' -> %s' % path if ok else '')

    def shutdown(self):
        try:
            self.executor.shutdown(timeout_sec=1.0)
            self.node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()
        except Exception:
            pass
