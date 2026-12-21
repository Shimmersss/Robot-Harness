"""为已导入的录制建立独立的 28 轴姿态和异常索引。"""

from contextlib import closing
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from pipeline.convert.bag_episode import FPS, SIGNAL_TOLERANCE_NS, InvalidBag, nearest, open_ros1, vector
from pipeline.record.check_bag import CAMERAS, STATES
from web import episodes

MOTOR = "/sensor_data_motor/motor_error_code"
INDEX_LOCK = Lock()


def analyze(path, frames, start_ns):
    from rosbags.highlevel import AnyReaderError
    from rosbags.rosbag1 import ReaderError

    signals = {topic: [] for topic in (*CAMERAS, STATES[0], MOTOR)}
    joints = []
    events = []

    def event(kind, topic, start, end, **detail):
        events.append({
            "kind": kind, "topic": topic, "time_s": (start - start_ns) / 1e9,
            "end_s": (end - start_ns) / 1e9, **detail,
        })

    last_fault = ()
    motor_samples = 0
    fault_start = None
    try:
        with open_ros1(path, (STATES[0], MOTOR)) as bag:
            selected = [connection for connection in bag.connections if connection.topic in signals]
            if selected:
                for connection, stamp, raw in bag.messages(connections=selected):
                    topic = connection.topic
                    if topic == STATES[0]:
                        try:
                            pose = vector(bag.deserialize(raw, connection.msgtype).joint_data.joint_q, 28)
                        except (AttributeError, InvalidBag, TypeError, ValueError):
                            continue
                        joints.append(pose)
                    elif topic == MOTOR:
                        codes = getattr(bag.deserialize(raw, connection.msgtype), "data", ())
                        if len(codes) != 28:
                            continue
                        motor_samples += 1
                        fault = tuple((i + 1, int(code)) for i, code in enumerate(codes) if code)
                        if fault != last_fault:
                            if last_fault:
                                event("motor", MOTOR, fault_start, stamp, codes=last_fault)
                            last_fault = fault
                            fault_start = stamp
                    signals[topic].append(stamp)
    except (AnyReaderError, ReaderError) as exc:
        raise InvalidBag(f"无法读取诊断话题：{exc}") from exc
    if last_fault:
        event("motor", MOTOR, fault_start, signals[MOTOR][-1], codes=last_fault)

    for topic in (*CAMERAS, STATES[0]):
        threshold = 1.5e9 / FPS if topic in CAMERAS else SIGNAL_TOLERANCE_NS
        stamps = signals[topic]
        for previous, stamp in zip(stamps, stamps[1:]):
            if stamp - previous > threshold:
                event("camera_gap" if topic in CAMERAS else "joint_gap", topic, previous, stamp)
        if topic == STATES[0] and frames:
            if not stamps:
                event("joint_gap", topic, start_ns + frames[0][0], start_ns + frames[-1][0])
            else:
                first, last = start_ns + frames[0][0], start_ns + frames[-1][0]
                if stamps[0] - first > threshold:
                    event("joint_gap", topic, first, stamps[0])
                if last - stamps[-1] > threshold:
                    event("joint_gap", topic, stamps[-1], last)

    aligned = {head for _, head in frames}
    if all(signals[topic] for topic in CAMERAS):
        first = max(signals[topic][0] for topic in CAMERAS)
        last = min(signals[topic][-1] for topic in CAMERAS)
        for head, stamp in enumerate(signals[CAMERAS[0]]):
            if first <= stamp <= last and head not in aligned:
                event("alignment", CAMERAS[0], stamp, stamp)

    poses = []
    for stamp, _ in frames:
        index = nearest(signals[STATES[0]], stamp + start_ns, SIGNAL_TOLERANCE_NS)
        poses.append(joints[index] if index is not None else None)
    return {
        "poses": poses, "motor_samples": motor_samples,
        "events": sorted(events, key=lambda item: item["time_s"]),
    }


def replay_index(root, inbox, episode_id):
    episode_path = episodes.episode_path(root, episode_id)
    cache = root / f"{episode_id}.replay-v1.json"
    with INDEX_LOCK:
        if cache.is_file():
            return json.loads(cache.read_text(encoding="utf-8"))
        with closing(episodes.connect(episode_path)) as db:
            info = episodes.metadata(db)
            frames = db.execute("SELECT stamp_ns, head FROM frames ORDER BY id").fetchall()
        try:
            source = episodes.source_bag(inbox, info["file"])
        except InvalidBag as exc:
            raise InvalidBag("原始 Bag 不在导入目录，无法补建 3D 姿态及异常索引。") from exc
        before = episodes.snapshot(source)
        expected_digest = info.get("bag_sha256") or episode_id
        with source.open("rb") as stream:
            if episodes.bag_digest(stream) != expected_digest:
                raise InvalidBag("原始 Bag 与已导入记录不一致。")
        result = analyze(source, frames, int(info["start_ns"]))
        if episodes.snapshot(source) != before:
            raise InvalidBag("原始 Bag 在读取时发生变化，请重试。")
        with NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", prefix=".replay-", delete=False) as out:
            temp = Path(out.name)
            try:
                json.dump(result, out, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                out.flush()
                temp.replace(cache)
            finally:
                temp.unlink(missing_ok=True)
        return result
