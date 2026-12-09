"""把 Kuavo ROS1 bag 对齐为可查询的单条演示。"""

from bisect import bisect_left
import json
import math

from pipeline.record.check_bag import CAMERAS, STATES, COMMANDS, MAX_GAP_NS, TopicStats

CAMERA_KEYS = ("head_cam_h", "wrist_cam_l", "wrist_cam_r")
DEFAULT_CAMERA_PROFILE = "standard"
CAMERA_PROFILES = {
    "standard": {
        "head_cam_h": CAMERAS[0],
        "wrist_cam_l": CAMERAS[1],
        "wrist_cam_r": CAMERAS[2],
    },
    "swapped_wrists": {
        "head_cam_h": CAMERAS[0],
        "wrist_cam_l": CAMERAS[2],
        "wrist_cam_r": CAMERAS[1],
    },
}
DEFAULT_HAND_PROFILE = "standard"
HAND_PROFILES = {
    "standard": {
        "left_hand": "left",
        "right_hand": "right",
    },
    "swapped_hands": {
        "left_hand": "right",
        "right_hand": "left",
    },
}
FPS = 15
CAMERA_TOLERANCE_NS = 50_000_000
SIGNAL_TOLERANCE_NS = 100_000_000
JOINT_NAMES = [
    f"{side}_{part}_{joint}"
    for side in ("left", "right")
    for part, size in (("arm", 7), ("hand", 6))
    for joint in range(1, size + 1)
]


class InvalidBag(ValueError):
    pass


def vector(values, size, scale=1.0, lower=-math.inf, upper=math.inf):
    if len(values) != size:
        raise InvalidBag(f"需要 {size} 维，收到 {len(values)} 维")
    result = [float(value) for value in values]
    if any(not math.isfinite(value) or not lower <= value <= upper for value in result):
        raise InvalidBag("数据含非有限值或超出量程")
    return [value * scale for value in result]


def signal(topic, msg):
    if topic == STATES[0]:
        return vector(msg.joint_data.joint_q[12:26], 14)
    if topic == COMMANDS[0]:
        return vector(msg.position, 14, math.pi / 180)
    values = msg.position if topic == STATES[1] else [*msg.left_hand_position, *msg.right_hand_position]
    return vector(values, 12, 0.01, 0, 100)


def interleave(arms, hands, hand_profile=DEFAULT_HAND_PROFILE):
    profile, _ = resolve_hand_profile(hand_profile)
    left_hand, right_hand = (hands[6:], hands[:6]) if profile == "swapped_hands" else (hands[:6], hands[6:])
    return arms[:7] + left_hand + arms[7:] + right_hand


def nearest(stamps, target, tolerance):
    if not stamps:
        return None
    index = bisect_left(stamps, target)
    choices = range(max(0, index - 1), min(len(stamps), index + 1))
    closest = min(choices, key=lambda item: abs(stamps[item] - target))
    return closest if abs(stamps[closest] - target) <= tolerance else None


def image_type(payload):
    if payload.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    raise InvalidBag("相机数据不是 JPEG 或 PNG 压缩图像")


def resolve_camera_profile(camera_profile=DEFAULT_CAMERA_PROFILE):
    profile = DEFAULT_CAMERA_PROFILE if camera_profile in (None, "") else camera_profile
    if not isinstance(profile, str) or profile not in CAMERA_PROFILES:
        raise InvalidBag(f"未知的相机映射配置：{camera_profile}")
    return profile, dict(CAMERA_PROFILES[profile])


def resolve_hand_profile(hand_profile=DEFAULT_HAND_PROFILE):
    profile = DEFAULT_HAND_PROFILE if hand_profile in (None, "") else hand_profile
    if not isinstance(profile, str) or profile not in HAND_PROFILES:
        raise InvalidBag(f"未知的灵巧手映射配置：{hand_profile}")
    return profile, dict(HAND_PROFILES[profile])


