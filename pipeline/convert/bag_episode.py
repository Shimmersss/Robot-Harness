"""把 Kuavo ROS1 bag 对齐为可查询的单条演示。"""

import json
import math
import struct
from array import array
from bisect import bisect_left
from collections import Counter
from contextlib import ExitStack, contextmanager
from decimal import Decimal, DecimalException
from itertools import accumulate
from operator import index as integer
from statistics import median
from types import SimpleNamespace

from pipeline.record.check_bag import CAMERAS, COMMANDS, MAX_GAP_NS, STATES, TopicStats

CAMERA_KEYS = ("head_cam_h", "wrist_cam_l", "wrist_cam_r")
METADATA_TOPICS = {
    camera.replace("/image_raw/compressed", "/metadata"): camera for camera in CAMERAS
}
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
CLOCK_WINDOW = 75  # 帧，15 Hz 下 5 秒
JOINT_NAMES = [
    f"{side}_{part}_{joint}"
    for side in ("left", "right")
    for part, size in (("arm", 7), ("hand", 6))
    for joint in range(1, size + 1)
]


class InvalidBag(ValueError):
    pass


@contextmanager
def open_ros1(path, topics):
    """优先用 AnyReader。仅在打开失败时排除无关话题的异常自定义定义。"""
    from rosbags.highlevel import AnyReader, AnyReaderError

    with ExitStack() as stack:
        try:
            reader = stack.enter_context(AnyReader([path]))
        except (AnyReaderError, KeyError, ValueError, SyntaxError):
            # AnyReader 打开时即解析所有消息定义，早于 messages 的话题过滤。
            from rosbags.rosbag1 import Reader
            from rosbags.typesys import (
                Stores,
                TypesysError,
                get_types_from_msg,
                get_typestore,
            )

            raw = stack.enter_context(Reader(path))
            store = get_typestore(Stores.EMPTY)
            needed = [c for c in raw.connections if c.topic in topics]
            try:
                for c in needed:
                    store.register(get_types_from_msg(c.msgdef.data, c.msgtype))
                for c in needed:
                    if c.digest and store.generate_msgdef(c.msgtype)[1] != c.digest:
                        raise InvalidBag(f"{c.topic} 消息定义摘要不匹配")
            except (TypesysError, KeyError, SyntaxError) as exc:
                raise InvalidBag(f"必需话题消息定义无效：{exc}") from exc
            reader = SimpleNamespace(
                connections=raw.connections,
                start_time=raw.start_time,
                end_time=raw.end_time,
                messages=raw.messages,
                deserialize=store.deserialize_ros1,
            )
        yield reader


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


def _header_ns(msg):
    """兼容 rosbags 的标准化时间和原生 ROS1 时间，缺失或无效以 0 表示。"""
    stamp = getattr(getattr(msg, "header", None), "stamp", None)
    try:
        sec = integer(getattr(stamp, "sec", getattr(stamp, "secs", None)))
        ns = integer(getattr(stamp, "nanosec", getattr(stamp, "nsecs", None)))
    except (TypeError, ValueError, OverflowError):
        return 0
    if 0 <= sec <= 0xFFFFFFFF and 0 <= ns < 1_000_000_000:
        return sec * 1_000_000_000 + ns
    return 0


def _arrival(raw):
    """只读 RealSense ROS1 Header + string json_data，保留毫秒小数精度。"""
    try:
        _, sec, ns, frame_len = struct.unpack_from("<4I", raw)
        size = struct.unpack_from("<I", raw, 16 + frame_len)[0]
        if len(raw) != 20 + frame_len + size or ns >= 1_000_000_000 or not (sec or ns):
            return None
        data = json.loads(bytes(raw[20 + frame_len :]), parse_float=Decimal)
        if not isinstance(data, dict) or data.get("clock_domain") != "global_time":
            return None
        value = data.get("time_of_arrival")
        if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
            return None
        ms = Decimal(value)
        if not ms.is_finite() or not 0 < ms < (2**32) * 1000:
            return None
        return sec * 1_000_000_000 + ns, round(ms * 1_000_000)
    except (struct.error, TypeError, ValueError, DecimalException, RecursionError):
        return None


def _delta_stats(values):
    values = list(values)
    if not values:
        return {"n": 0, "median_ms": None, "p95_abs_ms": None, "max_abs_ms": None}
    center = median(values)
    absolute = sorted(map(abs, values))
    return {
        "n": len(values),
        "median_ms": center / 1e6,
        "p95_abs_ms": absolute[math.ceil(0.95 * len(values)) - 1] / 1e6,
        "max_abs_ms": absolute[-1] / 1e6,
    }


