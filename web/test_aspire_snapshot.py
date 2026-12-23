"""静态体检的离线契约测试。替换配对器、ROS 和 SSH，不使用现场配置。"""

import ast
import io
import json
import sys
from contextlib import redirect_stdout
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np
import pytest

from web import aspire_real as web


def _snapshot(tmp_path, monkeypatch, missing=None, *, depth_mm=500, edit=None):
    packets = {
        "joints": NS(joint_data=NS(joint_q=[0.0] * 28)),
        "errors": NS(data=[0] * 28),
        "hand": NS(position=[0] * 12),
        "head": NS(data=b"head"),
        "depth": NS(
            data=np.full((32, 32), depth_mm, dtype="<u2").tobytes(),
            width=32,
            height=32,
            encoding="16UC1",
            is_bigendian=False,
            step=64,
        ),
        "left": NS(data=b"physical-left"),
        "right": NS(data=b"physical-right"),
    }
    if missing:
        packets.pop(missing)
    if edit:
        edit(packets)
    timing = {
        "ok": missing is None,
        "skew_ms": None if missing else 22.5,
        "proxy_streams": [] if missing else ["right"],
        "reason": "未同步" if missing else "",
        "streams": {
            "right": (
                {
                    "source": "header",
                    "raw_age_ms": None,
                    "age_ms": None,
                    "reason": "未收到腕图",
                }
                if missing
                else {"source": "time_of_arrival", "raw_age_ms": -931.2, "age_ms": 68.8}
            ),
        },
    }
    # 32×32 平面点全部在桌面 ROI 内，便于检查是否真正更新桌高。
    cal = {
        "camera_to_base": [
            [1, 0, 0, 0.5],
            [0, -1, 0, 0],
            [0, 0, -1, 0.63],
            [0, 0, 0, 1],
        ],
        "fx": 350,
        "fy": 350,
        "cx": 16,
        "cy": 16,
        "table_z_base_m": 0.13,
    }
    rospy = NS(init_node=Mock(), signal_shutdown=Mock())
    messages = NS(
        CompressedImage=object, Image=object, JointState=object, CameraInfo=object
    )
    modules = {
        "rospy": rospy,
        "sensor_msgs.msg": messages,
        "std_msgs.msg": NS(Float64MultiArray=object),
        "kuavo_msgs.msg": NS(sensorsData=object),
    }
    script = web._REMOTE_SNAPSHOT_SCRIPT
    assert script.startswith(web.CAMERA_TIMING_SOURCE)
    ast.parse(script, feature_version=(3, 8))
    assert "rospy.Publisher" not in script and "rospy.ServiceProxy" not in script
    timed = Mock(return_value=(packets, timing))
    result = io.StringIO()
    with (
        patch.dict(sys.modules, modules),
        patch("sys.stdin", io.StringIO(json.dumps(cal))),
        patch("os._exit"),
        redirect_stdout(result),
    ):
        exec(script[len(web.CAMERA_TIMING_SOURCE) :], {"timed_snapshot": timed})  # noqa: S102
    timed.assert_called_once_with(rospy, object, object, object, object, object, object)

    monkeypatch.setattr(web, "LATEST_SNAPSHOT", None)
    monkeypatch.setattr(web.robot_ssh, "ssh_args", Mock(return_value=["unused"]))
    monkeypatch.setattr(web.robot_ssh, "ssh_env", Mock(return_value={}))
    proc = NS(returncode=0, stdout=result.getvalue())
    monkeypatch.setattr(web.subprocess, "run", Mock(return_value=proc))
    summary = web.capture_readonly_snapshot(tmp_path, None)
    folder = web._real_loop_root(tmp_path) / "_latest_snapshot"
    assert json.loads((folder / "snapshot.json").read_text())["camera_timing"] == timing
    assert summary["camera_timing"] == timing
    for hand in ("left", "right"):
        if hand == missing:
            assert summary[f"wrist_{hand}_url"] is None
        else:
            assert (
                folder / f"wrist_{hand}.jpg"
            ).read_bytes() == f"physical-{hand}".encode()
    return summary


@pytest.mark.parametrize("missing", [None, "right"])
def test_matched_depth_keeps_table_even_if_wrist_missing(
    tmp_path, monkeypatch, missing
):
    snap = _snapshot(tmp_path, monkeypatch, missing)
    assert snap["ok"] and snap["has_depth"]
    assert snap["camera_timing"]["ok"] == (missing is None)
    assert snap["calibration"]["camera"]["live_table_z_m"] == 0.13
    assert snap["table_observation"]["live_measured"]


@pytest.mark.parametrize("missing", ["head", "depth"])
def test_missing_pair_preserves_previous_table(tmp_path, monkeypatch, missing):
    path = tmp_path / web.DEFAULT_LIVE_TABLE_PATH
    path.parent.mkdir(parents=True)
    previous = '{"table_z_base_m": 0.111}'
    path.write_text(previous)
    snap = _snapshot(tmp_path, monkeypatch, missing)
    assert not snap["ok"]
    assert path.read_text() == previous


def test_rejected_50mm_drift_does_not_replace_previous_table(tmp_path, monkeypatch):
    previous = _snapshot(tmp_path, monkeypatch)
    path = tmp_path / web.DEFAULT_LIVE_TABLE_PATH
    original = path.read_bytes()
    snap = _snapshot(tmp_path, monkeypatch, depth_mm=450)
    obs = snap["table_observation"]
    assert obs["drift_rejected"] and not obs["live_measured"]
    assert obs["measured_table_z_m"] == 0.18 and obs["delta_mm"] == 50
    assert snap["calibration"] == previous["calibration"]
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "edit",
    [
        lambda p: setattr(p["depth"], "encoding", "32FC1"),
        lambda p: setattr(p["depth"], "is_bigendian", True),
        lambda p: setattr(p["depth"], "step", 128),
        lambda p: setattr(p["depth"], "data", b"short"),
    ],
)
def test_invalid_depth_format_keeps_preview_only(tmp_path, monkeypatch, edit):
    snap = _snapshot(tmp_path, monkeypatch, edit=edit)
    assert snap["image_url"] and not snap["has_depth"] and not snap["ok"]
    assert snap["sensor_errors"] and not snap["table_observation"]["live_measured"]
    assert not (tmp_path / web.DEFAULT_LIVE_TABLE_PATH).exists()


@pytest.mark.parametrize(
    "edit",
    [
        lambda p: setattr(p["errors"], "data", []),
        lambda p: setattr(p["errors"], "data", [float("nan")]),
        lambda p: setattr(p["joints"].joint_data, "joint_q", [float("inf")] * 28),
    ],
)
def test_invalid_feedback_not_reported_healthy(tmp_path, monkeypatch, edit):
    snap = _snapshot(tmp_path, monkeypatch, edit=edit)
    assert not snap["ok"] and snap["sensor_errors"]
    json.dumps(snap, allow_nan=False)


def test_removed_auto_record_option_is_rejected(tmp_path):
    before = dict(web.JOB_STATE)
    with pytest.raises(ValueError, match="未启动任务"):
        web.start_real_loop(tmp_path, None, {"task_prompt": "入盒", "collect_foam": True, "dry_run": False, "confirmed": True})
    assert web.JOB_STATE == before
