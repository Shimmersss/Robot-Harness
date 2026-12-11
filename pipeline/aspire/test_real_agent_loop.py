"""离线单元测试：验证双臂标定模块与多模态 DeepSeek-V4.1-Flash 真机 ASPIRE 自诊断/自修闭环。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from pipeline.aspire.handeye_calibration import (
    GRASP_Z_ABOVE_TABLE_BOUNDS_M,
    PINCH_OFFSET_MAX_DELTA_M,
    HandCalibrationParams,
    build_bimanual_calibration_plan,
)
from pipeline.aspire.kuavo_real_aspire import KuavoKinematicsSolver, REAL_PINCH_LOCAL_OFFSET
from pipeline.aspire.real_agent_loop import (
    ScenePerceptionResult,
    _parse_json_response,
    plan_guarded_bimanual_grasp,
    run_multimodal_real_aspire_loop,
)
from pipeline.aspire.real_perception import kuavo_head_camera_to_base


ROBOT_XML = Path(".venv/kuavo-assets/xml/biped_s45.xml")
HAND_XML = Path(".venv/kuavo-hand-s49/xml/biped_s49.xml")


def _make_fake_table_rgbd(out_dir: Path, *, cam_cal_path: Path, block_present: bool = True) -> tuple[Path, Path]:
    """生成带真实外参投影的合成 180° 倒装头部 RGB-D 帧（含中央纸盒与右侧橙色方块）。"""
    w, h = 640, 480
    fx = fy = 367.1
    cx, cy = 316.4, 239.4
    t_c2b = kuavo_head_camera_to_base(0.0, 0.0, base_tilt_deg=52.0, head_rotation_180=True)
    t_c2b[:3, 3] = np.array([0.118, 0.0, 0.697])
    t_b2c = np.linalg.inv(t_c2b)
    table_z = 0.09

    cam_cal_path.write_text(
        json.dumps(
            {
                "fx": fx,
                "fy": fy,
                "cx": cx,
                "cy": cy,
                "width": w,
                "height": h,
                "camera_to_base": t_c2b.tolist(),
                "depth_scale": 1.0,
                "table_z_base_m": table_z,
                "method": "synthetic_unit_test",
            }
        ),
        encoding="utf-8",
    )

    # 先按桌面平面生成全图深度（mm uint16），并在纸盒和方块区域叠加高度
    ys, xs = np.mgrid[0:h, 0:w]
    rays_opt = np.stack([(xs - cx) / fx, (ys - cy) / fy, np.ones_like(xs, dtype=np.float64)], axis=-1)
    rays_b = rays_opt @ t_c2b[:3, :3].T
    cam_o = t_c2b[:3, 3]
    t_tbl = (table_z - cam_o[2]) / np.where(np.abs(rays_b[..., 2]) > 1e-4, rays_b[..., 2], -1.0)
    valid = (t_tbl > 0.25) & (t_tbl < 1.8)
    depth_m = np.where(valid, t_tbl, 0.0)
    rgb_raw = np.full((h, w, 3), 130, dtype=np.uint8)

    def _project_box(x0: float, x1: float, y0: float, y1: float, z_top: float, color: tuple[int, int, int]) -> None:
        pts_b = cam_o + rays_b * ((z_top - cam_o[2]) / np.where(np.abs(rays_b[..., 2]) > 1e-4, rays_b[..., 2], -1.0))[..., None]
        m = (pts_b[..., 0] >= x0) & (pts_b[..., 0] <= x1) & (pts_b[..., 1] >= y0) & (pts_b[..., 1] <= y1)
        z_t = (z_top - cam_o[2]) / np.where(np.abs(rays_b[..., 2]) > 1e-4, rays_b[..., 2], -1.0)
        ok = m & (z_t > 0.2) & (z_t < 1.8)
        depth_m[ok] = z_t[ok]
        rgb_raw[ok] = np.array(color, dtype=np.uint8)

    # 中央纸盒 (x in [0.46, 0.66], y in [-0.08, 0.08], rim z = 0.24)
    _project_box(0.46, 0.66, -0.08, 0.08, 0.24, (150, 120, 85))
    # 右侧橙色泡棉方块 (x in [0.45, 0.51], y in [-0.31, -0.25], top z = 0.145)
    if block_present:
        _project_box(0.45, 0.51, -0.31, -0.25, 0.145, (235, 130, 65))

    rgb_path = out_dir / "head_rgb.jpg"
    depth_path = out_dir / "head_depth.npy"
    Image.fromarray(rgb_raw).save(rgb_path, quality=95)
    np.save(depth_path, np.round(depth_m * 1000.0).astype(np.uint16))
    return rgb_path, depth_path


class FakeRealBackend:
    """离线测试用真机后端替身：第一轮模拟偏位未抓起，第二轮应用标定补丁后成功入盒。"""

    def __init__(self, cam_cal_path: Path) -> None:
        self.cam_cal_path = cam_cal_path
        self.exec_calls: list[dict] = []
        self.block_in_box = False

    def capture_scene(self, out_dir: Path) -> tuple[Path, Path, dict]:
        rgb_p, depth_p = _make_fake_table_rgbd(out_dir, cam_cal_path=self.cam_cal_path, block_present=not self.block_in_box)
        return rgb_p, depth_p, {"motor_faults": [], "head_rad": [-0.008, -0.004]}

    def run_bimanual_calibration(self, plan_dict: dict, out_dir: Path) -> Path:
        raise AssertionError("本用例不应触发标定")

    def execute_grasp_plan(self, plan_dict: dict, out_dir: Path) -> dict:
        out_dir.mkdir(parents=True, exist_ok=True)
        self.exec_calls.append(plan_dict)
        # 模拟第一轮因为故意偏置抓空，第二轮被 DeepSeek 修正 pinch_local 后成功入盒
        pinch_x = float(plan_dict["pinch_local"][0])
        success = pinch_x >= 0.005
        self.block_in_box = success
        grid_p = out_dir / "grid.jpg"
        wrist_p = out_dir / "wrist.jpg"
        final_p = out_dir / "final.jpg"
        for p in (grid_p, wrist_p, final_p):
            Image.new("RGB", (64, 48), (200, 120, 60)).save(p)
        return {
            "ok": True,
            "mode_restored_to_1": True,
            "final_faults": [],
            "self_check_cleared_from_table": success,
            "hand_fb": [85, 90, 73, 76, 73, 89] if success else [90, 96, 65, 99, 99, 99],
            "summary_grid_path": str(grid_p),
            "wrist_grasp_path": str(wrist_p),
            "final_head_path": str(final_p),
        }


class RealAgentLoopTest(unittest.TestCase):
    def test_hand_calibration_guarded_patch_clamps_and_persists(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "hand_cal.json"
            cal = HandCalibrationParams()
            # 试图施加超大的 +20 cm 偏移与负抓取高度，必须被硬安全边界截断
            applied = cal.apply_guarded_patch(
                "right",
                pinch_delta_local_m=[0.20, -0.20, 0.20],
                surface_ray_offset_m=0.99,
                grasp_z_above_table_m=-0.05,
                reason="越界安全测试",
            )
            nom = REAL_PINCH_LOCAL_OFFSET["right"]
            np.testing.assert_allclose(cal.pinch_local_for("right"), nom + np.array([1, -1, 1]) * PINCH_OFFSET_MAX_DELTA_M, atol=1e-5)
            self.assertEqual(cal.grasp_z_above_table_m, GRASP_Z_ABOVE_TABLE_BOUNDS_M[0])
            self.assertLessEqual(cal.surface_ray_offset_m, 0.045)
            self.assertIn("pinch_local_after", applied)

            cal.save(p)
            reloaded = HandCalibrationParams.load(p)
            self.assertEqual(reloaded.right_pinch_local, cal.right_pinch_local)
            self.assertEqual(reloaded.grasp_z_above_table_m, cal.grasp_z_above_table_m)

    def test_json_parser_handles_fences(self) -> None:
        parsed = _parse_json_response('```json\n{"action": "done", "diagnosis": "ok"}\n```')
        self.assertEqual(parsed["action"], "done")

    def test_bimanual_calibration_plan_is_straight_wrist_and_wall_safe(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        plan = build_bimanual_calibration_plan(kin)
        self.assertIn("left_keyframes", plan)
        self.assertIn("right_keyframes", plan)
        for side_key in ("left_keyframes", "right_keyframes"):
            cal_pts = [q for name, q in plan[side_key] if name.startswith("cal_")]
            self.assertEqual(len(cal_pts), 3)
            for q in cal_pts:
                self.assertEqual(q[5], 0.0)
                self.assertEqual(q[6], 0.0)

    def test_multimodal_self_repair_loop_fixes_pinch_offset_and_finishes(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cam_cal_p = root / "cam_cal.json"
            hand_cal_p = root / "hand_cal.json"
            # 故意把初始右手 pinch_local 设为偏小指侧的旧值 [-0.020, 0.040, -0.148]
            bad_hand = HandCalibrationParams(right_pinch_local=[-0.020, 0.040, -0.148])
            bad_hand.save(hand_cal_p)
            backend = FakeRealBackend(cam_cal_p)

            calls_seen: list[int] = []

            def fake_deepseek(payload: dict, images: list[tuple[str, Path]]) -> dict:
                rnd = int(payload["round"])
                calls_seen.append(rnd)
                self.assertGreaterEqual(len(images), 1)
                if rnd == 1:
                    return {
                        "diagnosis": "首轮尝试按当前标定抓取右侧橙色方块",
                        "action": "execute_grasp",
                        "policy": {"arm": "auto"},
                    }
                if rnd == 2:
                    # 第二轮收到腕部特写图后，模拟 DeepSeek 自主修正 pinch_local[0] (+0.035m)
                    self.assertTrue(any("腕部" in lbl for lbl, _ in images))
                    return {
                        "diagnosis": "腕部特写显示方块偏小指侧约3.5cm，修正三指捏合中心并复抓",
                        "action": "execute_grasp",
                        "calibration_patch": {
                            "pinch_delta_local_m": [0.035, 0.0, 0.010],
                            "reason": "对齐三指对捏中心",
                        },
                        "policy": {"arm": "right"},
                    }
                return {
                    "diagnosis": "最新实拍图确认右侧桌面已清空且方块落入盒中",
                    "action": "done",
                    "stop_reason": "任务完成",
                }

            summary = run_multimodal_real_aspire_loop(
                backend,
                kin,
                run_dir=root / "run",
                camera_cal_path=cam_cal_p,
                hand_cal_path=hand_cal_p,
                max_rounds=4,
                model_fn=fake_deepseek,
            )
            self.assertEqual(summary["status"], "done_verified_by_model")
            self.assertEqual(calls_seen, [1, 2, 3])
            self.assertEqual(len(backend.exec_calls), 2)
            # 验证 DeepSeek 的标定修正已落盘生效
            saved_cal = HandCalibrationParams.load(hand_cal_p)
            self.assertAlmostEqual(saved_cal.right_pinch_local[0], 0.015, places=4)

    def test_guarded_planner_rejects_unreachable_target(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        scene = ScenePerceptionResult(
            table_z_m=0.09,
            block_center_xyz=[0.95, -0.30, 0.11],  # 超出物理臂长
            block_surface_xyz=[0.93, -0.30, 0.12],
            block_top_z_m=0.14,
            block_roi_upright=[0, 10, 0, 10],
            block_area_px=300,
            box_ctr_xy=[0.55, 0.0],
            box_rim_z_m=0.24,
            recommended_arm="right",
            preview_image_path=Path("/tmp/nonexistent.jpg"),
        )
        ok, plan, reason = plan_guarded_bimanual_grasp(kin, scene, HandCalibrationParams(), {"arm": "right"})
        self.assertFalse(ok)
        self.assertIsNone(plan)
        self.assertIn("可达范围", reason)


if __name__ == "__main__":
    unittest.main()
