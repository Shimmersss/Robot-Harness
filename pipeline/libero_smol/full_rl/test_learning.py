"""数学核对与已知边界，不替代云端真模型和真实仿真验收。"""

import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import torch
from torch import nn

from . import (
    actors,
    audit,
    batch,
    calibration,
    contactmap,
    diagnostics,
    experiment,
    intervention,
    extend,
    field,
    ppo,
    recap,
    returns,
    sft,
    signals,
    watch,
)


class LearningTests(unittest.TestCase):
    def test_sources_count_draws_and_missing_conditions(self):
        kind = np.array([1, 1, 0, 2])
        plan = np.array([[1, 1, 2], [0, 3, 3]])
        markers = np.array([[1, 0, -1], [1, 1, 0]])
        self.assertEqual(
            signals.source_counts(kind, plan, markers),
            [[0, 1, 0], [2, 0, 1], [1, 0, 1]],
        )
        with self.assertRaises(ValueError):
            signals.source_counts(kind, plan, markers + 1)
        with self.assertRaises(ValueError):
            signals.source_counts(kind, plan[0], markers)

    def test_calibration_mask(self):
        # 同一组随机数从 10% 改到 30%，原本省略的标记仍应省略。
        adv = np.linspace(-0.5, 0.5, 10)
        d = dict(kind=np.array([0] + [1] * 8 + [2]), advantage=adv)
        d["positive"] = (adv > np.quantile(adv[1:-1], 0.30)) | (d["kind"] == 2)
        plan = np.arange(10).reshape(2, 5)
        u = (plan + 0.5) / 10
        marks = np.where(u < 0.1, 0, np.where(d["positive"][plan], 1, -1))
        with patch.object(calibration, "uniforms", return_value=u):
            positive, updated, stats = calibration.recode(
                d | dict(success=np.ones(10, bool), terminal=np.zeros(10, bool)),
                plan,
                marks,
            )
        self.assertEqual(int(np.sum(updated == 0)), 3)
        self.assertEqual(int(np.sum(positive[1:-1])), 3)
        self.assertTrue(positive[-1])
        self.assertEqual(stats["positive"], [0, 3, 1])
        self.assertTrue(np.all(updated[marks == 0] == 0))

    def test_extension_order_and_completion(self):
        # 只验证两个队列之间的结束信号交接，不创建机器或训练模型。
        self.assertEqual(len(set(batch.ORDER) & set(calibration.QUEUE)), 0)
        self.assertEqual(len(calibration.QUEUE), 7)
        with (
            TemporaryDirectory() as tmp,
            chdir(tmp),
            patch.object(extend, "prepare"),
            patch.object(batch, "run") as step,
            patch.object(batch, "note") as note,
        ):
            Path("saved").mkdir()
            for k in batch.ORDER:
                Path("saved", k + ".ok").touch()
            Path("batch.exit").write_text("0")
            extend.main()
            self.assertEqual(
                [c.args[0] for c in step.call_args_list], list(calibration.QUEUE[1:])
            )
            self.assertEqual(note.call_args.kwargs["state"], "done")
            self.assertEqual(Path("batch.exit").read_text().strip(), "0")
            self.assertEqual(Path("primary.exit").read_text().strip(), "0")
            extend.main()
            self.assertEqual(step.call_count, 6)

    def test_extension_failure(self):
        with (
            TemporaryDirectory() as tmp,
            chdir(tmp),
            patch.object(extend, "prepare"),
            patch.object(batch, "run", side_effect=RuntimeError("stop")),
            patch.object(batch, "note") as note,
        ):
            Path("primary.exit").write_text("0")
            with self.assertRaises(RuntimeError):
                extend.main()
            self.assertEqual(note.call_args.kwargs["state"], "failed")
            self.assertEqual(Path("batch.exit").read_text().strip(), "1")

    def test_outcome_partition(self):
        for height, key in [
            (0, "low"),
            (0.01999, "low"),
            (0.02, "partial"),
            (0.09999, "partial"),
            (0.10, "moved"),
        ]:
            self.assertEqual(diagnostics.bucket(height, False, False), key)
            self.assertEqual(diagnostics.bucket(height, True, False), "contact")
            self.assertEqual(diagnostics.bucket(height, True, True), "released")
        with self.assertRaises(ValueError):
            diagnostics.bucket(0.18, False, True)

    def test_frame_contacts_are_separate_from_success(self):
        self.assertEqual(
            [
                contactmap.bit(k)
                for k in ("gripper0_leftfinger", "basket_1_main", "floor", None)
            ],
            [1, 2, 4, 8],
        )
        hold = np.tile([True, True, False], (20, 1))
        self.assertEqual(contactmap.compare_hold("0" + "2" * 20, hold), (0, 0))
        self.assertEqual(contactmap.compare_hold("1" + "2" * 18 + "3", hold), (2, 1))
        self.assertEqual(contactmap.compare_hold("6" * 20, hold), (0, 0))

    def test_table_contact_after_release_is_a_diagnostic(self):
        clip = {"objects": "0" * 6 + "4" * 10 + "2266622226"}
        self.assertEqual(diagnostics.table_contacts(clip, 5, True), 4)
        self.assertIsNone(diagnostics.table_contacts(clip, 5, False))
        self.assertIsNone(diagnostics.table_contacts(None, 5, True))
        with self.assertRaises(ValueError):
            diagnostics.table_contacts(clip, 4, True)

    def test_disturbance_changes_only_applied_motion(self):
        a = {
            "positions": np.zeros((160, 16)),
            "mjstate": np.zeros((161, 6)),
            "applied": np.full((160, 7), 0.1),
            "actions": np.full((160, 7), 0.1),
            "means": np.zeros((5, 32, 7)),
        }
        b = {k: v.copy() for k, v in a.items()}
        b["applied"][103:118, 1] *= 0.55
        b["positions"][127, :3] = (0, 0.03, -0.04)
        b["positions"][127, 8:11] = (0.02, 0, 0)
        b["means"][4] = -0.2
        row = intervention.contrast(a, b)
        self.assertAlmostEqual(row["effector_128_mm"], 50)
        self.assertAlmostEqual(row["object_128_mm"], 20)
        self.assertEqual(row["object_160_mm"], 0)
        self.assertAlmostEqual(row["next_block_mae"], 0.2)
        b["actions"][127, 1] += 0.01
        with self.assertRaises(ValueError):
            intervention.contrast(a, b)

    def test_movie_events(self):
        # 视频的第零帧是初态。瞬间反向一个动作，不视作一次持续开爪。
        a = np.zeros((10, 7))
        a[:, -1] = [-1, 1, 1, 1, -1, 1, 1, -1, -1, -1]
        v = np.zeros((10, 16))
        v[5, 10] = 0.18
        v[5, 8:10] = [0.08, 0.02]
        v[5, 11:14] = [0.05, -0.02, 0.4]
        v[:, 6:8] = [0.02, -0.02]
        info = dict(
            steps=10,
            index=1,
            peak=0.18,
            released=True,
            stable=True,
            success=True,
            offset=[[0, 0], [0, 0]],
        )
        marks = watch.describe(info, v, a, np.ones((20, 3), dtype=bool))
        self.assertEqual(marks["end"], 30)
        self.assertEqual(
            marks["events"], [["闭爪", 2], ["最高点", 6], ["开爪", 8], ["命中", 10]]
        )
        self.assertEqual(marks["height"][5], 180)
        self.assertEqual(marks["gap"][0], 40)
        self.assertEqual(marks["distance"][5], 50)
        self.assertEqual(marks["distance"][4], 0)
        self.assertIsNone(watch.first_run([True, True, False, True]))
        with self.assertRaises(ValueError):
            watch.describe(info, v, a, np.empty((0, 3)))

    def test_movie_no_lift(self):
        info = dict(
            steps=2,
            index=2,
            peak=1e-15,
            released=False,
            stable=False,
            success=False,
            offset=[[0, 0], [0, 0]],
        )
        marks = watch.describe(
            info, np.zeros((2, 16)), np.ones((2, 7)), np.empty((0, 3))
        )
        self.assertEqual(marks["events"], [["结束", 2]])
        self.assertEqual(marks["end"], 2)

    def test_sampling_partition(self):
        starts = ppo.train_schedule()
        self.assertEqual(len(starts), 64)
        self.assertEqual(sorted(i for i, _ in starts), sorted(list(range(32)) * 2))
        self.assertEqual(len(set(starts)), 64)
        self.assertEqual(len(experiment.ARMS), 6)
        for group in experiment.TESTS.values():
            self.assertFalse(set(group) & set(i for i, _ in starts))
            for i in group:
                field.guard(i, "test")
        for i in (-1, 32, 35, 36, 49):
            with self.assertRaises(ValueError):
                field.guard(i, "train")

    def test_reward_recomp(self):
        for n in (1, 32, 33, 100, 187, 239, 240):
            t = np.arange(0, n, 32)
            for success in [True, False]:
                m, c, j, terminal = recap.transitions(t, n, success)
                expected = [
                    field.reward(
                        min(n - start, 32), start + 32 >= n, start + 32 >= n and success
                    )
                    for start in t
                ]
                np.testing.assert_allclose(c, expected)
                np.testing.assert_allclose(m, c + np.where(terminal, 0, m[j]))
                np.testing.assert_allclose(m, np.cumsum(expected[::-1])[::-1])
                self.assertAlmostEqual(m[0], -(n - 1 + 240 * (not success)) / 480)
                self.assertLessEqual(m.max(), 0.0)

    def test_offline_advantage_no_bleed(self):
        t = np.array([1, 2, 50, 60, 110, 150])
        m, c, j, end = recap.transitions(t, 167, True)
        adv, _, _ = returns.adv_tags(
            m, m[j], c, end, np.zeros(len(t), bool), np.ones(len(t), bool)
        )
        np.testing.assert_allclose(adv, 0, atol=1e-14)
        s = np.array([0.0, -0.3, -0.2, -0.4])
        _, positive, cut = returns.adv_tags(
            s,
            np.zeros(4),
            np.zeros(4),
            np.ones(4, bool),
            np.array([1, 0, 0, 0], bool),
            np.array([0, 1, 1, 1], bool),
        )
        self.assertAlmostEqual(cut, 0.26)
        np.testing.assert_array_equal(positive, [True, True, False, True])

    def test_gae_end_of_episode(self):
        r = [-0.2, -0.1, -0.6, -0.7]
        v = [0.2, 0.3, 0.5, -0.5]
        a, y = returns.gae(r, v, [False, True, False, True], lam=1.0)
        np.testing.assert_allclose(y, [-0.3, -0.1, -1.3, -0.7])
        np.testing.assert_allclose(a + v, y)
        with self.assertRaises(ValueError):
            returns.gae([1], [0.3], [False])

    def test_gaussian_density_and_kl(self):
        torch.manual_seed(42)
        n = 32
        old = torch.randn(n, 7, dtype=torch.float64)
        new = old + 0.001 * torch.randn_like(old)
        raw = returns.sample_command(old, torch.Generator().manual_seed(4))
        cov = torch.eye(n, dtype=torch.float64) * 0.075**2 + 0.026**2
        q = torch.distributions.MultivariateNormal(old.T, covariance_matrix=cov)
        p = torch.distributions.MultivariateNormal(new.T, covariance_matrix=cov)
        _, kl, ratio = returns.ppo_loss(new, old, raw, 1.0)
        self.assertAlmostEqual(
            float(torch.log(ratio)),
            float((p.log_prob(raw.T) - q.log_prob(raw.T)).sum()),
            places=10,
        )
        self.assertAlmostEqual(
            float(kl), float(torch.distributions.kl_divergence(q, p).sum()), places=10
        )

    def test_actor_gradient_and_sign(self):
        old = torch.zeros(32, 7)
        for sign in (1.0, -1.0):
            new = old.clone().requires_grad_(True)
            sample = old + 0.01
            loss, kl, ratio = returns.ppo_loss(new, old, sample, sign)
            loss.backward()
            self.assertEqual(float(ratio.detach()), 1.0)
            self.assertEqual(float(kl.detach()), 0.0)
            self.assertTrue(torch.all(new.grad * sign < 0))
        clipped, _, r = returns.ppo_loss(old + 0.075, old, old + 0.075, 1.0)
        self.assertGreater(r, 1.2)
        self.assertAlmostEqual(float(clipped), -1.2, places=5)

    def test_lora_trainable(self):
        base = nn.Linear(32, 24)
        delta = actors.LowRank(base)
        x = torch.randn(4, 32)
        original = base(x).detach()
        self.assertTrue(torch.equal(delta(x), original))
        opt = torch.optim.SGD(list(delta.parameters()), lr=0.01)
        for _ in range(2):
            opt.zero_grad()
            delta(x).square().mean().backward()
            opt.step()
        self.assertGreater(float(delta.down.weight.grad.norm()), 0)
        self.assertTrue(torch.equal(base(x), original))
        self.assertFalse(torch.equal(delta(x), original))

    def test_arm_condition(self):
        key = "observation.state"
        batch = {key: torch.ones(2, 8)}
        field.condition(batch, [1, -1])
        self.assertEqual(batch[key].shape, (2, 9))
        self.assertTrue(torch.equal(batch[key][:, :8], torch.ones(2, 8)))
        self.assertEqual(batch[key][:, 8].tolist(), [1, -1])

    def test_paired_inference(self):
        evidence = audit.pair([False] * 7, [True] * 7)
        self.assertEqual(evidence["gains"], 7)
        self.assertEqual(evidence["interval"], [100.0, 100.0])
        self.assertAlmostEqual(evidence["p"], 2 / 128)
        neutral = audit.pair([True, False], [False, True])
        self.assertEqual(neutral["interval"], [-100.0, 100.0])
        self.assertEqual(neutral["gains"], neutral["losses"])
        self.assertEqual(neutral["p"], 1.0)
        with self.assertRaises(ValueError):
            audit.pair([False], [])

    def test_stable_time_codes(self):
        self.assertEqual(experiment.TESTS, audit.CONDITIONS)
        self.assertEqual(set(experiment.ARMS), set(audit.BRANCHES))
        z = field.noise(42, 36, 32, 4, 32, "cpu")
        args = SimpleNamespace(samples=4, zero_noise=False, seed=42, device="cpu")
        config = SimpleNamespace(chunk_size=32, max_action_dim=32)
        self.assertTrue(torch.equal(z, field.serve.noise_for(args, config, 36, 32)))
        self.assertFalse(torch.equal(z, field.noise(42, 36, 0, 4, 32, "cpu")))

    def test_scope(self):
        model = nn.Module()
        model.config = SimpleNamespace()
        model.model = nn.Module()
        m = model.model.vlm_with_expert = nn.Module()
        m.vlm = nn.Module()
        m.vlm.vision_model = nn.Module()
        m.vlm.vision_model.q_proj = nn.Linear(4, 4)
        m.vlm.text_model = nn.Module()
        m.vlm.text_model.v_proj = nn.Linear(4, 4)
        m.lm_expert = nn.Module()
        m.lm_expert.v_proj = nn.Linear(4, 4)
        model.model.state_proj = nn.Linear(4, 4)
        head = actors.select(model, "head")
        self.assertTrue(all(".vlm." not in k for k in head))
        full = actors.select(model, "full")
        self.assertEqual(len(full), len(list(model.parameters())))
        low = actors.select(model, "lora")
        self.assertTrue(all(".down." in k or ".up." in k for k in low))
        self.assertAlmostEqual(sft.lr_ratio(60), 1)
        self.assertAlmostEqual(sft.lr_ratio(1200), 0.1)


if __name__ == "__main__":
    unittest.main()
