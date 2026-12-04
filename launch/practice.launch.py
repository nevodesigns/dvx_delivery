"""Rehearse without the robot: simulated robot + the real slam_toolbox + the real Nav2 + the app.

    ros2 launch dvx_delivery practice.launch.py                  # NitHub-like world
    ros2 launch dvx_delivery practice.launch.py world:=hall rviz:=true

Then open http://localhost:8000/team (PIN printed in the terminal) and http://localhost:8000/ on a phone.
Nav2 and slam_toolbox settings: the installed defaults of your ROS 2 version, with
config/practice_nav2.yaml and config/practice_slam.yaml on top (as the DVX UGV does).
"""
import os

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction, TimerAction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _merge(base, extra):
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def _rename(d, old, new):
    if isinstance(d, dict):
        return {k: _rename(v, old, new) for k, v in d.items()}
    if isinstance(d, list):
        return [_rename(v, old, new) for v in d]
    return new if d == old else d


def _merged(default_file, ours_file, out_name):
    with open(default_file) as f:
        params = yaml.safe_load(f)
    with open(ours_file) as f:
        _merge(params, yaml.safe_load(f))
    params = _rename(params, 'base_link', 'base_footprint')
    out = os.path.join(os.environ.get('ROS_HOME', os.path.expanduser('~/.ros')), out_name)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w') as f:
        yaml.safe_dump(params, f, sort_keys=False)
    return out


def _nav2_manager(context):
    """Newer Nav2 (Lyrical on) no longer starts a lifecycle manager in navigation_launch.py."""
    try:
        from nav2_bringup.navigation_launch import get_lifecycle_nodes
    except ImportError:
        return []
    return [Node(package='nav2_lifecycle_manager', executable='lifecycle_manager',
                 name='lifecycle_manager_navigation', output='screen',
                 parameters=[{'use_sim_time': False, 'autostart': True,
                              'node_names': list(get_lifecycle_nodes(context))}])]


def setup(context):
    share = get_package_share_directory('dvx_delivery')
    slam_share = get_package_share_directory('slam_toolbox')
    nav_share = get_package_share_directory('nav2_bringup')
    slam_params = _merged(os.path.join(slam_share, 'config', 'mapper_params_online_async.yaml'),
                          os.path.join(share, 'config', 'practice_slam.yaml'), 'dvx_practice_slam.yaml')
    nav_params = _merged(os.path.join(nav_share, 'params', 'nav2_params.yaml'),
                         os.path.join(share, 'config', 'practice_nav2.yaml'), 'dvx_practice_nav2.yaml')
    world = LaunchConfiguration('world').perform(context)
    actions = [
        Node(package='dvx_delivery', executable='sim_robot', name='dvx_sim_robot', output='screen',
             parameters=[{'world': world}]),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(slam_share, 'launch', 'online_async_launch.py')),
            launch_arguments={'slam_params_file': slam_params, 'use_sim_time': 'false'}.items()),
        TimerAction(period=4.0, actions=[IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(nav_share, 'launch', 'navigation_launch.py')),
            launch_arguments={'params_file': nav_params, 'use_sim_time': 'false', 'autostart': 'true',
                              'use_keepout_zones': 'False', 'use_speed_zones': 'False'}.items())]
            + _nav2_manager(context)),
    ]
    if LaunchConfiguration('app').perform(context).lower() in ('true', '1'):
        actions.append(Node(package='dvx_delivery', executable='server', name='dvx_delivery',
                            output='screen',
                            arguments=['--config', os.path.join(share, 'config', 'practice.yaml'),
                                       '--port', LaunchConfiguration('port').perform(context)]))
    if LaunchConfiguration('rviz').perform(context).lower() in ('true', '1'):
        actions.append(Node(package='rviz2', executable='rviz2', output='screen',
                            arguments=['-d', os.path.join(nav_share, 'rviz', 'nav2_default_view.rviz')]))
    return actions


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('world', default_value='nithub', description='nithub or hall'),
        DeclareLaunchArgument('app', default_value='true', description='Start DVX Delivery too'),
        DeclareLaunchArgument('port', default_value='8000'),
        DeclareLaunchArgument('rviz', default_value='false'),
        OpaqueFunction(function=setup),
    ])
