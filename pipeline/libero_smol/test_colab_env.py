"""用真实小型归档验证缓存读取、回退、分组和跨任务复用。"""

import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlparse

from pipeline.libero_smol import colab_env as env
from pipeline.libero_smol import colab_job as job


class PackageTests(unittest.TestCase):
    def test_parallel_model_download_and_serial_fallback(self):
        hub = SimpleNamespace(snapshot_download=lambda: None)
        for mode, client, parallel in (("auto", hub, True), ("auto", None, False), ("compare", hub, False)):
            with self.subTest(mode=mode, parallel=parallel):
                started = Event()
                ready = Event()

                def install(*args):
                    if parallel:
                        self.assertTrue(started.wait(timeout=3))
                    ready.set()
                    return {"env_source": "drive"}

                def fetch(drive, python):
                    self.assertTrue(drive)
                    self.assertEqual(python, sys.executable if parallel else "env/bin/python")
                    started.set()
                    self.assertTrue(ready.wait(timeout=3))
                    return '{"model_source":"hf"}\n'

                with (
                    patch.dict(os.environ, SMOL_MODEL_SOURCE=mode),
                    patch.dict(sys.modules, {"huggingface_hub": client}),
                    patch.object(env, "ensure", side_effect=install),
                    patch.object(env, "prepare_assets", side_effect=fetch),
                ):
                    self.assertEqual(env.setup(Path("."), "cpu", True), {
                        "env_source": "drive", "model_source": "hf", "parallel_setup": parallel
                    })

    def test_locked_files(self):
        lock = json.loads(env.LOCK.read_text())
        for backend, n in (("cpu", 62), ("cu128", 77)):
            spec = lock["common"] | lock[backend]
            self.assertEqual(len(spec), n)
            self.assertTrue(spec["torch"]["version"].endswith("+" + backend))
            self.assertTrue(spec["torchvision"]["version"].endswith("+" + backend))
            self.assertEqual(
                len(set(env.filename(name, item) for name, item in spec.items())), n
            )
            for name, item in spec.items():
                url = urlparse(item["url"])
                self.assertEqual(url.scheme, "https")
                self.assertIn(
                    url.netloc,
                    ["files.pythonhosted.org", "download-r2.pytorch.org", "github.com"],
                )
                self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
                file = env.filename(name, item)
                self.assertEqual(file, Path(file).name)
                self.assertTrue(file.endswith((".whl", ".zip", ".tar.gz")))
        self.assertNotEqual(env.key(lock["cpu"]), env.key(lock["cu128"]))

    def test_package_roundtrip_and_repair(self):
        with (
            tempfile.TemporaryDirectory() as td,
            patch.object(env.cache, "ROOT", Path(td) / "Drive"),
        ):
            root = Path(td)
            data = b"checked"
            file = root / "test.whl"
            spec = {
                "test": {
                    "url": "https://example.org/test.whl",
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            }

            def save():
                return env.package_group("cpu", spec, root, True)

            with patch.object(
                env.urllib.request, "urlopen", side_effect=lambda *a, **k: BytesIO(data)
            ) as fetch:
                self.assertEqual(save(), "network")
                file.unlink()
                self.assertEqual(save(), "drive")
                self.assertEqual(file.read_bytes(), data)
                self.assertEqual(fetch.call_count, 1)
                archive = next((root / "Drive/packages").glob("*.zip"))
                file.write_bytes(b"corrupt")
                env.cache.archive(archive, {"test.whl": file})
                self.assertEqual(save(), "network")
                self.assertEqual(fetch.call_count, 2)
                self.assertEqual(file.read_bytes(), data)
                self.assertEqual(save(), "drive")
                self.assertEqual(env.package_group("cpu", spec, root, False), "network")
                self.assertEqual(fetch.call_count, 3)
                self.assertEqual(len(list(archive.parent.iterdir())), 1)
            with patch.object(
                env.urllib.request,
                "urlopen",
                side_effect=lambda *a, **k: BytesIO(b"wrong"),
            ):
                with self.assertRaises(ValueError):
                    env.package_group("cpu", spec, root, False)

    def test_bad_or_incomplete_environment(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bin").mkdir()
            (root / "bin/python").symlink_to(sys.executable)
            self.assertFalse(env.valid_environment(root, {}))
            spec = {"smol-missing-local-dist": {"version": "1"}}
            (root / ".ready").write_text(env.key(spec))
            self.assertFalse(env.valid_environment(root, spec))
            self.assertFalse(env.valid_environment(root, {}))

    def test_cli_and_web_bundle(self):
        self.assertEqual(len(job.SCRIPTS), len(set(job.SCRIPTS)))
        for name in job.SCRIPTS:
            self.assertTrue((job.HERE / name).is_file())
        subprocess.run(["bash", "-n", str(job.HERE / "colab_train.sh")], check=True)
        text = subprocess.check_output(
            [sys.executable, str(job.HERE / "colab_job.py"), "--help"], text=True
        )
        for arg in ("--drive", "--no-drive", "--prepare-only", "--model-source"):
            self.assertIn(arg, text)
