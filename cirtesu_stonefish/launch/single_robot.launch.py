import os
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, LogInfo, OpaqueFunction, TimerAction # <--- Added TimerAction
from launch.substitutions import LaunchConfiguration, Command
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory

def launch_setup(context, *args, **kwargs):
    # Get the launch arguments
    robot_id = LaunchConfiguration('robot_id').perform(context)
    base_ns = LaunchConfiguration('base_ns').perform(context)
    pkg_core = get_package_share_directory('bluerov2_cirtesu_core')
    xacro_file = os.path.join(pkg_core, 'urdf', 'bluerov2_alpha', 'bluerov2_alpha.xacro')
   
    # --- DYNAMIC PORT CALCULATION ---
    rid = int(robot_id)
    
    # 1. Namespace: e.g., /bluerov0, /bluerov1
    namespace = f"{base_ns}{rid}"
    robot_description_content = Command([
        'xacro ', xacro_file,
        ' prefix:=', namespace, '/', # Pass prefix to Xacro
        # ' namespace:=', namespace 
    ])
    # 2. SITL Port for ardusim_patch (UDP) -> 9002, 9012, 9022...
    sitl_port = 9002 + (rid * 10)
    
    # 3. Mavlink Port for node.py -> 14445, 14455, 14465...
    mavlink_port = 14445 + (rid * 10)
    server_port = 14550 + (rid * 10)
    mavlink_url = f"udp:127.0.0.1:{mavlink_port}"
    robot_work_dir = f"/tmp/ardupilot_robot_{rid}"
    os.makedirs(robot_work_dir, exist_ok=True)
    # 4. ArduPilot Instance Flag (-I0, -I1, -I2)
    instance_flag = f"-I{rid}" 
    sys_id = rid + 1
    # Path to params
    # NOTE: Ensure 'bluerov_mav2ros' is the correct package name for where this file lives
    param_file_path = os.path.join(
        get_package_share_directory('bluerov_mav2ros'),
        'param',
        'stonefish_multirobot.params'
    )

    mode = LaunchConfiguration('mode').perform(context)

    # --- DEFINE THE SERVER NODE ---
    server_sim_node = Node(
        package='cirtesu_stonefish',
        executable='server_sim.py',
        name='stonefish_server',
        namespace=namespace,
        output='screen',
        parameters=[{
            'mavlink_url': f"udp:127.0.0.1:{server_port}",
            'control_mode': mode
        }]
    )

    delayed_server_sim = TimerAction(
        period=30.0,
        actions=[server_sim_node]
    )

    return [
        LogInfo(msg=f"--- Launching Robot {rid} : NS={namespace} : SITL={sitl_port} ---"),

        # 1. Main Bridge Node
        Node(
            package='bluerov_mav2ros',
            executable='node.py',
            name='bluerov_mav2ros',
            namespace=namespace,
            # output='screen',
            parameters=[{'mavlink_url': mavlink_url}]
        ),

        Node(
            package='robot_state_publisher',
            executable='robot_state_publisher',
            name='robot_state_publisher',
            namespace=namespace,
            output='screen',
            parameters=[{
                'robot_description': robot_description_content,
            }]
        ),

        # 2. Odom to TF (To visualize in Rviz)
        Node(
            package='cirtesu_stonefish',
            executable='odom2tf.py',
            name='odom2tf',
            # output='screen',
            namespace=namespace,
        ),
        
        # 3. Patch Node (Physics Bridge)
        Node(
            package='cirtesu_stonefish',
            executable='ardusim_patch.py',
            name='ardusim_patch',
            namespace=namespace,
            # output='screen',
            parameters=[{'sitl_port': sitl_port}]
        ),
       

        # 5. ArduSub Simulation Instance
        ExecuteProcess(
            cmd=[
                'sim_vehicle.py', 
                '-v', 'ArduSub', 
                '--model', 'JSON', 
                '--map', 
                '-L', 'CIRTESU', 
                '-m', 
                '--streamrate=-1',
                instance_flag, 
                f"--sysid={sys_id}",
                f"--out=udp:127.0.0.1:{mavlink_port}",
                f"--add-param-file={param_file_path}",
            ],
            # output='screen',
        ),
        
        # 6. The Delayed Server Node
        delayed_server_sim 
    ]

def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument(
            'mode', 
            default_value='CMD_VEL', 
            description='Control Mode: CMD_VEL or PWM'
        ),
        DeclareLaunchArgument('robot_id', default_value='0'),
        DeclareLaunchArgument('base_ns', default_value='bl2_'),
        OpaqueFunction(function=launch_setup)
    ])