"""离线单元测试：验证双臂标定模块与多模态 DeepSeek-V4.1-Flash 真机 ASPIRE 自诊断/自修闭环。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from pipeline.aspire import agent_api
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
    deproject_pixel_to_base,
    plan_guarded_bimanual_grasp,
    plan_guarded_primitive_motion,
    render_grid_overlay_image,
    run_general_multimodal_aspire_loop,
    run_multimodal_real_aspire_loop,
)
from pipeline.aspire.real_perception import load_camera_calibration_full
from web import aspire_real, robot_ssh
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
        pinch_x = float((plan_dict.get("pinch_local") or [0.015])[0])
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

    def test_grid_overlay_and_deproject_with_depth_and_plane_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cam_cal_p = tdir / "cam_cal.json"
            rgb_p, dep_p = _make_fake_table_rgbd(tdir, cam_cal_path=cam_cal_p)
            grid_p = render_grid_overlay_image(rgb_p, tdir / "grid.jpg")
            self.assertTrue(grid_p.is_file())

            intr, t_c2b, meta = load_camera_calibration_full(cam_cal_p)
            depth_m = np.load(dep_p).astype(np.float64) / 1000.0
            p_valid, used_depth = deproject_pixel_to_base(
                500.0,
                500.0,
                depth_m,
                intr=intr,
                t_c2b=t_c2b,
                depth_scale=float(meta["depth_scale"]),
                table_z_m=float(meta["table_z_base_m"]),
                target_z_above_table_m=0.02,
            )
            self.assertTrue(used_depth)
            self.assertTrue(np.all(np.isfinite(p_valid)))

            # 全零深度空洞时自动回退到桌面射线求交
            empty_depth = np.zeros_like(depth_m)
            p_fallback, used_depth_empty = deproject_pixel_to_base(
                500.0,
                500.0,
                empty_depth,
                intr=intr,
                t_c2b=t_c2b,
                depth_scale=1.0,
                table_z_m=0.09,
                target_z_above_table_m=0.02,
            )
            self.assertFalse(used_depth_empty)
            self.assertAlmostEqual(float(p_fallback[2]), 0.11, places=4)

    def test_pinch_and_fold_cloth_primitive_is_straight_wrist_and_wall_safe(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        cal = HandCalibrationParams()
        for arm, pick_xy, place_xy in (
            ("left", [0.46, 0.24], [0.48, 0.04]),
            ("right", [0.46, -0.24], [0.48, -0.04]),
        ):
            ok, plan, reason = plan_guarded_primitive_motion(
                kin,
                primitive="pinch_and_fold",
                arm=arm,
                pick_xyz=np.array([pick_xy[0], pick_xy[1], 0.108]),
                place_xyz=np.array([place_xy[0], place_xy[1], 0.130]),
                table_z_m=0.0884,
                hand_cal=cal,
                policy={"lift_above_table_m": 0.14, "place_above_table_m": 0.045},
            )
            self.assertTrue(ok, f"{arm}臂折衣规划失败: {reason}")
            assert plan is not None
            self.assertEqual(plan["primitive"], "pinch_and_fold")
            self.assertGreaterEqual(plan["wrist_above_table_m"], 0.036)
            if arm == "right":
                self.assertLessEqual(plan["max_abs_y_m"], 0.368)
            for _, q in plan["keyframes"]:
                self.assertEqual(q[5], 0.0)
                self.assertEqual(q[6], 0.0)

        # 超出安全工作区拦截
        ok_bad, _, reason_bad = plan_guarded_primitive_motion(
            kin,
            primitive="pinch_and_fold",
            arm="right",
            pick_xyz=np.array([0.85, -0.20, 0.11]),
            place_xyz=np.array([0.48, -0.05, 0.13]),
            table_z_m=0.0884,
            hand_cal=cal,
            policy={},
        )
        self.assertFalse(ok_bad)
        self.assertIn("工作区", reason_bad)

    def test_general_multimodal_loop_dry_run_and_cloth_folding_multi_step(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cam_cal_p = tdir / "cam_cal.json"
            hand_cal_p = tdir / "hand_cal.json"
            _make_fake_table_rgbd(tdir, cam_cal_path=cam_cal_p)

            # 1) Dry-Run 模式绝不触发真机执行
            backend_dry = FakeRealBackend(cam_cal_p)
            summary_dry = run_general_multimodal_aspire_loop(
                backend_dry,
                kin,
                task_prompt="把桌上的衣服先折左袖",
                run_dir=tdir / "dry_run",
                camera_cal_path=cam_cal_p,
                hand_cal_path=hand_cal_p,
                max_rounds=3,
                dry_run=True,
                model_fn=lambda _p, _imgs: {
                    "task_stage": "步骤 1/2 折叠左袖",
                    "diagnosis": "检测到左侧衣袖，规划 pinch_and_fold",
                    "action": "execute_primitive",
                    "primitive_plan": {
                        "primitive": "pinch_and_fold",
                        "arm": "left",
                        "pick_label": "左袖角",
                        "place_label": "衣服中心",
                        "pick_px_1000": [320, 560],
                        "place_px_1000": [500, 540],
                        "lift_above_table_m": 0.14,
                        "place_above_table_m": 0.045,
                    },
                },
            )
            self.assertEqual(summary_dry["status"], "dry_run_completed")
            self.assertEqual(len(backend_dry.exec_calls), 0)
            self.assertTrue((tdir / "dry_run/round_01/scene_preview.jpg").is_file())

            # 2) 多步叠衣服闭环：左袖折入 -> 右袖折入 -> 模型终验 done
            backend_live = FakeRealBackend(cam_cal_p)

            def fake_cloth_deepseek(payload, _imgs):
                rnd = payload["round"]
                if rnd == 1:
                    return {
                        "task_stage": "步骤 1/2 折叠左袖",
                        "diagnosis": "左袖展开，先用左臂折回中心",
                        "action": "execute_primitive",
                        "primitive_plan": {
                            "primitive": "pinch_and_fold",
                            "arm": "left",
                            "pick_px_1000": [340, 560],
                            "place_px_1000": [500, 540],
                        },
                    }
                if rnd == 2:
                    return {
                        "task_stage": "步骤 2/2 折叠右袖",
                        "diagnosis": "左袖已折好，换右臂折右袖",
                        "action": "execute_primitive",
                        "primitive_plan": {
                            "primitive": "pinch_and_fold",
                            "arm": "right",
                            "pick_px_1000": [660, 560],
                            "place_px_1000": [500, 540],
                        },
                    }
                return {
                    "task_stage": "验收完成",
                    "diagnosis": "双袖已整齐对折",
                    "action": "done",
                    "stop_reason": "衣物已叠放整齐",
                }

            summary_live = run_general_multimodal_aspire_loop(
                backend_live,
                kin,
                task_prompt="双臂叠衣服",
                run_dir=tdir / "cloth_live",
                camera_cal_path=cam_cal_p,
                hand_cal_path=hand_cal_p,
                max_rounds=4,
                dry_run=False,
                model_fn=fake_cloth_deepseek,
            )
            self.assertEqual(summary_live["status"], "done_verified_by_model")
            self.assertEqual(summary_live["rounds_executed"], 3)
            self.assertEqual(len(backend_live.exec_calls), 2)

    def test_web_aspire_real_safety_gates_and_calibration_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            # 未勾选 confirmed 必须拒绝真机运动
            with self.assertRaisesRegex(ValueError, "安全确认"):
                aspire_real.start_real_loop(
                    fake_root,
                    {"target": "lab@127.0.0.1", "port": 22, "interface": ""},
                    {"task_prompt": "叠衣服", "dry_run": False, "confirmed": False},
                )
            with self.assertRaisesRegex(ValueError, "安全确认"):
                aspire_real.run_arm_posture(
                    fake_root,
                    {"target": "lab@127.0.0.1", "port": 22, "interface": ""},
                    {"action": "raise", "arm": "both", "confirmed": False},
                )
            # 标定微调受硬限幅并可一键复位
            updated = aspire_real.update_hand_calibration(
                fake_root,
                {"arm": "right", "grasp_z_above_table_m": 0.001, "reason": "超限测试"},
            )
            self.assertAlmostEqual(updated["hand"]["grasp_z_above_table_m"], 0.014, places=4)
            reset = aspire_real.update_hand_calibration(fake_root, {"reset": True})
            self.assertAlmostEqual(reset["hand"]["grasp_z_above_table_m"], 0.015, places=4)

    def test_robot_ssh_password_persists_safely_and_never_echoes_public(self) -> None:
        prof = robot_ssh.profile({"target": "lab@192.168.31.235", "port": 22, "password": "saved-secret-value"})
        self.assertEqual(prof["password"], "saved-secret-value")
        # 持久化到 0600 忽略文件可保留密码，前端公开接口绝不返回明文密码
        persisted = robot_ssh.persisted_profile(prof)
        public = robot_ssh.public_profile(prof)
        self.assertEqual(persisted["password"], "saved-secret-value")
        self.assertNotIn("password", public)
        self.assertTrue(public["has_password"])
        # SSH 参数启用密码提示与 accept-new，命令行参数与终端复制命令绝不出现明文密码
        args = robot_ssh.ssh_args(prof)
        self.assertIn("BatchMode=no", args)
        self.assertIn("StrictHostKeyChecking=accept-new", args)
        self.assertNotIn("saved-secret-value", " ".join(args))
        env = robot_ssh.ssh_env(prof)
        self.assertEqual(env["SSH_ASKPASS_REQUIRE"], "force")
        self.assertEqual(env["KUAVO_SSH_PASS"], "saved-secret-value")
        # 清除密码后恢复纯免密模式
        cleared = robot_ssh.profile({"target": "lab@192.168.31.235", "port": 22, "clear_password": True}, previous=prof)
        self.assertNotIn("password", cleared)
        self.assertNotIn("password", robot_ssh.persisted_profile(cleared))
        self.assertIn("BatchMode=yes", robot_ssh.ssh_args(cleared))
        self.assertIsNone(robot_ssh.ssh_env(cleared))

    def test_model_profiles_crud_and_auto_detect(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        class _FakeModelServer(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/v1/models":
                    auth = self.headers.get("Authorization", "")
                    if auth != "Bearer sk-test-123456":
                        self.send_response(401)
                        self.end_headers()
                        return
                    body = json.dumps({"data": [{"id": "deepseek-v4.1-flash"}, {"id": "qwen2.5-vl-72b"}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format, *args):
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeModelServer)
        port = srv.server_address[1]
        t = Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store = Path(tmp) / "models.local.json"
                # 1. 自动检测（即使未带 /v1 也能自动回退试 /v1/models）
                det = agent_api.detect_remote_models(f"http://127.0.0.1:{port}", "sk-test-123456")
                self.assertEqual(det["models"], ["deepseek-v4.1-flash", "qwen2.5-vl-72b"])

                # 2. 新建并设为当前
                res1 = agent_api.save_model_profile(
                    {
                        "name": "测试服务",
                        "base_url": f"http://127.0.0.1:{port}/v1/chat/completions",
                        "api_key": "sk-test-123456",
                        "model": "deepseek-v4.1-flash",
                        "models": det["models"],
                        "set_active": True,
                    },
                    store_path=store,
                )
                saved = next(p for p in res1["profiles"] if p["name"] == "测试服务")
                self.assertEqual(saved["base_url"], f"http://127.0.0.1:{port}/v1")
                self.assertTrue(saved["has_key"])
                self.assertNotIn("sk-test-123456", json.dumps(res1))
                ep, mod, key = agent_api.model_settings(store_path=store)
                self.assertEqual(ep, f"http://127.0.0.1:{port}/v1/chat/completions")
                self.assertEqual(mod, "deepseek-v4.1-flash")
                self.assertEqual(key, "sk-test-123456")

                # 3. 修改模型名且留空 api_key：保留原密钥并可再次用原密钥自动检测
                agent_api.save_model_profile(
                    {
                        "id": saved["id"],
                        "name": "测试服务-更新",
                        "base_url": f"http://127.0.0.1:{port}/v1",
                        "api_key": "",
                        "model": "qwen2.5-vl-72b",
                        "set_active": True,
                    },
                    store_path=store,
                )
                det2 = agent_api.detect_models_for_profile({"id": saved["id"]}, store_path=store)
                self.assertEqual(det2["count"], 2)
                _, mod2, key2 = agent_api.model_settings(store_path=store)
                self.assertEqual(mod2, "qwen2.5-vl-72b")
                self.assertEqual(key2, "sk-test-123456")

                # 4. 删除自定义配置
                res3 = agent_api.delete_model_profile(saved["id"], store_path=store)
                self.assertFalse(any(p["id"] == saved["id"] for p in res3["profiles"]))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_raise_arms_return_from_arbitrary_poses_avoids_table_and_wall(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        import mujoco
        from pipeline.operate import raise_arms_to_grasp as rag

        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        mujoco.mj_resetData(kin.model, kin.data)
        mujoco.mj_forward(kin.model, kin.data)
        base_z = float(kin.data.body("base_link").xpos[2])
        table_z = 0.0884

        # 6 种典型「其他操作把机械臂带到的任意姿态」（左臂定义，右臂自动镜像）
        left_arbitrary = {
            "low_grasp": [-0.54, 0.36, -0.74, -1.23, -0.78, 0.0, 0.0],
            "above_box": [-1.40, 0.05, -1.20, -0.95, -0.35, 0.0, 0.0],
            "tilted_wrist": [-0.45, 0.22, -0.25, -1.45, -0.60, 0.22, -0.18],
            "low_below_table": [0.45, 0.15, 0.05, -0.55, 0.10, 0.0, 0.0],
            "high_reach": [-0.70, 0.18, -0.12, -1.68, 0.0, 0.0, 0.0],
            "already_rest": [0.14, 0.01, -0.01, -0.38, 0.0, 0.0, 0.0],
        }
        mirror = [1.0, -1.0, -1.0, 1.0, -1.0, 1.0, -1.0]

        for arm in ("left", "right"):
            tag = "l" if arm == "left" else "r"
            qids = kin.arm_qpos[arm]
            wrist_id = kin.model.body(f"zarm_{tag}7_link").id
            arm_body_ids = [
                i
                for i in range(kin.model.nbody)
                if f"zarm_{tag}" in (mujoco.mj_id2name(kin.model, mujoco.mjtObj.mjOBJ_BODY, i) or "")
            ]

            for case_name, ql in left_arbitrary.items():
                q_cur = ql if arm == "left" else [v * s for v, s in zip(ql, mirror)]
                # 右臂靠墙侧起点：模拟物理上已在墙内（j2 >= -0.22）
                if arm == "right" and q_cur[1] < -0.22:
                    q_cur[1] = -0.22
                stage1, stage2 = rag.plan_return_and_lower_waypoints(arm, q_cur, pose="pre-grasp")
                self.assertEqual(stage1[-1][0], "pre_grasp")
                self.assertEqual(stage1[-1][1][5:], [0.0, 0.0])
                self.assertEqual(stage2[-1][0], "rest")
                self.assertEqual(stage2[-1][1], [0.0] * 7)

                all_qs = [q_cur, *[q for _, q in stage1], *[q for _, q in stage2]]
                # 计算起点自身的最大 |y|，恢复轨迹绝不能比起点更往右侧墙外甩出
                mujoco.mj_resetData(kin.model, kin.data)
                kin.data.qpos[qids] = q_cur
                mujoco.mj_forward(kin.model, kin.data)
                start_max_y = max(abs(float(kin.data.xpos[bi][1])) for bi in arm_body_ids)
                for q0, q1 in zip(all_qs[:-1], all_qs[1:]):
                    q0a, q1a = np.asarray(q0), np.asarray(q1)
                    for alpha in np.linspace(0.0, 1.0, 15):
                        qa = (1.0 - alpha) * q0a + alpha * q1a
                        mujoco.mj_resetData(kin.model, kin.data)
                        kin.data.qpos[qids] = qa
                        mujoco.mj_forward(kin.model, kin.data)
                        w = kin.data.xpos[wrist_id] - np.array([0.0, 0.0, base_z])
                        if float(w[0]) > 0.28:
                            self.assertGreater(
                                float(w[2]),
                                table_z + 0.025,
                                f"{arm}/{case_name} 腕部过低接近桌面: w={w}",
                            )
                        if arm == "right":
                            max_y = max(abs(float(kin.data.xpos[bi][1])) for bi in arm_body_ids)
                            self.assertLessEqual(
                                max_y,
                                max(0.368, start_max_y + 0.005),
                                f"right/{case_name} 靠墙外甩越界: max|y|={max_y:.3f} (start={start_max_y:.3f})",
                            )

        # 验证不对称双臂起点同步对齐不报错且共同停在 pre_grasp
        l_wps = rag.plan_return_to_ready_waypoints("left", left_arbitrary["tilted_wrist"], "pre-grasp")
        r_wps = rag.plan_return_to_ready_waypoints(
            "right", [v * s for v, s in zip(left_arbitrary["already_rest"], mirror)], "pre-grasp"
        )
        synced = rag._sync_dual_waypoints(
            l_wps, r_wps, left_arbitrary["tilted_wrist"], [0.0] * 7, ("left", "right")
        )
        self.assertEqual(synced[-1][1], rag.get_arm_pose("left", "pre_grasp"))
        self.assertEqual(synced[-1][2], rag.get_arm_pose("right", "pre_grasp"))

    def test_l2_ast_sandbox_blocks_imports_and_dangerous_builtins(self) -> None:
        from pipeline.aspire.real_code_policy import PolicySafetyError, validate_policy_ast

        for bad in (
            "import os\ndef run_policy(robot, scene): pass",
            "def run_policy(robot, scene):\n    open('/etc/passwd')",
            "def run_policy(robot, scene):\n    robot.__class__.__mro__",
            "def foo(): pass",
        ):
            with self.assertRaises(PolicySafetyError):
                validate_policy_ast(bad)

    def test_l2_code_as_policies_self_repairs_sandbox_error_and_saves_memory(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        from pipeline.aspire.real_code_policy import ReflectionMemoryStore, run_code_as_policies_loop

        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cam_cal_p = tdir / "cam_cal.json"
            hand_cal_p = tdir / "hand_cal.json"
            mem_p = tdir / "reflection_memory.json"
            _make_fake_table_rgbd(tdir, cam_cal_path=cam_cal_p)
            backend = FakeRealBackend(cam_cal_p)

            call_idx = {"n": 0}

            def fake_l2_model(payload, _imgs):
                call_idx["n"] += 1
                rnd = payload["round"]
                if rnd == 1 and not payload.get("compile_retry_feedback"):
                    # 第 1 次故意写错：用左臂去够右侧 y=-0.28 -> 必须被沙盒拦截并触发同轮反思
                    return {
                        "task_stage": "第1步 试抓右侧方块",
                        "reflection": "尝试左臂抓取",
                        "root_cause": "",
                        "lesson_learned": "",
                        "action": "run_code",
                        "policy_code": (
                            "def run_policy(robot, scene):\n"
                            "    tz = scene['table_z']\n"
                            "    robot.move_to('left', [0.48, -0.28, tz + 0.14], tag='bad_cross')\n"
                        ),
                    }
                if rnd == 1 and payload.get("compile_retry_feedback"):
                    # 同轮收到真实物理可达域报错后，自己改成右臂完整两段抓取+放盒代码！
                    self.assertIn("超出left臂物理可达域", payload["compile_retry_feedback"][0]["error"])
                    return {
                        "task_stage": "第1步 右臂抓方块入盒",
                        "reflection": "收到护栏提示，改用右臂抓取右侧方块",
                        "root_cause": "右半桌物体误选左臂",
                        "lesson_learned": "右侧 y<-0.06 的目标必须由右臂抓取，先张开下降到位再先对掌后全闭",
                        "action": "run_code",
                        "policy_code": (
                            "def run_policy(robot, scene):\n"
                            "    tz = scene['table_z']\n"
                            "    robot.set_hand('right', [0,0,0,0,0,0], tag='open')\n"
                            "    robot.move_to('right', [0.48, -0.28, tz + 0.14], tag='pre', snap_camera=True)\n"
                            "    robot.move_to('right', [0.48, -0.28, tz + 0.02], tag='grasp')\n"
                            "    robot.set_hand('right', [0,100,0,0,0,0], duration_s=0.5, tag='oppose')\n"
                            "    robot.set_hand('right', [100,100,100,100,100,100], duration_s=1.0, tag='pinch', snap_camera=True)\n"
                            "    robot.move_to('right', [0.48, -0.28, tz + 0.25], tag='lift', snap_camera=True)\n"
                            "    robot.move_to('right', [0.55, -0.02, tz + 0.24], tag='drop')\n"
                            "    robot.set_hand('right', [0,0,0,0,0,0], duration_s=0.8, tag='release', snap_camera=True)\n"
                        ),
                    }
                # 第 2 轮应该已经能在 reflection_memory 中看到上一轮沉淀的经验
                self.assertTrue(len(payload.get("reflection_memory", [])) >= 1)
                return {
                    "task_stage": "终验完成",
                    "reflection": "头部图确认方块已落入盒中",
                    "root_cause": "",
                    "lesson_learned": "",
                    "action": "done",
                    "stop_reason": "任务成功闭环",
                }

            summary = run_code_as_policies_loop(
                backend,
                kin,
                task_prompt="把桌面上的方块放入纸盒",
                run_dir=tdir / "l2_run",
                camera_cal_path=cam_cal_p,
                hand_cal_path=hand_cal_p,
                memory_path=mem_p,
                max_rounds=3,
                dry_run=False,
                model_fn=fake_l2_model,
            )
            self.assertEqual(summary["status"], "done_verified_by_model")
            self.assertEqual(summary["rounds_executed"], 2)
            self.assertEqual(summary["history"][0]["compile_retries"], 1)
            self.assertEqual(len(backend.exec_calls), 1)
            self.assertEqual(backend.exec_calls[0]["program_type"], "action_program_v1")
            self.assertTrue((tdir / "l2_run/round_01/policy.py").is_file())
            self.assertTrue((tdir / "l2_run/round_01/scene_preview.jpg").is_file())
            # 验证每次模型调用都在全文流文件里写了分隔标题，供网页回放完整思考过程
            self.assertTrue(summary["history"][0].get("stream_available"))
            self.assertIn("sha", summary["history"][0].get("system_prompt_info", {}))
            r1_stream = (tdir / "l2_run/live_stream/round_01_reasoning.txt").read_text(encoding="utf-8")
            self.assertIn("首次思考", r1_stream)
            self.assertIn("沙盒打回 · 第 1 次改代码", r1_stream)
            # 验证长期反思记忆已落盘持久化
            saved_mem = ReflectionMemoryStore(mem_p).load()
            self.assertEqual(len(saved_mem), 1)
            self.assertIn("右臂抓取", saved_mem[0]["lesson"])

    def test_l2_full_7dof_bimanual_hug_and_wrist_control(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        from pipeline.aspire.real_code_policy import GuardedPolicyCompiler, compile_policy_code
        from pipeline.aspire.real_perception import load_camera_calibration_full

        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cam_cal_p = tdir / "cam_cal.json"
            rgb_p, dep_p = _make_fake_table_rgbd(tdir, cam_cal_path=cam_cal_p)
            intr, t_c2b, cam_meta = load_camera_calibration_full(cam_cal_p)
            tz = float(cam_meta.get("table_z_base_m", 0.0884))
            comp = GuardedPolicyCompiler(
                kin,
                raw_rgb_path=rgb_p,
                depth_m=np.load(dep_p).astype(np.float64) / 1000.0,
                intr=intr,
                t_c2b=t_c2b,
                depth_scale=float(cam_meta.get("depth_scale", 1.0)),
                table_z_m=tz,
                hand_cal=HandCalibrationParams(),
                table_floor_z_m=tz - 0.015,
            )
            code = """
