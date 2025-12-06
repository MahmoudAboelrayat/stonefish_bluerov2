#!/usr/bin/env python3
import rclpy
from rclpy.node import Node

import socket
import struct
import json
import time 

from std_msgs.msg import Float64MultiArray
from sensor_msgs.msg import NavSatFix
from sensor_msgs.msg import Imu
from nav_msgs.msg import Odometry
from sensor_msgs.msg import FluidPressure
from mavros_msgs.msg import RCOut


from tf_transformations import quaternion_from_euler, euler_from_quaternion

import numpy as np

class Patch(Node):
    def __init__(self, node_name, namespace):
        super().__init__(node_name, namespace=namespace)
        self.declare_parameter('sitl_port', 9002)
        self.declare_parameter('sitl_ip', '127.0.0.1')
        
        self.sitl_port = self.get_parameter('sitl_port').value
        self.sitl_ip = self.get_parameter('sitl_ip').value
        # Subscribers
        self.create_subscription(Imu, "imu/data", self._imu_callback, 1),
        self.create_subscription(NavSatFix, "gps", self._gps_callback, 1),
        self.create_subscription(Odometry, "navigator/odometry", self._odom_callback, 1),
        self.create_subscription(FluidPressure, "pressure", self._barometer_callback, 1)

        # Publishers
        self.pub_pwm = self.create_publisher(Float64MultiArray, "setpoint/pwm", 1)
        self.rc_out_pub = self.create_publisher(RCOut, "/bluerov2/rc/out", 1)
        # Publish everything
        self.timer = self.create_timer(1/50, self.looper)

        self.sock_sitl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # self.sock_sitl.bind(('', 9012))
        self.sock_sitl.bind(('', self.sitl_port))
        self.sock_sitl.settimeout(0.1)

        self.imu = None
        self.gps = None
        self.odom = None
        self.barometer = None
        
        self.gps_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) # IPV4, UDP
        self.gps_addr = ("127.0.0.1", 5760)


        self.namespace = self.get_namespace()

    def _imu_callback(self, msg):
        self.imu = msg

    def _gps_callback(self, msg):
        self.gps = msg

    def _odom_callback(self, msg):
        self.odom = msg
    def _barometer_callback(self, msg):
        self.barometer = msg.fluid_pressure


    def looper(self):
        if self.imu is None or self.odom is None:
            self.get_logger().info("Wating for callbacks", once=False)
            time.sleep(.5)
            return
        
        self.get_logger().info("Callbacks received", once=True)
        
        try:
            data, address = self.sock_sitl.recvfrom(100)
        except Exception as ex:
            time.sleep(0.01)
            return 
    
        parse_format = 'HHI16H'
        magic = 18458

        if len(data) != struct.calcsize(parse_format):
            print("got packet of len %u, expected %u" % (len(data), struct.calcsize(parse_format)))
            return 
        
        decoded = struct.unpack(parse_format,data)

        if magic != decoded[0]:
            print("Incorrect protocol magic %u should be %u" % (decoded[0], magic))
            return 

        frame_rate_hz = decoded[1]
        frame_count = decoded[2]
        pwm = decoded[3:]
        


        if self.namespace=='/blueboat':
            TAM = np.array([[.5, .5],[1, -1]])
            pwm_setpoint_polar = np.array([(pwm[2]-1500)/500, (pwm[0]-1500)/500])
            pwm_setpoint = np.matmul(np.linalg.pinv(TAM), pwm_setpoint_polar)
        else:
            pwm_thrusters = pwm[0:8]
            pwm_setpoint = [(x-1500)/400 for x in pwm_thrusters]

        # print(pwm_setpoint)

        # print(pwm_setpoint)
        msg_pwm = Float64MultiArray(data=pwm_setpoint)
        msg_rc_out = RCOut(channels=pwm_thrusters)
        # Publish pwm 
        self.pub_pwm.publish(msg_pwm)
        self.get_logger().info(f"Published PWM: {msg_pwm.data}", once=True)
        self.rc_out_pub.publish(msg_rc_out)
        # Set mesasges
        accel = (self.imu.linear_acceleration.x, self.imu.linear_acceleration.y, self.imu.linear_acceleration.z)
        gyro = (self.imu.angular_velocity.x, self.imu.angular_velocity.y, self.imu.angular_velocity.z)
        
        pose_position = (
            self.odom.pose.pose.position.x,
            self.odom.pose.pose.position.y,
            self.odom.pose.pose.position.z
        )

        pose_attitude = euler_from_quaternion([
            self.odom.pose.pose.orientation.x,
            self.odom.pose.pose.orientation.y,
            self.odom.pose.pose.orientation.z,
            self.odom.pose.pose.orientation.w
        ])
        # pose_attitude = (pose_attitude[0]+3.1416, pose_attitude[1], pose_attitude[2])

        twist_linear = (
            self.odom.twist.twist.linear.x,
            self.odom.twist.twist.linear.y,
            self.odom.twist.twist.linear.z,
            self.odom.twist.twist.angular.x,
            self.odom.twist.twist.angular.y,
            self.odom.twist.twist.angular.z,
        )
        
        c_time = self.get_clock().now().to_msg()
        c_time = c_time.sec + c_time.nanosec/1e9

        # build JSON format
        # Build barometer format
        #print(pose_attitude)
        barometer_fmt = {
            "pressure": self.barometer,  # Presión en hPa o la unidad que estés utilizando
        }
        IMU_fmt = {
            "gyro" : gyro,
            "accel_body" : accel
        }
        JSON_fmt = {
            "timestamp" : c_time,
            "imu" : IMU_fmt,
            "position" : pose_position,
            "attitude" : pose_attitude,
            "velocity" : twist_linear,                  
        }
        JSON_string = "\n" + json.dumps(JSON_fmt,separators=(',', ':')) + "\n"

        # Send to AP
        self.sock_sitl.sendto(bytes(JSON_string,"ascii"), address)


def main(args=None):
    rclpy.init(args=args)
    
    # Enviar JSON inicial al arrancar para que ArduSub empiece a recibir
    init_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    init_json = json.dumps({"timestamp": time.time()}) + "\n"
    init_sock.sendto(init_json.encode(), ("127.0.0.1", 9003))  # o 9002 si es blueboat
    init_sock.close()

    patch = Patch(node_name="ardusim_patch_test", namespace='bluerov2')
    # patch = Patch(node_name="ardusim_patch", namespace='blueboat')
    
    rclpy.spin(patch)

    # Destroy the node explicitly, otherwise it will be done automatically
    # when the garbage collector destroys the node object)
    patch.destroy_node()
    rclpy.shutdown()


if __name__ == "__main__":
    main()
