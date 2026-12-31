"""仿真录包：纠偏起点、与真机一致的左右和方向、中断续跑。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from pipeline.aspire import sim_bag, sim_batch
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.sim_demos import sample_episode

ASSETS = ROBOT_XML.is_file() and HAND_XML.is_file() and sim_bag.TEMPLATE.is_file()


def fake(args):
    group, seed, out = args
    row = {"group": group, "seed": seed, "kept": seed % 5 != 0, "reason": "" if seed % 5 else "没入盒"}
    if row["kept"] and out is not None:
        path = Path(out) / "bags" / f"{group}-{seed}.bag"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x" * 10)
        row.update(bag=str(path.relative_to(out)), bytes=10)
    return row


class InlinePool:
    """在当前进程里直接执行，免去真实仿真。"""

    def __init__(self, *_, **__):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def apply_async(self, call, args):
        value = call(*args)
        return mock.Mock(ready=lambda: True, get=lambda: value)


class Batch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        for name, value in (("Pool", InlinePool), ("_job", fake)):
            patch = mock.patch.object(sim_batch, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def rows(self):
        return [json.loads(line) for line in (self.out / "manifest.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_reaches_targets_and_resumes_without_repeating(self):
        first = sim_batch.run(self.out, {"normal": 6, "miss": 3}, free=0)
        self.assertTrue(first["complete"])
        self.assertEqual(first["kept"], {"normal": 6, "miss": 3})
        before = len(self.rows())
        again = sim_batch.run(self.out, {"normal": 8, "miss": 3}, free=0)
        self.assertEqual(again["kept"], {"normal": 8, "miss": 3})
        seeds = [(r["group"], r["seed"]) for r in self.rows()]
        self.assertEqual(len(seeds), len(set(seeds)))
        self.assertGreater(len(seeds), before)

    def test_missing_or_truncated_bag_is_redone(self):
        sim_batch.run(self.out, {"normal": 4}, free=0)
        victims = [self.out / r["bag"] for r in self.rows() if r["kept"]][:2]
        victims[0].unlink()
        victims[1].write_bytes(b"x")
        with open(self.out / "manifest.jsonl", "a", encoding="utf-8") as file:
            file.write('{"group": "normal", "se')  # 断电时写了一半
            file.write("\n")
        self.assertEqual(sim_batch.run(self.out, {"normal": 4}, free=0)["kept"], {"normal": 4})
        self.assertTrue(all(v.stat().st_size == 10 for v in victims))

    def test_smaller_training_set_is_a_subset(self):
        from pipeline.aspire.bag_dataset import choose

        sim_batch.run(self.out, {"normal": 10, "off": 4}, free=0)
        small = [r["seed"] for r in choose(self.out, {"normal": 5})]
        large = [r["seed"] for r in choose(self.out, {"normal": 9})]
        self.assertEqual(small, large[:5])
        with self.assertRaises(SystemExit):
            choose(self.out, {"off": 5})

    def test_stops_when_disk_is_low_and_pauses_a_bad_group(self):
        self.assertEqual(sim_batch.run(self.out, {"normal": 50}, free=10**18)["stop"], "磁盘剩余空间不足")

        def bad(args):
            return {"group": args[0], "seed": args[1], "kept": args[1] % 2 == 0, "reason": "没入盒"}

        with mock.patch.object(sim_batch, "_job", bad):
            summary = sim_batch.run(self.out / "bad", {"off": 500}, free=0)
        self.assertIn("off", summary["paused"])
        self.assertFalse(summary["complete"])

    def test_pilot_and_training_seeds_do_not_meet(self):
        starts = sorted(sim_batch.SEEDS.values())
        self.assertTrue(all(b - a >= 100_000 for a, b in zip(starts, starts[1:])))
        self.assertGreater(sim_batch.PILOT, max(starts) + 1_000_000)


class Groups(unittest.TestCase):
    def test_variant_keeps_the_original_randomization(self):
        base = sample_episode(14_100_003)
        for group in ("off", "midway", "miss"):
            ep = sim_batch.build(group, 14_100_003)
            self.assertEqual(ep, sim_batch.build(group, 14_100_003))
            self.assertEqual({k: ep[k] for k in base}, base)

    def test_weak_only_keeps_hard_scenes(self):
        found = [sim_batch.build("weak", s) for s in range(12_900_000, 12_900_080)]
        self.assertEqual({e["weak"] for e in found if e} - {"远左侧", "大转角", "12-31 站位"}, set())
        self.assertTrue(any(found) and not all(found))


@unittest.skipUnless(ASSETS, "缺少本机 Kuavo 模型或 bag 模板")
class RealBag(unittest.TestCase):
    def test_sides_and_directions_match_the_robot(self):
        import io

        from PIL import Image

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.bag"
            writer = sim_bag.BagWriter(path)
            state, action = np.arange(26) / 100, np.arange(26) / 100 + 0.2
            shades = {"head_cam_h": 40, "wrist_cam_l": 120, "wrist_cam_r": 200}
            for i in range(300):
                ns = sim_bag.EPOCH_NS + i * 10_000_000
                writer.signals(ns, state, action)
                if i % 3 == 0:
                    for camera, shade in shades.items():
                        image = np.full((480, 640, 3), shade, np.uint8)
                        image[:100, :100] = 255  # 转正后左上角有白块
                        writer.image(camera, ns, image)
            writer.close()
            db, report = sim_bag.open_episode(path)
            self.assertEqual(report["quality"], "passed")
            got = [json.loads(v) for v in db.execute("SELECT state, action FROM frames WHERE id = 5").fetchone()]
            np.testing.assert_allclose(got[0], state, atol=1e-6)
            np.testing.assert_allclose(got[1], action, atol=1e-6)
            for camera, shade in shades.items():
                data = db.execute("SELECT data FROM images WHERE camera = ? AND id = 0", (camera,)).fetchone()[0]
                image = np.asarray(Image.open(io.BytesIO(data)))
                corner = image[-50, -50] if camera == "head_cam_h" else image[50, 50]
                self.assertGreater(corner.min(), 240)
                self.assertAlmostEqual(float(image[240, 320].mean()), shade, delta=3)
            db.close()


if __name__ == "__main__":
    unittest.main()
