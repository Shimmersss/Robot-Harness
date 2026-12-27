"""只用临时目录验证留出、来源记录和评测选择，不需要模型或设备。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from pipeline.convert.export_dataset import CAMERA_KEYS, LANGUAGE_KEY, PARTS, image_key
from pipeline.gr00t.experiment import build_manifest, list_candidates, load_manifest, select_episodes
from pipeline.gr00t.make_holdout import make_holdout
from pipeline.gr00t.training import validate_dataset
from web.holdout import create_subset


def dataset(directory):
    meta = directory / "meta"
    meta.mkdir(parents=True)
    features = {key: {"shape": [26]} for key in ("action", "observation.state")}
    features.update({image_key(key): {"dtype": "video"} for key in CAMERA_KEYS})
    info = {"codebase_version": "v2.1", "features": features, "fps": 15, "chunks_size": 2,
            "data_path": "data/{episode_chunk}/{episode_index}.parquet",
            "video_path": "videos/{video_key}/{episode_index}.mp4",
            "total_frames": 54, "total_episodes": 3}
    (meta / "info.json").write_text(json.dumps(info))
    parts = {key: {"start": v[0], "end": v[1]} for key, v in PARTS.items()}
    modality = {"state": parts, "action": parts, "annotation": {LANGUAGE_KEY: {"original_key": "task_index"}},
                "video": {k: {"original_key": image_key(k)} for k in CAMERA_KEYS}}
    (meta / "modality.json").write_text(json.dumps(modality))
    (meta / "tasks.jsonl").write_text('{"task_index": 0, "task": "task"}\n')
    (meta / "stats.json").write_text('{"do_not_copy":true}')
    (meta / "relative_stats.json").write_text("{}")
    sources = []
    for idx in range(3):
        count = 17 + idx
        data = np.full((count, 26), [0.1, 99, 0.3][idx], dtype=np.float32)
        table = pa.table({"observation.state": list(data), "action": list(data + 1),
                          "episode_index": [idx] * count, "index": range(count)})
        part = directory / info["data_path"].format(episode_chunk=idx // 2, episode_index=idx)
        part.parent.mkdir(exist_ok=True, parents=True)
        pq.write_table(table, part)
        for key in CAMERA_KEYS:
            path = directory / info["video_path"].format(video_key=image_key(key), episode_index=idx)
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(str(idx).encode())
        for name, values in (("episodes", {"length": count}), ("episodes_stats", {"stats": {}})):
            with (meta / f"{name}.jsonl").open("a") as stream:
                stream.write(json.dumps({"episode_index": idx, **values}) + "\n")
        sources.append({"episode_index": idx, "clip_id": f"E{idx}", "bag_sha256": str(idx),
                        "original_bag_sha256": "same" if idx < 2 else "different",
                        "original_bag_time_range_s": [3 * idx, 3 * idx + 1]})
    (meta / "kuavo_source.json").write_text(json.dumps({"episodes": sources, "task": "task"}))


class ExperimentTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.original = self.root / "original"
        self.train = self.root / "train"
        dataset(self.original)

    def test_stats_and_mapping(self):
        old = self.root / "train.part"
        old.mkdir()
        marker = old / "important"
        marker.write_text("保留")
        make_holdout(self.original, self.train, [1])
        self.assertEqual(marker.read_text(), "保留")
        validate_dataset(self.train)
        meta = self.train / "meta"
        stats = json.loads((meta / "stats.json").read_text())
        self.assertNotIn("do_not_copy", stats)
        self.assertAlmostEqual(stats["action"]["mean"][0], (17 * 1.1 + 19 * 1.3) / 36)
        self.assertEqual(stats["index"]["max"], [35])
        self.assertEqual(stats["episode_index"]["max"], [1])
        self.assertEqual(stats["action"]["count"], [36])
        self.assertFalse((meta / "relative_stats.json").exists())
        source = json.loads((meta / "kuavo_source.json").read_text())
        self.assertEqual(source["episodes"][1]["source_episode_index"], 2)
        self.assertEqual(source["holdout"]["clips"], ["E1"])
        self.assertEqual([x["name"] for x in list_candidates(self.root)], ["original", "train"])

    def test_failures_do_not_publish(self):
        with patch("pipeline.gr00t.make_holdout.shutil.copy2", side_effect=OSError("中断")):
            with self.assertRaises(OSError):
                make_holdout(self.original, self.train, [1])
        self.assertEqual(list(self.root.iterdir()), [self.original])
        for bad in ([], [0, 1, 2], [99]):
            with self.assertRaises(ValueError):
                make_holdout(self.original, self.train, bad)

    def test_concurrent(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(make_holdout, self.original, self.train, [1]) for _ in range(2)]
        self.assertEqual(sum(j.exception() is None for j in jobs), 1)
        validate_dataset(self.train)
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_web_subset_returns_counts_without_touching_source(self):
        cfg = {"datasets_path": self.root}
        body = {"source": "original", "name": "train", "holdout": [2, 0]}
        before = {p: p.read_bytes() for p in self.original.rglob("*") if p.is_file()}
        self.assertEqual(create_subset(cfg, body), {"name": "train", "episodes": 1, "frames": 18, "holdout": [0, 2]})
        validate_dataset(self.train)
        self.assertEqual(before, {p: p.read_bytes() for p in self.original.rglob("*") if p.is_file()})
        with self.assertRaisesRegex(ValueError, "已存在"):
            create_subset(cfg, body)
        self.assertFalse((self.train / "meta/relative_stats.json").exists())
        self.assertEqual(json.loads((self.train / "meta/stats.json").read_text())["action"]["count"], [18])

    def test_web_subset_refuses_ambiguous_or_outside_paths(self):
        cfg = {"datasets_path": self.root}
        body = {"source": "original", "name": "train", "holdout": [1]}
        (self.root / "occupied").mkdir()
        (self.root / "broken").symlink_to(self.root / "missing")
        (self.root / "alias").symlink_to(self.original)
        for field, values in (
                ("holdout", [[], [1, 1], [False], [1.0], [0, 1, 2], [3], [-1], ["1"], "1", None]),
                ("source", ["../original", "alias", str(self.original), ".hidden", "missing", "original/"]),
                ("name", ["../out", ".hidden", "/tmp/test", "original", "occupied", "broken", "a" * 65])):
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    create_subset(cfg, {**body, field: value})
        self.assertNotIn("alias", {item["name"] for item in list_candidates(self.root)})
        self.assertTrue((self.root / "broken").is_symlink())
        self.assertFalse(any((self.root / "occupied").iterdir()))
        for relative in ("meta/info.json", "data/0", "videos"):
            path = self.original / relative
            moved = path.with_suffix(".local")
            path.rename(moved)
            path.symlink_to(moved)
            with self.assertRaisesRegex(ValueError, "符号链接"):
                create_subset(cfg, body)
            path.unlink()
            moved.rename(path)
        info_file = self.original / "meta/info.json"
        info = json.loads(info_file.read_text())
        for field in ("data_path", "video_path"):
            info_file.write_text(json.dumps({**info, field: "../outside"}))
            with self.assertRaisesRegex(ValueError, "越界"):
                create_subset(cfg, body)
        self.assertFalse(self.train.exists())
        self.assertFalse(any(p.name.startswith(".train-") for p in self.root.iterdir()))

    def test_web_subset_concurrency_and_atomic_failure(self):
        cfg = {"datasets_path": self.root}
        body = {"source": "original", "name": "train", "holdout": [0]}
        with patch("pipeline.gr00t.make_holdout.shutil.copy2", side_effect=OSError("中断")):
            with self.assertRaisesRegex(ValueError, "无法生成"):
                create_subset(cfg, body)
        self.assertEqual(list(self.root.iterdir()), [self.original])
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(create_subset, cfg, body) for _ in range(2)]
        self.assertEqual(sum(j.exception() is None for j in jobs), 1)
        self.assertEqual(sum(isinstance(j.exception(), ValueError) for j in jobs), 1)
        validate_dataset(self.train)
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_nested_holdout_preserves_original_episode(self):
        (self.original / "meta/kuavo_source.json").unlink()
        make_holdout(self.original, self.train, [0])
        make_holdout(self.train, self.root / "nested", [0])
        result = build_manifest(self.root, ["nested"], ["original"], ["0:2"], strict=False)
        row = result["train"][0]
        self.assertEqual((row["source_dataset"], row["source_episode"]), ("original", 2))
        self.assertIn("重复", "".join(result["errors"]))
        self.assertEqual(result["datasets"]["nested"]["task"], "task")

    def test_task_tables_and_individual_reviews(self):
        path = self.original / "meta/kuavo_source.json"
        prov = json.loads(path.read_text())
        prov["episodes"][0].update(outcome="failure", annotations={"failure_reason": "掉落"},
                                   action_sources={"arm": "verified_l2_target", "hand": "next_frame:/dexhand/state"})
        prov["episodes"][1].update(outcome="success", review_scope="clip", recording_outcome="failure",
                                   recording_failure_reason="抓空")
        prov["episodes"][2].update(outcome="unreviewed")
        path.write_text(json.dumps(prov))
        make_holdout(self.original, self.train, [2])
        args = (self.root, ["train"], ["original"], ["0:2"])
        result = build_manifest(*args)
        warnings = "".join(result["warnings"])
        for message in ("已标为失败", "尚未复核", "灵巧手动作使用反馈", "动作来源未知", "片段复核成功"):
            self.assertIn(message, warnings)
        self.assertEqual(result["train"][0]["failure_reason"], "掉落")
        self.assertEqual(result["train"][1]["recording_failure_reason"], "抓空")
        self.assertEqual(result["evaluation"][0]["outcome"], "unreviewed")
        for filename, key, value in (("tasks.jsonl", "task", "different"), ("episodes.jsonl", "tasks", ["other"])):
            table = self.train / "meta" / filename
            original = table.read_text()
            entries = [json.loads(line) for line in original.splitlines()]
            entries[0][key] = value
            table.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
            self.assertIn("任务文本不一致", "".join(build_manifest(*args, strict=False)["errors"]))
            with self.assertRaisesRegex(ValueError, "任务文本不一致"):
                build_manifest(*args)
            table.write_text(original)

    def test_strict_and_preview(self):
        make_holdout(self.original, self.train, [1])
        args = (self.root, ["train"], ["original"])
        result = build_manifest(*args, episodes=["0:1", "0:9"], strict=False)
        self.assertTrue(result["errors"])
        self.assertEqual(result["matched"], ["0:1"])
        self.assertEqual(result["missing"], ["0:9"])
        self.assertEqual(result["evaluation"][0]["source_overlap"], ["E0"])
        with self.assertRaisesRegex(ValueError, "同源"):
            build_manifest(*args, episodes=["0:1"])
        with self.assertRaisesRegex(ValueError, "重复"):
            build_manifest(*args, episodes=["0:0"], allow_shared_source=True)
        result = build_manifest(*args, episodes=["0:1"], allow_shared_source=True)
        self.assertTrue(result["warnings"])
        self.assertFalse(result["errors"])
        with self.assertRaisesRegex(ValueError, "路径|名称|元数据"):
            build_manifest(self.root, ["../train"], ["original"])
        for bad in (["1"], ["0:2", "0:2"], [], ["-1:4"]):
            with self.assertRaises(ValueError):
                select_episodes(bad, ["0:2"])

    def test_mutation_detected(self):
        make_holdout(self.original, self.train, [2])
        result = build_manifest(self.root, ["train"], ["original"], episodes=["0:2"])
        fn = self.root / "exp.json"
        fn.write_text(json.dumps(result))
        self.assertEqual(load_manifest(fn, self.root), result)
        (self.train / "meta/stats.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "不一致"):
            load_manifest(fn, self.root)
