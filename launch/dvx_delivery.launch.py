"""Start DVX Delivery.

    ros2 launch dvx_delivery dvx_delivery.launch.py
    ros2 launch dvx_delivery dvx_delivery.launch.py config:=/path/to/my_settings.yaml port:=8080
    ros2 launch dvx_delivery dvx_delivery.launch.py sim:=true          # simulated robot
    ros2 launch dvx_delivery dvx_delivery.launch.py fake_robot:=true   # fake ROS robot, for testing
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def setup(context):
    args = []
    config = LaunchConfiguration('config').perform(context)
    if config:
        args += ['--config', config]
    args += ['--port', LaunchConfiguration('port').perform(context)]
    if LaunchConfiguration('sim').perform(context).lower() in ('true', '1'):
        args.append('--sim')
    nodes = [Node(package='dvx_delivery', executable='server', name='dvx_delivery',
                  output='screen', arguments=args)]
    if LaunchConfiguration('fake_robot').perform(context).lower() in ('true', '1'):
        nodes.append(Node(package='dvx_delivery', executable='fake_robot', name='dvx_fake_robot',
                          output='screen'))
    return nodes


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('config', default_value='', description='Your settings YAML'),
        DeclareLaunchArgument('port', default_value='8000', description='Web port'),
        DeclareLaunchArgument('sim', default_value='false', description='Simulated robot, no ROS robot'),
        DeclareLaunchArgument('fake_robot', default_value='false',
                              description='Also start a fake ROS robot (testing without hardware)'),
        OpaqueFunction(function=setup),
    ])
