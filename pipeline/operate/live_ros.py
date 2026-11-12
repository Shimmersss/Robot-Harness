"""通过 SSH 运行的 ROS 只读采样器。"""

import base64
import json
import math
import threading
import time

import roslib.message
import rospy


TOPICS = {
    "/head_camera/color/image_raw/compressed": ("head_cam_h", lambda m: m.data, 0.15),
    "/left_wrist_camera/color/image_raw/compressed": ("wrist_cam_l", lambda m: m.data, 0.15),
    "/right_wrist_camera/color/image_raw/compressed": ("wrist_cam_r", lambda m: m.data, 0.15),
    "/sensors_data_raw": ("joints", lambda m: m.joint_data.joint_q, 0.25),
    "/dexhand/state": ("hands", lambda m: m.position, 0.25),
    "/kuavo_arm_traj": ("arm_command", lambda m: m.position, 0.25),
    "/control_robot_hand_position": (
        "hand_command", lambda m: list(m.left_hand_position) + list(m.right_hand_position), 0.25,
    ),
    "/sensor_data_motor/motor_error_code": ("motor_errors", lambda m: m.data, 0.5),
    "/humanoid/mpc/arm_control_mode": ("arm_mode", lambda m: m.data, 0.5),
}


def main():
    rospy.init_node("kuavo_web_monitor", anonymous=True, disable_signals=True)
    pending = {}
    last = {}
    subscribers = {}
    lock = threading.Lock()

    def receive(msg, spec):
        key, read, interval = spec
        now = time.monotonic()
        with lock:
            if now - last.get(key, -math.inf) < interval:
                return
            last[key] = now
        try:
            value = read(msg)
            if isinstance(value, (bytes, bytearray)):
                result = {"key": key, "image": base64.b64encode(value).decode("ascii")}
            else:
                result = {"key": key, "value": [v if math.isfinite(v) else None for v in value]}
        except (TypeError, AttributeError, ValueError):
            return
        with lock:
            pending[key] = result

    next_poll = 0
    while not rospy.is_shutdown():
        now = time.monotonic()
        if now >= next_poll:
            next_poll = now + 2
            try:
                for topic, msg_name in rospy.get_published_topics():
                    if topic in TOPICS and topic not in subscribers:
                        msg_type = roslib.message.get_message_class(msg_name)
                        if msg_type is not None:
                            subscribers[topic] = rospy.Subscriber(
                                topic, msg_type, receive, TOPICS[topic], queue_size=1,
                                buff_size=2**22,
                            )
                ready = rospy.get_param("/hardware/is_ready", None)
                print(json.dumps({"key": "hardware_ready", "value": ready}), flush=True)
            except (OSError, rospy.ROSException):
                pass
        with lock:
            batch = list(pending.values())
            pending.clear()
        for item in batch:
            print(json.dumps(item, allow_nan=False), flush=True)
        time.sleep(0.04)


if __name__ == "__main__":
    main()
