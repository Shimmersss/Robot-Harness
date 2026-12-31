"""用现有合成 bag 及内存 SQLite 检查时序诊断与旧版导入行为。"""

import json
import sqlite3
import struct
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from pipeline.convert.bag_episode import CAMERAS, METADATA_TOPICS, STATES, capture_stamps, read_episode
from pipeline.convert.test_camera_mapping import _build_fake_rosbags_modules
from web.episodes import SCHEMA


def _read(modules, **options):
    with patch.dict(sys.modules, modules), closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA)
        result = read_episode(Path("synthetic.bag"), db, **options)
        json.dumps(result, allow_nan=False)
        return result, db.execute("SELECT * FROM frames ORDER BY id").fetchall()


def test_old_bag_missing_all_headers_preserves_frames_and_quality():
    modules = _build_fake_rosbags_modules()
    result, frames = _read(modules)
    legacy, original = _read(modules, camera_timing=False)
    report = result.pop("camera_timing")
    assert result == legacy and frames == original
    assert report["head_in_overlap"] == 46
    assert report["exported"] == len(frames) == 45
    for camera in report["cameras"].values():
        assert camera["header_missing_or_invalid"] == 46
        assert camera["header_minus_bag"]["median_ms"] is None
    pairs = report["cameras"]["wrist_cam_l"]["exported_pairs"]
    assert pairs["missing_either_header"] == 45
    assert pairs["header_outside_tolerance"] == 0


def test_skew_order_missing_and_swapped_topics_do_not_change_alignment():
    modules = _build_fake_rosbags_modules()
    api = modules["rosbags.highlevel"]

    class Reader(api.AnyReader):
        def messages(self, connections=None):
            for conn, stamp, raw in super().messages(connections):
                if raw == (CAMERAS[1], 22):
                    continue
                if raw[0] == CAMERAS[2] and 0 < raw[1] < 45:
                    stamp += 5_000_000
                yield conn, stamp, raw

        def deserialize(self, raw, msgtype):
            msg = super().deserialize(raw, msgtype)
            topic, i = raw
            if topic not in CAMERAS:
                return msg
            offset = dict(zip(CAMERAS, [-10, 40, 55]))[topic]
            if topic == CAMERAS[2]:
                if i == 2:
                    i = 1
                elif i == 3:
                    i = 0
                elif i == 4:
                    return msg
            stamp = self.start_time + i * 66_666_667 + offset * 1_000_000
            sec, ns = divmod(stamp, 1_000_000_000)
            if topic == CAMERAS[1]:
                t = SimpleNamespace(secs=sec, nsecs=ns)
            else:
                t = SimpleNamespace(sec=sec, nanosec=ns)
            msg.header = SimpleNamespace(stamp=t)
            return msg

    api.AnyReader = Reader
    options = {"camera_profile": "swapped_wrists"}
    result, frames = _read(modules, **options)
    legacy, original = _read(modules, **options, camera_timing=False)
    report = result.pop("camera_timing")
    assert result == legacy and frames == original
    assert result["quality"] == "passed"
    assert report["exported"] == len(frames) == 44
    left = report["cameras"]["wrist_cam_l"]
    right = report["cameras"]["wrist_cam_r"]
    assert left["topic"] == CAMERAS[2]
    assert left["header_order"] == {"duplicate": 1, "backward": 1}
    assert left["header_missing_or_invalid"] == 1
    assert left["header_minus_bag"]["median_ms"] == 50
    pairs = left["exported_pairs"]
    assert pairs["bag_minus_head"]["max_abs_ms"] == 5
    assert pairs["header_minus_head"]["median_ms"] == 65
    assert pairs["relative_header_minus_bag"]["median_ms"] == 60
    assert pairs["relative_outside_tolerance"] == 42
    assert pairs["header_outside_tolerance"] == 42
    assert pairs["missing_either_header"] == 1
    assert right["unmatched_in_overlap"] == 1
    assert right["exported_pairs"]["header_minus_head"]["median_ms"] == 50
    assert right["exported_pairs"]["header_outside_tolerance"] == 0


MS = 1_000_000


def _late(delay_ms, late=(), clock_ms=0):
    """15 Hz 拍摄，late 里的帧连同前面几帧一起堵到同一时刻到达。"""
    headers = [10**18 + i * 66_666_667 for i in range(200)]
    received = [h + delay_ms * MS for h in headers]
    for i in late:
        received[i] = received[max(late)] + (i - max(late)) * MS
    return [h + clock_ms * MS for h in headers], received


