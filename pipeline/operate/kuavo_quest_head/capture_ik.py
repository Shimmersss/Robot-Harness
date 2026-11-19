#!/usr/bin/python3
"""在项目 VR 会话中适配现场已核对的 IK；原厂工作区保持只读。"""
import hashlib
from pathlib import Path
import sys


def adapt(source):
    if hashlib.sha256(source).hexdigest() != "c5b18002c991471f9d3baa4a82299900052b6e133b393d378b51d10cd52624cb":
        raise RuntimeError("IK 版本变化，请重新核对手势与左右手适配")
    code = source.decode()
    for original, replacement in (
        ("class IkRos", "from arm_capture import ArmCapture\n\nclass IkRos"),
        ("        self.quest3_arm_info_transformer = ", "        self.capture = ArmCapture()\n        self.quest3_arm_info_transformer = "),
        ("        self.sensor_data_raw = msg", "        self.capture.joints(msg.joint_data.joint_q)\n        self.sensor_data_raw = msg"),
        ("        self.hand_finger_data = [left_finger_joints, right_finger_joints]",
         "        self.hand_finger_data = [left_finger_joints, right_finger_joints]\n"
         "        self.capture.pose(quest_bone_poses_msg.is_hand_tracking, quest_bone_poses_msg.is_high_confidence, left_finger_joints, right_finger_joints)"),
        ("            is_runing_last = is_runing", "            if self.capture.tick(self):\n                rate.sleep()\n                continue\n            is_runing_last = is_runing"),
        ("        if self.hold_arm_timer is None:\n            self.pub.publish(msg)",
         "        if self.hold_arm_timer is None:\n            self.capture.publish(self, msg)"),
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
