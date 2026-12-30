"""实测低桌、旧桌兼容、手眼标定及实时体检的同源检查。"""

import ast
import json
import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from pipeline.aspire.handeye_calibration import evaluate_calibration_quality
from pipeline.aspire.table_height import TABLE_HEIGHT_SOURCE
from pipeline.aspire.worktable import (
    WORKTABLE_SOURCE,
    observed_worktable,
    planning_table,
    plane_height,
    table_transforms,
)


@pytest.fixture
def scene(tmp_path):
    profile = dict(
        height_m=0.760,
        depth_shape=[80, 120],
        surface_uv=[[0, 0], [119, 0], [119, 79], [0, 79]],
        exclude_uv=[[0, 0, 120, 30]],
    )
    (tmp_path / "worktable.json").write_text(json.dumps(profile))
    tf = {}
    for parent, k in [
        ("odom", "base_link"),
        ("base_link", "zhead_1_link"),
        ("zhead_1_link", "zhead_2_link"),
    ]:
        tf[k] = [12.0, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0], parent]
    tf["base_link"][1] = [1.0, 2.0, 0.825]
    tf["base_link"][2] = (
        Rotation.from_euler("xyz", [0.2, 2, 34], degrees=True).as_quat().tolist()
    )
    level, _ = table_transforms(tf, 12.0)
    cam = np.diag([1.0, -1.0, -1.0, 1.0])
    cam[:3, 3] = [0.52, 0, 1.36]
    cam = np.linalg.inv(level) @ cam
    profile["survey_head_from_camera"] = cam.tolist()
    info = dict(
        width=120,
        height=80,
        K=[320, 0, 60, 0, 320, 40, 0, 0, 1],
        D=[0.0] * 5,
        model="plumb_bob",
    )
    depth = np.full((80, 120), 0.6)
    depth[:30, :] = 0.54
    return tmp_path / "c.json", profile, tf, level, cam, info, depth


def test_sync_and_remote_match(scene):
    _, profile, tf, level, cam, info, depth = scene
    args = (depth, profile, dict(ok=True, joint_stamp=12.0), tf, info)
    a = observed_worktable(*args)
    ns = {}
    src = TABLE_HEIGHT_SOURCE + WORKTABLE_SOURCE
    ast.parse(src, feature_version=(3, 8))
    exec(src, ns)
    assert ns["observed_worktable"](*args) == a
    assert a["height_m"] == pytest.approx(0.76)
    assert a["survey_only"] and a["table_z_m"] < 0
    assert a["tilt_to_gravity_deg"] == pytest.approx(0.0, abs=1e-7)
    for x, y in ((0.43, 0.28), (0.58, -0.05)):
        z = plane_height(a["base_plane"], x, y)
        assert (level @ np.array([x, y, z, 1]))[2] == pytest.approx(0.76)
        assert z < a["upper_z_m"]


@pytest.mark.parametrize(
    "failure",
    [
        "clock",
        "tf_time",
        "parent",
        "height",
        "tilt",
        "missing",
        "depth",
        "bad_scale",
        "calibration",
    ],
)
def test_bad_observation_does_not_fall_back_to_old_table(scene, failure):
    _, profile, tf, _, cam, info, depth = scene
    if failure == "tf_time":
        tf["base_link"][0] = 11.0
    if failure == "parent":
        tf["base_link"][3] = "wrong"
    if failure == "height":
        depth[30:] = 0.55
    if failure == "tilt":
        depth[30:] += (np.arange(120) - 60) * 0.00012
    if failure == "missing":
        info = None
    if failure == "depth":
        depth[:] = np.nan
    with pytest.raises(ValueError):
        observed_worktable(
            depth,
            profile,
            dict(ok=failure != "clock", joint_stamp=12.0),
            tf,
            info,
            cam,
            scale=1.25 if failure == "bad_scale" else 1.0,
            calibrated_z=0.135 if failure == "calibration" else None,
        )


def test_legacy_frame_incompatible_and_real_floor(scene):
    path, _, tf, _, cam, info, depth = scene
    telemetry = dict(
        camera_timing=dict(ok=True, joint_stamp=12.0), table_tf=tf, depth_info=info
    )
    kwargs = dict(intr=None, t_c2b=cam, camera_file=path, telemetry=telemetry)
    for meta in [
        dict(table_z_base_m=0.135),
        dict(
            worktable_height_m=0.760,
            table_z_base_m=-0.048,
            approved_for_execution=False,
        ),
    ]:
        with pytest.raises(ValueError):
            planning_table(depth, meta=meta, **kwargs)
    z, m = planning_table(
        depth, meta=dict(worktable_height_m=0.760, table_z_base_m=-0.048), **kwargs
    )
    assert 0 > z >= m["upper_z_m"] and z >= m["trusted_upper_z_m"] - 0.015
    assert not m["survey_only"]


def test_quality_uses_physical_datum(scene):
    _, _, _, level, _, _, _ = scene
    cam = np.eye(4)
    cam[:3, 3] = [0.12, 0, 0.68]
    payload = dict(
        camera_to_base=cam.tolist(),
        table_z_base_m=-0.048,
        table_std_mm=2.0,
        table_normal_tilt_deg=0.6,
        level_from_base=level.tolist(),
        worktable_height_m=0.760,
    )

    def ok(**kw):
        return evaluate_calibration_quality(
            {**payload, **kw},
            expected_table_z_m=-0.048,
            mode="keypoints",
            metrics=dict(reproj_med_px=2.0, reproj_med_mm=2.0),
        )["passed"]

    assert ok()
    # 主线已把无低桌信息的桌高范围放宽到 -0.25–0.35 m，-0.048 m 不再因此被拒。
    assert ok(worktable_height_m=None)
    assert not ok(level_from_base=None)
    assert not ok(table_normal_tilt_deg=1.01)
    assert not ok(table_z_base_m=-0.09)
    assert not ok(table_std_mm=11)


def test_missing_calibration_finishes_preview_before_policy(tmp_path):
    from pipeline.aspire.real_code_policy import run_code_as_policies_loop

    class Capture:
        def capture_scene(self, folder):
            return folder / "rgb.jpg", folder / "depth.npy", {}

    with pytest.raises(FileNotFoundError):
        run_code_as_policies_loop(
            Capture(),
            None,
            task_prompt="左手方块入盒",
            run_dir=tmp_path,
            camera_cal_path=tmp_path / "missing.json",
            hand_cal_path=tmp_path / "hand.json",
            memory_path=tmp_path / "memory.json",
            mesh_store_dir=tmp_path / "mesh",
            arm_preference="left",
            dry_run=True,
            model_fn=lambda *_: pytest.fail("缺少标定时不应进入策略调用"),
        )
    report = json.loads((tmp_path / "run_summary.json").read_text())
    assert report["status"] == "failed"
    assert report["history"][0]["failed_stage"] == "calibration"
    assert report["history"][0]["action"] == "failed"
    assert not report["history"][0].get("in_progress")
