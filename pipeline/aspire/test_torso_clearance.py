"""机身外壳距离检查的测试。"""

import json
import unittest
from pathlib import Path

import mujoco
import numpy as np

from pipeline.aspire import left_pinch_skill as skill_module
from pipeline.aspire.left_pinch_skill import (TORSO_GAP_M, Block, LeftPinchSkill, PlanPort, SkillStop, Twin,
                                              plan_left_pinch)
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.torso_clearance import FAR_M

SCENE = json.loads((Path(__file__).parent / "scene_left_760_cal1231.json").read_text(encoding="utf-8"))
PLANE, BOX = SCENE["table"]["plane_in_base"], SCENE["box"]["center_xy_base_m"]
# 2026-12-31 真机搬运段的真实关节角，原始网格密采样算出离外壳 6.5 和 2.0 mm。
CLOSE_POSES = [[-0.484, -0.344, -0.193, -1.105, -1.548, 0.07, 0.0], [-0.414, -0.328, -0.219, -1.195, -1.547, 0.07, 0.0]]


@unittest.skipUnless(ROBOT_XML.exists() and HAND_XML.exists(), "缺少机器人模型")
class TorsoClearanceTest(unittest.TestCase):
    def setUp(self):
        profile = skill_module.PROFILE
        skill_module.PROFILE = "left_760_cal1231"
        self.addCleanup(setattr, skill_module, "PROFILE", profile)

    def twin(self, block):
        twin = Twin(PLANE, block, BOX)
        self.addCleanup(twin.close)
        return twin

    def test_poses_that_nearly_touched_are_rejected(self):
        twin = self.twin((0.50, 0.30))
        for pose, real_mm in zip(CLOSE_POSES, (6.5, 2.0)):
            gap, link = twin.torso_gap(np.array(pose), np.array(pose))
            self.assertAlmostEqual(gap * 1000, real_mm, delta=3)
            self.assertEqual(link, "zarm_l4_link")
            self.assertIsNone(twin.collision(pose, [0] * 6))  # 原来的碰撞检查看不出来
        self.assertAlmostEqual(twin.torso_gap(np.zeros(7), np.zeros(7))[0], FAR_M)
        with self.assertRaises(ValueError):
            twin.torso_gap(np.full(7, np.nan), np.full(7, np.nan))

    def test_move_near_the_torso_is_refused_before_it_starts(self):
        twin = self.twin((0.50, 0.30))
        port = PlanPort(twin, Block(np.zeros(3), 0.0, np.full(2, 48.6)))
        skill = LeftPinchSkill(twin, port, "orange", (0.50, 0.30), BOX)
        skill.q = np.array([-0.55, 0.3, -0.5, -1.2, -1.0, 0.07, 0.0])
        with self.assertRaisesRegex(SkillStop, "离机身外壳只有"):
            skill._move("carry", CLOSE_POSES[0], 0.1)
        self.assertEqual(port.steps, [])

    def test_whole_route_keeps_away_from_the_torso(self):
        for block, yaw in (((0.457, 0.263), 35), ((0.56, 0.235), 0), ((0.475, 0.33), -35)):
            with self.subTest(block=block, yaw=yaw):
                twin = self.twin(block)
                center = np.r_[twin.table_xy(block), twin.half_height]
                port = PlanPort(twin, Block(center, np.radians(yaw), np.full(2, 48.6)))
                report = LeftPinchSkill(twin, port, "orange", block, BOX).run()
                self.assertTrue(report["ok"], report["error"])
                arms = [np.array(s["q"]) for s in port.steps if s["type"] == "move"]
                self.assertGreater(min(twin.torso_gap(a, b)[0] for a, b in zip(arms, arms[1:])), TORSO_GAP_M + 0.01)

    def test_hand_stays_level_over_the_box(self):
        plan = plan_left_pinch("orange", (0.50, 0.30), BOX, PLANE)
        twin = self.twin((0.50, 0.30))
        down = next(s["q"] for s in plan["steps"] if s.get("tag") == "down")
        twin.data.qpos[twin.env.arm_qpos["left"]] = down
        mujoco.mj_kinematics(twin.env.model, twin.data)
        rotation = twin.kin._tcp(down)[1] @ twin.kin.palm_down.inv().as_matrix()
        self.assertLess(np.degrees(np.arccos(rotation[2, 2])), 8)


if __name__ == "__main__":
    unittest.main()
