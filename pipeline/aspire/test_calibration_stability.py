"""外参稳定性的离线几何验证。不依赖已录制的相机数据。"""

import json

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from pipeline.aspire.handeye_calibration import calibration_stability


def _pose(yaw, xyz):
    t = np.eye(4)
    t[:3, :3] = Rotation.from_euler("ZY", [yaw, 140], degrees=True).as_matrix()
    t[:3, 3] = xyz
    return t


def test_omitted_pose_shift_uses_one_common_optical_point():
    ref = _pose(5, [0.15, -0.03, 0.68])
    left = _pose(10, [0.18, -0.02, 0.68])
    right = _pose(-5, [0.15, -0.03, 0.68])
    report = calibration_stability(
        ref,
        leave_one_out=[("cal_l1", ref), ("cal_r2", right)],
        arm_solutions={"left": left, "right": right},
    )
    json.dumps(report, allow_nan=False)
    assert report["reference"]["yaw_deg"] == 5
    assert report["arms"]["left"]["yaw_delta_deg"] == 5
    assert report["arms"]["right"]["yaw_delta_deg"] == -10
    assert report["arms"]["right"]["translation_mm"] == 0
    lr = report["left_minus_right"]
    assert lr["translation_xyz_mm"] == [30, 10, 0]
    assert lr["translation_mm"] == pytest.approx(np.hypot(30, 10), abs=0.001)
    assert lr["rotation_deg"] == lr["yaw_delta_deg"] == 15
    same, rotated = report["leave_one_out"]
    assert same["omitted_tag"] == "cal_l1"
    assert rotated["omitted_tag"] == "cal_r2"
    assert rotated["rotation_deg"] == 10
    assert rotated["points"]["block_left"]["distance_mm"] > 0
    assert set(lr["points"]) == {"block_left", "block_right", "relay", "box_rim"}
    for label, point in report["probes_base_m"].items():
        assert same["points"][label]["distance_mm"] == 0
        camera = np.linalg.solve(ref, np.r_[point, 1])
        delta = ((left @ camera) - (right @ camera))[:3] * 1000
        assert lr["points"][label]["delta_xyz_mm"] == pytest.approx(delta, abs=0.001)
        assert lr["points"][label]["distance_mm"] == pytest.approx(
            np.linalg.norm(delta), abs=0.001
        )


def test_angular_wrap_and_translation_are_distinct():
    ref = _pose(179, [0, 0, 0.7])
    rotated = _pose(-179, [0, 0, 0.7])
    shifted = _pose(179, [0.003, -0.004, 0.7])
    report = calibration_stability(
        ref, leave_one_out=[("A", rotated), ("B", shifted)], arm_solutions={}
    )
    a, b = report["leave_one_out"]
    assert a["rotation_deg"] == a["yaw_delta_deg"] == 2
    assert b["rotation_deg"] == b["yaw_delta_deg"] == 0
    for p in b["points"].values():
        assert p["distance_mm"] == 5
        assert p["delta_xyz_mm"] == [3, -4, 0]


def test_missing_subsets_do_not_imply_zero_error():
    ref = _pose(0, [0, 0, 0.7])
    report = calibration_stability(ref, leave_one_out=[], arm_solutions={})
    assert report["arms"] == {}
    assert report["left_minus_right"] is None
    assert report["leave_one_out"] == []