def run_policy(robot, scene):
    tz = scene["table_z"]
    robot.set_hands([0,0,0,0,0,0], [0,0,0,0,0,0], tag="open_both")
    robot.move_both([0.46, 0.15, tz + 0.10], [0.46, -0.15, tz + 0.10],
                    left_palm_mode="inward", right_palm_mode="inward", tag="hug_ready")
    lp = robot.get_ee_pose("left")
    rp = robot.get_ee_pose("right")
    assert lp["palm_normal"][1] < -0.85 and rp["palm_normal"][1] > 0.85
    robot.move_both([0.46, 0.10, tz + 0.20], [0.46, -0.10, tz + 0.20],
                    left_palm_mode="inward", right_palm_mode="inward", tag="hug_lift")
    robot.move_to("left", [0.44, 0.18, tz + 0.16], palm_mode="up", tag="palm_up")
    assert robot.get_ee_pose("left")["palm_normal"][2] > 0.85
    q = robot.get_arm_q("left")
    q[5] = min(0.4, q[5] + 0.2)
    robot.move_joints("left", q, tag="wrist_pitch")
"""
            prog = compile_policy_code(code, comp, {"table_z": tz})
            self.assertEqual(prog["arm"], "both")
            self.assertTrue(any(s["type"] == "move_both" for s in prog["steps"]))
            self.assertTrue(any(s["type"] == "hand_both" for s in prog["steps"]))
            self.assertLess(prog["max_ik_err_mm"], 5.0)

    def test_multimodal_api_retries_reasoning_502_and_surfaces_error_detail(self) -> None:
        import io
        from unittest.mock import patch
        from urllib.error import HTTPError
        from pipeline.aspire.real_agent_loop import call_multimodal_deepseek

        seen_bodies: list[dict] = []

        class _FakeResp:
            def __init__(self, payload: dict) -> None:
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self, _n: int = -1) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        class _FakeOpener:
            def open(self, req, timeout=0):
                body = json.loads(req.data.decode("utf-8"))
                seen_bodies.append(body)
                if len(seen_bodies) == 1:
                    err_json = json.dumps(
                        {
                            "error": {
                                "message": "WPS Comate: an empty reply — cut at its length, the whole output spent on reasoning (limit 4096)"
                            }
                        }
                    ).encode("utf-8")
                    raise HTTPError(req.full_url, 502, "Bad Gateway", {}, io.BytesIO(err_json))
                return _FakeResp({"choices": [{"message": {"content": '{"action": "done"}'}}]})

        with (
            patch("pipeline.aspire.real_agent_loop.build_api_opener", return_value=_FakeOpener()),
            patch("pipeline.aspire.real_agent_loop.resolve_highest_reasoning_effort", return_value="high"),
        ):
            out = call_multimodal_deepseek(
                {"round": 1},
                [],
                settings=("http://127.0.0.1:3425/v1/chat/completions", "wps-comate/deepseek-v4.1-flash", ""),
                max_tokens=4096,
            )
        self.assertEqual(out, {"action": "done"})
        self.assertEqual(len(seen_bodies), 2)
        self.assertEqual(seen_bodies[0]["max_tokens"], 4096)
        self.assertEqual(seen_bodies[0]["reasoning_effort"], "high")
        self.assertGreaterEqual(seen_bodies[1]["max_tokens"], 32768)

    def test_multimodal_api_drops_unsupported_reasoning_effort_and_redacts_secrets(self) -> None:
        import io
        from unittest.mock import patch
        from urllib.error import HTTPError
        from pipeline.aspire.real_agent_loop import call_multimodal_deepseek

        seen_bodies: list[dict] = []

        class _FakeOpener:
            def open(self, req, timeout=0):
                body = json.loads(req.data.decode("utf-8"))
                seen_bodies.append(body)
                if "reasoning_effort" in body:
                    err = json.dumps({"error": {"message": "Unknown parameter: reasoning_effort"}}).encode("utf-8")
                    raise HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(err))
                err2 = json.dumps({"error": {"message": "upstream failed with Bearer sk-secret123456789"}}).encode("utf-8")
                raise HTTPError(req.full_url, 500, "Internal Server Error", {}, io.BytesIO(err2))

        with (
            patch("pipeline.aspire.real_agent_loop.build_api_opener", return_value=_FakeOpener()),
            patch("pipeline.aspire.real_agent_loop.resolve_highest_reasoning_effort", return_value="max"),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                call_multimodal_deepseek(
                    {"round": 1},
                    [],
                    settings=("https://api.example.com/v1/chat/completions", "test-model", "sk-testkey123456"),
                )
        # max -> xhigh -> high -> None，最后一步命中 HTTP 500
        self.assertEqual([b.get("reasoning_effort") for b in seen_bodies], ["max", "xhigh", "high", None])
        self.assertEqual(seen_bodies[0]["max_tokens"], 32768)
        self.assertIn("HTTP 500", str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))
        self.assertNotIn("sk-secret123456789", str(ctx.exception))

    def test_pick_highest_reasoning_effort_tiers(self) -> None:
        self.assertEqual(agent_api.pick_highest_reasoning_effort({"reasoning_levels": ["none", "low", "high", "max"]}), "max")
        self.assertEqual(agent_api.pick_highest_reasoning_effort({"reasoning_levels": ["low", "medium", "high"]}), "high")
        self.assertEqual(agent_api.pick_highest_reasoning_effort({"supported_reasoning_levels": [{"effort": "low"}, {"effort": "xhigh"}]}), "xhigh")
        self.assertIsNone(agent_api.pick_highest_reasoning_effort({"reasoning": False}))

    def test_sse_streaming_continues_truncated_reasoning_and_aborts_on_stop(self) -> None:
        from unittest.mock import patch
        from pipeline.aspire.real_agent_loop import UserStoppedError, call_multimodal_deepseek

        seen_requests: list[dict] = []
        progress_events: list[dict] = []

        class _FakeSSEResp:
            def __init__(self, lines: list[str]) -> None:
                self._lines = [ln.encode("utf-8") for ln in lines]
                self.headers = {"Content-Type": "text/event-stream"}

            def __iter__(self):
                return iter(self._lines)

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        class _FakeOpener:
            def open(self, req, timeout=0):
                body = json.loads(req.data.decode("utf-8"))
                seen_requests.append(body)
                if len(seen_requests) == 1:
                    # 第一段：只有思维链、正文为空且 finish_reason=length（模拟 32768 截断）
                    return _FakeSSEResp([
                        'data: {"choices":[{"delta":{"reasoning_content":"先分析桌面黄色方块位置..."}}]}\n',
                        'data: {"choices":[{"delta":{"reasoning_content":"初步得出应该用左臂抓取。"},"finish_reason":"length"}]}\n',
                        "data: [DONE]\n",
                    ])
                # 第二段：紧接上一轮思考续想并输出最终 JSON
                return _FakeSSEResp([
                    'data: {"choices":[{"delta":{"reasoning_content":"紧接结论，准备输出。"}}]}\n',
                    'data: {"choices":[{"delta":{"content":"{\\"action\\": \\"done\\"}" },"finish_reason":"stop"}]}\n',
                    "data: [DONE]\n",
                ])

        with (
            patch("pipeline.aspire.real_agent_loop.build_api_opener", return_value=_FakeOpener()),
            patch("pipeline.aspire.real_agent_loop.resolve_highest_reasoning_effort", return_value="max"),
        ):
            res = call_multimodal_deepseek(
                {"round": 2},
                [],
                settings=("http://127.0.0.1:3425/v1/chat/completions", "workbuddy-ai/deepseek-v4.1-flash", ""),
                on_progress=progress_events.append,
            )
        self.assertEqual(res, {"action": "done"})
        self.assertEqual(len(seen_requests), 2)
        self.assertTrue(seen_requests[0]["stream"])
        self.assertEqual(seen_requests[0]["max_tokens"], 32768)
        self.assertEqual(seen_requests[0]["reasoning_effort"], "max")
        # 第二段请求中必须把第一段的思维链喂回去续想
        joined_msgs = json.dumps(seen_requests[1]["messages"], ensure_ascii=False)
        self.assertIn("初步得出应该用左臂抓取", joined_msgs)
        self.assertTrue(any(ev.get("event") == "continuing_reasoning" for ev in progress_events))

        # 验证流式思考中途触发 stop_check 立即抛出 UserStoppedError
        with (
            patch("pipeline.aspire.real_agent_loop.build_api_opener", return_value=_FakeOpener()),
            patch("pipeline.aspire.real_agent_loop.resolve_highest_reasoning_effort", return_value="max"),
        ):
            with self.assertRaises(UserStoppedError):
                call_multimodal_deepseek(
                    {"round": 2},
                    [],
                    settings=("http://127.0.0.1:3425/v1/chat/completions", "workbuddy-ai/deepseek-v4.1-flash", ""),
                    stop_check=lambda: True,
                )

    def test_save_model_profile_copies_key_from_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_p = Path(tmp) / "models.json"
            res1 = agent_api.save_model_profile(
                {
                    "name": "主配置",
                    "base_url": "https://api.example.com/v1",
                    "api_key": "sk-original-secret-9999",
                    "model": "m1",
                },
                store_path=store_p,
            )
            src_id = res1["active_id"]
            res2 = agent_api.save_model_profile(
                {
                    "name": "主配置 (副本)",
                    "copy_key_from": src_id,
                    "base_url": "https://api.example.com/v1",
                    "api_key": "",
                    "model": "m2",
                },
                store_path=store_p,
            )
            copy_id = res2["active_id"]
            self.assertNotEqual(copy_id, src_id)
            copy_view = next(p for p in res2["profiles"] if p["id"] == copy_id)
            self.assertTrue(copy_view["has_key"])
            cfg = agent_api.model_configuration(store_path=store_p)
            self.assertEqual(cfg["KUAVO_ASPIRE_API_KEY"], "sk-original-secret-9999")
            self.assertEqual(cfg["KUAVO_ASPIRE_MODEL"], "m2")

    def test_aspire_memory_lifecycle_grade_update_delete_and_human_protection(self) -> None:
        from pipeline.aspire.memory_store import ReflectionMemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = ReflectionMemoryStore(Path(tmp) / "reflection_memory.json")
            human = store.add_lesson("下降阶段手指必须保持全张 [0,0,0,0,0,0]", source="human", topic="grasp")
            cand1 = store.add_lesson("半合漏斗下探可以提高抓取容错", source="model_reflection", topic="grasp")
            cand2 = store.add_lesson("越盒高度取 rim_z + 0.10", source="model_reflection", topic="transport")
            self.assertIsNotNone(human)
            self.assertIsNotNone(cand1)
            self.assertIsNotNone(cand2)
            assert human and cand1 and cand2
            self.assertEqual(human["status"], "verified")
            self.assertEqual(cand1["status"], "candidate")

            prompt_view = store.recent_for_prompt()
            h_view = next(x for x in prompt_view if x["id"] == human["id"])
            self.assertTrue(h_view["readonly_for_model"])
            self.assertEqual(h_view["status"], "verified")

            applied = store.apply_model_ops(
                [
                    {"op": "delete", "id": human["id"], "reason": "尝试删人工铁律"},
                    {
                        "op": "grade",
                        "id": cand1["id"],
                        "verdict": "wrong",
                        "reason": "实拍证明半合会撞偏方块",
                        "updated_lesson": "抓取前下探必须全张，靠 y 偏移 1.5cm 对准中心",
                    },
                    {"op": "grade", "id": cand2["id"], "verdict": "useful", "reason": "成功越过盒沿"},
                    {"op": "add", "topic": "localize", "trigger": "边缘小方块", "lesson": "优先结合像素中心校验 snap_object"},
                ],
                task_tag="方块入盒",
                allow_promote=True,
            )
            outcomes = {op.get("id", op["op"]): op.get("outcome") or op.get("op") for op in applied}
            self.assertEqual(outcomes[human["id"]], "skipped_human_protected")
            self.assertEqual(outcomes[cand1["id"]], "replaced")
            self.assertEqual(outcomes[cand2["id"]], "promoted_verified")

            items = {it["id"]: it for it in store.load()}
            self.assertIn(human["id"], items)
            self.assertEqual(items[cand1["id"]]["lesson"], "抓取前下探必须全张，靠 y 偏移 1.5cm 对准中心")
            self.assertEqual(items[cand1["id"]]["revision"], 2)
            self.assertEqual(items[cand1["id"]]["status"], "candidate")
            self.assertEqual(items[cand2["id"]]["status"], "verified")
            self.assertGreaterEqual(items[cand2["id"]]["evidence_count"], 1)

            applied2 = store.apply_model_ops(
                [{"op": "grade", "id": cand1["id"], "verdict": "wrong", "reason": "仍不适用直接删除"}],
                allow_promote=True,
            )
            self.assertEqual(applied2[0]["outcome"], "deleted")
            self.assertNotIn(cand1["id"], {it["id"] for it in store.load()})
            log = store.load_changelog()
            self.assertTrue(any(ev.get("op") == "delete" and ev.get("id") == cand1["id"] for ev in log))
            self.assertTrue(any(ev.get("op") == "promote" and ev.get("id") == cand2["id"] for ev in log))

    def test_l2_stitch_execution_photos_preserves_all_key_steps_and_wrist_lock(self) -> None:
        import ast
        import base64
        import io
        from pipeline.aspire.real_robot_runner import (
            REMOTE_EXECUTE_PROGRAM_SCRIPT,
            _select_key_step_frames,
            stitch_execution_photos,
        )

        # 验证下位机远端脚本语法合法且包含抓取腕图锁定逻辑
        ast.parse(REMOTE_EXECUTE_PROGRAM_SCRIPT)
        self.assertIn("grasp_wrist_locked", REMOTE_EXECUTE_PROGRAM_SCRIPT)

        # 构造 9 个 L2 抓拍步（含 close 与 release），验证不会在第 4 步被截断且保留首、闭合、尾步
        buf = io.BytesIO()
        Image.new("RGB", (64, 48), (120, 180, 90)).save(buf, format="JPEG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        tags = ["above_block", "grasp", "oppose", "close", "lift", "over_box", "place", "release", "retreat"]
        step_frames = [
            {"tag": t, "arm": "left", "is_grasp_close": (t == "close"), "b64": b64}
            for t in tags
        ]
        chosen = _select_key_step_frames(step_frames, max_keep=7)
        chosen_tags = [c["tag"] for c in chosen]
        self.assertEqual(len(chosen_tags), 7)
        self.assertEqual(chosen_tags[0], "above_block")
        self.assertIn("close", chosen_tags)
        self.assertEqual(chosen_tags[-1], "retreat")

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "exec"
            saved = stitch_execution_photos(
                out_dir,
                {
                    "step_frames": step_frames,
                    "final_head": b64,
                    "at_grasp_wrist": b64,
                    "at_grasp_wrist_tag": "left:close",
                },
                "left",
            )
            grid_p = Path(saved["summary_grid_path"])
            self.assertTrue(grid_p.is_file())
            # 7 个步骤头图 + 1 Final + 1 Grasp Wrist = 9 格 (3x3 = 1440x1080)
            with Image.open(grid_p) as im:
                self.assertEqual(im.size, (1440, 1080))
            self.assertTrue(Path(saved["wrist_grasp_path"]).is_file())
            self.assertTrue(Path(saved["final_head_path"]).is_file())

    def test_estimate_live_table_z_and_flexion_close_detection(self) -> None:
        from pipeline.aspire.real_agent_loop import diagnose_hand_grasp_feedback, estimate_live_table_z

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cal_p = tdir / "cam_cal.json"
            # 生成真实桌面 z=0.09 m 的合成深度图，但传入偏高 2.5 cm 的旧标定 0.115 m
            _rgb, dep_p = _make_fake_table_rgbd(tdir, cam_cal_path=cal_p, block_present=True)
            intr, t_c2b, meta = load_camera_calibration_full(cal_p)
            depth_m = np.load(dep_p).astype(np.float64) / 1000.0
            live_z, info = estimate_live_table_z(
                depth_m,
                intr=intr,
                t_c2b=t_c2b,
                depth_scale=float(meta["depth_scale"]),
                calibrated_table_z_m=0.115,
            )
            self.assertTrue(info["live_measured"])
            self.assertAlmostEqual(live_z, 0.09, delta=0.004)
            self.assertAlmostEqual(info["delta_mm"], -25.0, delta=4.0)

        # 验证 release=[0,100,0,0,0,0] 不会把前面的空捏闭合覆盖成 HOLDING_OBJECT
        diag = diagnose_hand_grasp_feedback(
            {
                "hand_events": [
                    {"at": "close", "cmd": [100, 100, 100, 100, 100, 100], "fb": [88.0, 99.0, 56.0, 99.0, 99.0, 99.0]},
                    {"at": "after_lift", "cmd": [100, 100, 100, 100, 100, 100], "fb": [88.0, 99.0, 56.0, 99.0, 99.0, 99.0]},
                    {"at": "release", "cmd": [0, 100, 0, 0, 0, 0], "fb": [4.0, 99.0, 13.0, 30.0, 31.0, 29.0]},
                ]
            }
        )
        self.assertEqual(diag["grasp_status"], "SLIPPED_OR_EMPTY")

    def test_live_human_guidance_injects_into_next_thought_only(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        from pipeline.aspire.real_code_policy import run_code_as_policies_loop

        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cam_cal_p = tdir / "cam_cal.json"
            hand_cal_p = tdir / "hand_cal.json"
            mem_p = tdir / "reflection_memory.json"
            guide_p = tdir / ".human_guidance.jsonl"
            _make_fake_table_rgbd(tdir, cam_cal_path=cam_cal_p)
            backend = FakeRealBackend(cam_cal_p)

            seen_guides: list[list[str] | None] = []
            events: list[dict] = []

            def fake_model(payload, _imgs):
                seen_guides.append(payload.get("human_guidance_for_next_thought"))
                if payload["round"] == 1:
                    # 模拟操作员在第 1 轮执行期间实时追加一条引导，期望第 2 轮思考时注入
                    guide_p.write_text(
                        json.dumps({"id": "g1", "time": "21:15:00", "text": "下一轮抓深5mm并把y往里收1cm"}, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
                    return {
                        "task_stage": "第1步 试抓",
                        "reflection": "首轮尝试",
                        "action": "run_code",
                        "policy_code": (
                            "def run_policy(robot, scene):\n"
                            "    tz = scene['table_z']\n"
                            "    robot.move_to('right', [0.48, -0.28, tz + 0.14], tag='pre')\n"
                            "    robot.move_to('right', [0.48, -0.28, tz + 0.02], tag='grasp')\n"
                        ),
                    }
                return {
                    "task_stage": "终验",
                    "reflection": "已采纳现场引导完成任务",
                    "action": "done",
                    "stop_reason": "已按引导完成",
                }

            summary = run_code_as_policies_loop(
                backend,
                kin,
                task_prompt="把方块放入纸盒",
                run_dir=tdir / "run_g",
                camera_cal_path=cam_cal_p,
                hand_cal_path=hand_cal_p,
                memory_path=mem_p,
                max_rounds=3,
                dry_run=False,
                model_fn=fake_model,
                on_event=events.append,
                guidance_file=guide_p,
            )
            self.assertEqual(summary["status"], "done_verified_by_model")
            self.assertIsNone(seen_guides[0])
            self.assertEqual(seen_guides[1], ["下一轮抓深5mm并把y往里收1cm"])
            self.assertTrue(any(e.get("stage") == "guidance_consumed" and "g1" in (e.get("consumed_ids") or []) for e in events))
            self.assertEqual(summary["history"][1]["human_guidance_received"][0]["text"], "下一轮抓深5mm并把y往里收1cm")

    def test_abort_thinking_cancels_blocked_http_socket_immediately(self) -> None:
        import socket
        import threading
        import time
        from unittest.mock import patch
        from pipeline.aspire.real_agent_loop import UserStoppedError, call_multimodal_deepseek

        # 启动一个本地静默 TCP 服务端（接收连接后 20 秒不回包，模拟模型首包卡住）
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(1)
        accepted: list[socket.socket] = []

        def _accept_and_hang() -> None:
            try:
                srv.settimeout(5.0)
                conn, _ = srv.accept()
                accepted.append(conn)
                time.sleep(3.0)
            except OSError:
                pass

        th = threading.Thread(target=_accept_and_hang, daemon=True)
        th.start()

        stop_flag = {"v": False}

        def _trigger_stop() -> None:
            time.sleep(0.25)
            stop_flag["v"] = True

        threading.Thread(target=_trigger_stop, daemon=True).start()
        t0 = time.monotonic()
        try:
            with patch("pipeline.aspire.real_agent_loop.resolve_highest_reasoning_effort", return_value="high"):
                with self.assertRaises(UserStoppedError):
                    call_multimodal_deepseek(
                        {"round": 1},
                        [],
                        settings=(f"http://127.0.0.1:{port}/v1/chat/completions", "test-model", ""),
                        timeout_s=20,
                        stop_check=lambda: stop_flag["v"],
                    )
            dt = time.monotonic() - t0
            self.assertLess(dt, 2.0, f"思考断流耗时过长：{dt:.2f}s")
        finally:
            for c in accepted:
                try:
                    c.close()
                except OSError:
                    pass
            srv.close()

    def test_model_profile_reasoning_effort_persistence_and_request_binding(self) -> None:
        import os
        from unittest.mock import patch
        from pipeline.aspire.real_agent_loop import call_multimodal_deepseek

        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "aspire_models.local.json"
            with patch.dict(os.environ, {
                "KUAVO_ASPIRE_API_BASE_URL": "",
                "KUAVO_ASPIRE_MODEL": "",
                "KUAVO_ASPIRE_API_KEY": "",
                "KUAVO_ASPIRE_REASONING_EFFORT": "",
            }):
                res1 = agent_api.save_model_profile(
                    {
                        "name": "本地网关",
                        "base_url": "http://127.0.0.1:3425/v1",
                        "model": "workbuddy-ai/deepseek-v4.1-flash",
                        "reasoning_effort": "medium",
                    },
                    store_path=store,
                )
                prof = next(p for p in res1["profiles"] if p["name"] == "本地网关")
                self.assertEqual(prof["reasoning_effort"], "medium")
                self.assertEqual(res1["status"]["reasoning_effort"], "medium")
                self.assertEqual(agent_api.model_reasoning_effort(store_path=store), "medium")

                # 编辑其它字段不传 reasoning_effort 时保留原档位
                res2 = agent_api.save_model_profile(
                    {
                        "id": prof["id"],
                        "name": "本地网关改名",
                        "base_url": "http://127.0.0.1:3425/v1",
                        "model": "workbuddy-ai/deepseek-v4.1-flash",
                    },
                    store_path=store,
                )
                self.assertEqual(res2["status"]["reasoning_effort"], "medium")

                # 非法档位报错
                with self.assertRaises(ValueError):
                    agent_api.save_model_profile(
                        {
                            "id": prof["id"],
                            "name": "本地网关改名",
                            "base_url": "http://127.0.0.1:3425/v1",
                            "model": "workbuddy-ai/deepseek-v4.1-flash",
                            "reasoning_effort": "super_ultra",
                        },
                        store_path=store,
                    )

                # 验证 call_multimodal_deepseek 自动采用激活配置的 medium / default
                seen_bodies: list[dict] = []

                class _FakeResp:
                    headers = {"Content-Type": "application/json"}
                    def read(self, _n: int = -1) -> bytes:
                        return json.dumps({"choices": [{"message": {"content": '{"action": "done"}'}}]}).encode("utf-8")
                    def __enter__(self):
                        return self
                    def __exit__(self, *_a):
                        return False

                class _FakeOpener:
                    def open(self, req, timeout=0):
                        seen_bodies.append(json.loads(req.data.decode("utf-8")))
                        return _FakeResp()

                with (
                    patch("pipeline.aspire.real_agent_loop.build_api_opener", return_value=_FakeOpener()),
                    patch("pipeline.aspire.real_agent_loop.model_settings", return_value=("http://127.0.0.1:3425/v1/chat/completions", "m", "")),
                    patch("pipeline.aspire.real_agent_loop.model_reasoning_effort", return_value="medium"),
                ):
                    out = call_multimodal_deepseek({"round": 1}, [], stream=False)
                self.assertEqual(out, {"action": "done"})
                self.assertEqual(seen_bodies[-1].get("reasoning_effort"), "medium")

                with (
                    patch("pipeline.aspire.real_agent_loop.build_api_opener", return_value=_FakeOpener()),
                    patch("pipeline.aspire.real_agent_loop.model_settings", return_value=("http://127.0.0.1:3425/v1/chat/completions", "m", "")),
                    patch("pipeline.aspire.real_agent_loop.model_reasoning_effort", return_value="default"),
                ):
                    call_multimodal_deepseek({"round": 1}, [], stream=False)
                self.assertNotIn("reasoning_effort", seen_bodies[-1])

    def test_remote_scripts_syntax_and_dynamic_dual_arm_timeout(self) -> None:
        import ast
        from pipeline.aspire.real_robot_runner import (
            REMOTE_CAPTURE_SCRIPT,
            REMOTE_EXECUTE_PROGRAM_SCRIPT,
            REMOTE_EXECUTE_SCRIPT,
            SSHRealRobotBackend,
        )

        for script in (REMOTE_CAPTURE_SCRIPT, REMOTE_EXECUTE_SCRIPT, REMOTE_EXECUTE_PROGRAM_SCRIPT):
            ast.parse(script)
            self.assertIn("os._exit(0)", script)
            self.assertIn("rospy.signal_shutdown", script)

        # 模拟一个 32 步双臂长程交接程序，确认动态超时远大于旧的 260s 硬编码
        long_steps = []
        for arm in ("left", "right"):
            for k in range(14):
                long_steps.append({
                    "type": "move",
                    "arm": arm,
                    "tag": f"seg_{k}",
                    "q": [0.8 if k % 2 else -0.8, 0.2, -0.3, -1.5, 0.4, 0.0, 0.0],
                    "speed_rad_s": 0.12,
                })
        timeout_s = SSHRealRobotBackend._estimate_exec_timeout_s(
            {"program_type": "action_program_v1", "steps": long_steps}
        )
        self.assertGreaterEqual(timeout_s, 500)
        self.assertLessEqual(timeout_s, 900)

    def test_load_run_detail_marks_orphaned_running_as_interrupted(self) -> None:
        from web import aspire_real

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "runs/aspire/real_loop/web_20261217_999999_live"
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "run_summary.json").write_text(
                json.dumps(
                    {
                        "timestamp_utc": "2026-12-17T07:02:43+00:00",
                        "task_prompt": "双臂交接测试",
                        "status": "running",
                        "dry_run": False,
                        "history": [
                            {
                                "round": 1,
                                "in_progress": True,
                                "live_stage": "executing",
                                "live_status_text": "正在真机执行…",
                                "action": "run_code",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            detail = aspire_real.load_run_detail(root, "web_20261217_999999_live")
            self.assertEqual(detail["status"], "interrupted")
            r0 = detail["rounds"][0]
            self.assertFalse(r0.get("in_progress", False))
            self.assertEqual(r0.get("interrupted_stage"), "executing")
            self.assertIn("真机执行", str(r0.get("error", "")))

    def test_l2_loop_persists_failed_summary_on_execution_error(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        from pipeline.aspire.real_code_policy import run_code_as_policies_loop

        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cam_cal_p = tdir / "cam_cal.json"
            hand_cal_p = tdir / "hand_cal.json"
            mem_p = tdir / "reflection_memory.json"
            _make_fake_table_rgbd(tdir, cam_cal_path=cam_cal_p)

            class _FailingExecBackend(FakeRealBackend):
                def execute_grasp_plan(self, plan_dict, out_dir):
                    raise RuntimeError("模拟下位机执行超时")

            backend = _FailingExecBackend(cam_cal_p)

            def fake_model(_payload, _imgs):
                return {
                    "task_stage": "第1步 试抓",
                    "reflection": "测试失败落盘",
                    "action": "run_code",
                    "policy_code": (
                        "def run_policy(robot, scene):\n"
                        "    tz = scene['table_z']\n"
                        "    robot.move_to('right', [0.48, -0.28, tz + 0.14], tag='pre')\n"
                    ),
                }

            run_dir = tdir / "run_fail"
            with self.assertRaisesRegex(RuntimeError, "模拟下位机执行超时"):
                run_code_as_policies_loop(
                    backend,
                    kin,
                    task_prompt="测试执行失败落盘",
                    run_dir=run_dir,
                    camera_cal_path=cam_cal_p,
                    hand_cal_path=hand_cal_p,
                    memory_path=mem_p,
                    max_rounds=2,
                    dry_run=False,
                    model_fn=fake_model,
                )
            summary = json.loads((run_dir / "run_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "failed")
            self.assertFalse(summary["history"][0].get("in_progress", False))
            self.assertEqual(summary["history"][0].get("failed_stage"), "executing")
            self.assertIn("模拟下位机执行超时", summary["history"][0].get("error", ""))

    def test_l2_calibration_patch_applies_before_same_round_compile_without_double_apply(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        from pipeline.aspire.handeye_calibration import HandCalibrationParams
        from pipeline.aspire.real_code_policy import run_code_as_policies_loop

        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cam_cal_p = tdir / "cam_cal.json"
            hand_cal_p = tdir / "hand_cal.json"
            mem_p = tdir / "reflection_memory.json"
            _make_fake_table_rgbd(tdir, cam_cal_path=cam_cal_p)
            base_hc = HandCalibrationParams()
            base_hc.save(hand_cal_p)
            orig_r_z = base_hc.right_pinch_local[2]
            backend = FakeRealBackend(cam_cal_p)

            calls = {"n": 0}

            def fake_model(payload, _imgs):
                calls["n"] += 1
                if payload["round"] == 1 and calls["n"] == 1:
                    # 第一次故意越界触发沙盒重试，验证重试时不会把 pinch_delta_local_m 叠加两次
                    return {
                        "task_stage": "第1步 试修标定",
                        "reflection": "尝试下移捏合点并调整抓取高度",
                        "action": "run_code",
                        "calibration_patch": {
                            "arm": "right",
                            "pinch_delta_local_m": [0.0, 0.0, -0.02],
                            "grasp_z_above_table_m": 0.030,
                            "surface_ray_offset_m": 0.010,
                            "reason": "本轮即时修正",
                        },
                        "policy_code": (
                            "def run_policy(robot, scene):\n"
                            "    robot.move_to('right', [0.95, -0.25, scene['table_z'] + 0.10], tag='bad_far')\n"
                        ),
                    }
                if payload["round"] == 1:
                    return {
                        "task_stage": "第1步 试修标定（重试通过）",
                        "reflection": "修正目标坐标并在本轮直接采用新标定",
                        "action": "run_code",
                        "calibration_patch": {
                            "arm": "right",
                            "pinch_delta_local_m": [0.0, 0.0, -0.02],
                            "grasp_z_above_table_m": 0.030,
                            "surface_ray_offset_m": 0.010,
                            "reason": "本轮即时修正",
                        },
                        "policy_code": (
                            "def run_policy(robot, scene):\n"
                            "    p = robot.deproject(500, 500)\n"
                            "    robot.log(f\"gz={scene['grasp_z_above_table_m']:.3f},pz={p[2]-scene['table_z']:.3f}\")\n"
                            "    robot.move_to('right', [0.48, -0.26, scene['table_z'] + scene['grasp_z_above_table_m']], tag='grasp')\n"
                        ),
                    }
                return {"task_stage": "终验", "reflection": "完成", "action": "done", "stop_reason": "ok"}

            summary = run_code_as_policies_loop(
                backend,
                kin,
                task_prompt="验证本轮标定补丁即时生效",
                run_dir=tdir / "run_patch",
                camera_cal_path=cam_cal_p,
                hand_cal_path=hand_cal_p,
                memory_path=mem_p,
                max_rounds=2,
                dry_run=False,
                model_fn=fake_model,
            )
            self.assertEqual(summary["status"], "done_verified_by_model")
            r1 = summary["history"][0]
            logs = r1["plan_summary"]["policy_logs"]
            # 确认本轮编译时 scene['grasp_z_above_table_m'] 和 deproject 默认高度都已立刻变成 0.030！
            self.assertTrue(any("gz=0.030,pz=0.030" in s for s in logs), f"未在本轮编译前生效：{logs}")
            # 确认重试一次没有双倍叠加：仅偏移一次 -0.020 m
            saved_hc = HandCalibrationParams.load(hand_cal_p)
            self.assertAlmostEqual(saved_hc.right_pinch_local[2], orig_r_z - 0.020, places=4)
            self.assertAlmostEqual(saved_hc.grasp_z_above_table_m, 0.030, places=4)
            self.assertAlmostEqual(saved_hc.surface_ray_offset_m, 0.010, places=4)
            # 确认 L2 实时桌高也已同步落盘
            live_tbl_p = tdir / "live_table_z.json"
            self.assertTrue(live_tbl_p.is_file())
            live_tbl = json.loads(live_tbl_p.read_text(encoding="utf-8"))
            self.assertAlmostEqual(live_tbl["table_z_base_m"], 0.09, delta=0.005)

    def test_l2_bimanual_calibration_action_remote_script_and_live_table_card(self) -> None:
        if not (ROBOT_XML.exists() and HAND_XML.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        import ast
        import base64
        import io
        import zlib
        from unittest.mock import patch
        from pipeline.aspire.real_code_policy import run_code_as_policies_loop
        from pipeline.aspire.real_robot_runner import REMOTE_BIMANUAL_CAL_SCRIPT, SSHRealRobotBackend
        from web import aspire_real

        # 1. 验证远端双臂标定脚本与只读快照脚本语法及 ROS 安全退出
        ast.parse(REMOTE_BIMANUAL_CAL_SCRIPT)
        ast.parse(aspire_real._REMOTE_SNAPSHOT_SCRIPT)
        self.assertIn("os._exit(0)", REMOTE_BIMANUAL_CAL_SCRIPT)
        self.assertIn("rospy.signal_shutdown", REMOTE_BIMANUAL_CAL_SCRIPT)

        # 2. 验证 SSHRealRobotBackend.run_bimanual_calibration 正确解包 6 组 RGB-D 与 cal_meta.json
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            buf = io.BytesIO()
            Image.new("RGB", (64, 48), (90, 120, 150)).save(buf, format="JPEG")
            jpg_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            dep_arr = np.full((48, 64), 800, dtype=np.uint16)
            dep_z_b64 = base64.b64encode(zlib.compress(dep_arr.tobytes())).decode("ascii")
            tags = ["cal_l1_far_hi", "cal_l2_near_lo", "cal_l3_mid_hi", "cal_r1_far_hi", "cal_r2_near_lo", "cal_r3_mid_hi"]
            fake_remote = {
                "ok": True,
                "head_K": [367.0, 0.0, 32.0, 0.0, 367.0, 24.0, 0.0, 0.0, 1.0],
                "depth_shape": [48, 64],
                "bg_rgb_b64": jpg_b64,
                "bg_depth_zlib_b64": dep_z_b64,
                "captures": [
                    {
                        "tag": t,
                        "q_left_actual": [0.0] * 7,
                        "q_right_actual": [0.0] * 7,
                        "head_rad": [0.0, 0.0],
                        "rgb_b64": jpg_b64,
                        "depth_zlib_b64": dep_z_b64,
                    }
                    for t in tags
                ],
                "arm_ctrl_mode_restored": True,
            }
            ssh_be = SSHRealRobotBackend(["ssh", "dummy"])
            with patch.object(ssh_be, "_run_remote_python", return_value=fake_remote):
                cal_out = ssh_be.run_bimanual_calibration({"left_keyframes": [], "right_keyframes": []}, tdir / "cal_unpack")
            self.assertTrue((cal_out / "bg_head_rgb.jpg").is_file())
            self.assertTrue((cal_out / "bg_head_depth.npy").is_file())
            self.assertTrue((cal_out / "cal_meta.json").is_file())
            self.assertEqual(np.load(cal_out / "cal_l1_far_hi_head_depth.npy").shape, (48, 64))

            # 3. 验证 L2 循环支持 run_bimanual_calibration（Dry-Run 零运动；Live 触发重标定并限最多 1 次）
            kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
            cam_cal_p = tdir / "runs/aspire/calibration/head_camera_to_base_calibrated.json"
            hand_cal_p = tdir / "runs/aspire/calibration/hand_tcp_calibrated.json"
            mem_p = tdir / "runs/aspire/reflection_memory.json"
            cam_cal_p.parent.mkdir(parents=True, exist_ok=True)
            (tdir / "seed").mkdir(parents=True, exist_ok=True)
            _make_fake_table_rgbd(tdir / "seed", cam_cal_path=cam_cal_p)
            class _CalTrackingBackend(FakeRealBackend):
                def __init__(self, cp: Path) -> None:
                    super().__init__(cp)
                    self.cal_calls = 0

                def run_bimanual_calibration(self, plan_dict: dict, out_dir: Path) -> Path:
                    self.cal_calls += 1
                    out_dir.mkdir(parents=True, exist_ok=True)
                    return out_dir

            backend = _CalTrackingBackend(cam_cal_p)

            dry_sum = run_code_as_policies_loop(
                backend,
                kin,
                task_prompt="外参漂移自检",
                run_dir=tdir / "runs/aspire/real_loop/dry_cal",
                camera_cal_path=cam_cal_p,
                hand_cal_path=hand_cal_p,
                memory_path=mem_p,
                max_rounds=3,
                dry_run=True,
                model_fn=lambda _p, _i: {
                    "task_stage": "建议重标定",
                    "reflection": "头部外参有偏斜",
                    "action": "run_bimanual_calibration",
                },
            )
            self.assertEqual(dry_sum["status"], "dry_run_completed")
            self.assertEqual(backend.cal_calls, 0)

            def fake_live_model(payload, imgs):
                r = payload["round"]
                if r == 1:
                    return {
                        "task_stage": "第1轮 触发双臂自动标定",
                        "reflection": "检测到外参全局偏斜，启动6点重标定",
                        "action": "run_bimanual_calibration",
                    }
                if r == 2:
                    # 确认上一轮标定验证图已喂入第2轮，同时验证二次触发会被防循环护栏拦截
                    self.assertTrue(any("标定骨架验证图" in lbl for lbl, _ in imgs))
                    return {
                        "task_stage": "第2轮 尝试重复标定",
                        "reflection": "再次请求标定应被限流",
                        "action": "run_bimanual_calibration",
                    }
                return {"task_stage": "终验", "reflection": "完成", "action": "done", "stop_reason": "ok"}

            fake_solved = {
                "depth_scale": 1.118,
                "table_z_base_m": 0.0942,
                "table_std_mm": 1.85,
                "pitch_down_deg": 51.4,
                "yaw_deg": 3.1,
                "roll_deg": -0.2,
            }

            def _fake_solve(cal_dir, _kin, *, output_json, proof_image_path):
                from pipeline.aspire.handeye_calibration import save_live_table_z

                output_json.write_text(
                    json.dumps({**json.loads(output_json.read_text(encoding="utf-8")), **fake_solved}, ensure_ascii=False),
                    encoding="utf-8",
                )
                if proof_image_path is not None:
                    Image.new("RGB", (120, 80), (40, 140, 80)).save(proof_image_path)
                save_live_table_z(
                    {"live_measured": True, "table_z_m": 0.0942, "calibrated_table_z_m": 0.0942, "delta_mm": 0.0, "std_mm": 1.85},
                    camera_cal_path=output_json,
                    source="bimanual_calibration",
                )
                return fake_solved

            with patch("pipeline.aspire.real_code_policy.solve_bimanual_calibration_from_dir", side_effect=_fake_solve):
                live_sum = run_code_as_policies_loop(
                    backend,
                    kin,
                    task_prompt="自动重标定并继续",
                    run_dir=tdir / "runs/aspire/real_loop/live_cal",
                    camera_cal_path=cam_cal_p,
                    hand_cal_path=hand_cal_p,
                    memory_path=mem_p,
                    max_rounds=3,
                    dry_run=False,
                    model_fn=fake_live_model,
                )
            self.assertEqual(live_sum["status"], "done_verified_by_model")
            self.assertEqual(backend.cal_calls, 1)
            self.assertIn("new_camera_calibration", live_sum["history"][0])
            self.assertIn("最多自动执行 1 次", live_sum["history"][1].get("plan_rejected", ""))

            # 4. 验证 Web calibration_summary 与 load_run_detail 同步返回实时 table_z
            cal_view = aspire_real.calibration_summary(tdir)
            self.assertIn("live_table_z_m", cal_view["camera"])
            self.assertAlmostEqual(cal_view["camera"]["live_table_z_m"], 0.09, delta=0.01)
            detail = aspire_real.load_run_detail(tdir, "live_cal")
            self.assertIn("calibration", detail)
            self.assertIn("live_table_z_m", detail["calibration"]["camera"])

    def test_calibration_quality_gates_head_drift_and_table_floor_guards(self) -> None:
        from pipeline.aspire.handeye_calibration import (
            evaluate_calibration_quality,
            rollback_calibration_backup,
            write_camera_calibration_with_backup,
        )
        from pipeline.aspire.real_agent_loop import check_head_pose_drift, estimate_live_table_z

        # 1. 验证 evaluate_calibration_quality 拒绝 scale=0.82 / table_z=0.32 与左/右臂零点偏差 >35mm
        bad_cal = {
            "camera_to_base": [
                [1.0, 0.0, 0.0, 0.065],
                [0.0, 1.0, 0.0, 0.002],
                [0.0, 0.0, 1.0, 0.769],
                [0.0, 0.0, 0.0, 1.0],
            ],
            "depth_scale": 0.818,
            "table_z_base_m": 0.320,
            "table_std_mm": 1.6,
            "table_normal_tilt_deg": 0.1,
        }
        q_bad = evaluate_calibration_quality(
            bad_cal,
            expected_table_z_m=0.135,
            mode="auto_silhouette",
            arm_mode="both",
            metrics={"silhouette_out_px": 5.0, "forearm_depth_med_mm": 20.0, "forearm_depth_n": 10, "lr_pos_diff_mm": 104.0},
        )
        self.assertFalse(q_bad["passed"])
        keys_failed = {c["key"] for c in q_bad["checks"] if not c["ok"]}
        self.assertIn("depth_scale", keys_failed)
        self.assertIn("table_z", keys_failed)
        self.assertIn("lr_consistency", keys_failed)

        # 2. 验证合理 3+3 候选通过验收门禁
        good_cal = {
            "camera_to_base": [
                [1.0, 0.0, 0.0, 0.105],
                [0.0, 1.0, 0.0, 0.005],
                [0.0, 0.0, 1.0, 0.688],
                [0.0, 0.0, 0.0, 1.0],
            ],
            "depth_scale": 1.0,
            "table_z_base_m": 0.135,
            "table_std_mm": 1.9,
            "table_normal_tilt_deg": 0.05,
        }
        q_good = evaluate_calibration_quality(
            good_cal,
            expected_table_z_m=0.135,
            mode="keypoints",
            arm_mode="right",
            metrics={"reproj_med_px": 4.2, "reproj_med_mm": 6.1, "loo_max_mm": 8.3, "loo_med_mm": 5.0},
        )
        self.assertTrue(q_good["passed"], f"合法候选应通过门禁：{q_good}")

        # 3. 验证写入前自动备份与一键回滚
        with tempfile.TemporaryDirectory() as tmp:
            cal_p = Path(tmp) / "head_camera_to_base_calibrated.json"
            cal_p.write_text(json.dumps({**good_cal, "tag": "v1"}, ensure_ascii=False), encoding="utf-8")
            written = write_camera_calibration_with_backup({**good_cal, "tag": "v2", "table_z_base_m": 0.140}, cal_p)
            self.assertIn("previous_calibration_backup", written)
            bk_name = Path(written["previous_calibration_backup"]).name
            self.assertTrue((Path(tmp) / "backups" / bk_name).is_file())
            restored = rollback_calibration_backup(bk_name, camera_cal_path=cal_p)
            self.assertEqual(restored.get("tag"), "v1")

        # 4. 验证头部关节偏转检测（ok / warn / blocked）
        cam_meta = {"head_rad": [-0.008, -0.001]}
        self.assertTrue(check_head_pose_drift({"head_q": [-0.008, -0.002]}, cam_meta)["ok"])
        w = check_head_pose_drift({"head_q": [-0.008, -0.001 + np.radians(1.8)]}, cam_meta)
        self.assertFalse(w["ok"])
        self.assertFalse(w["blocked"])
        b = check_head_pose_drift({"head_q": [-0.008 + np.radians(3.2), -0.001]}, cam_meta)
        self.assertTrue(b["blocked"])

        # 5. 验证 estimate_live_table_z 漂移超 35 mm 时拒采纳并保留标定值
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cal_p = tdir / "cam_cal.json"
            _rgb, dep_p = _make_fake_table_rgbd(tdir, cam_cal_path=cal_p, block_present=True)
            intr, t_c2b, meta = load_camera_calibration_full(cal_p)
            depth_m = np.load(dep_p).astype(np.float64) / 1000.0
            # 真实桌面 0.09 m，故意传入偏高 50 mm 的标定 0.140 m -> 超过 35 mm 门禁应拒绝采纳
            z_out, info = estimate_live_table_z(
                depth_m, intr=intr, t_c2b=t_c2b, depth_scale=float(meta["depth_scale"]), calibrated_table_z_m=0.140
            )
            self.assertFalse(info["live_measured"])
            self.assertTrue(info.get("drift_rejected"))
            self.assertAlmostEqual(z_out, 0.140, places=4)


if __name__ == "__main__":
    unittest.main()
