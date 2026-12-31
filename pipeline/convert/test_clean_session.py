"""长录制清洗：周期识别、停顿、质检、清单校验和切包核对。"""
import json
from pathlib import Path

import numpy as np
import pytest

from pipeline.convert import clean_session as cs
from pipeline.record.check_bag import CAMERAS, COMMANDS, STATES


def fake(duration=20.0):
    """右手字段对应物理左手，5 秒合拢、12 秒松手，8 到 10 秒手臂停住。"""
    data = {"duration_s": np.array(duration), "state_stride": np.array(10)}
    camera = np.arange(0, duration, 1 / 15)
    for topic in CAMERAS:
        data["t" + topic] = camera.copy()
        data["captured" + topic] = (camera * 1e9).astype(np.int64) + 5_000_000_000
        data["crc" + topic] = np.arange(len(camera), dtype=np.uint32)
    raw = np.arange(0, duration, 0.001)
    data["t" + STATES[0]] = raw
    joints = np.zeros((len(raw[::10]), 28))
    command_t = np.arange(0, duration, 0.05)
    arm = np.repeat(np.interp(command_t, [0, 8, 10, duration], [0, 0.4, 0.4, 0.9])[:, None], 14, 1)
    joints[:, 12:26] = np.interp(raw[::10], command_t, arm[:, 0])[:, None]
    data["v" + STATES[0]] = joints
    data["t" + STATES[1]] = np.arange(0, duration, 0.005)
    data["v" + STATES[1]] = np.zeros((len(data["t" + STATES[1]]), 12))
    data["t" + COMMANDS[0]] = data["t" + COMMANDS[1]] = command_t
    data["v" + COMMANDS[0]] = arm
    hand = np.zeros((len(command_t), 12))
    hand[(command_t >= 5) & (command_t < 12), 6:] = 58
    data["v" + COMMANDS[1]] = hand
    for topic, value in ((cs.FAULT, 0.0), (cs.STANCE, 1.0)):
        data["t" + topic], data["v" + topic] = raw, np.full(len(raw), value)
    return data


def test_grip_cycle_uses_physical_side():
    assert cs.grip_cycles(fake(), "left") == [{"close_s": 5.0, "release_s": 12.0}]
    assert cs.grip_cycles(fake(), "right") == []


def test_unreleased_grip_is_kept():
    data = fake()
    data["v" + COMMANDS[1]][:, 6:][data["t" + COMMANDS[1]] >= 12] = 58
    assert cs.grip_cycles(data, "left") == [{"close_s": 5.0, "release_s": None}]


def test_clean_clip_is_training_ready_and_idle_is_reported():
    report = cs.quality(fake(), 2.0, 14.0)
    assert report["training_ready"], report["issues"]
    (begin, end), = report["idle_spans_s"]
    assert begin == pytest.approx(8, abs=0.11) and end == pytest.approx(10, abs=0.11)


def test_late_arrival_is_not_a_dropped_frame():
    data, topic = fake(), CAMERAS[1]
    late = (data["t" + topic] > 6) & (data["t" + topic] < 6.6)
    data["t" + topic][late] = 6.6
    report = cs.quality(data, 2.0, 14.0)
    assert report["max_gap_s"][topic] > 0.5
    assert report["training_ready"], report["issues"]


def test_dropped_frames_faults_and_stance_block_training():
    data, topic = fake(), CAMERAS[1]
    keep = ~((data["t" + topic] > 6) & (data["t" + topic] < 6.5))
    for key in ("t", "captured", "crc"):
        data[key + topic] = data[key + topic][keep]
    report = cs.quality(data, 2.0, 14.0)
    assert not report["training_ready"] and report["capture"][topic]["gaps"] == 1
    assert cs.quality(data, 8.0, 14.0)["training_ready"]
    data["v" + cs.FAULT][9000] = 3
    data["v" + cs.STANCE][9000] = 0
    issues = "".join(cs.quality(data, 8.0, 14.0)["issues"])
    assert "故障码" in issues and "站立" in issues


def drop(data, topic, keep, keys=("t", "captured", "crc")):
    for key in keys:
        data[key + topic] = data[key + topic][keep]


@pytest.mark.parametrize("lost", [(2, 6), (10, 14), (0, 6), (10, 20), (1, 15)])
def test_missing_picture_at_either_end_blocks_training(lost):
    data, topic = fake(), CAMERAS[1]
    t = data["t" + topic]
    drop(data, topic, (t < lost[0]) | (t >= lost[1]))
    report = cs.quality(data, 2.0, 14.0)
    assert not report["training_ready"]
    assert "丢帧" in "".join(report["issues"])


