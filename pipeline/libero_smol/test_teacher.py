"""离线测试 ASPIRE 的定位、重抓和训练标签，无需下载仿真场景或示范。"""

from contextlib import nullcontext
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HAS_DEPS = all(find_spec(name) is not None for name in ("numpy", "PIL", "scipy"))
if HAS_DEPS:
    import numpy as np

    from pipeline.libero_smol import aspire_teacher as teacher, rollout


@unittest.skipUnless(HAS_DEPS, "老师的离线测试需要 numpy、Pillow 和 scipy")
class TeacherTest(unittest.TestCase):
    def test_segmentation_depth_to_world(self):
        model = SimpleNamespace(camera_name2id=lambda name: 0, cam_fovy=[90.], stat=SimpleNamespace(extent=2.),
                                vis=SimpleNamespace(map=SimpleNamespace(znear=.5, zfar=4.)))
        data = SimpleNamespace(cam_xmat=np.array([[0, -1, 0, 1, 0, 0, 0, 0, 1]]), cam_xpos=[[10, 20, 30]])
        seg = np.zeros((4, 4, 2), dtype=int)
        seg[0, 2] = [5, 7]
        z = np.zeros((4, 4))
        z[0, 2], z[3, 3] = 4 / 7, 1.
        sim = SimpleNamespace(model=model, data=data, render=lambda *a, **kw: (seg, z))
        labels, depth, k, pose = teacher.camera(sim, "agentview", 4)
        # 左下角原点的 (2,0) 翻转为 (2,3)，深度 2 米，光学坐标 (0.5,1.5,2)。
        np.testing.assert_array_equal(np.argwhere(labels == 7), [[3, 2]])
        np.testing.assert_allclose(depth[[0, 3, 0], [0, 2, 3]], [1, 2, 8])
        np.testing.assert_allclose(teacher._points(labels == 7, depth, k, pose), [[11.5, 20.5, 28.]])

    def test_wrist_requires_visible_width_and_height(self):
        sim = SimpleNamespace(model=SimpleNamespace(geom_name2id={"cream_cheese_1_g0": 1, "basket_1_g0": 2}.__getitem__))
        scene = np.zeros((60, 60), dtype=int)
        scene[:20, :20], scene[25:60, 25:60] = 1, 2
        hand = np.zeros_like(scene)
        calib = (np.ones_like(scene), np.diag([200., 200., 1.]), np.eye(4))
        for height, view, xy in [(6, "agentview", [.0475, .0475]), (11, "wrist", [.1475, .025])]:
            hand[:height, 20:40] = 1
            with patch.object(teacher, "camera", side_effect=[(scene, *calib), (hand, *calib)]):
                frame = teacher.localize(sim, wrist=True)
            self.assertEqual(frame["view"], view)
            np.testing.assert_allclose(frame["block_xyz"], [*xy, .9905])
            np.testing.assert_allclose(frame["box_xyz"], [.21, .21, 1.])

    @staticmethod
    def images(obs):
        # 两路像素分别记录执行前步号和视角，避免编码器成为测试依赖。
        t = obs["step"]
        return tuple(np.array([[[t % 256, t // 256, j]]], dtype=np.uint8) for j in (0, 1))

    def episode(self, index, *, feedback=True, truth=True, visible_miss=True):
        def obs(t):
            return dict(step=t, robot0_eef_pos=np.array([t / 1000, 0., .2]),
                        robot0_eef_quat=[1., 0., 0., 0.], robot0_gripper_qpos=[.02, -.02],
                        cream_cheese_1_pos=np.array([float(truth), 0., .2 if truth and t else 0.]))

        def localize(sim, wrist):
            # 第一次空抓抬升后可重新看见奶酪盒。其他抬升与搬运时，手指遮挡物体。
            visible = env.t <= 42 or (visible_miss and 102 <= env.t <= 128 and index == 3)
            return dict(block_pixels=400 if visible else 0, block_xyz=[.05, -.1, .009] if visible else None,
                        box_xyz=[0., .26, .04], rim_z=.13, box_span_xy=[.17, .18], view="wrist" if wrist else "agentview")

        def step(action):
            env.t += 1
            return obs(env.t), 0., False, {}

        env = SimpleNamespace(t=0, step=step, check_success=lambda: truth, sim=None)
        with patch.object(teacher, "reset", return_value=obs(0)), patch.object(teacher, "localize", localize), \
                patch.object(teacher, "pack_images", self.images):
            return teacher.episode(env, None, index, feedback)

    def test_retry_needs_visual_evidence_and_feedback(self):
        sim, trace = self.episode(3)
        other, failed = self.episode(3, truth=False)
        self.assertEqual(trace["metrics"]["event_types"], ["empty_grasp", "retry"])
        self.assertEqual(trace["metrics"]["attempts"], 2)
        self.assertTrue(trace["metrics"]["success"])
        self.assertFalse(failed["metrics"]["success"])
        self.assertEqual(trace["observations"], failed["observations"])
        self.assertEqual([r["command"] for r in sim.actions], [r["command"] for r in other.actions])
        for kwargs in (dict(feedback=False), dict(visible_miss=False)):
            _, control = self.episode(3, **kwargs)
            self.assertNotIn("retry", control["metrics"]["event_types"])
            self.assertFalse(control["metrics"]["corrected"])

    def test_drop_does_not_drive_back_to_pick_or_previous_place(self):
        with patch.object(teacher, "reset", return_value={"cream_cheese_1_pos": [0., 0., 0.]}):
            sim = teacher.Panda(None, None, np.zeros(3), False, 1.)
        sim.stage, sim.target, sim.grip = "transfer", np.array([.1, -.1, .01]), 1.
        with patch.object(sim, "drive") as drive:
            sim.open()
            self.assertEqual(sim.grip, -1.)
            drive.assert_not_called()
            # 正常放置只执行一次，后续撤离不能复用旧的放置目标。
            place = np.array([.12, .21, .17])
            sim.move(place)
            drive.reset_mock()
            sim.open()
            sim.open()
            drive.assert_called_once_with(place, 20)

    def save(self, folder, sim, trace):
        video = nullcontext(SimpleNamespace(stdin=BytesIO(), returncode=0))
        with patch.object(rollout, "video", return_value=video), patch.object(teacher, "pack_images", self.images), \
                patch.object(teacher, "encode", lambda images, path: (images[:, 0, 0], 0.)):
            return teacher.save_demo(folder, sim, trace, 0)

    def test_last_188_steps_and_command_mask(self):
        for index, start, invalid, masked in [(0, 16, range(32), 16), (3, 102, range(54, 72), 0)]:
            with self.subTest(index=index), TemporaryDirectory() as tmp:
                sim, trace = self.episode(index)
                self.assertEqual([r["stage"] for r in trace["observations"] if r["view"] == "wrist"],
                                 ["approach", "realign" if index == 0 else "approach"])
                self.assertEqual([i for i, r in enumerate(sim.actions) if not r["valid"]], list(invalid))
                row = self.save(Path(tmp), sim, trace)
                self.assertEqual((row["start"], row["valid_actions"]), (start, 188 - masked))
                actions = sim.actions[start:]
                self.assertEqual(sum(r["command"] != r["applied"] for r in actions), 15)
                t = np.arange(start, start + 188)
                with np.load(Path(tmp) / "ep_000.npz") as data:
                    np.testing.assert_array_equal(data["action_valid"], np.arange(188) >= masked)
                    np.testing.assert_array_equal(data["action"], [r["command"] for r in actions])
                    np.testing.assert_allclose(data["state"][:, 0], t / 1000)
                    for j, key in enumerate(("main", "wrist")):
                        expected = np.column_stack((t % 256, t // 256, np.full_like(t, j)))
                        np.testing.assert_array_equal(data[key], expected)

    def test_exclude_control_failures_and_held_out_states(self):
        for i in (-1, 32, 36):
            with self.assertRaises(ValueError):
                teacher.episode(None, None, i)
        sim, trace = self.episode(0)
        for flag in ("feedback", "corrected", "success"):
            with TemporaryDirectory() as tmp, patch.dict(trace["metrics"], {flag: False}):
                self.assertIsNone(self.save(Path(tmp), sim, trace))
                self.assertFalse(list(Path(tmp).glob("ep_*.npz")))


if __name__ == "__main__":
    unittest.main()
