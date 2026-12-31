"""加宽的站位范围和伸手时的机身移动：覆盖实测、旧场景不变、规划与仿真一致。"""

import unittest

import mujoco
import numpy as np

import pipeline.aspire.kuavo_box_env as kb
from pipeline.aspire.body_sway import ARM_DOWN, JOINTS
from pipeline.aspire.kuavo_box_env import TCP_SITES, KuavoBoxEnv, real_cases
from pipeline.aspire.low_table_pinch import PinchKinematics
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.sim_demos import sample_episode

ASSETS = ROBOT_XML.is_file() and HAND_XML.is_file()
# 2026-12-31 标定时的一个姿势，腿部编码器推算机身后移 11.4 mm、后仰 0.26°、右转 0.18°。
REACH = np.array([-0.871, 0.234, -0.876, -1.298, -0.19, -0.299, 0.483])
OLD_SEED_7_BLOCK = [0.504689264575, 0.328673172874]
MEASURED = {"back_m_per_kgm": 0.0085, "lean_back_deg": 0.27, "lag_s": 0.5,
            "drift_back_m": 0.0, "drift_yaw_deg": -0.18, "drift_start_s": 0.0}


class Stance(unittest.TestCase):
    def test_range_covers_both_measured_days(self):
        tables = [sample_episode(seed)["case"]["overrides"]["table"] for seed in range(300)]
        rows = np.array([[t["near_edge_x_m"], t["yaw_deg"], t["plane_in_base"][0], t["plane_in_base"][3]] for t in tables])
        # 桌面倾斜和高度已按标定后的头部外参换算。
        for measured in ([0.365, 7.7, -0.0678, 0.0649], [0.411, -1.9, -0.0542, 0.0556]):
            self.assertTrue((rows.min(0) < measured).all() and (rows.max(0) > measured).all(), measured)

    def test_objects_stay_on_the_table(self):
        for seed in range(300):
            case = sample_episode(seed)["case"]
            table = case["overrides"]["table"]
            yaw = np.radians(table["yaw_deg"])
            for xy, margin in ((case["block_xy"], 0.035), (case["box_xy"], 0.12)):
                deep = np.cos(yaw) * xy[0] + np.sin(yaw) * xy[1]
                side = np.cos(yaw) * xy[1] - np.sin(yaw) * xy[0]
                self.assertGreater(deep, table["near_edge_x_m"] + margin)
                self.assertLess(abs(side), 0.4967 - margin)

    def test_old_range_is_still_reproducible(self):
        old = sample_episode(7, wide_stance=False)
        self.assertNotIn("body_sway", old["case"])
        np.testing.assert_allclose(old["case"]["block_xy"], OLD_SEED_7_BLOCK, atol=1e-9)


    def test_readings_carry_the_calibrated_offset(self):
        errors = np.array([sample_episode(seed)["joint_error"] for seed in range(300)])
        offset = kb.scene_spec({"profile": "left_760_cal1231"}).profile["calibration"]["reading_to_true_rad"]
        np.testing.assert_allclose(errors.mean(0), -np.array(offset), atol=0.002)
        self.assertEqual(sample_episode(3, wide_stance=False)["case"]["profile"], "left_760")


@unittest.skipUnless(ASSETS, "缺少本机 Kuavo 模型")
class Calibration(unittest.TestCase):
    def test_hand_looks_the_same_from_the_wrist_camera(self):
        """手是经左腕相机量的，重新标定后它在左腕画面里不能动。"""
        seen = []
        for name in ("left_760", "left_760_cal1231"):
            case = {**kb.real_cases(name)[0]}
            env = KuavoBoxEnv(ROBOT_XML, HAND_XML, case, real_dynamics=True)
            model, data = env.model, env.data
            kb.mujoco.mj_forward(model, data)
            cam = data.cam(kb.LEFT_WRIST_CAMERA)
            turn, wrist = cam.xmat.reshape(3, 3), model.body("zarm_l7_link").id
            rows = [data.xpos[i] for i in range(model.nbody) if model.body(i).name.startswith("l_")]
            rows += [data.geom_xpos[g] for g in range(model.ngeom) if model.geom_bodyid[g] == wrist]
            seen.append((np.array(rows) - cam.xpos) @ turn)
            env.close()
        np.testing.assert_allclose(seen[0], seen[1], atol=2e-4)


@unittest.skipUnless(ASSETS, "缺少本机 Kuavo 模型")
class Sway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        case = sample_episode(5000)["case"]
        case["body_sway"] = dict(MEASURED)
        cls.env = KuavoBoxEnv(ROBOT_XML, HAND_XML, case, real_dynamics=True)

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def hold(self, arm, seconds):
        env, data = self.env, self.env.data
        data.qpos[env.arm_qpos["left"]] = arm
        data.ctrl[env.arm_ctrl["left"]] = arm + env.real_left.bias
        data.qvel[:] = 0
        env.real_left.reset()
        env.sway.reset()
        mujoco.mj_forward(env.model, data)
        env.sway.start()
        for _ in range(round(seconds / env.model.opt.timestep)):
            env._mj_step()
        return data.qpos[env.sway.qpos].copy()

    def test_matches_the_measured_reach(self):
        back, pitch, yaw = self.hold(REACH, 3.0)
        self.assertAlmostEqual(back * 1000, -11.4, delta=1.5)
        self.assertAlmostEqual(np.degrees(pitch), -0.26, delta=0.03)
        self.assertAlmostEqual(np.degrees(yaw), -0.18, delta=0.01)

    def test_body_stays_put_with_the_arm_down(self):
        back, pitch, _ = self.hold(ARM_DOWN, 1.0)
        self.assertLess(abs(back), 0.0005)
        self.assertLess(abs(np.degrees(pitch)), 0.03)

    def test_planner_knows_where_the_hand_ends_up(self):
        env = self.env
        kin = PinchKinematics(env)
        self.hold(REACH, 3.0)
        site = env.data.site(TCP_SITES["left"])
        hand = site.xpos + site.xmat.reshape(3, 3) @ kin.pinch_in_tcp
        joints = env.data.qpos[env.arm_qpos["left"]].copy()
        self.assertLess(np.linalg.norm(kin.point(joints) - hand), 0.0005)
        kin.sway = None  # 不计机身移动会差约 1 cm
        self.assertGreater(np.linalg.norm(kin.point(joints) - hand), 0.008)

    def test_measured_scenes_keep_a_fixed_body(self):
        env = KuavoBoxEnv(ROBOT_XML, HAND_XML, real_cases()[0])
        try:
            self.assertIsNone(env.sway)
            names = {env.model.joint(i).name for i in range(env.model.njnt)}
            self.assertFalse(names & {name for name, *_ in JOINTS})
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