@pytest.mark.parametrize("clock_ms", [0, 900, -3000])
def test_late_frames_return_to_capture_order_whatever_the_camera_clock(clock_ms):
    headers, received = _late(40, late=(50, 51, 52, 53), clock_ms=clock_ms)
    stamps, report = capture_stamps(headers, received)
    steps = {b - a for a, b in zip(stamps, stamps[1:])}
    assert steps == {66_666_667}
    assert stamps[0] == received[0] and stamps[50] < received[50] - 150 * MS
    assert report["source"] == "header" and report["late_frames"] == 3


def test_unreliable_capture_stamps_fall_back_to_record_time():
    headers, received = _late(40)
    jumped = [h + (500 * MS if i >= 120 else 0) for i, h in enumerate(headers)]
    drifting = [h + i * 2 * MS for i, h in enumerate(headers)]
    for bad in ([0, *headers[1:]], [headers[1], *headers[1:]], jumped, drifting):
        stamps, report = capture_stamps(bad, received)
        assert stamps is received and report["source"] == "bag" and report["reason"]


@pytest.mark.parametrize("count,at", [(200, 160), (200, 195), (200, 5), (46, 30), (46, 2), (46, 44)])
@pytest.mark.parametrize("jump_ms", [400, 80, -60])
def test_clock_jump_is_found_in_short_clips_and_at_the_ends(count, at, jump_ms):
    headers, received = (s[:count] for s in _late(40))
    headers = [h + (jump_ms * MS if i >= at else 0) for i, h in enumerate(headers)]
    stamps, report = capture_stamps(headers, received)
    assert stamps is received and report["source"] == "bag"


@pytest.mark.parametrize("late", [(0, 1, 2, 3, 4, 5), (40, 41, 42, 43, 44, 45)])
@pytest.mark.parametrize("lost", [(), (20,), (20, 21, 22)])
def test_late_or_lost_frames_are_not_mistaken_for_a_clock_jump(late, lost):
    """首尾拥堵和相机丢帧同时出现，仍按拍摄时间配对。"""
    headers, received = _late(40, late=late)
    keep = [i for i in range(46) if i not in lost]
    headers, received = [headers[i] for i in keep], [received[i] for i in keep]
    stamps, report = capture_stamps(headers, received)
    assert report["source"] == "header"
    assert {s - h for s, h in zip(stamps, headers)} == {40 * MS}


def test_jumped_wrist_clock_keeps_every_frame_paired():
    """审查用例：短片里一路腕相机时钟前跳 400 ms，原来头部第 36 帧配到腕部第 30 帧且质检通过。"""
    modules = _build_fake_rosbags_modules()
    api = modules["rosbags.highlevel"]

    class Reader(api.AnyReader):
        def deserialize(self, raw, msgtype):
            msg = super().deserialize(raw, msgtype)
            if raw[0] in CAMERAS:
                jump = 400 * MS if raw[0] == CAMERAS[1] and raw[1] >= 30 else 0
                sec, ns = divmod(self.start_time + raw[1] * 66_666_667 + jump, 10**9)
                msg.header = SimpleNamespace(stamp=SimpleNamespace(sec=sec, nanosec=ns))
            return msg

    api.AnyReader = Reader
    result, frames = _read(modules)
    _, original = _read(modules, camera_timing=False)
    assert frames == original and len(frames) == 45
    wrist = result["camera_timing"]["cameras"]["wrist_cam_l"]["capture_alignment"]
    assert wrist == {"source": "bag", "reason": "拍摄时标与录包时间偏差不稳定"}


def test_late_burst_leaves_no_sampling_gap():
    modules = _build_fake_rosbags_modules()
    api = modules["rosbags.highlevel"]
    late = range(20, 25)

    class Reader(api.AnyReader):
        def messages(self, connections=None):
            for conn, stamp, raw in super().messages(connections):
                if raw[0] == CAMERAS[1] and raw[1] in late:
                    stamp += (late[-1] - raw[1]) * 66_000_000
                yield conn, stamp, raw

        def deserialize(self, raw, msgtype):
            msg = super().deserialize(raw, msgtype)
            if raw[0] in CAMERAS:
                sec, ns = divmod(self.start_time + raw[1] * 66_666_667, 10**9)
                msg.header = SimpleNamespace(stamp=SimpleNamespace(sec=sec, nanosec=ns))
            return msg

    api.AnyReader = Reader
    result, _ = _read(modules)
    legacy, _ = _read(modules, camera_timing=False)
    assert result["frame_count"] == 45 and result["dropped_frames"] == 1
    assert legacy["frame_count"] < 45
    assert result["camera_timing"]["alignment"] == "capture_time_with_median_delay"


