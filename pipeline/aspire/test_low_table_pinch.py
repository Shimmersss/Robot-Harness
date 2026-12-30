"""低桌捏取手姿的测试。手姿要能还原真机关节角，抓取用公开观测完成整回合。"""

import unittest

import numpy as np

from pipeline.aspire.feedback_rgbd_v3 import _box_geometry
from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, real_cases
from pipeline.aspire.low_table_pinch import PinchKinematics, run_case, sample_case
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML


class RimTest(unittest.TestCase):
    def box(self, rim_points):
        rng = np.random.default_rng(0)
        floor = np.c_[rng.uniform(-0.12, 0.12, (9000, 2)), np.full(9000, 0.008)]
        t = np.linspace(-0.12, 0.12, rim_points // 2)
        rim = np.r_[np.c_[t, np.full_like(t, 0.14), np.full_like(t, 0.09)],
                    np.c_[np.full_like(t, 0.12), t, np.full_like(t, 0.09)]]
        return _box_geometry(np.r_[floor, rim])

    def test_thin_rim_is_found_above_a_dominant_floor(self):
        self.assertAlmostEqual(self.box(200)[1], 0.09, places=3)

    def test_a_few_stray_points_are_not_a_rim(self):
        self.assertAlmostEqual(self.box(20)[1], 0.008, places=3)


@unittest.skipUnless(ROBOT_XML.exists() and HAND_XML.exists(), "缺少机器人模型")
class PinchTest(unittest.TestCase):
    def test_solver_reproduces_the_real_arm(self):
        env = KuavoBoxEnv(ROBOT_XML, HAND_XML, real_cases()[0], real_dynamics=True)
        self.addCleanup(env.close)
        kinematics = PinchKinematics(env)
        self.assertLess(kinematics.pinch_spread_m.max(), 0.004)
        for item in env.scene.profile["real_grasps"]["items"]:
            joints, error = kinematics.solve(
                kinematics.point(item["arm_before_rad"]), 0.0, kinematics.grasp_arm, free_wrist=False)
            self.assertLess(error, 0.001)
            np.testing.assert_allclose(joints[3:], item["arm_before_rad"][3:], atol=0.03)

    def test_turned_block_goes_into_the_box(self):
        # 种子 1017 的方块转了 30°，手不跟随转角时会掉落。
        result = run_case(sample_case(1017), max_attempts=1)
        self.assertTrue(result["success"], result["failure_reason"])
        self.assertLess(result["evaluation"]["box_shift_m"], 0.005)

    def test_hand_returns_after_release_at_a_far_box(self):
        result = run_case(sample_case(9), max_attempts=1)
        self.assertTrue(result["success"], result["failure_reason"])
        self.assertEqual([a["error"] for a in result["actions"] if not a["ok"]], [])
        self.assertEqual(result["actions"][-1]["action"], "home")

    def test_outer_block_is_visible_and_regrasped_after_a_drop(self):
        result = run_case(real_cases()[6], disturbance="drop")
        self.assertTrue(result["success"], result["failure_reason"])
        self.assertEqual(result["attempts"], 2)


if __name__ == "__main__":
    unittest.main()
