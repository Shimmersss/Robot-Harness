"""Unit tests for dual-arm Kuavo v45+v49 foam-block-in-box MuJoCo env and ASPIRE loop helpers."""

import json
import os
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
ROBOT_XML = ROOT / ".venv/kuavo-assets/xml/biped_s45.xml"
HAND_XML = ROOT / ".venv/kuavo-hand-s49/xml/biped_s49.xml"
UPSTREAM = ROOT / ".venv/aspire-upstream/src"

import sys

for p in (ROOT, UPSTREAM):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from cap_harness.runtime import ProgramExecutor
from pipeline.aspire import box_agent_loop, kuavo_box_env


REFERENCE_DUAL_ARM_PROGRAM = """ctx = get_task_context()
q = ctx.metadata["default_grasp_quat_wxyz"]
frame = get_robot_state().base_frame

blk = localize_object("orange foam block")
box = localize_object("cardboard box")
if not blk.ok or not box.ok:
    raise ValueError("localization failed")

bc = blk.geometry.pose.position
xc = box.geometry.pose.position
rim_z = xc[2] + box.geometry.extents[2] * 0.5
arm = "left" if bc[1] > xc[1] else "right"
side_sign = 1.0 if arm == "left" else -1.0

open_gripper(arm=arm)
move_to_pose(Pose([bc[0] - 0.06, bc[1] + side_sign * 0.05, bc[2] + 0.04], q, frame), arm=arm)
move_to_pose(Pose([bc[0], bc[1], bc[2]], q, frame), arm=arm)
close_gripper(arm=arm)
lift_z = rim_z + 0.11
move_to_pose(Pose([bc[0], bc[1], lift_z], q, frame), arm=arm)
move_to_pose(Pose([xc[0], xc[1], lift_z], q, frame), arm=arm)
move_to_pose(Pose([xc[0], xc[1], rim_z + 0.055], q, frame), arm=arm)
open_gripper(arm=arm)
move_to_pose(Pose([xc[0], xc[1], lift_z + 0.04], q, frame), arm=arm)
go_home(arm=arm)
result = {"arm": arm}
"""


