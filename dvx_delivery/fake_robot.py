"""A fake robot on ROS 2, for testing DVX Delivery's ROS side without hardware or Gazebo.

It wraps the simulated robot and offers what SLAM + Nav2 + the robot offer:
/map (growing, transient local), TF map->odom->base_footprint, /odom, /scan, /plan,
the navigate_to_pose action (goals outside the map are aborted, like Nav2), and /cmd_vel.

    ros2 run dvx_delivery fake_robot                          # cmd_vel as TwistStamped
    ros2 run dvx_delivery fake_robot --ros-args -p stamped:=false   # plain Twist (Humble style)
"""
import math
import time

import rclpy
from geometry_msgs.msg import PoseStamped, TransformStamped, Twist, TwistStamped
from nav2_msgs.action import NavigateToPose
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from tf2_ros import TransformBroadcaster

from .driver_sim import SimDriver


def _quat(yaw):
    return 0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)


class FakeRobot(Node):
    def __init__(self):
        super().__init__('dvx_fake_robot')
        self.declare_parameter('stamped', True)
        self.declare_parameter('speed', 0.35)
        self.stamped = self.get_parameter('stamped').value
        self.sim = SimDriver({'speed_mps': self.get_parameter('speed').value, 'lidar_range_m': 8.0},
                             log=lambda m: self.get_logger().info(m))
        cb = ReentrantCallbackGroup()
        map_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.map_pub = self.create_publisher(OccupancyGrid, '/map', map_qos)
        self.odom_pub = self.create_publisher(Odometry, '/odom', 10)
        self.scan_pub = self.create_publisher(LaserScan, '/scan', qos_profile_sensor_data)
        self.plan_pub = self.create_publisher(Path, '/plan', 10)
        self.tf = TransformBroadcaster(self)
        msg_type = TwistStamped if self.stamped else Twist
        self.create_subscription(msg_type, '/cmd_vel', self._on_cmd, 10, callback_group=cb)
        self.action = ActionServer(self, NavigateToPose, 'navigate_to_pose', self._execute,
                                   goal_callback=lambda g: GoalResponse.ACCEPT,
                                   cancel_callback=lambda g: CancelResponse.ACCEPT,
                                   callback_group=cb)
        self._map_version = -1
        self._active = None
        self.create_timer(0.05, self._tick, callback_group=cb)
        self.create_timer(1.0, self._publish_map, callback_group=cb)
        self.get_logger().info('Fake robot ready, cmd_vel type: %s' % msg_type.__name__)

    def _on_cmd(self, msg):
        t = msg.twist if self.stamped else msg
        self.sim.teleop(t.linear.x, t.angular.z)

    def _tick(self):
        x, y, yaw = self.sim.pose()
        now = self.get_clock().now().to_msg()
        qx, qy, qz, qw = _quat(yaw)
        tfs = []
        for parent, child, px, py, q in (('map', 'odom', 0.0, 0.0, (0.0, 0.0, 0.0, 1.0)),
                                          ('odom', 'base_footprint', x, y, (qx, qy, qz, qw))):
            t = TransformStamped()
            t.header.stamp = now
            t.header.frame_id = parent
            t.child_frame_id = child
            t.transform.translation.x = px
            t.transform.translation.y = py
            (t.transform.rotation.x, t.transform.rotation.y,
             t.transform.rotation.z, t.transform.rotation.w) = q
            tfs.append(t)
        self.tf.sendTransform(tfs)
        od = Odometry()
        od.header.stamp = now
        od.header.frame_id = 'odom'
        od.child_frame_id = 'base_footprint'
        od.pose.pose.position.x = x
        od.pose.pose.position.y = y
        od.pose.pose.orientation.z, od.pose.pose.orientation.w = qz, qw
        self.odom_pub.publish(od)
        sc = LaserScan()
        sc.header.stamp = now
        sc.header.frame_id = 'lidar_link'
        sc.angle_min, sc.angle_max = -math.pi, math.pi
        sc.angle_increment = math.radians(10)
        sc.range_min, sc.range_max = 0.08, 8.0
        sc.ranges = [5.0] * 36
        self.scan_pub.publish(sc)

    def _publish_map(self):
        gm = self.sim.map()
        if gm is None or gm.version == self._map_version:
            return
        self._map_version = gm.version
        m = OccupancyGrid()
        m.header.stamp = self.get_clock().now().to_msg()
        m.header.frame_id = 'map'
        m.info.resolution = gm.resolution
        m.info.width, m.info.height = gm.width, gm.height
        m.info.origin.position.x, m.info.origin.position.y = gm.ox, gm.oy
        m.info.origin.orientation.w = 1.0
        m.data = [v if v != 255 else -1 for v in gm.data]
        self.map_pub.publish(m)

    def _execute(self, goal_handle):
        p = goal_handle.request.pose.pose
        q = p.orientation
        yaw = math.atan2(2.0 * q.w * q.z, 1.0 - 2.0 * q.z * q.z)
        token = self.sim.send_goal(p.position.x, p.position.y, yaw)
        self._active = token
        result = NavigateToPose.Result()
        while rclpy.ok():
            if goal_handle.is_cancel_requested:
                self.sim.cancel()
                goal_handle.canceled()
                return result
            if self._active != token:       # preempted by a newer goal
                goal_handle.abort()
                return result
            st = self.sim.goal_state(token)
            if st == 'succeeded':
                goal_handle.succeed()
                return result
            if st in ('failed', 'canceled'):
                goal_handle.abort()
                return result
            fb = NavigateToPose.Feedback()
            f = self.sim.goal_feedback(token)
            if f.get('distance') is not None:
                fb.distance_remaining = float(f['distance'])
                eta = float(f.get('eta') or 0.0)
                fb.estimated_time_remaining.sec = int(eta)
            goal_handle.publish_feedback(fb)
            path = Path()
            path.header.frame_id = 'map'
            for px, py in self.sim.path():
                ps = PoseStamped()
                ps.pose.position.x, ps.pose.position.y = px, py
                path.poses.append(ps)
            self.plan_pub.publish(path)
            time.sleep(0.2)
        return result


def main(args=None):
    rclpy.init(args=args)
    node = FakeRobot()
    ex = MultiThreadedExecutor(num_threads=4)
    ex.add_node(node)
    try:
        ex.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.sim.shutdown()
        try:  # ros2 launch may send a second Ctrl-C while we clean up
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()
        except (KeyboardInterrupt, Exception):
            pass


if __name__ == '__main__':
    main()
