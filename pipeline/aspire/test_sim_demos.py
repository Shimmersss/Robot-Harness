"""仿真示范生成：可复现、动作可回放、写出的数据集能被训练侧读取。"""

import json
import tempfile
import unittest
from pathlib import Path

import mujoco
import numpy as np

from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, real_cases
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.sim_demos import MAX_GAP, RIGHT_REST, apply_dynamics, generate, run_episode, sample_episode
from pipeline.convert.bag_episode import FPS

ASSETS = ROBOT_XML.is_file() and HAND_XML.is_file()


def replay(row):
    """只用数据集里的动作驱动仿真，相当于一个完全记住示范的策略。"""
    ep = row["episode"]
    states, actions = row["arrays"]
    env = KuavoBoxEnv(ROBOT_XML, HAND_XML, ep["case"], real_dynamics=True)
    try:
        data, left = env.data, env.real_left
        env.set_block_friction(env.model.geom_friction[env.block_geom, 0] * ep["friction"])
        apply_dynamics(left, ep)
        arm = actions[:, :7] - np.array(ep["joint_error"])
        data.qpos[env.arm_qpos["left"]] = states[0, :7] - np.array(ep["joint_error"])
        data.qpos[env.arm_qpos["right"]] = data.ctrl[env.arm_ctrl["right"]] = RIGHT_REST
        left.reset()
        env.sway.reset()
        mujoco.mj_forward(env.model, data)
        env.sway.start()
        dt = env.model.opt.timestep
        env.arms_moved.add("left")
        for step in range(round(len(actions) / FPS / dt)):
            i = min(int(step * dt * FPS), len(actions) - 1)
            j, w = min(i + 1, len(actions) - 1), step * dt * FPS - i
            data.ctrl[env.arm_ctrl["left"]] = arm[i] * (1 - w) + arm[j] * w
            data.ctrl[env.finger_ctrl["left"]] = env._finger_targets_from_cmd6("left", actions[i, 7:13] * 100)
            env._mj_step()
            env._record_step_telemetry()
        return env.evaluate_episode()
    finally:
        env.close()


class Sampling(unittest.TestCase):
    def test_same_seed_same_episode(self):
        first, again = sample_episode(7), sample_episode(7)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(again, sort_keys=True))
        self.assertNotEqual(first["case"]["block_xy"], sample_episode(8)["case"]["block_xy"])

    def test_props_never_look_like_the_block(self):
        for seed in range(200):
            for prop in sample_episode(seed)["case"]["look"]["props"]:
                self.assertLess(prop["rgb"][0], prop["rgb"][2] + 0.15)

    @unittest.skipUnless(ASSETS, "缺少本机 Kuavo 模型")
    def test_measured_scene_is_untouched_without_overrides(self):
        env = KuavoBoxEnv(ROBOT_XML, HAND_XML, real_cases()[0])
        try:
            self.assertFalse([env.model.geom(i).name for i in range(env.model.ngeom) if env.model.geom(i).name.startswith("look_")])
        finally:
            env.close()


@unittest.skipUnless(ASSETS, "缺少本机 Kuavo 模型")
class BlockFriction(unittest.TestCase):
    def test_every_contact_with_the_block_uses_the_requested_value(self):
        for scale in (0.4, 1.0, 1.3):
            env = KuavoBoxEnv(ROBOT_XML, HAND_XML, real_cases()[0])
            try:
                friction, block = env.model.geom_friction, env.block_geom
                before = friction[:, 0].copy()
                value = before[block] * scale
                env.set_block_friction(value)
                # MuJoCo 取接触双方中较大的系数。
                np.testing.assert_allclose(np.maximum(friction[:, 0], friction[block, 0]), value)
                if scale >= 1:
                    others = np.arange(len(before)) != block
                    np.testing.assert_array_equal(friction[others, 0], before[others])
            finally:
                env.close()

    def test_changing_it_again_starts_from_the_original_surfaces(self):
        env = KuavoBoxEnv(ROBOT_XML, HAND_XML, real_cases()[0], real_dynamics=True)
        try:
            friction, block = env.model.geom_friction, env.block_geom
            before = friction.copy()
            env.set_block_friction(before[block, 0] * 0.4)
            self.assertLess(friction[env.table_geom, 0], before[env.table_geom, 0])
            env.set_block_friction(before[block, 0] * 0.8)
            np.testing.assert_allclose(friction[:, 0], np.minimum(before[:, 0], before[block, 0] * 0.8))
            env.reset()
            env.set_block_friction(before[block, 0])
            np.testing.assert_array_equal(friction, before)
        finally:
            env.close()


@unittest.skipUnless(ASSETS, "缺少本机 Kuavo 模型")
class Motion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = [run_episode(seed) for seed in (1001, 1002)]

    def test_keeps_moving_and_stays_within_robot_limits(self):
        for row in self.rows:
            self.assertTrue(row["kept"], row["reason"])
            states, actions = row["arrays"]
            self.assertEqual((states.shape, actions.shape), ((row["frames"], 26),) * 2)
            self.assertLess(np.abs(actions[:, :7] - states[:, :7]).max(), MAX_GAP + 1e-6)
            self.assertLess(row["frames"] / FPS, 35)
            # 除合拢和松手外不应停顿。
            still = np.abs(np.diff(actions[:, :13], axis=0)).max(1) < 5e-4
            self.assertLess(still.mean(), 0.15)
            np.testing.assert_allclose(actions[:, 13:20], np.tile(RIGHT_REST, (len(actions), 1)), atol=1e-6)

    def test_recorded_actions_alone_finish_the_task(self):
        for row in self.rows:
            result = replay(row)
            self.assertTrue(result["success"], result["diagnoses"])


@unittest.skipUnless(ASSETS, "缺少本机 Kuavo 模型")
class Export(unittest.TestCase):
    def test_dataset_loads_in_both_formats(self):
        from lerobot.datasets.lerobot_dataset import LeRobotDataset

        from pipeline.deploy.groot.mapping import DeployProfile
        from pipeline.gr00t.training import validate_dataset

        with tempfile.TemporaryDirectory() as tmp:
            kept, _ = generate("demo", 2, seed=1001, jobs=2, out=tmp)
            groot, v3 = Path(tmp) / "demo-groot-v21", Path(tmp) / "demo-v3"
            validate_dataset(groot)
            self.assertEqual(DeployProfile.load(groot / "meta/kuavo_source.json").head_rotation, 180)
            data = LeRobotDataset("local/demo", root=v3, video_backend="pyav")
            self.assertEqual((data.num_episodes, len(data)), (2, sum(r["frames"] for r in kept)))
            second = kept[0]["frames"]
            item = data[second]
            self.assertEqual((int(item["episode_index"]), int(item["frame_index"])), (1, 0))
            self.assertEqual(tuple(item["observation.images.wrist_cam_l"].shape), (3, 480, 640))
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["demo-groot-v21", "demo-v3"])


if __name__ == "__main__":
    unittest.main()