class KuavoBoxEnvTest(unittest.TestCase):
    def test_manifest_summary_parses_real_and_synthetic_manifest(self):
        sample = [
            {"id": "A1", "hand": "physical_left", "tail_after_release_s": 5.0},
            {"id": "B5", "hand": "physical_right", "tail_after_release_s": 1.8},
            {"id": "C1", "hand": "physical_left", "tail_after_release_s": 5.0},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "manifest.json"
            p.write_text(json.dumps(sample), encoding="utf-8")
            out = box_agent_loop.summarize_real_bag_manifest(p)
        self.assertEqual(out["total_clips"], 3)
        self.assertEqual(out["physical_left_count"], 2)
        self.assertEqual(out["physical_right_count"], 1)
        self.assertEqual(out["reviewed_failed_ids"], ["B5", "C1"])
        self.assertEqual(out["reviewed_success_count"], 1)

    @unittest.skipUnless(ROBOT_XML.is_file() and HAND_XML.is_file(), "缺少本机 Kuavo v45/v49 XML 资产")
    def test_baseline_fails_and_dual_arm_reference_passes_left_and_right(self):
        if "MUJOCO_GL" not in os.environ:
            os.environ["MUJOCO_GL"] = "egl"
            os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
            os.environ.setdefault("__EGL_VENDOR_LIBRARY_FILENAMES", "/usr/share/glvnd/egl_vendor.d/50_mesa.json")

        # 1) Baseline must fail on left-side scene (wrong arm / low lift / off-center).
        left_case = kuavo_box_env.SCENES["development"][1]
        env_base = kuavo_box_env.KuavoBoxEnv(ROBOT_XML, HAND_XML, left_case)
        try:
            ProgramExecutor(env_base.build_registry()).execute_program(box_agent_loop.BASELINE_PROGRAM)
            ev_base = env_base.evaluate_episode()
            self.assertFalse(ev_base["success"])
            self.assertFalse(ev_base["correct_arm_used"])
        finally:
            env_base.close()

        # 2) Reference dual-arm program must pass BOTH right-side and left-side cases.
        for case in kuavo_box_env.SCENES["development"][:2]:
            env = kuavo_box_env.KuavoBoxEnv(ROBOT_XML, HAND_XML, case)
            try:
                exec_res = ProgramExecutor(env.build_registry()).execute_program(REFERENCE_DUAL_ARM_PROGRAM)
                ev = env.evaluate_episode()
                self.assertTrue(exec_res.ok, f"{case['id']} exec failed: {exec_res.error}")
                self.assertTrue(ev["success"], f"{case['id']} eval failed: {ev['diagnoses']}")
                self.assertTrue(ev["correct_arm_used"])
                self.assertTrue(ev["inside_box"])
                self.assertTrue(ev["box_upright"])
                self.assertGreater(ev["fitness_score"], 0.85)
            finally:
                env.close()

    @unittest.skipUnless(ROBOT_XML.is_file() and HAND_XML.is_file(), "缺少本机 Kuavo v45/v49 XML 资产")
    def test_hard_eval_recording_and_groot_v21_sim_export(self):
        if "MUJOCO_GL" not in os.environ:
            os.environ["MUJOCO_GL"] = "egl"
            os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
            os.environ.setdefault("__EGL_VENDOR_LIBRARY_FILENAMES", "/usr/share/glvnd/egl_vendor.d/50_mesa.json")

        # 1) 验证 hard_eval 场景与 3 路相机 15Hz 轨迹录制
        hard_case = kuavo_box_env.SCENES["hard_eval"][0]
        env = kuavo_box_env.KuavoBoxEnv(ROBOT_XML, HAND_XML, hard_case, record_fps=15)
        try:
            exec_res = ProgramExecutor(env.build_registry()).execute_program(REFERENCE_DUAL_ARM_PROGRAM)
            self.assertTrue(exec_res.ok, f"hard_eval exec failed: {exec_res.error}")
            self.assertGreaterEqual(len(env.recorded_frames), 16)
            frame0 = env.recorded_frames[0]
            self.assertEqual(frame0["state"].shape, (26,))
            self.assertEqual(frame0["action"].shape, (26,))
            self.assertEqual(set(frame0["images"].keys()), {"head_cam_h", "wrist_cam_l", "wrist_cam_r"})
        finally:
            env.close()

        # 2) 验证 export_sim_groot_v21 产出通过 validate_dataset 校验的 2 回合左右手均衡数据集
        try:
            from pipeline.aspire.export_sim_lerobot import export_sim_groot_v21
        except ImportError:
            self.skipTest("缺少 av/pyarrow 依赖，跳过 GR00T v2.1 视频与 parquet 导出测试")

        with tempfile.TemporaryDirectory() as tmp:
            prog_path = Path(tmp) / "ref_prog.py"
            prog_path.write_text(REFERENCE_DUAL_ARM_PROGRAM, encoding="utf-8")
            out_dir = Path(tmp) / "sim_ds"
            summary = export_sim_groot_v21(
                ROBOT_XML,
                HAND_XML,
                prog_path,
                out_dir,
                num_episodes=2,
                seed_start=200,
                max_attempts=6,
            )
            self.assertEqual(summary["episodes_kept"], 2)
            self.assertEqual(summary["side_counts"], {"left": 1, "right": 1})
            self.assertTrue((out_dir / "meta" / "info.json").is_file())
            self.assertTrue((out_dir / "meta" / "modality.json").is_file())
            self.assertTrue((out_dir / "data" / "chunk-000" / "episode_000001.parquet").is_file())

    @unittest.skipUnless(ROBOT_XML.is_file() and HAND_XML.is_file(), "缺少本机 Kuavo v45/v49 XML 资产")
    def test_six_dof_per_finger_tool_preserves_posture_and_succeeds(self):
        if "MUJOCO_GL" not in os.environ:
            os.environ["MUJOCO_GL"] = "egl"
            os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
            os.environ.setdefault("__EGL_VENDOR_LIBRARY_FILENAMES", "/usr/share/glvnd/egl_vendor.d/50_mesa.json")

        dexterous_program = """ctx = get_task_context()
q = ctx.metadata["default_grasp_quat_wxyz"]
frame = get_robot_state().base_frame
blk = localize_object("orange foam block")
box = localize_object("cardboard box")
bc = blk.geometry.pose.position
xc = box.geometry.pose.position
rim_z = xc[2] + box.geometry.extents[2] * 0.5
arm = "left" if bc[1] > xc[1] else "right"
side = 1.0 if arm == "left" else -1.0

set_hand_fingers([10, 78, 0, 0, 0, 0], arm=arm, duration_s=0.35)
move_to_pose(Pose([bc[0] - 0.06, bc[1] + side * 0.05, bc[2] + 0.04], q, frame), arm=arm)
move_to_pose(Pose([bc[0], bc[1], bc[2]], q, frame), arm=arm)
set_hand_fingers({"thumb": 25, "thumb_aux": 85, "index": 92, "middle": 92, "ring": 90, "pinky": 88}, arm=arm, duration_s=0.55)
lift_z = rim_z + 0.12
move_to_pose(Pose([bc[0], bc[1], lift_z], q, frame), arm=arm)
mid_hand = get_hand_state(arm=arm)
move_to_pose(Pose([xc[0], xc[1], lift_z], q, frame), arm=arm)
move_to_pose(Pose([xc[0], xc[1], rim_z + 0.055], q, frame), arm=arm)
set_hand_preset("flat_spread", 1.0, arm=arm, duration_s=0.45)
move_to_pose(Pose([xc[0], xc[1], lift_z + 0.04], q, frame), arm=arm)
go_home(arm=arm)
result = {"arm": arm, "mid_target_6": mid_hand["target_6"]}
"""
        env = kuavo_box_env.KuavoBoxEnv(ROBOT_XML, HAND_XML, kuavo_box_env.SCENES["development"][1])
        try:
            exec_res = ProgramExecutor(env.build_registry()).execute_program(dexterous_program)
            ev = env.evaluate_episode()
            self.assertTrue(exec_res.ok, f"dexterous exec failed: {exec_res.error}")
            self.assertTrue(ev["success"], f"dexterous eval failed: {ev['diagnoses']}")
            # 确认 move_to_pose 期间自定义 6 维手指目标未被 1D 夹爪覆盖
            self.assertEqual(list(exec_res.result["mid_target_6"]), [25.0, 85.0, 92.0, 92.0, 90.0, 88.0])
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
