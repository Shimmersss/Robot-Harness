"""纯 ASPIRE 真机适配层（kuavo_real_aspire）与 VLM 感知解析（vlm_perception_server）的离线单元测试。"""

from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
ROBOT_XML = ROOT / ".venv/kuavo-assets/xml/biped_s45.xml"
HAND_XML = ROOT / ".venv/kuavo-hand-s49/xml/biped_s49.xml"
UPSTREAM = ROOT / ".venv/aspire-upstream/src"

for _p in (ROOT, UPSTREAM):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from pipeline.aspire.vlm_perception_server import bbox_to_refined_mask, parse_qwen_bbox_1000


class VlmPerceptionHelpersTest(unittest.TestCase):
    def test_parse_qwen_bbox_1000_variants(self):
        # 1) Qwen3-VL 标准 0..1000 列表
        self.assertEqual(parse_qwen_bbox_1000("```json\n[250, 500, 500, 750]\n```", 640, 480), [160, 240, 320, 360])
        # 2) 带 bbox_2d 字段的 JSON
        self.assertEqual(
            parse_qwen_bbox_1000('{"bbox_2d": [500, 250, 750, 500], "label": "box"}', 640, 480),
            [320, 120, 480, 240],
        )
        # 3) 无法解析返回 None
        self.assertIsNone(parse_qwen_bbox_1000("no box found", 640, 480))

    def test_bbox_to_refined_mask_filters_orange_inside_bbox_only(self):
        rgb = np.full((240, 320, 3), 80, dtype=np.uint8)
        # 框外放一个“红椅”干扰区
        rgb[10:40, 10:40] = np.array([230, 55, 35], dtype=np.uint8)
        # 框内放一个橙色泡棉块
        rgb[105:135, 145:175] = np.array([240, 120, 30], dtype=np.uint8)
        mask = bbox_to_refined_mask(rgb, [140, 100, 180, 140], "orange foam block")
        self.assertEqual(int(mask[10:40, 10:40].sum()), 0)
        self.assertGreaterEqual(int(mask[105:135, 145:175].sum()), 800)


