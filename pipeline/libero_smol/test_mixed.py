"""纠错示范加载、训练切分和动作掩码，不连接设备或加载模型。"""

import hashlib
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HAS_DEPS = all(find_spec(name) is not None for name in ("av", "numpy", "torch"))
if HAS_DEPS:
    import av
    import numpy as np

    from pipeline.libero_smol import train


def video():
    # 使用真实的 20 Hz 视频和 PyAV 解码。缩小分辨率，避免单测创建数 GB 的临时文件。
    buf = BytesIO()
    with av.open(buf, "w", format="mp4") as container:
        stream = container.add_stream("mpeg4", rate=20)
        stream.width = stream.height = 16
        frame = np.zeros((16, 16, 3), np.uint8)
        frame[:, 8:] = 255
        for _ in range(188):
            container.mux(stream.encode(av.VideoFrame.from_ndarray(frame, format="rgb24")))
        container.mux(stream.encode())
    return np.frombuffer(buf.getvalue(), dtype=np.uint8)


@unittest.skipUnless(HAS_DEPS, "训练数据测试需要 PyAV、numpy 和 torch")
class MixedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = TemporaryDirectory()
        cls.addClassCleanup(root.cleanup)
        cls.root = Path(root.name)
        cls.clip = video()
        cls.base = cls.root / "base"
        cls.write_data(cls.base, 36)

    @classmethod
    def write_data(cls, folder, count, mask=None, valid_actions=None):
        folder.mkdir(exist_ok=True)
        rows = []
        for i in range(count):
            extra = folder != cls.base
            x = .75 if extra else i / 40
            path = folder / f"ep_{i:03d}.npz"
            arrays = dict(state=np.full((188, 8), x, np.float32), action=np.full((188, 7), x, np.float32))
            if mask is not None and i == 0:
                arrays["action_valid"] = mask
                arrays["action"][1] = -1.
            np.savez(path, main=cls.clip, wrist=cls.clip, success=True, **arrays)
            row = dict(index=i, filename=path.name, success=True, split="train" if extra or i < 32 else "val",
                       sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            if extra:
                row["source_index"] = 31
            if valid_actions is not None:
                row.update(teacher_start=47, valid_actions=valid_actions)
            rows.append(row)
        train.save_json(folder / "summary.json", dict(task=train.TASK, hz=20, frames=188, episodes=rows))
        return rows

    def load(self, extra=None, dagger=None):
        with patch.object(train, "IMAGE_SIZE", 16):
            return train.episodes(self.base, self.root / "cache", extra, dagger)

    def test_baseline_stats_rng_and_splits(self):
        rgb, state, action, stats = self.load()
        self.assertIsInstance(rgb, np.memmap)
        self.assertEqual(stats["ids"], {"train": list(range(32)), "val": list(range(32, 36))})
        self.assertEqual(train.training_mask(stats, action.shape[:2]), (None, None))
        for key, data in (("state", state), ("action", action)):
            values = data[:32].astype(np.float64)
            np.testing.assert_array_equal(stats[key]["mean"], values.mean(axis=(0, 1)))
            np.testing.assert_array_equal(stats[key]["std"], values.std(axis=(0, 1)))
        rng = np.random.default_rng(42)
        actual = train.sample_frames(np.random.default_rng(42), stats["ids"]["train"], 64)
        np.testing.assert_array_equal(actual, (rng.choice(list(range(32)), 64), rng.integers(0, 188, 64)))

    def test_masked_correction(self):
        extra = self.root / "masked"
        mask = np.ones(188, dtype=bool)
        mask[[1, 187]] = False
        self.write_data(extra, 2, mask)
        rgb, state, action, stats = self.load(extra)
        self.assertEqual(rgb.shape[:3], (38, 188, 2))
        ids = stats["ids"]
        self.assertEqual(ids, {"train": list(range(32)) + [36, 37], "val": list(range(32, 36))})
        self.assertEqual([(e["row"], e["source_index"]) for e in stats["extra"]], [(36, 31), (37, 31)])
        valid, starts = train.training_mask(stats, action.shape[:2])
        self.assertEqual(len(starts), 34 * 188 - 2)
        self.assertFalse(valid[32:36].any())
        np.testing.assert_array_equal(valid[36], mask)
        for key, data in (("state", state), ("action", action)):
            np.testing.assert_array_equal(stats[key]["mean"], data[valid].mean(axis=0, dtype=np.float64))
        ep, t = train.sample_frames(np.random.default_rng(42), ids["train"], 5000, starts)
        self.assertTrue(valid[ep, t].all())
        self.assertEqual(set(ep), set(ids["train"]))
        y, pad = train.windows(action, np.array([36, 36]), np.array([0, 186]), valid)
        self.assertEqual(pad[0].sum(), 1)
        self.assertTrue(pad[0, 1] and (y[0, 1] == 0).all())
        self.assertEqual((~pad[1]).sum(), 1)

    def test_continuation_quota(self):
        valid = np.ones((5, 188), dtype=bool)
        valid[1] = False
        valid[2, :14] = False
        valid[3, 87:] = False
        valid[4, 75:] = False
        stats = dict(dagger=[dict(row=3), dict(row=4)])

        def sample():
            return train.mixture(np.random.default_rng(42), stats, valid, 400, 12, .1)

        plan = sample()
        self.assertEqual(plan.shape, (400, 12, 2))
        np.testing.assert_array_equal(plan, sample())
        ep, t = plan.reshape(-1, 2).T
        self.assertTrue(valid[ep, t].all())
        self.assertEqual((ep >= 3).sum(), 480)
        self.assertTrue(((ep >= 3).reshape(-1, 60).sum(axis=1) == 6).all())
        with self.assertRaises(ValueError):
            train.mixture(np.random.default_rng(42), stats, valid, 1, 12, .1)

    def test_inherit_scale_keeps_new_mask(self):
        extra, dagger = self.root / "old-scale", self.root / "add"
        self.write_data(extra, 1)
        self.write_data(dagger, 1, np.arange(188) < 90, 90)
        *_, old = self.load(extra)
        *_, new = self.load(extra, dagger)
        self.assertNotEqual(new["state"], old["state"])
        train.inherit_scale(new, old)
        self.assertEqual(new["state"], old["state"])
        self.assertEqual(new["action"], old["action"])
        self.assertEqual(len(new["invalid_actions"]), 98)
        with self.assertRaises(ValueError):
            train.inherit_scale(new, dict(old, extra=[]))

    def test_unmasked_correction(self):
        extra = self.root / "plain"
        self.write_data(extra, 1)
        _, _, action, stats = self.load(extra)
        self.assertNotIn("invalid_actions", stats)
        self.assertNotIn("dagger", stats)
        self.assertEqual(stats["ids"]["train"][-1], 36)
        np.testing.assert_array_equal(stats["action"]["mean"],
                                      action[stats["ids"]["train"]].mean(axis=(0, 1), dtype=np.float64))

    def test_rejects_mislabeled_correction(self):
        folder = self.root / "invalid"
        folder.mkdir()
        row = dict(index=0, source_index=31, split="train", success=True, filename="ep_000.npz")
        for change in ({"source_index": 32}, {"source_index": 49}, {"source_index": -1}, {"source_index": True},
                       {"index": 1}, {"filename": "ep_001.npz"}, {"success": False}, {"split": "val"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                train.save_json(folder / "summary.json", dict(task=train.TASK, hz=20, frames=188,
                                                              episodes=[row | change]))
                train.manifest(folder, extra=True)

    def test_mask_dtype(self):
        extra = self.root / "bad-mask"
        self.write_data(extra, 1, np.ones(188, dtype=np.uint8))
        with self.assertRaisesRegex(ValueError, "action_valid"):
            self.load(extra)

    def test_dagger_mixed(self):
        extra, dagger = self.root / "extra", self.root / "dagger"
        self.write_data(extra, 2)
        count = 17
        row, = self.write_data(dagger, 1, np.arange(188) < count, count)
        rgb, state, action, stats = self.load(extra, dagger)
        self.assertEqual(rgb.shape[:3], (39, 188, 2))
        self.assertEqual(stats["ids"], {"train": list(range(32)) + [36, 37, 38], "val": list(range(32, 36))})
        self.assertEqual(stats["dagger"], [dict(row=38, index=0, source_index=31, sha256=row["sha256"],
                                                teacher_start=47, valid_actions=count)])
        valid, starts = train.training_mask(stats, action.shape[:2])
        self.assertEqual(len(starts), 34 * 188 + count)
        np.testing.assert_array_equal(starts[starts[:, 0] == 38, 1], np.arange(count))
        for key, data in (("state", state), ("action", action)):
            values = np.concatenate([data[:32], data[36:38]]).reshape(-1, data.shape[-1])
            values = np.concatenate([values, data[38, :count]]).astype(np.float64)
            np.testing.assert_array_equal(stats[key]["mean"], values.mean(axis=0))
            np.testing.assert_array_equal(stats[key]["std"], values.std(axis=0))
        block, pad = train.windows(action, np.full(count, 38), np.arange(count), valid)
        np.testing.assert_array_equal(pad, np.arange(count)[:, None] + np.arange(train.CHUNK) >= count)
        self.assertTrue((block[pad] == 0).all())
        np.testing.assert_array_equal(block[0, :count], action[38, :count])

    def test_dagger_only(self):
        folder = self.root / "dagger-only"
        for count in (1, 188):
            with self.subTest(count=count):
                self.write_data(folder, 1, np.arange(188) < count, count)
                _, _, action, stats = self.load(dagger=folder)
                self.assertNotIn("extra", stats)
                self.assertEqual(stats["dagger"][0]["row"], 36)
                valid, starts = train.training_mask(stats, action.shape[:2])
                if count == 1:
                    self.assertEqual(len(starts), 32 * 188 + 1)
                    np.testing.assert_array_equal(starts[-1], [36, 0])
                else:
                    self.assertEqual((valid, starts), (None, None))

    def test_rejects_bad_dagger_mask(self):
        folder = self.root / "bad-dagger-mask"
        for count, mask in ((188, None), (2, np.arange(188) < 3), (2, np.isin(np.arange(188), [0, 2])),
                            (1, np.ones(1, bool)), (188, np.ones(188, np.uint8))):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "action_valid"):
                self.write_data(folder, 1, mask, count)
                self.load(dagger=folder)

    def test_rejects_bad_dagger_manifest(self):
        folder = self.root / "bad-dagger-meta"
        row, = self.write_data(folder, 1, np.ones(188, bool), 188)
        for key, choices in (("valid_actions", (None, 0, 189, 1.5, True)),
                             ("teacher_start", (None, 0, -1, 1.5, True)), ("source_index", (32, 36))):
            for value in choices:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    train.save_json(folder / "summary.json", dict(task=train.TASK, hz=20, frames=188,
                                                                  episodes=[row | {key: value}]))
                    train.manifest(folder, dagger=True)