def _stamp_order(stamps):
    previous = None
    duplicate = backward = 0
    for stamp in stamps:
        if previous is not None:
            duplicate += int(stamp == previous)
            backward += int(stamp < previous)
        previous = stamp
    return {"duplicate": duplicate, "backward": backward}


def _clock_jumped(headers, late):
    """逐帧找时钟跳变，短片和首尾也能查到。

    跳变时时标间隔突然多出（或少掉）一段，延迟下限从此同量降低（或升高）。
    丢帧也会让间隔变大，但下限不变。拥堵改变延迟时，时标间隔照常。
    """
    steps = [b - a for a, b in zip(headers, headers[1:])]
    if not steps:
        return False
    usual = median(steps)
    before = accumulate(late, min)
    after = list(accumulate(reversed(late), min))[-2::-1]
    return any(
        abs(step - usual) > CAMERA_TOLERANCE_NS
        and abs(a - b) > CAMERA_TOLERANCE_NS
        and abs((a - b) - (step - usual)) < CAMERA_TOLERANCE_NS
        for step, a, b in zip(steps, before, after)
    )


def capture_stamps(headers, received):
    """按拍摄时标去掉单帧晚到，返回 (对齐时间, 说明)。时标不可靠时原样返回录包时间。

    每路各用自己的中位延迟换算，正常帧仍落在通常的收图时刻，相机时钟整体偏快或偏慢不影响结果。
    """
    if len(headers) != len(received) or not all(headers):
        return received, {"source": "bag", "reason": "拍摄时标缺失"}
    if any(b <= a for a, b in zip(headers, headers[1:])):
        return received, {"source": "bag", "reason": "拍摄时标重复或倒退"}
    delays = [b - h for h, b in zip(headers, received)]
    shift = round(median(delays))
    late = [d - shift for d in delays]
    # 拥堵只会让延迟变大，各时段最快的一帧仍然稳定。时钟跳变或漂移才会移动这个下限。
    starts = [*range(0, len(late) - CLOCK_WINDOW + 1, CLOCK_WINDOW), max(0, len(late) - CLOCK_WINDOW)]
    floors = [min(late[i:i + CLOCK_WINDOW]) for i in starts]
    if max(floors) - min(floors) > CAMERA_TOLERANCE_NS or _clock_jumped(headers, late):
        return received, {"source": "bag", "reason": "拍摄时标与录包时间偏差不稳定"}
    return [h + shift for h in headers], {
        "source": "header", "shift_ms": shift / 1e6, "late_max_ms": max(late) / 1e6,
        "late_frames": sum(d > CAMERA_TOLERANCE_NS for d in late),
    }


