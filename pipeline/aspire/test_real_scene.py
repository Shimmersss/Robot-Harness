"""实测低桌场景：默认场景不变，几何和相机与实测一致，真机抓取能在仿真里复现。"""
import json
import sys
import unittest
from pathlib import Path

import mujoco
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / ".venv/aspire-upstream/src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
from pipeline.aspire import kuavo_box_env as kb  # noqa: E402
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML  # noqa: E402

PROFILE = json.loads(kb.SCENE_PROFILES["left_760"].read_text(encoding="utf-8"))


class ProfileTest(unittest.TestCase):
    def test_default_spec_uses_module_constants(self):
        spec = kb.scene_spec(kb.SCENES["development"][0])
        self.assertIsNone(spec.profile)
        self.assertEqual((spec.table_height, spec.block_half[0], spec.base_pos[2]), (0.96, 0.028, 0.98))

    def test_unknown_profile_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "实测场景"):
            kb.scene_spec({"profile": "nope"})

    def test_measured_plane_becomes_table_top(self):
        spec = kb.scene_spec({"profile": "left_760"})
        a, b, c, d = PROFILE["table"]["plane_in_base"]
        for x, y in ((0.4, 0.3), (0.63, -0.05)):
            point = np.array([x, y, -(d + a * x + b * y) / c])
            world = spec.base_rotation @ point + spec.base_pos
            self.assertAlmostEqual(world[2], 0.760, places=4)
            np.testing.assert_allclose(world[:2], spec.world_xy(x, y), atol=1e-9)

    def test_nine_real_grasps_and_assumptions_are_listed(self):
        cases = kb.real_cases()
        self.assertEqual(len({c["id"] for c in cases}), 9)
        self.assertIn("block.mass_kg", PROFILE["assumed"])


@unittest.skipUnless(ROBOT_XML.is_file() and HAND_XML.is_file(), "缺本机机器人模型")
class RealSceneTest(unittest.TestCase):
    def test_geometry_and_cameras(self):
        env = kb.KuavoBoxEnv(ROBOT_XML, HAND_XML, kb.real_cases()[0], real_dynamics=True)
        m, d = env.model, env.data
        self.assertAlmostEqual(d.geom_xpos[env.table_geom, 2] + m.geom_size[env.table_geom, 2], 0.760, places=4)
        np.testing.assert_allclose(m.geom_size[env.block_geom], PROFILE["block"]["half_size_m"], atol=1e-6)
        self.assertAlmostEqual(m.body_subtreemass[m.body("zarm_l7_link").id], 0.712, places=3)
        self.assertAlmostEqual(d.body("foam_block").xpos[2], 0.760 + 0.02325, places=3)
        for camera, focal in ((kb.HEAD_CAMERA, 367.12), (kb.LEFT_WRIST_CAMERA, 393.63)):
            view = env._camera_observation(camera)
            self.assertAlmostEqual(view.intrinsics[0, 0], focal, places=1)
        head = env._camera_observation(kb.HEAD_CAMERA).camera_pose
        # 现场标定板解出的头部相机位置，独立于这里的连杆外参。
        np.testing.assert_allclose(head.position, [0.1276, -0.0216, 0.6796], atol=0.002)
        env.close()

    def test_failed_motion_returns_a_result(self):
        env = kb.KuavoBoxEnv(ROBOT_XML, HAND_XML, kb.real_cases()[0])
        result = env.move_to_pose({"position": [1.5, 1.5, 1.5]}, arm="left")
        self.assertFalse(result.ok)
        self.assertEqual(result.status.value, "planner_failed")
        pose = env.get_robot_state().end_effector_poses["left"]
        env._step_interpolate_cmd6 = lambda *a: 1
        near = {"position": pose.position + [0, 0, 0.05], "quaternion_wxyz": pose.quaternion_wxyz}
        missed = env.move_to_pose(near, arm="left")
        self.assertFalse(missed.ok)
        self.assertEqual(missed.status.value, "controller_failed")

    def test_real_grasps_hold_in_simulation(self):
        from pipeline.aspire.real_grasp_replay import replay, replay_into_box

        for index in (0, 2, 6):
            row = replay(index)
            self.assertTrue(row["held"], row)
            self.assertLess(row["turned_deg"], 10, row)
            self.assertLess(abs(row["reading"][0] - row["real_reading"][0]), 3, row)
        placed = replay_into_box()
        self.assertTrue(placed["in_box"], placed)
        self.assertLess(placed["box_shift_mm"], 10)

    def test_finger_joints_move_together(self):
        env = kb.KuavoBoxEnv(ROBOT_XML, HAND_XML, kb.real_cases()[0], real_dynamics=True)
        hand, m, d = env.real_left, env.model, env.data
        for level in (20, 45, 65):
            env.data.ctrl[env.finger_ctrl["left"]] = hand.finger_targets([5, 100, *[level] * 4])
            for _ in range(600):
                env._mj_step()
            q = d.qpos[env.finger_qpos["left"]]
            for i in (2, 4, 6, 8):
                self.assertLess(abs(q[i + 1] - np.interp(q[i], hand.mcp, hand.pip)), 0.09)
        self.assertEqual(m.neq, 4)
        self.assertTrue(np.isfinite(d.qpos).all())


if __name__ == "__main__":
    unittest.main()
