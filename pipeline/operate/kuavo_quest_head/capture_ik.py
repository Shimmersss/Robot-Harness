#!/usr/bin/python3
"""在项目 VR 会话中适配现场已核对的 IK；原厂工作区保持只读。"""
import hashlib
from pathlib import Path
import sys

# 原厂 IK 在任一只手高过肩时把肩俯仰限到 20°/s，现场跟随抬手明显滞后；手低于肩时仍为 120°/s。
RAISED_SHOULDER_VEL_LIMIT = 60.0


def trigger_bend(travel):
    """左右前扳机共用的平滑曲线，前段分配更多弯曲量，后段逐渐降低增益。"""
    x = min(1.0, max(0.0, travel))
    return int(100 * x * (1.5 - 0.5 * x) + 0.5)


def adapt(source):
    if hashlib.sha256(source).hexdigest() != "c5b18002c991471f9d3baa4a82299900052b6e133b393d378b51d10cd52624cb":
        raise RuntimeError("IK 版本变化，请重新核对手势与左右手适配")
    code = source.decode()
    for original, replacement in (
        ("        if self.__send_srv:", "        if self.__send_srv and self.capture.mode == 'controller':"),
        ("        self.arm_control_mode_sub = rospy.Subscriber(",
         "        from ocs2_msgs.msg import mpc_target_trajectories\n"
         "        self.capture_echo_sub = rospy.Subscriber('/humanoid_mpc_target_arm', mpc_target_trajectories, self.capture.observe_echo, queue_size=1)\n"
         "        self.arm_control_mode_sub = rospy.Subscriber("),
        ("        if len(msg.data) >= 2:", "        self.capture.observe_mode(msg.data)\n        if len(msg.data) >= 2:"),
        ("left_hand_position[i] = int(100.0 * joyStick_data.left_trigger)",
         "left_hand_position[i] = trigger_bend(joyStick_data.left_trigger)"),
        ("right_hand_position[i] = int(100.0 * joyStick_data.right_trigger)",
         "right_hand_position[i] = trigger_bend(joyStick_data.right_trigger)"),
        # 原厂启动确认为双扳机过半或双手 OK；X+A 请求模式 2 时同样放行，等待期间即共享项目层状态。
        ("            while not self.quest3_arm_info_transformer.is_runing:\n",
         "            while not (self.quest3_arm_info_transformer.is_runing or self.capture.start_requested):\n"),
        ("                self.hand_finger_data_process(0)\n                if self.stop_event.is_set():\n",
         "                self.hand_finger_data_process(0)\n                self.capture.share_state(starting=True)\n"
         "                if self.stop_event.is_set():\n"),
        ("shoulder_vel_limit = 20.0  # deg/s",
         f"shoulder_vel_limit = {RAISED_SHOULDER_VEL_LIMIT!r}  # deg/s，项目适配"),
        ("class IkRos", "from capture_ik import trigger_bend\nfrom arm_capture import ArmCapture, arm_limits\n\nclass IkRos"),
        ("        self.quest3_arm_info_transformer = ", "        self.capture = ArmCapture(arm_limits(model_file))\n        self.quest3_arm_info_transformer = "),
        ("        self.sensor_data_raw = msg", "        self.capture.joints(msg.joint_data.joint_q)\n        self.sensor_data_raw = msg"),
        ("        self.hand_finger_data = [left_finger_joints, right_finger_joints]",
         "        self.hand_finger_data = [left_finger_joints, right_finger_joints]\n"
         "        self.capture.pose(quest_bone_poses_msg.is_hand_tracking, quest_bone_poses_msg.is_high_confidence, left_finger_joints, right_finger_joints)"),
        ("    def arm_mode_callback(self, msg):",
         "    def arm_mode_callback(self, msg):\n        self.capture.controller_request(msg.data)"),
        ("            is_runing_last = is_runing", "            if self.capture.tick(self):\n                rate.sleep()\n                continue\n            is_runing_last = is_runing"),
        ("        if self.hold_arm_timer is None:\n            self.pub.publish(msg)",
         "        if self.hold_arm_timer is None:\n            self.capture.publish(self, msg, arm_agl_limited)"),
        ("robot_hand_position.left_hand_position = left_hand_position\n            robot_hand_position.right_hand_position = right_hand_position",
         "robot_hand_position.left_hand_position = right_hand_position\n            robot_hand_position.right_hand_position = left_hand_position"),
    ):
        if code.count(original) != 1:
            raise RuntimeError("无法匹配 IK 适配位置：" + original)
        code = code.replace(original, replacement)
    return code


if __name__ == "__main__":
    import rospkg
    # roslaunch 可能传入 catkin 的 devel 转发脚本；从已解析的包定位实际源码。
    src = Path(rospkg.RosPack().get_path("motion_capture_ik")) / "scripts/ik_ros_uni.py"
    if Path(sys.argv[1]).name != src.name:
        raise RuntimeError("此适配器仅用于 Python IK")
    sys.argv = [str(src), *sys.argv[2:]]
    sys.path.insert(0, str(src.parent))
    exec(compile(adapt(src.read_bytes()), str(src), "exec"), {"__file__": str(src), "__name__": "__main__"})