class _CameraTiming:
    """仅暂存每条图像的时间和配对索引，不复制图像或高频信号。"""

    def __init__(self, topics):
        self.topics = topics
        self.headers = {topic: array("q") for topic in topics.values()}
        self.head = array("q")
        self.wrists = {topics[key]: array("q") for key in CAMERA_KEYS[1:]}
        self.unmatched = dict.fromkeys(self.wrists, 0)
        self.capture = {}
        self.metadata_counts = Counter()
        self.arrivals = {topic: {} for topic in topics.values()}

    def metadata(self, connection, raw):
        topic = METADATA_TOPICS[connection.topic]
        self.metadata_counts[topic] += 1
        if topic not in self.wrists or connection.msgtype not in (
            "realsense2_camera/msg/Metadata",
            "realsense2_camera/Metadata",
        ):
            return
        item = _arrival(raw)
        if item is not None:
            stamp, arrival = item
            # 同一路相同时间若有多条元数据，不任取其中一条。
            records = self.arrivals[topic]
            records[stamp] = None if stamp in records else arrival

    def metadata_report(self, topic, headers):
        records = self.arrivals[topic]
        counts = Counter(headers) if records else {}
        deltas = _delta_stats(
            arrival - h
            for h, arrival in records.items()
            if arrival is not None and counts[h] == 1
        )
        return {
            "messages": self.metadata_counts[topic],
            "arrival_minus_header": deltas,
            "unmatched_or_ignored": self.metadata_counts[topic] - deltas["n"],
        }

    def report(self, times, overlap_count):
        head = self.topics["head_cam_h"]
        cameras = {}
        for key, topic in self.topics.items():
            stamps, headers = times[topic], self.headers[topic]
            entry = cameras[key] = {
                "topic": topic,
                "messages": len(headers),
                "metadata": self.metadata_report(topic, headers),
                "header_missing_or_invalid": headers.count(0),
                "header_order": _stamp_order(h for h in headers if h),
                "bag_order": _stamp_order(stamps),
                "header_minus_bag": _delta_stats(
                    h - b for h, b in zip(headers, stamps) if h
                ),
            }
            if topic in self.capture:
                entry["capture_alignment"] = self.capture[topic]
            if topic == head:
                continue
            indices = self.wrists[topic]
            bag, header, relative = array("q"), array("q"), array("q")
            for i, j in zip(self.head, indices):
                bag.append(stamps[j] - times[head][i])
                if headers[j] and self.headers[head][i]:
                    header.append(headers[j] - self.headers[head][i])
                    relative.append(header[-1] - bag[-1])
            entry["unmatched_in_overlap"] = self.unmatched[topic]
            entry["exported_pairs"] = {
                "reused_wrist": _stamp_order(indices)["duplicate"],
                "missing_either_header": len(bag) - len(header),
                "bag_minus_head": _delta_stats(bag),
                "header_minus_head": _delta_stats(header),
                "relative_header_minus_bag": _delta_stats(relative),
                "header_outside_tolerance": sum(
                    abs(v) > CAMERA_TOLERANCE_NS for v in header
                ),
                "relative_outside_tolerance": sum(
                    abs(v) > CAMERA_TOLERANCE_NS for v in relative
                ),
            }
        return {
            "alignment": ("capture_time_with_median_delay"
                          if any(c["source"] == "header" for c in self.capture.values())
                          else "nearest_bag_record_time"),
            "tolerance_ms": CAMERA_TOLERANCE_NS / 1e6,
            "head_in_overlap": overlap_count,
            "exported": len(self.head),
            "cameras": cameras,
            "note": (
                "各相机用拍摄时标加本路中位延迟配对，时标不可靠的一路按 bag 记录时间配对，见 capture_alignment。"
                "以下时差均为原始录包时差。各相机统计全段，重复和回退比较相邻有效时间。"
                "未匹配数以共同覆盖内头帧计，配对差仅统计写入帧，方向为腕减头。"
                "相对偏差是两路 header 减记录时间之差，可能包含时钟偏移和传输延迟。"
                "metadata 只对同一路唯一同戳的 RealSense global_time 计算原始 "
                "time_of_arrival（毫秒）减图像 header，其他类型仅计数。"
                "超差仅沿用相机配对容差作诊断，不影响保留帧或验收。"
            ),
        }


