"""A lightweight 2D robot simulator for rehearsing with the REAL slam_toolbox and Nav2.

It does what the robot's hardware does, nothing more: a 2D lidar (/scan, raycast in a
practice world, 360 beams, 8 m, 6 Hz like the Camsense X1), wheel odometry (/odom and TF
odom -> base_footprint) and driving from /cmd_vel (Twist or TwistStamped, whichever the
publishers use). SLAM makes the map and Nav2 drives, exactly as on the robot.

    ros2 run dvx_delivery sim_robot --ros-args -p world:=nithub
    ros2 launch dvx_delivery practice.launch.py          # this + SLAM + Nav2 + the app
"""
import math
import os
import random
import threading
import time

import rclpy
from geometry_msgs.msg import TransformStamped, Twist, TwistStamped
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from tf2_ros import StaticTransformBroadcaster, TransformBroadcaster

from . import worlds

TWIST = 'geometry_msgs/msg/Twist'
TWIST_STAMPED = 'geometry_msgs/msg/TwistStamped'


class SimRobot(Node):
    def __init__(self):
        super().__init__('dvx_sim_robot')
        self.declare_parameter('world', 'nithub')
        self.declare_parameter('scan_rate', 6.0)
        self.declare_parameter('beams', 360)
        self.declare_parameter('range_max', 8.0)
        self.declare_parameter('noise', 0.01)
        self.declare_parameter('robot_radius', 0.16)
        world = worlds.get(self.get_parameter('world').value)
        self.w, self.h, self.ox, self.oy, self.cells = worlds.rasterize(world)
        self.x, self.y, self.yaw = world['start']
        self.v = self.wz = 0.0
        self.cmd_stamp = 0.0
        self.lock = threading.Lock()
        self.range_max = float(self.get_parameter('range_max').value)
        self.beams = int(self.get_parameter('beams').value)
        self.noise = float(self.get_parameter('noise').value)
        self.radius = float(self.get_parameter('robot_radius').value)

        self.scan_pub = self.create_publisher(LaserScan, '/scan', qos_profile_sensor_data)
        self.odom_pub = self.create_publisher(Odometry, '/odom', 10)
        self.tf = TransformBroadcaster(self)
        self.static_tf = StaticTransformBroadcaster(self)
        st = TransformStamped()
        st.header.stamp = self.get_clock().now().to_msg()
        st.header.frame_id = 'base_footprint'
        st.child_frame_id = 'lidar_link'
        st.transform.translation.z = worlds.LIDAR_HEIGHT
        st.transform.rotation.w = 1.0
        self.static_tf.sendTransform(st)

        self.cmd_sub = None
        self.cmd_type = None
        self._pick_cmd_type()
        self.create_timer(2.0, self._pick_cmd_type)
        self.create_timer(0.02, self._step)
        self.create_timer(1.0 / float(self.get_parameter('scan_rate').value), self._scan)
        self.last = time.time()
        self.get_logger().info('Simulated robot in the %s world' % world['name'])

    # ---- cmd_vel, whichever type is in use
    def _pick_cmd_type(self):
        kinds = set()
        for info in self.get_publishers_info_by_topic('/cmd_vel'):
            if info.node_name != self.get_name():
                kinds.add(info.topic_type)
        if TWIST_STAMPED in kinds:
            kind = TWIST_STAMPED
        elif TWIST in kinds:
            kind = TWIST
        elif self.cmd_type:
            return
        else:
            kind = TWIST if os.environ.get('ROS_DISTRO', '') in ('humble', 'iron') else TWIST_STAMPED
        if kind == self.cmd_type:
            return
        if self.cmd_sub is not None:
            self.destroy_subscription(self.cmd_sub)
        stamped = kind == TWIST_STAMPED
        self.cmd_sub = self.create_subscription(
            TwistStamped if stamped else Twist, '/cmd_vel',
            (lambda m: self._on_cmd(m.twist)) if stamped else self._on_cmd, 10)
        self.cmd_type = kind
        self.get_logger().info('Listening for %s on /cmd_vel' % kind)

    def _on_cmd(self, t):
        with self.lock:
            self.v = max(-0.5, min(0.5, t.linear.x))
            self.wz = max(-2.0, min(2.0, t.angular.z))
            self.cmd_stamp = time.time()

    # ---- world
    def _occ(self, x, y):
        i = int((x - self.ox) / worlds.RES)
        j = int((y - self.oy) / worlds.RES)
        if not (0 <= i < self.w and 0 <= j < self.h):
            return False          # outside the world: open air (beyond the entrance)
        return self.cells[j * self.w + i] >= 50

    def _collides(self, x, y):
        r = self.radius
        for a in range(0, 360, 30):
            if self._occ(x + r * math.cos(math.radians(a)), y + r * math.sin(math.radians(a))):
                return True
        return self._occ(x, y)

    def _step(self):
        now = time.time()
        dt = min(0.1, now - self.last)
        self.last = now
        with self.lock:
            if now - self.cmd_stamp > 0.5:     # like diff_drive_controller's cmd_vel_timeout
                self.v = self.wz = 0.0
            v, wz = self.v, self.wz
        nyaw = math.atan2(math.sin(self.yaw + wz * dt), math.cos(self.yaw + wz * dt))
        nx = self.x + v * dt * math.cos(nyaw)
        ny = self.y + v * dt * math.sin(nyaw)
        self.yaw = nyaw
        if not self._collides(nx, ny):
            self.x, self.y = nx, ny
        else:
            v = 0.0
        stamp = self.get_clock().now().to_msg()
        t = TransformStamped()
        t.header.stamp = stamp
        t.header.frame_id = 'odom'
        t.child_frame_id = 'base_footprint'
        t.transform.translation.x = self.x
        t.transform.translation.y = self.y
        t.transform.rotation.z = math.sin(self.yaw / 2.0)
        t.transform.rotation.w = math.cos(self.yaw / 2.0)
        self.tf.sendTransform(t)
        od = Odometry()
        od.header.stamp = stamp
        od.header.frame_id = 'odom'
        od.child_frame_id = 'base_footprint'
        od.pose.pose.position.x = self.x
        od.pose.pose.position.y = self.y
        od.pose.pose.orientation = t.transform.rotation
        od.twist.twist.linear.x = v
        od.twist.twist.angular.z = wz
        self.odom_pub.publish(od)

    def _scan(self):
        n = self.beams
        inc = 2 * math.pi / n
        step = worlds.RES * 0.5
        ranges = []
        x, y, yaw = self.x, self.y, self.yaw
        for k in range(n):
            a = yaw - math.pi + k * inc
            ca, sa = math.cos(a), math.sin(a)
            d = 0.1
            hit = float('inf')
            while d < self.range_max:
                if self._occ(x + ca * d, y + sa * d):
                    hit = d + random.gauss(0.0, self.noise)
                    break
                d += step
            ranges.append(hit)
        sc = LaserScan()
        sc.header.stamp = self.get_clock().now().to_msg()
        sc.header.frame_id = 'lidar_link'
        sc.angle_min = -math.pi
        sc.angle_max = math.pi - inc
        sc.angle_increment = inc
        sc.scan_time = 1.0 / float(self.get_parameter('scan_rate').value)
        sc.range_min = 0.08
        sc.range_max = self.range_max
        sc.ranges = ranges
        self.scan_pub.publish(sc)


def main(args=None):
    rclpy.init(args=args)
    node = SimRobot()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()
        except (KeyboardInterrupt, Exception):
            pass


if __name__ == '__main__':
    main()
