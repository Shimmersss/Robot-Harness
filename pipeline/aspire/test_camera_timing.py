"""相机主机钟差、腕部元数据及动作复核的离线边界。"""

import ast
import json
import struct
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest

from pipeline.aspire import real_robot_runner as runner
from pipeline.aspire.camera_clock import CameraClock
from pipeline.aspire.camera_timing import (
    REMOTE_TIMING_CHECK,
    CameraSync,
    timed_snapshot,
    timing_summary,
)


class Rig:
    def __init__(self):
        self.now = 100.0
        self.ros = NS(Time=NS(now=lambda: NS(to_sec=lambda: self.now)))
        self.sync = CameraSync(self.ros)

    def image(self, key, stamp):
        stamp = NS(to_sec=lambda t=stamp: t, to_nsec=lambda t=stamp: round(t * 1e9))
        msg = NS(
            header=NS(stamp=stamp, frame_id="cam"),
            _connection_header={"callerid": "peer"},
        )
        self.sync.add(key, msg)
        return msg

    def driver(self, stamp, i, frame=b"cam", **kwargs):
        data = {
            "clock_domain": "global_time",
            "time_of_arrival": (self.now - 0.069) * 1000,
            "frame_timestamp": stamp * 1000,
            "frame_counter": 117132 + i,
            "hw_timestamp": 3571979699 + i * 66678,
        }
        data.update(kwargs)
        body = json.dumps(data).encode()
        wire = (
            struct.pack("<4I", i, *divmod(round(stamp * 1e9), 10**9), len(frame))
            + frame
        )
        wire += struct.pack("<I", len(body)) + body
        msg = NS(_connection_header={"type": "realsense2_camera/Metadata"}, _buff=wire)
        self.sync.add_metadata("right", msg)

    def step(self, i, drift=0, metadata=True, **kwargs):
        self.now = 100 + i / 15
        stamp = self.now + 0.931 + drift
        self.image("head", self.now - 0.085)
        self.image("depth", self.now - 0.080)
        self.image("left", self.now - 0.071)
        self.image("right", stamp)
        if metadata:
            self.driver(stamp, i, **kwargs)


@pytest.fixture
def rig():
    fixture = Rig()
    with patch("time.monotonic", lambda: fixture.now):
        yield fixture


KEYS = ("head", "depth", "left", "right")


def test_independent_date_bracket_and_sender_expiry(rig):
    offset, error = CameraClock.bracket((10.902, 10.904, 10), (10.908, 10.911, 11))
    assert offset == pytest.approx(0.0935)
    assert error == pytest.approx(0.0045)
    for b in [
        (10.908, 10.911, 10),
        (10.908, 10.911, 12),
        (10.901, 10.903, 11),
        (10.92, 10.93, 11),
    ]:
        assert CameraClock.bracket((10.902, 10.904, 10), b) is None
    clock = rig.sync.clock
    clock.estimate = (offset, error, 100, 100, ("peer",))
    assert clock.read(100.1, 100.1, {"elsewhere"})["source"] == "raw"
    assert clock.read(106, 106, {"peer"})["source"] == "raw"
    assert clock.read(101.2, 101, {"peer"})["source"] == "raw"
    for k in KEYS:
        rig.image(k, 100.081)
    _, result = rig.sync.snapshot(KEYS, allow_proxy=False)
    assert result["ok"] and not result["proxy_streams"]
    assert result["streams"]["right"]["raw_age_ms"] == -81
    assert result["streams"]["right"]["age_ms"] == pytest.approx(12.5)
    assert not rig.sync.snapshot(KEYS, floor=99.984, allow_proxy=False)[0]
    assert rig.sync.snapshot(KEYS, floor=99.98, allow_proxy=False)[0]


def test_compensate_only_verified_future_wrist_for_preview(rig):
    for i in range(4):
        rig.step(i)
        assert not rig.sync.snapshot(KEYS)[0]
    rig.step(4)
    frames, r = rig.sync.snapshot(KEYS)
    assert set(frames) == set(KEYS)
    assert r["proxy_streams"] == ["right"]
    assert r["streams"]["right"]["raw_age_ms"] == -931
    assert r["streams"]["right"]["age_ms"] == 69
    assert r["skew_ms"] == 16
    assert not rig.sync.snapshot(KEYS, allow_proxy=False)[0]
    assert rig.sync.snapshot(KEYS[:3], allow_proxy=False)[0]
    # 晚到元数据，已有的上一帧仍然在有效期内。不得拿最新图配上一个时间。
    rig.step(5, metadata=False)
    f, r = rig.sync.snapshot(KEYS)
    assert f["right"] is frames["right"]
    rig.now += 0.20
    assert not rig.sync.snapshot(KEYS)[0]


@pytest.mark.parametrize(
    "failure",
    [
        {"frame": b"wrong"},
        {"clock_domain": "hardware_clock"},
        {"frame_counter": 123},
        {"time_of_arrival": 1},
        {"hw_timestamp": 3571979699},
        {"frame_timestamp": 90},
        {"time_of_arrival": 101333},
        {"drift": 0.080},
        {"metadata": False},
    ],
)
def test_no_proxy_for_unstable_or_mismatched_metadata(rig, failure):
    for i in range(4):
        rig.step(i)
    rig.step(4, **failure)
    assert not rig.sync.snapshot(KEYS)[0]