def read_episode(
    path,
    db,
    camera_profile=DEFAULT_CAMERA_PROFILE,
    hand_profile=DEFAULT_HAND_PROFILE,
    *,
    camera_timing=True,
    teacher=None,
    camera_clock=None,
    source_frames=None,
):
    """遥操以通常的收图时刻对齐，晚到的帧按拍摄时标放回原位。旧版自动采集用校正后的原图时标。

    camera_timing=False 时不读拍摄时标，全部按录包时间配对。
    """
    from rosbags.highlevel import AnyReaderError
    from rosbags.rosbag1 import ReaderError

    profile, camera_topics = resolve_camera_profile(camera_profile)
    h_profile, hand_mapping = resolve_hand_profile(hand_profile)
    topic_to_camera = {topic: key for key, topic in camera_topics.items()}
    timing = _CameraTiming(camera_topics) if camera_timing or teacher is not None else None
    state_headers = {k:array("q") for k in STATES} if teacher is not None else None
    topics = CAMERAS + STATES + COMMANDS
    stats = {topic: TopicStats() for topic in topics}
    times = {topic: [] for topic in topics}
    signals = {topic: [] for topic in STATES + COMMANDS}
    try:
        with open_ros1(path, topics) as reader:
            connections = [connection for connection in reader.connections if connection.topic in stats]
            if not connections:
                raise InvalidBag("bag 中没有项目所需的相机或动作话题")
            if timing is not None:
                connections.extend(c for c in reader.connections if c.topic in METADATA_TOPICS)
            start_ns, end_ns = reader.start_time, reader.end_time
            for connection, stamp, raw in reader.messages(connections=connections):
                topic = connection.topic
                if timing is not None and topic in METADATA_TOPICS:
                    timing.metadata(connection, raw)
                    continue
                msg = reader.deserialize(raw, connection.msgtype)
                try:
                    if topic in CAMERAS:
                        if timing is not None:
                            timing.headers[topic].append(_header_ns(msg))
                        payload = msg.data.tobytes()
                        db.execute(
                            "INSERT INTO images VALUES (?, ?, ?, ?)",
                            (topic_to_camera[topic], len(times[topic]), image_type(payload), payload),
                        )
                    else:
                        if state_headers is not None and topic in state_headers:
                            state_headers[topic].append(_header_ns(msg))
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
    alignment_times = times
    if teacher is not None:
        from pipeline.convert.collection_time import SourceClock

        if h_profile != "swapped_hands" or profile != "swapped_wrists":
            raise InvalidBag("当前 L2 执行器要求物理左右手和腕图使用实测互换映射")
        teacher.match(times, signals)
        clock = SourceClock(camera_clock, teacher.begin, teacher.end)
        alignment_times = {
            k: clock.stamps(k, timing.headers[k], times[k], camera=True) for k in CAMERAS
        }
        for topic in STATES:
            alignment_times[topic] = clock.stamps(topic, state_headers[topic], times[topic], camera=False)
        camera_start = max(alignment_times[t][0] for t in CAMERAS)
        camera_end = min(alignment_times[t][-1] for t in CAMERAS)
        if camera_start > teacher.begin or camera_end < teacher.end:
            raise InvalidBag("三路图像未覆盖本次完整执行")
        camera_start, camera_end = teacher.begin, teacher.end
    elif timing is not None:
        alignment_times = dict(times)
        for topic in CAMERAS:
            if times[topic]:
                alignment_times[topic], timing.capture[topic] = capture_stamps(timing.headers[topic], times[topic])
        if all(times[t] for t in CAMERAS):
            camera_start = max(start_ns, *(alignment_times[t][0] for t in CAMERAS))
            camera_end = min(alignment_times[t][-1] for t in CAMERAS)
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
    for head_index, stamp in enumerate(alignment_times[head_topic]):
        if not camera_start <= stamp <= camera_end:
            continue
        wrists = [nearest(alignment_times[topic], stamp, CAMERA_TOLERANCE_NS) for topic in wrist_topics]
        if timing is not None:
            for topic, idx in zip(wrist_topics, wrists):
                if idx is None:
                    timing.unmatched[topic] += 1
        state_indices = [nearest(alignment_times[topic], stamp, SIGNAL_TOLERANCE_NS) for topic in STATES]
        if None in wrists + state_indices:
            dropped += 1
            continue
        state_parts = [signals[topic][index] for topic, index in zip(STATES, state_indices)]
        if teacher is not None:
            action = teacher.at(stamp)
        else:
            action_parts = []
            for command, state in zip(COMMANDS, STATES):
                if times[command]:
                    index = nearest(times[command], stamp, SIGNAL_TOLERANCE_NS)
                    source = command
                else:
                    # 缺少整路指令时，按约定使用下一张头部图像对应的反馈。
                    head_times = alignment_times[head_topic]
                    index = None
                    if head_index + 1 < len(head_times):
                        index = nearest(times[state], head_times[head_index + 1], SIGNAL_TOLERANCE_NS)
                    source = state
                if index is not None:
                    action_parts.append(signals[source][index])
            action = interleave(*action_parts, hand_profile=h_profile) if len(action_parts) == len(COMMANDS) else None
        if action is None:
            dropped += 1
            continue
        if teacher is not None and source_frames is not None:
            source = {"aligned_index": frame_count, **teacher.target_times(stamp)}
            for key, topic, idx in zip(CAMERA_KEYS, (head_topic, *wrist_topics), (head_index, *wrists)):
                source[key] = {
                    "image_index": idx, "raw_ns": timing.headers[topic][idx],
                    "controller_ns": alignment_times[topic][idx], "receipt_ns": times[topic][idx],
                }
            for name, topic, idx in zip(("arm_feedback_ns", "hand_feedback_ns"), STATES, state_indices):
                source[name] = alignment_times[topic][idx]
            source_frames.append(source)
        db.execute(
            "INSERT INTO frames VALUES (?, ?, ?, ?, ?, ?, ?)",
            (frame_count, stamp - start_ns, head_index, *wrists,
             json.dumps(interleave(*state_parts, hand_profile=h_profile)),
             json.dumps(action)),
        )
        if frame_count == 0:
            first_frame_ns = stamp
        if timing is not None:
            timing.head.append(head_index)
            for topic, idx in zip(wrist_topics, wrists):
                timing.wrists[topic].append(idx)
        last_frame_ns = stamp
        frame_count += 1
    if last_frame_ns - first_frame_ns <= 2_000_000_000:
        errors.append("对齐帧覆盖不足或等于 2 秒")

    result = {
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
        "action_sources": {"arm": "verified_l2_target", "hand": "verified_l2_target"} if teacher is not None else {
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
    if timing is not None:
        result["camera_timing"] = timing.report(times, frame_count + dropped)
        if teacher is not None:
            result["camera_timing"].update(
                alignment="clock_corrected_header",
                clock=clock.report,
                note="头图与双腕按各自 Header 减实测跨机钟差配对。状态用控制机 Header，"
                     "动作用不晚于该头图的最后一拍发布目标。原始录包时差只作审计。",
            )
    return result
