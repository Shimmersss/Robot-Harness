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


if __name__ == "__main__":
    unittest.main()
