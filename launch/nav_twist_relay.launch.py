"""Start a robot's SLAM + Nav2 launch so that Nav2 on Humble can drive a Jazzy (TwistStamped) robot.

Nav2 on Humble publishes geometry_msgs/Twist on /cmd_vel; a Jazzy diff_drive_controller only
listens for TwistStamped. On Humble this renames Nav2's final output to twist_topic, where the
DVX Delivery app (ros.nav_twist_topic) turns it into the robot's type. On Jazzy and later
(Nav2 can send TwistStamped itself) the robot's launch runs unchanged.

    ros2 launch dvx_delivery nav_twist_relay.launch.py package:=dvx_ugv_bringup file:=slam_nav.launch.py

The renames are set at the top level on purpose: Nav2 is often started from a TimerAction,
which keeps only local variables, so renames inside a GroupAction would be lost by then.
"""
import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, LogInfo
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import SetRemap
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    humble = os.environ.get('ROS_DISTRO', '') in ('humble', 'iron')
    actions = [
        DeclareLaunchArgument('package', default_value='dvx_ugv_bringup'),
        DeclareLaunchArgument('file', default_value='slam_nav.launch.py'),
        DeclareLaunchArgument('twist_topic', default_value='/cmd_vel_nav_twist'),
        DeclareLaunchArgument('rviz', default_value='false'),
    ]
    if humble:
        actions += [
            LogInfo(msg=['Humble Nav2: its Twist output goes to ', LaunchConfiguration('twist_topic'),
                         ' and DVX Delivery relays it to the robot as TwistStamped']),
            SetRemap(src='cmd_vel', dst='cmd_vel_nav'),
            SetRemap(src='cmd_vel_smoothed', dst=LaunchConfiguration('twist_topic')),
        ]
    actions.append(IncludeLaunchDescription(
        PythonLaunchDescriptionSource(PathJoinSubstitution(
            [FindPackageShare(LaunchConfiguration('package')), 'launch', LaunchConfiguration('file')])),
        launch_arguments={'rviz': LaunchConfiguration('rviz')}.items()))
    return LaunchDescription(actions)