class KuavoRealAspireAdapterTest(unittest.TestCase):
    @unittest.skipUnless(ROBOT_XML.is_file() and HAND_XML.is_file(), "缺少本机 Kuavo v45/v49 XML 资产")
    def test_real_aspire_dry_run_executes_unmodified_policy_with_zero_motion(self):
        from cap_harness.runtime import ProgramExecutor
        from pipeline.aspire.kuavo_box_env import HOME_ARM_QPOS
        from pipeline.aspire.kuavo_real_aspire import (
            KuavoKinematicsSolver,
            KuavoRealAspireAdapter,
            PrecomputedBboxSegmenter,
            _StaticSnapshotTransport,
            synthesize_plane_depth,
        )
        from pipeline.aspire.kuavo_real_bridge import (
            KuavoBridgeConfig,
            KuavoLiveSnapshot,
            KuavoRealBridge,
            StreamSample,
        )
        from pipeline.aspire.real_perception import (
            CameraIntrinsics,
            RealScenePerception,
            kuavo_head_camera_to_base,
        )
        from pipeline.aspire.test_box_env import REFERENCE_DUAL_ARM_PROGRAM

        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        intr = CameraIntrinsics(fx=605.0, fy=605.0, cx=319.5, cy=239.5, width=640, height=480)
        cam_to_base = kuavo_head_camera_to_base(
            head_mount_pos=np.array([0.16, 0.0, 0.62], dtype=np.float64),
            cam_offset_in_head=np.array([0.04, 0.0, 0.02], dtype=np.float64),
            base_tilt_deg=58.0,
        )
        rgb = np.full((480, 640, 3), 90, dtype=np.uint8)
        # 模拟左手侧橙色方块与中央纸盒像素框
        blk_bb = [180, 250, 225, 295]
        box_bb = [305, 200, 405, 345]
        rgb[blk_bb[1] : blk_bb[3], blk_bb[0] : blk_bb[2]] = np.array([240, 120, 30], dtype=np.uint8)
        depth = synthesize_plane_depth(intr, cam_to_base, box_bbox=box_bb, block_bbox=blk_bb)

        snap = KuavoLiveSnapshot(
            now_s=100.0,
            arm_state=StreamSample(99.98, np.concatenate([HOME_ARM_QPOS["left"], HOME_ARM_QPOS["right"]]).tolist()),
            dexhand_state=StreamSample(99.98, [10, 70, 0, 0, 0, 0, 10, 70, 0, 0, 0, 0]),
            motor_error_code=StreamSample(99.99, [0.0] * 28),
            head_rgb=StreamSample(99.97, rgb),
            head_depth=StreamSample(99.97, depth),
        )
        bridge = KuavoRealBridge(
            _StaticSnapshotTransport(snap),
            KuavoBridgeConfig(
                allow_physical_motion=False,
                camera_profile="swapped_wrists",
                hand_profile="swapped_hands",
            ),
        )
        perc = RealScenePerception(PrecomputedBboxSegmenter({"block": blk_bb, "box": box_bb}))
        adapter = KuavoRealAspireAdapter(bridge, perc, kin, intr, cam_to_base, dry_run=True)

        exec_res = ProgramExecutor(adapter.build_registry()).execute_program(REFERENCE_DUAL_ARM_PROGRAM)
        self.assertTrue(exec_res.ok, f"dry-run failed: {exec_res.error}")
        self.assertEqual(sorted({a.arm for a in adapter.planned_actions}), ["left"])
        self.assertGreaterEqual(len(adapter.planned_actions), 8)
        self.assertEqual(bridge.command_publish_count, 0)
        self.assertTrue(all((not c["ok"]) and c["code"] == "safety_interlock" for c in adapter.interlock_checks))

        # 同步验证 6 维逐指原语在真机适配层上的 swapped_hands 路由与只读互锁
        dex_prog = """ctx = get_task_context()
assert ctx.metadata["hand_channels"] == ["thumb", "thumb_aux", "index", "middle", "ring", "pinky"]
set_hand_fingers([10, 75, 0, 0, 0, 0], arm="left")
set_hand_fingers({"thumb": 80, "index": 76}, arm="left")
hs = get_hand_state(arm="left")
set_hand_preset("pinch", 0.0, arm="right")
result = {"left_target": hs["target_6"]}
"""
        dex_res = ProgramExecutor(adapter.build_registry()).execute_program(dex_prog)
        self.assertTrue(dex_res.ok, f"dexterous real dry-run failed: {dex_res.error}")
        self.assertEqual(list(dex_res.result["left_target"]), [80.0, 75.0, 76.0, 0.0, 0.0, 0.0])
        # swapped_hands 下：物理左手 [80, 75, 76, 0, 0, 0] 应路由至 ros_right_6，物理右手 pinch 路由至 ros_left_6
        last_hand = adapter.planned_actions[-1]
        self.assertEqual(last_hand.kind, "hand_fingers")
        self.assertEqual(last_hand.details["ros_left_6"], [78, 95, 76, 15, 15, 15])
        self.assertEqual(last_hand.details["ros_right_6"], [80, 75, 76, 0, 0, 0])
        self.assertEqual(bridge.command_publish_count, 0)

    @unittest.skipUnless(ROBOT_XML.is_file() and HAND_XML.is_file(), "缺少本机 Kuavo v45/v49 XML 资产")
    def test_tabletop_guard_rejects_direct_sweep_and_accepts_tuck_lift_reach(self):
        from pipeline.aspire.kuavo_real_aspire import (
            KuavoKinematicsSolver,
            TabletopSafetyZone,
        )

        kin = KuavoKinematicsSolver(ROBOT_XML, HAND_XML)
        zone = TabletopSafetyZone(table_z_m=0.183, table_front_x_m=0.30, z_clearance_m=0.055, x_clearance_m=0.055)
        q_start_l = np.array([0.1529, 0.0027, -0.0103, -0.3754, 0.0011, 0.0004, 0.0])
        q_start_r = np.array([0.1471, 0.0042, 0.01183, -0.37041, 0.00305, 0.00114, 0.0])

        # 1) 复现 2026-12-10 第 3 步 B 卡桌沿事故：直接从 ready 线性插值回 start 必须被拦截！
        q_old_ready = np.array([-0.55, 0.22, -0.20, -1.15, 0.0, 0.0, 0.0])
        bad_wps = [
            ((1.0 - i / 20.0) * q_old_ready + (i / 20.0) * q_start_l).tolist() + q_start_r.tolist()
            for i in range(21)
        ]
        ok_bad, msg_bad = kin.validate_arm_trajectory_clearance("left", bad_wps, zone)
        self.assertFalse(ok_bad, "直接线性下放穿过桌沿的轨迹必须被桌面禁入区拦截")
        self.assertIn("闯入桌面禁入区", msg_bad)

        # 2) 验证纯前后平面（无侧展 |y|<=0.36m）「往后屈肘 -> 贴身抬高 -> 前伸」及逆序下放左右双臂均 100% 零违规
        for arm, q_rest in (("left", q_start_l), ("right", q_start_r)):
            raise_seq = [q_rest] + [q for _, q in kin.plan_safe_raise_keyframes(arm)]
            lower_seq = [raise_seq[-1]] + [q for _, q in kin.plan_safe_lower_keyframes(arm, q_rest)]
            for seq_name, seq in (("raise", raise_seq), ("lower", lower_seq)):
                for a, b in zip(seq, seq[1:]):
                    wps = []
                    for i in range(25):
                        q_arm = (1.0 - i / 24.0) * a + (i / 24.0) * b
                        pts = kin.fk_arm_check_points(arm, q_arm)
                        for link_name, pt in pts.items():
                            self.assertLessEqual(
                                abs(float(pt[1])),
                                0.36,
                                f"{arm} {seq_name} {link_name} 侧展超限（靠墙风险）：y={pt[1]:.3f}m",
                            )
                        if arm == "left":
                            wps.append(q_arm.tolist() + q_start_r.tolist())
                        else:
                            wps.append(q_start_l.tolist() + q_arm.tolist())
                    ok_safe, msg_safe = kin.validate_arm_trajectory_clearance(arm, wps, zone)
                    self.assertTrue(ok_safe, f"{arm} {seq_name} 安全三段轨迹不应违规：{msg_safe}")

    def test_table_plane_ransac_rejects_vertical_face_and_outliers(self):
        from pipeline.aspire.real_perception import (
            CameraIntrinsics,
            align_camera_extrinsics_to_table_plane,
            kuavo_head_camera_to_base,
        )

        intr = CameraIntrinsics(fx=367.0, fy=367.0, cx=320.0, cy=240.0, width=640, height=480)
        t_true = kuavo_head_camera_to_base(0.0, 0.0, base_tilt_deg=53.0, head_rotation_180=True)
        t_raw = kuavo_head_camera_to_base(0.0, 0.0, base_tilt_deg=7.5, head_rotation_180=True)
        t_raw[:3, 3] = t_true[:3, 3]
        cam_o = t_true[:3, 3]

        # 生成水平桌面 (z=0.17) + 20% 立面离群点 (x=0.35) 的合成深度图
        depth_mm = np.zeros((480, 640), dtype=np.uint16)
        ys, xs = np.mgrid[120:320, 180:460]
        rays_opt = np.stack([(xs - intr.cx) / intr.fx, (ys - intr.cy) / intr.fy, np.ones_like(xs, dtype=np.float64)], axis=-1)
        rays_base = rays_opt @ t_true[:3, :3].T
        # 水平桌面交点
        t_plane = (0.17 - cam_o[2]) / rays_base[..., 2]
        valid = (t_plane > 0.3) & (t_plane < 1.8)
        depth_mm[120:320, 180:460][valid] = np.round(t_plane[valid] * 1000.0).astype(np.uint16)
        # 在底部 35 行注入竖直桌沿立面离群点 (x=0.65)
        t_vert = (0.65 - cam_o[0]) / np.where(np.abs(rays_base[165:200, :, 0]) > 1e-4, rays_base[165:200, :, 0], 1.0)
        v_ok = (t_vert > 0.3) & (t_vert < 1.8)
        self.assertGreater(int(v_ok.sum()), 200)
        depth_mm[285:320, 180:460][v_ok] = np.round(t_vert[v_ok] * 1000.0).astype(np.uint16)

        mask_mixed = np.zeros((480, 640), dtype=bool)
        mask_mixed[120:320, 180:460] = True
        _, info = align_camera_extrinsics_to_table_plane(depth_mm, mask_mixed, intr, t_raw, depth_scale=0.001)
        self.assertAlmostEqual(info["table_z_base_m"], 0.17, delta=0.01)
        self.assertAlmostEqual(info["corrected_pitch_down_deg"], 53.0, delta=1.0)
        self.assertLess(info["plane_rms_mm"], 3.0)

        # 纯立面掩码必须被法向校正角/下俯角合理性检查直接拒绝
        mask_vert_only = np.zeros((480, 640), dtype=bool)
        mask_vert_only[285:320, 180:460] = True
        with self.assertRaisesRegex(RuntimeError, "误拟合立面"):
            align_camera_extrinsics_to_table_plane(depth_mm, mask_vert_only, intr, t_raw, depth_scale=0.001)

    def test_calibration_full_depth_scale_and_surface_ray_offset(self) -> None:
        """验证双臂标定 JSON 扩展字段（depth_scale）加载与可见表面沿视线补偿至物体中心。"""
        import json
        import tempfile
        from pipeline.aspire.real_perception import (
            CameraIntrinsics,
            RealScenePerception,
            kuavo_head_camera_to_base,
            load_camera_calibration_full,
        )

        intr = CameraIntrinsics(fx=367.1, fy=367.1, cx=316.4, cy=239.4, width=640, height=480)
        cam_to_base = kuavo_head_camera_to_base(0.0, 0.0, base_tilt_deg=52.0, head_rotation_180=True)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cal.json"
            p.write_text(
                json.dumps(
                    {
                        "fx": intr.fx,
                        "fy": intr.fy,
                        "cx": intr.cx,
                        "cy": intr.cy,
                        "width": intr.width,
                        "height": intr.height,
                        "camera_to_base": cam_to_base.tolist(),
                        "depth_scale": 1.1205,
                        "table_z_base_m": 0.0884,
                        "method": "bimanual_6pose_test",
                    }
                ),
                encoding="utf-8",
            )
            loaded_intr, loaded_ext, meta = load_camera_calibration_full(p)
            self.assertAlmostEqual(loaded_intr.fx, 367.1, places=3)
            self.assertAlmostEqual(meta["depth_scale"], 1.1205, places=4)
            self.assertAlmostEqual(meta["table_z_base_m"], 0.0884, places=4)

        rgb = np.full((480, 640, 3), 120, dtype=np.uint8)
        # 模拟近端强顶光下稍浅橙色泡棉块（H≈18°, S≈0.38）
        rgb[210:260, 290:340] = np.array([235, 165, 130], dtype=np.uint8)
        depth = np.full((480, 640), 0.70, dtype=np.float64)
        perc = RealScenePerception()
        obj_raw = perc.locate_object(rgb, depth, loaded_intr, loaded_ext, "orange foam block", depth_scale=1.0)
        obj_shifted = perc.locate_object(
            rgb, depth, loaded_intr, loaded_ext, "orange foam block", depth_scale=1.0, surface_ray_offset_m=0.026
        )
        # 视线补偿应将中心沿相机射线推远约 2.6 cm（+X、-Z）
        shift_vec = obj_shifted.center - obj_raw.center
        self.assertAlmostEqual(float(np.linalg.norm(shift_vec)), 0.026, delta=1e-4)
        self.assertGreater(float(shift_vec[0]), 0.01)
        self.assertLess(float(shift_vec[2]), -0.01)

    def test_straight_wrist_pinch_ik_bimanual_and_wall_safe(self) -> None:
        """验证直腕 5-DoF（j6=j7=0）三指对捏逆解在左右双臂均精准掌心朝下且右臂靠墙安全。"""
        from pipeline.aspire.kuavo_real_aspire import (
            KuavoKinematicsSolver,
            REAL_HAND_CUBE_PINCH,
            REAL_HAND_OPEN,
            REAL_HAND_PRE_OPPOSE,
        )

        self.assertEqual(REAL_HAND_OPEN, (0, 0, 0, 0, 0, 0))
        self.assertEqual(REAL_HAND_PRE_OPPOSE, (0, 100, 0, 0, 0, 0))
        self.assertEqual(REAL_HAND_CUBE_PINCH, (100, 100, 100, 100, 100, 100))

        robot_xml = Path(".venv/kuavo-assets/xml/biped_s45.xml")
        hand_xml = Path(".venv/kuavo-hand-s49/xml/biped_s49.xml")
        if not (robot_xml.exists() and hand_xml.exists()):
            self.skipTest("缺少本机 MuJoCo 模型资产")
        kin = KuavoKinematicsSolver(robot_xml, hand_xml)

        # 右臂靠墙侧实机目标点
        ok_r, q_r, err_r, info_r = kin.solve_straight_wrist_pinch_ik(
            "right",
            np.array([0.48, -0.28, 0.11]),
            np.array([-0.32, -0.22, 0.22, -1.50, 1.25, 0.0, 0.0]),
        )
        self.assertTrue(ok_r, f"右臂直腕逆解失败：err={err_r}")
        self.assertEqual(float(q_r[5]), 0.0)
        self.assertEqual(float(q_r[6]), 0.0)
        self.assertLess(err_r, 0.005)
        self.assertLess(info_r["curl_nz"], -0.90)
        self.assertLessEqual(info_r["max_abs_y_m"], 0.365)

        # 左臂镜像目标点
        ok_l, q_l, err_l, info_l = kin.solve_straight_wrist_pinch_ik(
            "left",
            np.array([0.48, 0.28, 0.11]),
            np.array([-0.32, 0.22, -0.22, -1.50, -1.25, 0.0, 0.0]),
        )
        self.assertTrue(ok_l, f"左臂直腕逆解失败：err={err_l}")
        self.assertEqual(float(q_l[5]), 0.0)
        self.assertEqual(float(q_l[6]), 0.0)
        self.assertLess(err_l, 0.005)
        self.assertLess(info_l["curl_nz"], -0.90)


if __name__ == "__main__":
    unittest.main()