def read_episode(path, db, camera_profile=DEFAULT_CAMERA_PROFILE, hand_profile=DEFAULT_HAND_PROFILE):
    from rosbags.highlevel import AnyReader, AnyReaderError
    from rosbags.rosbag1 import ReaderError

    profile, camera_topics = resolve_camera_profile(camera_profile)
    h_profile, hand_mapping = resolve_hand_profile(hand_profile)
    topic_to_camera = {topic: key for key, topic in camera_topics.items()}
    topics = CAMERAS + STATES + COMMANDS
    stats = {topic: TopicStats() for topic in topics}
    times = {topic: [] for topic in topics}
    signals = {topic: [] for topic in STATES + COMMANDS}
    try:
        with AnyReader([path]) as reader:
            connections = [connection for connection in reader.connections if connection.topic in stats]
            if not connections:
                raise InvalidBag("bag 中没有项目所需的相机或动作话题")
            start_ns, end_ns = reader.start_time, reader.end_time
            for connection, stamp, raw in reader.messages(connections=connections):
                topic = connection.topic
                msg = reader.deserialize(raw, connection.msgtype)
                try:
                    if topic in CAMERAS:
                        payload = msg.data.tobytes()
                        db.execute(
                            "INSERT INTO images VALUES (?, ?, ?, ?)",
                            (topic_to_camera[topic], len(times[topic]), image_type(payload), payload),
                        )
                    else:
                        signals[topic].append(signal(topic, msg))
                except (AttributeError, InvalidBag) as exc:
                    raise InvalidBag(f"{topic} 在录制后 {(stamp - start_ns) / 1e9:.3f} 秒：{exc}") from exc
                stats[topic].add(stamp)
                times[topic].append(stamp)
    except (AnyReaderError, ReaderError) as exc:
        raise InvalidBag(f"无法读取 ROS1 bag：{exc}") from exc

    required = CAMERAS + STATES
    errors = [f"缺少 {topic}" for topic in required if not times[topic]]
    camera_start = max(stats[topic].first_ns for topic in CAMERAS)
    camera_end = min(stats[topic].last_ns for topic in CAMERAS)
    overlap = max(0, camera_end - camera_start)
    if overlap <= 2_000_000_000:
        errors.append("三路相机共同覆盖不足或等于 2 秒")
    for topic in required:
        entry = stats[topic]
        if entry.count and max(entry.max_gap_ns, entry.first_ns - camera_start,
                               camera_end - entry.last_ns) > MAX_GAP_NS:
            errors.append(f"{topic} 中断超过 1 秒或未覆盖相机时段")

    head_topic = camera_topics["head_cam_h"]
    wrist_topics = (camera_topics["wrist_cam_l"], camera_topics["wrist_cam_r"])
    frame_count = 0
    dropped = 0
    first_frame_ns = last_frame_ns = 0
    for head_index, stamp in enumerate(times[head_topic]):
        if not camera_start <= stamp <= camera_end:
            continue
        wrists = [nearest(times[topic], stamp, CAMERA_TOLERANCE_NS) for topic in wrist_topics]
        state_indices = [nearest(times[topic], stamp, SIGNAL_TOLERANCE_NS) for topic in STATES]
        if None in wrists + state_indices:
            dropped += 1
            continue
        state_parts = [signals[topic][index] for topic, index in zip(STATES, state_indices)]
        action_parts = []
        for command, state in zip(COMMANDS, STATES):
            if times[command]:
                index = nearest(times[command], stamp, SIGNAL_TOLERANCE_NS)
                source = command
            else:
                # 缺少整路指令时，按约定使用下一张头部图像对应的反馈。
                head_times = times[head_topic]
                index = None
                if head_index + 1 < len(head_times):
                    index = nearest(times[state], head_times[head_index + 1], SIGNAL_TOLERANCE_NS)
                source = state
            if index is not None:
                action_parts.append(signals[source][index])
        if len(action_parts) != len(COMMANDS):
            dropped += 1
            continue
        db.execute(
            "INSERT INTO frames VALUES (?, ?, ?, ?, ?, ?, ?)",
            (frame_count, stamp - start_ns, head_index, *wrists,
             json.dumps(interleave(*state_parts, hand_profile=h_profile)),
             json.dumps(interleave(*action_parts, hand_profile=h_profile))),
        )
        if frame_count == 0:
            first_frame_ns = stamp
        last_frame_ns = stamp
        frame_count += 1
    if last_frame_ns - first_frame_ns <= 2_000_000_000:
        errors.append("对齐帧覆盖不足或等于 2 秒")

    return {
        "start_ns": str(start_ns),
        "duration_s": (end_ns - start_ns) / 1e9,
        "camera_overlap_s": overlap / 1e9,
        "camera_profile": profile,
        "camera_topics": camera_topics,
        "hand_profile": h_profile,
        "hand_mapping": hand_mapping,
        "fps": FPS,
        "frame_count": frame_count,
        "dropped_frames": dropped,
        "quality": "passed" if not errors else "failed",
        "quality_errors": errors,
        "action_sources": {
            part: topic if times[topic] else f"next_frame:{state}"
            for part, topic, state in zip(("arm", "hand"), COMMANDS, STATES)
        },
        "topics": {
            topic: {
                "count": entry.count,
                "hz": ((entry.count - 1) * 1e9 / (entry.last_ns - entry.first_ns)
                       if entry.last_ns > entry.first_ns else None),
                "max_gap_s": entry.max_gap_ns / 1e9,
            }
            for topic, entry in stats.items()
        },
    }
