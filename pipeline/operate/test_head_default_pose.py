from __future__ import annotations

import os
from unittest import mock

from pipeline.operate import kuavo_head_default_pose_daemon as mod


def test_clamp_head_target_respects_safe_limits() -> None:
    assert mod.clamp_head_target(0.0, 22.0) == (0.0, 22.0)
    assert mod.clamp_head_target(99.0, 45.0) == (60.0, 28.0)
    assert mod.clamp_head_target(-99.0, -45.0) == (-60.0, -25.0)


def test_load_config_defaults_and_env_override() -> None:
    with mock.patch.dict(os.environ, {}, clear=True):
        cfg = mod.load_config()
    assert cfg["yaw_deg"] == 0.0
    assert cfg["pitch_deg"] == 22.0
    assert cfg["settle_sec"] == 2.0
    assert cfg["ramp_speed_dps"] == 15.0

    with mock.patch.dict(
        os.environ,
        {
            "DEFAULT_HEAD_YAW_DEG": "5.0",
            "DEFAULT_HEAD_PITCH_DEG": "35.0",
            "HEAD_RAMP_SPEED_DPS": "10.0",
        },
        clear=True,
    ):
        cfg2 = mod.load_config()
    assert cfg2["yaw_deg"] == 5.0
    assert cfg2["pitch_deg"] == 28.0  # clamped inside safe pitch limit
    assert cfg2["ramp_speed_dps"] == 10.0


def test_build_ramp_points_monotonic_and_exact_endpoint() -> None:
    pts = mod.build_ramp_points(0.0, 0.0, 0.0, 22.0, speed_dps=15.0, rate_hz=25.0)
    assert len(pts) >= 35
    assert pts[-1] == (0.0, 22.0)
    pitches = [p for _, p in pts]
    assert all(pitches[i] <= pitches[i + 1] + 1e-9 for i in range(len(pitches) - 1))
    assert pitches[0] > 0.0 and pitches[0] < 1.0  # cosine ease-in starts gently


def test_is_standing_knees_deg() -> None:
    assert mod.is_standing_knees_deg(52.1, 52.7) is True
    assert mod.is_standing_knees_deg(10.0, 12.0) is False
    assert mod.is_standing_knees_deg(52.0, 15.0) is False
    assert mod.is_standing_knees_deg(70.0, 52.0) is False
