"""本地归档读写与恢复校验，使用临时目录，不占用云端实例。"""
from contextlib import chdir, redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from pipeline.libero_smol import drive_cache as cache


class DriveCacheTest(unittest.TestCase):
    def test_archive_old_time_and_untrusted_names(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            f = root/"data"
            f.write_bytes(b"train")
            os.utime(f, (0, 0))
            dest = root/"cache"/"pack.zip"
            cache.archive(dest, {"data": f})
            f.unlink()
            with zipfile.ZipFile(dest, "a") as z:
                z.writestr("../not-data", "skip")
            cache.restore(dest, {"data": f})
            self.assertEqual(f.read_bytes(), b"train")
            self.assertFalse((root/"not-data").exists())
            with self.assertRaises(FileNotFoundError):
                cache.archive(dest, {"incomplete": root/"missing"})
            cache.restore(dest, {"data": f})
            self.assertEqual(f.read_bytes(), b"train")

    def test_model_offline_hit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            model = root/"weight"
            model.write_bytes(b"content")
            dest = root/"models.zip"
            cache.archive(dest, {"test/base/model.safetensors": model})
            sha = hashlib.sha256(model.read_bytes()).hexdigest()
            specs = {"test/base": ("revision", sha, ["model.safetensors"])}
            with patch.dict(os.environ, HF_HOME=str(root)), patch.object(cache, "MODELS", specs), \
                    patch.object(cache, "WEIGHTS", dest):
                cache.prepare_models(True)
                base = root/"hub/models--test--base"
                self.assertEqual((base/"refs/main").read_text(), "revision")
                self.assertEqual((base/"snapshots/revision/model.safetensors").read_bytes(), b"content")

    def test_unmounted(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(cache, "DRIVE", Path(folder)):
            with self.assertRaises(RuntimeError):
                cache.mounted()

    def test_plan_key(self):
        paths = {cache.resume_dir(*plan) for plan in [(2, 1, 1), (2, 1, 0), (2, 2, 1), (3, 1, 1)]}
        self.assertEqual(len(paths), 4)


class CacheSelectionTest(unittest.TestCase):
    """在临时目录实测两个独立归档的完整性、选择逻辑与失败恢复。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(self.root))
        self.log = self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.dict(os.environ, SMOL_CACHE_ROOT=str(self.root/"local"),
                                     SMOL_MODEL_SOURCE="auto", HF_HOME=str(self.root/"hf")))
        self.weights = self.root/"drive/models/test.zip"
        self.input = self.root/"source"
        self.input.write_bytes(b"test weight")
        self.config = self.root/"config.json"
        self.config.write_text('{"id":1}')
        self.sources = {"test/base/model.safetensors": self.input, "test/base/config.json": self.config}
        specs = {"test/base": ("pinned", cache.digest(self.input), ["model.safetensors", "config.json"])}
        self.enterContext(patch.multiple(cache, MODELS=specs, WEIGHTS=self.weights))
        self.fetch = self.enterContext(patch.object(cache, "fetch_models", side_effect=self.download))

    def download(self, files, temp):
        for key, path in files.items():
            self.assertTrue(path.is_relative_to(temp))
            self.assertFalse(path.exists())
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.sources[key].read_bytes())

    def test_auto_starts_from_drive_then_local_without_network(self):
        cache.archive(self.weights, self.sources)
        first = cache.prepare_models(True)
        self.assertEqual((first["model_cache"], first["model_source"]), ("hit", "drive"))
        self.assertNotIn("hf_model_s", first)
        self.assertFalse(cache.history())
        self.assertEqual(cache.prepare_models(True)["model_source"], "local")
        cache.model_files()["test/base/config.json"].unlink()
        self.assertEqual(cache.prepare_models(True)["model_source"], "drive")
        cache.model_files()["test/base/model.safetensors"].write_bytes(b"bad")
        self.assertEqual(cache.prepare_models(True)["model_source"], "drive")
        del os.environ["SMOL_CACHE_ROOT"]
        self.assertEqual(cache.prepare_models(True)["model_source"], "drive")
        self.fetch.assert_not_called()

    def test_comparison_requires_two_cold_copies_and_records_both_times(self):
        cache.archive(self.weights, self.sources)
        cache.prepare_models(True)
        os.environ["SMOL_MODEL_SOURCE"] = "compare"
        with patch.object(cache, "restore", wraps=cache.restore) as restore:
            result = cache.prepare_models(True)
        restore.assert_called_once()
        self.fetch.assert_called_once()
        self.assertNotEqual(restore.call_args.args[1], self.fetch.call_args.args[0])
        times = cache.history()
        for key in ("drive_model_s", "hf_model_s"):
            self.assertEqual(times[key], result[key])
            self.assertGreater(times[key], 0)
        self.assertEqual(result["model_source"], cache.faster(times))
        self.assertGreaterEqual(result["model_s"]+.0001, sum(times.values()))
        os.environ["SMOL_MODEL_SOURCE"] = "auto"
        self.assertEqual(cache.prepare_models(True)["model_source"], "local")
        self.fetch.assert_called_once()

    def test_missing_drive_is_populated_and_compared_once(self):
        os.environ["SMOL_MODEL_SOURCE"] = "compare"
        cache.prepare_models(True)
        self.assertTrue(cache.history())
        self.fetch.assert_called_once()
        with self.assertRaises(ValueError):
            cache.prepare_models(False)
        os.environ["SMOL_MODEL_SOURCE"] = "drive"
        self.assertEqual(cache.prepare_models(True)["model_source"], "drive")

    def test_cold_auto_follows_history_and_switches_on_download_error(self):
        cache.archive(self.weights, self.sources)
        cache.save_history(dict(hf_model_s=10, drive_model_s=20))
        result = cache.prepare_models(True)
        self.assertEqual((result["model_cache"], result["model_source"]), ("miss", "hf"))
        del os.environ["SMOL_CACHE_ROOT"]
        self.fetch.side_effect = TimeoutError("not for logs")
        self.assertEqual(cache.prepare_models(True)["model_source"], "drive")
        self.assertEqual(self.fetch.call_count, 2)
        self.assertNotIn("not for logs", self.log.getvalue())
        self.weights.with_suffix(".timing.json").write_text('{"model_key":"other"}')
        self.assertEqual(cache.prepare_models(True)["model_source"], "drive")
        self.assertEqual(self.fetch.call_count, 2)

    def test_bad_drive_falls_back_and_is_repaired(self):
        self.input.write_bytes(b"corrupted")
        cache.archive(self.weights, self.sources)
        self.input.write_bytes(b"test weight")
        self.assertEqual(cache.prepare_models(True)["model_source"], "hf")
        os.environ["SMOL_MODEL_SOURCE"] = "drive"
        self.assertEqual(cache.prepare_models(True)["model_source"], "drive")
        self.fetch.assert_called_once()

    def test_failed_compare_does_not_publish_bad_result(self):
        cache.archive(self.weights, self.sources)
        cache.prepare_models(True)
        self.input.write_bytes(b"corrupt download")
        os.environ["SMOL_MODEL_SOURCE"] = "compare"
        with self.assertRaises(ValueError):
            cache.prepare_models(True)
        self.assertEqual(cache.history(), {})
        cache.verify_models(cache.model_files())

    def test_dataset_miss_local_drive_then_corruption(self):
        files = cache.dataset_files()
        Path("packed").mkdir()
        rows = []
        for name, path in files.items():
            if name.endswith(".npz"):
                path.write_bytes(name.encode())
                rows.append(dict(filename=name, sha256=cache.digest(path)))
        files["summary.json"].write_text(json.dumps(dict(episodes=rows)))
        self.enterContext(patch.multiple(cache, MANIFEST=cache.digest(files["summary.json"]),
                                         DATASET=self.root/"drive/datasets/a.zip"))
        self.enterContext(patch.object(cache, "mounted"))
        marker = Path("dataset-hit")
        marker.touch()
        self.assertEqual(cache.stage_data()["dataset_cache"], "miss")
        self.assertFalse(marker.exists())
        cache.prepare_data(True)
        self.assertEqual(cache.stage_data()["dataset_source"], "local")
        self.assertTrue(marker.is_file())
        cache.dataset_cache().write_bytes(b"damaged")
        self.assertEqual(cache.stage_data()["dataset_source"], "drive")
        cache.prepare_data(True)
        self.assertEqual(cache.stage_data(False)["dataset_source"], "local")
        self.assertEqual(json.loads(self.log.getvalue().splitlines()[-1])["dataset_cache"], "hit")
