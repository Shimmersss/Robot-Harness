"""离线检查风险触发、原地交接和接管训练包，无需真实模型或仿真器。"""

from contextlib import nullcontext
import hashlib
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pipeline.libero_smol import dagger_report

HAS_DEPS = all(find_spec(name) is not None for name in ("numpy", "PIL", "scipy"))
if HAS_DEPS:
    import numpy as np

    from pipeline.libero_smol import aspire_teacher, dagger
    from pipeline.libero_smol.collect import SETTLE


@unittest.skipUnless(HAS_DEPS, "接管测试需要 numpy、Pillow 和 scipy")
class DaggerTest(unittest.TestCase):
    def test_risk_thresholds(self):
        def risk(*, t=64, closed=True, xyz=(0., 0., .1), width=.02, block=None, dy=0., dz=0., grip=1.):
            return dagger.decide(t, xyz, width, block, [0., .25, .1], [0., dy, dz, 0., 0., 0., grip], closed)

        self.assertEqual(risk(closed=False, block=[.037, -.017, .01]), "none")
        for p in ([.038, 0., .01], [0., -.018, .01]):
            self.assertEqual(risk(closed=False, block=p), "off_center")
        self.assertEqual(risk(closed=False, block=[.05, 0., .04]), "none")
        self.assertEqual(risk(block=[0., 0., .01], grip=-1.), "empty_grasp")
        self.assertEqual(risk(width=.011, xyz=[0., 0., .02], block=[0., 0., .01]), "empty_grasp")
        self.assertEqual(risk(t=96, xyz=[0., 0., .04]), "empty_grasp")
        # 遮挡时用末端位置判断能否释放。能看见物体时以物体为准。
        self.assertEqual(risk(grip=-1., width=.012), "early_release")
        self.assertEqual(risk(grip=-1., width=.011), "empty_grasp")
        self.assertEqual(risk(grip=-1., block=[0., .25, .12]), "none")
        self.assertEqual(risk(grip=-1., xyz=[0., .25, .15]), "none")
        self.assertEqual(risk(dy=.33, dz=.21), "low_lift")
        for change in (dict(dy=.32), dict(dz=.22), dict(width=.011), dict(xyz=[0., 0., .157])):
            self.assertEqual(risk(**(dict(dy=.33, dz=.21) | change)), "none")
        for closed, limit in ((False, 96), (True, 192)):
            self.assertEqual(risk(closed=closed, t=limit-1), "none")
            self.assertEqual(risk(closed=closed, t=limit), "stalled")

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def collect(self, *, held=True, success_at=80, chunk=32):
        """只替代设备、模型和像素，执行正式的重置、交接、老师控制与记录代码。"""
        commands = []
        initial = object()

        def obs():
            t = len(commands) - SETTLE
            return dict(t=t, robot0_eef_pos=np.array([t / 1000, 0., .125]),
                        robot0_eef_quat=[1., 0., 0., 0.], robot0_gripper_qpos=[.02, -.02],
                        cream_cheese_1_pos=np.zeros(3))

        def step(action):
            commands.append(action)
            return obs(), 0., False, {}

        def images(frame):
            return tuple(np.array([[[frame["t"], j, 0]]], np.uint8) for j in (0, 1))

        def sense(sim, wrist):
            t = obs()["t"]
            # 松开命令到来时，分别展示已抬起和物体仍留在桌面的观测。
            block = [.03, 0., .12 if held and t >= 36 else .01] if t < 90 else None
            return dict(block_xyz=block, block_pixels=200 if block else 0, box_xyz=[0., .26, .04],
                        rim_z=.13, box_span_xy=[.17, .18], view="wrist" if wrist else "agentview")

        def predict(images, state, index, t):
            # 学生的 x 命令裁剪后恒为 1，老师的 x 命令限幅为 0.65。
            proposal = np.zeros((chunk, 7), np.float32)
            proposal[:, 0], proposal[:, -1] = 2., -1.
            if t == 32:
                proposal[:4, -1] = 1.
            return proposal, {}

        env = SimpleNamespace(seed=Mock(), reset=Mock(), set_init_state=Mock(return_value=obs()), sim=None,
                              step=step, check_success=lambda: obs()["t"] >= success_at)
        stream = BytesIO()
        video = nullcontext(SimpleNamespace(stdin=stream, returncode=0))
        policy = SimpleNamespace(predict=predict, close=Mock())
        with (patch.object(dagger, "Policy", return_value=policy), patch.object(dagger, "video", return_value=video),
              patch.object(dagger, "localize", sense), patch.object(aspire_teacher, "localize", sense),
              patch.object(dagger, "pack_images", images), patch.object(aspire_teacher, "pack_images", images)):
            trial, sim = dagger.run(env, initial, 31, None, self.out)
        env.reset.assert_called_once_with()
        env.set_init_state.assert_called_once_with(initial)
        trace = json.loads((self.out / "source_031" / "trace.json").read_text())
        self.assertEqual(trial, trace["trial"])
        self.assertEqual(len(commands), trial["steps"] + SETTLE)
        frames = np.frombuffer(stream.getvalue(), np.uint8).reshape(-1, 2, 3)
        np.testing.assert_array_equal(frames[:, 0, 0], np.arange(trial["steps"] + 1))
        return trial, sim, trace, np.asarray(commands[SETTLE:])

    def check_handoff(self, held):
        trial, sim, trace, commands = self.collect(held=held)
        self.assertEqual(trial["reason"], "early_release" if held else "empty_grasp")
        self.assertEqual((trial["teacher_start"], trial["student_steps"]), (36, 36))
        last = trace["checks"][-1]
        self.assertEqual(last["proposed"][-1], -1.)
        np.testing.assert_array_equal(last["state"], sim.states[0])
        np.testing.assert_array_equal(commands[:36], [r["action"] for r in trace["student"]])
        np.testing.assert_array_equal(commands[36:], [r["command"] for r in trace["teacher"]])
        self.assertTrue((commands[:36, 0] == 1.).all())
        self.assertLessEqual(np.abs(commands[36:, 0]).max(), .650001)
        self.assertEqual(commands[36, -1], 1. if held else -1.)
        # 接管过短时重复末帧并屏蔽，过长时从交接点起保留前 188 步。
        n = len(commands) - 36
        self.assertTrue(n < 188 if held else n > 188)
        with patch.object(dagger, "encode", lambda frames, path: (frames[:, 0, 0], 0.)):
            row = dagger.save(self.out, trial, sim, 0)
        path = self.out / "ep_000.npz"
        self.assertEqual(row["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual((row["split"], row["source_index"], row["valid_actions"]), ("train", 31, min(n, 188)))
        steps = 36 + np.minimum(np.arange(188), n-1)
        with np.load(path) as data:
            np.testing.assert_array_equal(data["action_valid"], np.arange(188) < n)
            np.testing.assert_array_equal(data["action"], commands[steps])
            np.testing.assert_allclose(data["state"][:, 0], steps / 1000)
            for j, view in enumerate(("main", "wrist")):
                np.testing.assert_array_equal(data[view][:, 0], steps)
                self.assertTrue((data[view][:, 1] == j).all())

    def test_hold_and_pad_short_recovery(self):
        self.check_handoff(True)

    def test_regrasp_and_truncate_long_recovery(self):
        self.check_handoff(False)

    def test_no_intervention_no_teacher_labels(self):
        trial, sim, _, _ = self.collect(success_at=35)
        self.assertTrue(trial["success"])
        self.assertIsNone(trial["teacher_start"])
        self.assertEqual(sim.actions, [])
        self.assertIsNone(dagger.save(self.out, trial, sim, 0))

    def test_unsuccessful_recovery_excluded(self):
        # 该夹持分支一共 140 步。仅末九步成功，还不足以通过老师的稳定性检查。
        trial, sim, _, _ = self.collect(success_at=132)
        self.assertEqual([a["success"] for a in sim.actions[-10:]], [False] + [True] * 9)
        self.assertFalse(trial["success"])
        self.assertIsNone(dagger.save(self.out, trial, sim, 0))
        self.assertFalse(list(self.out.glob("ep_*.npz")))

    def test_boundaries(self):
        for i in (-1, 32, 36, 49):
            with self.assertRaises(ValueError):
                dagger.run(None, None, i, None, self.out)
        with self.assertRaises(ValueError):
            self.collect(chunk=31)
        for start, actions in ((0, [{}]), (32, [])):
            with self.assertRaises(ValueError):
                dagger.save(self.out, dict(success=True, teacher_start=start), SimpleNamespace(actions=actions), 0)


class RecheckTest(unittest.TestCase):
    def setUp(self):
        config = dict(horizon=32, control_hz=20, settle_steps=10, max_steps=240)
        ids = dagger_report.compare.INDICES

        def run():
            records = {i: (dict(index=i, success=False), [0.]*8, [[0.]*3, [0.]*3]) for i in ids}
            return dict(config=config, base="base", seed=42, sources=[], records=records)

        self.old, self.new = run(), run()
        self.new["records"][45][1][7] = 0.003
        self.extra = dict(**config, task=dagger_report.compare.TASK, indices=[45],
                          episodes=[dict(index=45, success=True)])

    def check(self, state):
        checked = dict(index=45, success=True), state, [[0.]*3, [0.]*3]
        with patch.object(dagger_report.report, "read", return_value=self.extra), \
                patch.object(dagger_report.compare, "trial", return_value=checked):
            return dagger_report.check_starts(self.old, self.new, Path("."))

    def test_main_rollout_preserved(self):
        pairs = self.check([0.]*8)
        self.assertEqual(len(pairs), 14)
        row = next(b for a, b in pairs if a["index"] == 45)
        self.assertFalse(row["success"])
        self.assertEqual(row["recheck"], dict(finger_mm=3., success=True))

    def test_no_selective_or_unmatched_replacement(self):
        with self.assertRaises(ValueError):
            self.check([0.]*7+[1e-8])
        self.new["records"][38][1][7] = 1e-8
        with self.assertRaises(ValueError):
            self.check([0.]*8)


if __name__ == "__main__":
    unittest.main()