def test_recording_that_ends_with_the_clip_is_still_ready():
    report = cs.quality(fake(), 0.0, 20.0)
    assert report["training_ready"], report["issues"]


@pytest.mark.parametrize("topic, label", [(cs.FAULT, "电机故障码"), (cs.STANCE, "站立标志")])
def test_missing_safety_signal_is_not_reported_as_healthy(topic, label):
    data = fake()
    full = data["t" + topic]
    drop(data, topic, full < 1, ("t", "v"))
    report = cs.quality(data, 2.0, 14.0)
    assert not report["training_ready"] and f"没有采到{label}" in report["issues"]
    if topic == cs.FAULT:
        assert report["motor_faults"] is None
    data = fake()
    drop(data, topic, (full < 5) | (full > 7), ("t", "v"))
    assert f"{label}最长间隔" in "".join(cs.quality(data, 2.0, 14.0)["issues"])


@pytest.mark.parametrize("change", [
    {"id": "a1"}, {"use": "train"}, {"end_s": 99}, {"close_s": 9}, {"start_s": 5.5, "end_s": 5.0},
])
def test_bad_segment_is_rejected(change):
    good = {"id": "A1", "use": "sim", "start_s": 1, "end_s": 5, "close_s": 3, "release_s": None}
    cs.check_segments([good, {**good, "id": "A2", "start_s": 5, "end_s": 8, "close_s": 6}], 20)
    with pytest.raises(ValueError):
        cs.check_segments([{**good, **change}], 20)


def test_overlap_is_rejected():
    item = {"use": "sim", "close_s": None, "release_s": None}
    with pytest.raises(ValueError, match="重叠"):
        cs.check_segments([{**item, "id": "A1", "start_s": 0, "end_s": 5},
                           {**item, "id": "A2", "start_s": 4, "end_s": 8}], 20)


def test_cut_keeps_stamps_and_payload(tmp_path: Path):
    rosbag1 = pytest.importorskip("rosbags.rosbag1")
    source = tmp_path / "source.bag"
    with rosbag1.Writer(source) as writer:
        link = writer.add_connection("/x", "std_msgs/msg/String", msgdef="string data\n",
                                     md5sum="992ce8a1687cec8c8bd883ec73ca41d1", latching=0)
        for i in range(100):
            raw = f"{i:04d}".encode()
            writer.write(link, 10**18 + i * 10**8, len(raw).to_bytes(4, "little") + raw)
    result = cs.cut_clip(source, tmp_path / "clip.bag", 2.0, 4.0)
    assert result["messages"] == 21 and result["payload_hash_match"]
    with rosbag1.Reader(tmp_path / "clip.bag") as reader:
        rows = [(stamp, bytes(raw)) for _, stamp, raw in reader.messages()]
    assert rows[0] == (10**18 + 2 * 10**9, b"\x04\x00\x00\x000020") and rows[-1][0] == 10**18 + 4 * 10**9
    with pytest.raises(FileExistsError):
        cs.cut_clip(source, tmp_path / "clip.bag", 2.0, 4.0)
    assert json.dumps(result)


def test_bag_without_stance_can_be_scanned_but_is_not_training_ready(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace as NS

    topics = [t for t in cs.SCAN_TOPICS if t != cs.STANCE]
    links = [NS(topic=t, msgtype="") for t in topics]
    message = NS(
        header=NS(stamp=NS(sec=1, nanosec=0)), data=np.zeros(4, np.uint8), position=np.zeros(14),
        joint_data=NS(joint_q=np.zeros(28)), left_hand_position=np.zeros(6), right_hand_position=np.zeros(6),
    )
    reader = NS(start_time=0, end_time=10**9, connections=links, deserialize=lambda raw, kind: message,
                messages=lambda connections: ((c, i * 10**8, b"x") for i in range(10) for c in connections))
    monkeypatch.setattr(cs, "open_ros1", lambda *a: nullcontext(reader))
    data = cs.scan("old.bag")
    assert len(data["t" + cs.STANCE]) == 0
    report = cs.quality(data, 0.0, 0.9)
    assert "没有采到站立标志" in report["issues"] and not report["training_ready"]
    links.pop(0)
    with pytest.raises(cs.InvalidBag, match="缺少话题"):
        cs.scan("old.bag")
