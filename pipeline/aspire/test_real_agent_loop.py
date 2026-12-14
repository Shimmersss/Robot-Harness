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
            self.assertAlmostEqual(reset["hand"]["grasp_z_above_table_m"], 0.020, places=4)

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
                    # 同轮收到精确物理报错后，自己改成右臂完整两段抓取+放盒代码！
                    self.assertIn("左臂不应跨过胸前", payload["compile_retry_feedback"][0]["error"])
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
            # 验证长期反思记忆已落盘持久化
            saved_mem = ReflectionMemoryStore(mem_p).load()
            self.assertEqual(len(saved_mem), 1)
            self.assertIn("右臂抓取", saved_mem[0]["lesson"])


if __name__ == "__main__":
    unittest.main()