def test_stale_duplicate_newest_and_phase_reuse(rig):
    for k in KEYS:
        rig.image(k, 99.92)
    _, r = rig.sync.snapshot(KEYS, allow_proxy=False)
    assert rig.sync.still_fresh(r)
    assert not rig.sync.snapshot(KEYS, after=100, allow_proxy=False)[0]
    assert not rig.sync.snapshot(KEYS, floor=99.92, allow_proxy=False)[0]
    rig.image("right", 99.92)
    assert not rig.sync.snapshot(KEYS)[0]
    rig.image("right", 99.91)
    assert not rig.sync.snapshot(KEYS)[0]
    rig.image("right", 101.0)
    assert not rig.sync.snapshot(KEYS, allow_proxy=False)[0]
    rig.now += 0.19
    assert not rig.sync.still_fresh(r)


def test_find_earlier_matching_triplet_and_discard_stale_capture(rig):
    rig.image("depth", 99.84)
    rig.image("head", 99.83)
    prev = rig.image("right", 99.82)
    rig.image("right", 99.98)
    frames, r = rig.sync.snapshot(("head", "right", "depth"), allow_proxy=False)
    assert frames["right"] is prev and r["skew_ms"] == 20
    rig.now += 0.25
    for k in KEYS:
        rig.image(k, 99.99)
    assert not rig.sync.snapshot(KEYS)[0]


def test_parallel_snapshot_matches_nearest_pose_and_removes_subscribers(rig):
    ros = rig.ros
    ros.AnyMsg = object
    ros.is_shutdown = lambda: False
    subscriptions = []

    def subscribe(topic, cls, callback, **kwargs):
        sub = Mock()
        subscriptions.append(sub)
        if topic.endswith("metadata"):
            return sub
        for t in [99.932, 99.998] if topic == "/sensors_data_raw" else [99.93]:
            callback(NS(header=NS(stamp=NS(to_sec=lambda t=t: t)), topic=topic))
        return sub

    ros.Subscriber = subscribe
    with patch.object(CameraClock, "start", lambda self, *_: self.ready.set()):
        packets, r = timed_snapshot(ros, *([object] * 5))
    assert r["ok"] and r["joint_offset_ms"] == pytest.approx(2)
    assert packets["left"].topic.startswith("/right_wrist_camera/")
    assert packets["right"].topic.startswith("/left_wrist_camera/")
    assert len(subscriptions) == 9
    for sub in subscriptions:
        sub.unregister.assert_called_once()


def test_host_clock_cannot_expire_into_raw_timeline(rig):
    rig.sync.clock.estimate = (0.03, 0.004, 94.0, 94.0, ("peer",))
    for k in KEYS:
        rig.image(k, 99.99)
    images, report = rig.sync.snapshot(KEYS, allow_proxy=False)
    assert not images and "失效" in report["reason"]


def test_new_head_should_not_steal_previous_depth(rig):
    first = rig.image("head", 99.91)
    rig.image("depth", 99.905)
    rig.image("right", 99.90)
    rig.image("head", 99.977)
    matched, report = rig.sync.snapshot(("head", "depth", "right"))
    assert matched["head"] is first
    assert report["skew_ms"] == 10


def test_snapshot_retries_missing_independent_clock_inside_existing_timeout(rig):
    ros = rig.ros
    ros.AnyMsg = object
    ros.is_shutdown = lambda: False

    def subscribe(topic, cls, callback, **kwargs):
        if not topic.endswith("metadata"):
            callback(
                NS(
                    header=NS(stamp=NS(to_sec=lambda: 99.93)),
                    _connection_header={"callerid": "peer"},
                )
            )
        return Mock()

    ros.Subscriber = subscribe
    calls = []

    def read_clock(self, now, tick, senders):
        calls.append(tick)
        return {
            "source": "raw" if len(calls) == 1 else "xmlrpc_date",
            "uncertainty_s": 0.0,
            "offset_s": 0.0,
        }

    with (
        patch.object(CameraClock, "start", lambda self, *_: self.ready.set()),
        patch.object(CameraClock, "read", read_clock),
        patch("time.sleep", lambda s: setattr(rig, "now", rig.now + s)),
    ):
        packets, r = timed_snapshot(ros, *([object] * 6), prefer_clock=True)
    assert len(calls) == 2 and r["clock"]["source"] == "xmlrpc_date"
    assert packets["joints"] and packets["depth_info"]


def test_clock_history_only_keeps_measured_three_camera_references():
    clock = CameraClock()
    readings = [
        (0.092, 0.004, 79.0, 100.0, ["h", "l"]),
        (0.093, 0.003, 80.0, 101.0, ["h", "l", "r"]),
    ]

    # 在内存内运行原后台逻辑，检查第一次仅两路同机时不能被采集器挪用。
    def inline(*, target, daemon):
        assert daemon
        return NS(start=target)

    fake = NS(is_shutdown=Mock(side_effect=[False, False, True]))
    with (
        patch("threading.Thread", inline),
        patch("time.sleep"),
        patch.object(clock, "measure", side_effect=readings),
    ):
        clock.start(fake, True)
    assert clock.observations == [
        {
            "controller_ns": 101000000000,
            "monotonic_ns": 80000000000,
            "offset_ns": 93000000,
            "uncertainty_ns": 3000000,
        }
    ]
