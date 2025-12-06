#!/usr/bin/env python3
"""
ROS2 MAVLink Bridge with Predefined Control Mode
- Parameter 'control_mode': 'PWM' (RC Override) or 'CMD_VEL' (Twist)
- No auto-switching: The mode is locked at startup.
"""

import rclpy
from rclpy.node import Node
from geometry_msgs.msg import Twist
from std_msgs.msg import Int32, Bool, Float64
from mavros_msgs.msg import OverrideRCIn
from nav_msgs.msg import Odometry
from pymavlink import mavutil
import numpy as np
import time

class CmdVelMAV(Node):
    def __init__(self):
        super().__init__('mavlink_bridge')

        # ---------------- 1. Parameters ----------------
        self.declare_parameter('mavlink_url', 'udp:127.0.0.1:14550')
        self.declare_parameter('control_mode', 'PWM')  # Default to PWM (RC Override)
        
        connection_string = self.get_parameter('mavlink_url').value
        self.control_mode = self.get_parameter('control_mode').value.upper()

        self.get_logger().info(f"--- BRIDGE STARTED ---")
        self.get_logger().info(f"MAVLink URL:  {connection_string}")

        # ---------------- 2. MAVLink Connection ----------------
        try:
            self.mav = mavutil.mavlink_connection(connection_string)
            self.mav.wait_heartbeat(timeout=5)
        except Exception as e:
            self.get_logger().error(f"Connection failed: {e}")
        
        self.get_logger().info("connection established")
        self.target_system = self.mav.target_system
        self.target_component = self.mav.target_component
        
        # State Variables
        self.rc_channel_values = [1500] * 18
        
        # ---------------- 3. Velocity Mapping -----------------
        # (Polynomial coefficients for Thruster curve)
        coefficients = np.array([
            1.3871668161975536e-25, -2.080750463000313e-21, 1.3983334487807407e-17,
            -5.543948233018681e-14, 1.4359451930265564e-10, -2.5387836010458446e-07,
            0.0003102899349247361, -0.25886076958834003, 141.07497402237286,
            -45353.82880615414, 6531725.54047377
        ])
        x_pwm = np.linspace(1100, 1900, 801)
        y_vel = np.polyval(coefficients, x_pwm)
        self.velocidades = np.zeros(801)
        for idx in range(len(x_pwm)):
            self.velocidades[idx] = -y_vel[idx] if idx < 400 else y_vel[idx]

        # ---------------- 4. Dynamic Topic Handling ----------------
        ns = self.get_namespace()
        
        # If no namespace (single robot), force specific prefixes
        if ns == '/' or not ns:
            topic_prefix_std = '/bluerov/'
            topic_prefix_legacy = '/bluerov2/' 
            self.get_logger().info("No namespace: Using defaults (/bluerov/ and /bluerov2/)")
        else:
            topic_prefix_std = '' 
            topic_prefix_legacy = '' 
            self.get_logger().info(f"Namespace '{ns}' detected: Using relative topics")

        # Define Topic Names
        t_cmd_vel = f"{topic_prefix_std}cmd_vel"
        t_rc = f"{topic_prefix_legacy}rc/override"  # Uses legacy prefix if no NS
        t_alt = f"{topic_prefix_legacy}global_position/rel_alt" # Uses legacy prefix if no NS
        
        t_camera = f"{topic_prefix_std}camera"
        t_arm = f"{topic_prefix_std}arm_disarm"
        t_odom = f"{topic_prefix_std}navigator/odometry"
        
        # ---------------- 5. Subscribers ----------------
        # We subscribe to BOTH, but logic inside callback decides what to ignore
        self.create_subscription(Twist, t_cmd_vel, self.cmd_vel_callback, 10)
        self.create_subscription(OverrideRCIn, t_rc, self.channel_pwm_callback, 10)
        
        self.create_subscription(Int32, t_camera, self.cam_callback, 10)
        self.create_subscription(Bool, t_arm, self.arm_callback, 10)
        self.create_subscription(Odometry, t_odom, self.odom_callback, 10)

        # ---------------- 6. Publishers ----------------
        self.depth_publisher = self.create_publisher(Float64, t_alt, 10)

        # ---------------- 7. Timers ----------------
        self.heartbeat_timer = self.create_timer(1.0, self.send_heartbeat)
        self.mav_timer = self.create_timer(0.02, self.process_mavlink)
        self.get_logger().info("Setting MANUAL mode and arming ROV...")
        self.set_mode("manual")
        self.get_logger().info(f"Control Mode: {self.control_mode}")

        time.sleep(0.5)  # small delay to allow mode change
        self.arm_throttle(True)

        self.get_logger().info("CmdVelMAV Node Initialized")
    # ---------------- MAVLink Helpers -------------------
    def send_heartbeat(self):
        self.mav.mav.heartbeat_send(
            mavutil.mavlink.MAV_TYPE_SURFACE_BOAT,
            mavutil.mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
            0, 0, 0
        )

    def odom_callback(self, msg: Odometry):
        z_value = msg.pose.pose.position.z
        out_msg = Float64()
        out_msg.data = -z_value
        self.depth_publisher.publish(out_msg)

    def process_mavlink(self):
        """Process incoming MAVLink messages to prevent timeout"""
        while True:
            msg = self.mav.recv_match(blocking=False)
            if msg is None:
                break

    def set_rc_channel_pwm(self, channel_id, pwm):
        if channel_id < 1 or channel_id > 18:
            self.get_logger().warn(f"Invalid RC channel: {channel_id}")
            return
        
        self.rc_channel_values[channel_id-1] = int(pwm)
        self.mav.mav.rc_channels_override_send(
            self.target_system,
            self.target_component,
            *self.rc_channel_values
        )

    def arm_throttle(self, arm: bool):
        if arm:
            self.mav.arducopter_arm()
            self.get_logger().info("ROV Armed")
        else:
            self.mav.arducopter_disarm()
            self.get_logger().info("ROV Disarmed")

    def set_mode(self, mode):
        """Set ArduSub mode"""
        mode = mode.upper()
        if mode not in self.mav.mode_mapping():
            self.get_logger().warn(f"Unknown mode: {mode}")
            return
        mode_id = self.mav.mode_mapping()[mode]
        self.mav.set_mode(mode_id)
        self.get_logger().info(f"Mode set to {mode}")

    # ---------------- cmd_vel callback -----------------
    def cmd_vel_callback(self, msg):
        # --- MODE CHECK ---
        if self.control_mode != 'CMD_VEL':
            return # Ignore message if not in correct mode
        # ------------------

        # Map velocities to thrusters
        self.map_velocity(msg.linear.x, 5, "X")
        self.map_velocity(msg.linear.y, 6, "Y")
        self.map_velocity(msg.linear.z, 3, "Z")
        self.map_velocity(msg.angular.z, 4, "Yaw")
        self.map_velocity(msg.angular.y, 1, "Pitch")
        self.map_velocity(msg.angular.x, 2, "Roll")
        

    def map_velocity(self, value, channel, name=""):
        if -1.0 <= value <= 1.0 and value != 0.0:
            idx = np.argmin(np.abs(self.velocidades - value))
            pwm = idx + 1100
            self.set_rc_channel_pwm(channel, pwm)
        else:
            self.set_rc_channel_pwm(channel, 1500)
  
    # ---------------- RC Override Callback -----------------
    def channel_pwm_callback(self, msg):
        # --- MODE CHECK ---
        if self.control_mode != 'PWM':
            return # Ignore message if not in correct mode
        # ------------------
        
        # Original logic kept as requested
        for i in range(8):
            self.set_rc_channel_pwm(i+1, msg.channels[i])
            self.get_logger().info(f"PWM Override Received (ch {i+1}): {msg.channels[i]}")

    # ---------------- Camera callback ------------------
    def cam_callback(self, msg):
        # Camera works in ANY mode
        pwm = msg.data
        if 1100 <= pwm <= 1900:
            self.set_rc_channel_pwm(15, pwm)
            time.sleep(3) # Your original blocking sleep logic
            self.servvelant = pwm
            self.set_rc_channel_pwm(15, 1500)

    # ---------------- Arm/Disarm callback ---------------
    def arm_callback(self, msg: Bool):
        self.arm_throttle(msg.data)

def main(args=None):
    rclpy.init(args=args)
    node = CmdVelMAV()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        node.arm_throttle(False)
    finally:
        node.destroy_node()
        rclpy.shutdown()

if __name__ == "__main__":
    main()