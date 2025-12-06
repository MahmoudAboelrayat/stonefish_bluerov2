import os
import tempfile
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction, LogInfo
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution, Command
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.substitutions import FindPackageShare
from ament_index_python.packages import get_package_share_directory
from launch.actions import TimerAction
from launch_ros.actions import Node

def launch_setup(context, *args, **kwargs):
    # ---------------------------------------------------------
    # 1. Configuration & Paths
    # ---------------------------------------------------------
    num_robots = int(LaunchConfiguration('num_robots').perform(context))
    raw_poses = LaunchConfiguration('spawn_poses').perform(context)
    pose_list = [p.strip() for p in raw_poses.split(';') if p.strip()]

    # Package Directories
    pkg_stonefish = get_package_share_directory('cirtesu_stonefish') 
    pkg_mav2ros = get_package_share_directory('bluerov_mav2ros')
    pkg_core = get_package_share_directory('bluerov2_cirtesu_core')
    # Files
    world_scn_path = os.path.join(pkg_stonefish, 'scenarios/cirtesu', 'multi_robot_cirtesu.scn')
    robot_scn_rel_path =os.path.join(pkg_stonefish, 'scenarios/cirtesu', 'bluerov2_cirtesu_alpha.scn')

    # robot_scn_rel_path = "$(find cirtesu_stonefish)/scenarios/cirtesu/bluerov2_cirtesu_alpha.scn"
    worker_launch_path = os.path.join(pkg_stonefish, 'launch', 'single_robot.launch.py')

    launch_list = []

    # A. The Tank State Publisher (Static Environment)
    tank_xacro = os.path.join(pkg_core, 'urdf', 'cirtesu', 'cirtesu.urdf.xacro')
    tank_desc = Command(['xacro ', tank_xacro])
    
    launch_list.append(Node(
        package='robot_state_publisher',
        executable='robot_state_publisher',
        name='tank_state_publisher',
        output='screen',
        parameters=[{'robot_description': tank_desc}],
        # Remap standard /robot_description to /tank_description to avoid conflict
        remappings=[('/robot_description', '/cirtesu/robot_description')]
    ))

    # B. Static TF for World -> Tank
    launch_list.append(Node(
        package='tf2_ros',
        executable='static_transform_publisher',
        arguments=["0", "0", "0", "0", "3.1416", "0", "world_ned", "cirtesu_tank"]
    ))

    # C. RViz (One instance for everyone)
    rviz_config = os.path.join(pkg_core, 'config', 'bluerov_sim.rviz')
    launch_list.append(Node(
        package='rviz2',
        executable='rviz2',
        name='rviz2',
        arguments=['-d', rviz_config]
    ))
    # ---------------------------------------------------------
    # 2. Dynamic Scenario Generation 
    # ---------------------------------------------------------
    with open(world_scn_path, 'r') as f:
        world_content = f.read()

    if "</scenario>" not in world_content:
        raise Exception("Invalid .scn file: missing </scenario> tag")
    
    base_content = world_content.replace("</scenario>", "")
    robots_xml = ""

    for i in range(num_robots):
        robot_name = f"bl2_{i}"
        
        # Position Logic
        if i < len(pose_list):
            parts = [float(x) for x in pose_list[i].split(',')]
            x = parts[0] if len(parts) > 0 else 0.0
            y = parts[1] if len(parts) > 1 else 0.0
            z = parts[2] if len(parts) > 2 else 0.0
            yaw = parts[3] if len(parts) > 3 else 0.0
            pos_str = f"{x} {y} {z}"
            orient_str = f"0.0 0.0 {yaw}"
        else:
            pos_str = f"3.0 {i * 1.5} 0.2" 
            orient_str = "0.0 0.0 1.57"

        robots_xml += f"""
        <include file="{robot_scn_rel_path}">
            <arg name="vehicle_name" value="{robot_name}"/>
            <arg name="position" value="{pos_str}"/>
            <arg name="orientation" value="{orient_str}"/>
        </include>
        """

    final_scenario_content = base_content + robots_xml + "\n</scenario>"

    # Save to Temp File
    temp_scn = tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.scn')
    temp_scn.write(final_scenario_content)
    temp_scn.close()

   

    # ---------------------------------------------------------
    # 3. Launch Stonefish (Using YOUR preferred method)
    # ---------------------------------------------------------
    stonefish_launch = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            PathJoinSubstitution([
                FindPackageShare('stonefish_ros2'), 'launch', 'stonefish_simulator.launch.py'
            ])
        ),
        launch_arguments={
            'simulation_data': PathJoinSubstitution([
                FindPackageShare('cirtesu_stonefish'), 'data'
            ]),
            # HERE IS THE CHANGE: We point to the temp file, not the static one
            'scenario_desc': temp_scn.name, 
            'simulation_rate': '300.0', # Recommended for stability
            'window_res_x': '1200',
            'window_res_y': '800',
            'rendering_quality': 'low'
        }.items()
    )
    
    launch_list.append(stonefish_launch)

    # ---------------------------------------------------------
    # 4. Launch Robots (The Workers)
    # ---------------------------------------------------------
    for i in range(num_robots):
        robot_launch = IncludeLaunchDescription(
            PythonLaunchDescriptionSource(worker_launch_path),
            launch_arguments={
                'robot_id': str(i),       
                'base_ns': 'bl2_'      
            }.items()
        )
        # Robot 0 starts at T+0s, Robot 1 at T+3s, Robot 2 at T+6s...
        delayed_launch = TimerAction(
            period=3.0 * i, 
            actions=[robot_launch]
        )

        launch_list.append(delayed_launch)

    return launch_list

def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('num_robots', default_value='2'),
        DeclareLaunchArgument('spawn_poses', default_value=''),
        OpaqueFunction(function=launch_setup)
    ])