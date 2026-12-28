"""通过 SSH 运行的 ROS 只读采样器。"""

import base64
import json
import math
import sys
import threading
import time

import roslib.message
import rospy


CAMERAS = {
    "/head_camera/color/image_raw/compressed": ("head_cam_h", lambda m: m.data, 0.15),
    "/left_wrist_camera/color/image_raw/compressed": ("wrist_cam_l", lambda m: m.data, 0.15),
    "/right_wrist_camera/color/image_raw/compressed": ("wrist_cam_r", lambda m: m.data, 0.15),
}
CAMERA_KEYS = {spec[0] for spec in CAMERAS.values()}
TOPICS = {
    "/sensors_data_raw": ("joints", lambda m: m.joint_data.joint_q, 0.25),
    "/dexhand/state": ("hands", lambda m: m.position, 0.25),
    "/kuavo_arm_traj": ("arm_command", lambda m: m.position, 0.25),
    "/control_robot_hand_position": (
        "hand_command", lambda m: list(m.left_hand_position) + list(m.right_hand_position), 0.25,
    ),
    "/sensor_data_motor/motor_error_code": ("motor_errors", lambda m: m.data, 0.5),
    "/humanoid/mpc/arm_control_mode": ("arm_mode", lambda m: m.data, 0.5),
    "/quest_joystick_data": ("triggers", lambda m: (m.left_trigger, m.right_trigger), 0.1),
    "/leju_quest_bone_poses": ("quest_frames", lambda m: [1], 0.5),
    "/kuavo_vla/headless_state": ("headless", lambda m: [int(m.data.startswith("已校准"))], 0.5),
}


def main():
    rospy.init_node("kuavo_web_monitor", anonymous=True, disable_signals=True)
    pending = {}
    last = {}
    subscribers = {}
    lock = threading.Lock()
    enabled = set()

    def read_previews():
        nonlocal enabled
        for line in sys.stdin.buffer:
            with lock:
                enabled = set(line.decode("ascii").strip().split(",")) & CAMERA_KEYS
        rospy.signal_shutdown("已关闭网页监看")

    threading.Thread(target=read_previews, daemon=True).start()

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
            if key not in CAMERA_KEYS or key in enabled:
                pending[key] = result

    next_poll = 0
    previous = None
    while not rospy.is_shutdown():
        now = time.monotonic()
        with lock:
            previews = enabled
        if previews != previous or now >= next_poll:
            previous = previews
            next_poll = now + 2
            topics = {**TOPICS, **{topic: spec for topic, spec in CAMERAS.items() if spec[0] in previews}}
            for topic in subscribers.keys() - topics.keys():
                subscribers.pop(topic).unregister()
            try:
                published = rospy.get_published_topics()
                present = {topic for topic, _ in published}
                print(json.dumps({"key": "ros_topics", "value": {
                    spec[0]: topic in present for topic, spec in {**CAMERAS, **TOPICS}.items()
                }}), flush=True)
                for topic, msg_name in published:
                    if topic in topics and topic not in subscribers:
                        msg_type = roslib.message.get_message_class(msg_name)
                        if msg_type is not None:
                            subscribers[topic] = rospy.Subscriber(
                                topic, msg_type, receive, topics[topic], queue_size=1,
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