@pytest.mark.parametrize("broken_definition", [False, True])
def test_raw_metadata_in_ros1_bag(tmp_path, broken_definition):
    """真正写入 ROS1 容器，包含可解析与损坏的额外类型定义。"""
    from rosbags.rosbag1 import Writer
    from rosbags.typesys import Stores, get_types_from_msg, get_typestore

    path = tmp_path / "metadata.bag"
    types = get_typestore(Stores.ROS1_NOETIC)
    for name, definition in {
        "kuavo_msgs/msg/sensorsData": "kuavo_msgs/Angles joint_data",
        "kuavo_msgs/msg/Angles": "float64[28] joint_q",
        "example/msg/Hand": "float64[12] position",
        "realsense2_camera/msg/Metadata": "std_msgs/Header header\nstring json_data",
        "orbbec_camera/msg/Metadata": "std_msgs/Header header\nstring json_data",
    }.items():
        types.register(get_types_from_msg(definition + "\n", name))

    def string(raw):
        return struct.pack("<I", len(raw)) + raw

    with Writer(path) as writer:
        cameras = [
            writer.add_connection(t, "sensor_msgs/msg/CompressedImage", typestore=types)
            for t in CAMERAS
        ]
        arm = writer.add_connection(
            STATES[0], "kuavo_msgs/msg/sensorsData", typestore=types
        )
        hand = writer.add_connection(STATES[1], "example/msg/Hand", typestore=types)
        metadata = []
        for topic, image in METADATA_TOPICS.items():
            if image == CAMERAS[0] and broken_definition:
                conn = writer.add_connection(
                    topic,
                    "other_camera/msg/Metadata",
                    msgdef="??? unsupported",
                    md5sum="0" * 32,
                )
            else:
                name = "orbbec_camera" if image == CAMERAS[0] else "realsense2_camera"
                conn = writer.add_connection(
                    topic, f"{name}/msg/Metadata", typestore=types
                )
            metadata.append(conn)
        for i in range(46):
            ms = 1_700_000_000_000 + i * 67
            t = ms * 1_000_000
            hdr = struct.pack("<III", i, *divmod(t, 10**9)) + string(b"optical")
            for cam in cameras:
                writer.write(cam, t, hdr + string(b"jpeg") + string(b"\xff\xd8\xff"))
            writer.write(arm, t, bytes(28 * 8))
            writer.write(hand, t, bytes(12 * 8))
            if i == 0:
                writer.write(metadata[0], t, b"ignored")
                # 两腕时间相同，左右 metadata 不得互串。录包先后和匹配无关。
                for j, delta in ((1, 12), (2, -31)):
                    body = json.dumps(
                        {"clock_domain": "global_time", "time_of_arrival": ms + delta}
                    ).encode()
                    writer.write(metadata[j], t + 90_000_000, hdr + string(body))
            if i == 1:
                for bad in (b"{}", b"[1]", b"not json", b"\xff"):
                    writer.write(metadata[1], t, hdr + string(bad))
                writer.write(metadata[1], t, hdr[:8])
            if i == 2:
                body = string(
                    b'{"clock_domain":"global_time","time_of_arrival":1700000000222}'
                )
                writer.write(metadata[1], t, hdr + body)
                writer.write(metadata[1], t, hdr + body)

    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA)
        result = read_episode(path, db, camera_profile="swapped_wrists")
    assert result["quality"] == "passed"
    assert result["frame_count"] == 45
    cameras = result["camera_timing"]["cameras"]
    assert cameras["head_cam_h"]["metadata"]["unmatched_or_ignored"] == 1
    left = cameras["wrist_cam_l"]["metadata"]
    right = cameras["wrist_cam_r"]["metadata"]
    assert left["arrival_minus_header"]["median_ms"] == -31
    assert right["arrival_minus_header"]["median_ms"] == 12
    assert right["arrival_minus_header"]["n"] == 1
    assert right["unmatched_or_ignored"] == 7


def test_export_keeps_import_timing_separate_from_trimmed_output():
    from pipeline.convert.export_dataset import read_episode_camera_provenance

    entry, _ = _read(_build_fake_rosbags_modules())
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO episode (metadata) VALUES (?)", (json.dumps(entry),))
        source = read_episode_camera_provenance(db)
        assert source["bag_camera_timing"] == entry["camera_timing"]
        db.execute("UPDATE episode SET metadata='{}'")
        assert "bag_camera_timing" not in read_episode_camera_provenance(db)
