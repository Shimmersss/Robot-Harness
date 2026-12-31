"""在临时目录执行笔记本中的提取与参数逻辑，不申请实例或挂载网盘。"""
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from pipeline.libero_smol import colab_notebook as nb


class NotebookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def notebook(self, *args, **kwargs):
        raw = nb.build_notebook(*args, **kwargs)
        self.assertNotIn(str(Path.home()).encode(), raw)
        book = json.loads(raw)
        self.assertEqual(book["nbformat"], 4)
        self.assertEqual([c["cell_type"] for c in book["cells"]], ["markdown", "code"])
        self.assertEqual(book["cells"][-1]["outputs"], [])
        tree = ast.parse("".join(book["cells"][-1]["source"]))
        last = tree.body.pop().value
        self.assertEqual(last.func.id, "_run")
        namespace = {}
        exec(compile(tree, "notebook", "exec"), namespace)
        self.assertTrue(namespace["auto_release"])
        self.assertFalse(namespace["prepare_only"])
        return book, namespace, [ast.literal_eval(arg) for arg in last.args[:-2]]

    def test_unpack_scripts(self):
        with patch.object(nb.colab_job, "inputs", side_effect=AssertionError):
            book, code, args = self.notebook("L4", 200, 12, True, True, 20, True)
        self.assertEqual(book["metadata"]["colab"]["gpuType"], "L4")
        self.assertEqual(args[1], ["bash", "colab_train.sh", "200", "12", "cuda", "drive", "resume", "20", "0", "1"])
        code["_unpack_scripts"](self.root, args[2], args[3])
        self.assertEqual({p.name for p in self.root.iterdir()}, set(nb.colab_job.SCRIPTS))
        for script in nb.colab_job.SCRIPTS:
            self.assertEqual((self.root / script).read_bytes(), (nb.colab_job.HERE / script).read_bytes())
        args[3]["train.py"] = "invalid"
        with self.assertRaises(ValueError):
            code["_unpack_scripts"](self.root, args[2], args[3])

    def test_options(self):
        book, _, args = self.notebook("CPU", 2, 1, drive=False)
        self.assertNotIn("accelerator", book["metadata"])
        self.assertEqual(args[1][4:], ["cpu", "local", "fresh", "400", "0", "0"])
        for params in [dict(gpu="T4"), dict(steps=0), dict(batch=True), dict(quick="false"),
                       dict(resume_every=0), dict(drive=False, resume=True), dict(gpu="L4; exit")]:
            with self.subTest(params=params), self.assertRaises(ValueError):
                nb.build_notebook(**(dict(gpu="L4", steps=2, batch=1) | params))

    def test_hardware(self):
        with patch.object(nb.shutil, "which", return_value="nvidia-smi"), patch.object(nb.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "NVIDIA L4, 23034 MiB")
            nb._check_hardware("L4")
            with self.assertRaises(RuntimeError):
                nb._check_hardware("CPU")
            run.return_value.stdout = "Tesla T4, 15360 MiB"
            with self.assertRaises(RuntimeError):
                nb._check_hardware("L4")
        with patch.object(nb.shutil, "which", return_value=None), patch.dict(os.environ, COLAB_GPU="1"):
            with self.assertRaises(RuntimeError):
                nb._check_hardware("CPU")

    def test_upload_and_whitelist(self):
        src = self.root / "data"
        src.mkdir()
        sha = hashlib.sha256(b"frames").hexdigest()
        for i in range(36):
            (src / f"ep_{i:03d}.npz").write_bytes(b"frames")
        manifest = json.dumps({"episodes": [{"sha256": sha}] * 36}).encode()
        (src / "summary.json").write_bytes(manifest)
        (src / "other").write_bytes(b"ignore")
        checksum = hashlib.sha256(manifest).hexdigest()
        archive = self.root / "data.zip"
        with patch.multiple(nb.colab_job, DATA=src, MANIFEST=checksum):
            nb.dataset_zip(archive)
            with self.assertRaises(FileExistsError):
                nb.dataset_zip(archive)
            _, code, _ = self.notebook("CPU", 2, 1)
        code["_unpack_data"](self.root, archive, checksum)
        self.assertEqual(len(list((self.root / "packed").iterdir())), 37)
        self.assertEqual((self.root / "packed/ep_035.npz").read_bytes(), b"frames")
        with zipfile.ZipFile(archive) as z:
            files = {name: z.read(name) for name in z.namelist()}
        for key, blob in [("packed/ep_035.npz", b"changed"), ("packed/summary.json", b"bad"),
                          ("packed/ep_001.npz", bytes(3 << 20)), ("../outside", b"bad")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                archive.write_bytes(nb._pack({**files, key: blob}.items()))
                code["_unpack_data"](self.root, archive, checksum)
        self.assertEqual((self.root / "packed/ep_035.npz").read_bytes(), b"frames")
        self.assertFalse((self.root / "outside").exists())

    def test_sync_and_release_when_training_fails(self):
        events = []
        fake = SimpleNamespace(
            drive=SimpleNamespace(mount=lambda _: events.append("mount"),
                                  flush_and_unmount=lambda **kw: events.append("flush")),
            runtime=SimpleNamespace(unassign=lambda: events.append("release")), files=None)
        _, code, args = self.notebook("CPU", 2, 1)
        code["_check_hardware"] = lambda gpu: None
        with patch.dict(sys.modules, {"google.colab": fake}), \
                patch.object(tempfile, "mkdtemp", return_value=str(self.root)), \
                patch.object(subprocess, "check_output", return_value='{"dataset_cache":"hit"}') as probe, \
                patch.object(subprocess, "run", side_effect=RuntimeError("训练中断")) as run:
            with self.assertRaisesRegex(RuntimeError, "训练中断"):
                code["_run"](*args, False, True)
        self.assertEqual(probe.call_args.args[0], ["python3", "drive_cache.py", "probe"])
        self.assertEqual(run.call_args.kwargs["env"]["CUDA_VISIBLE_DEVICES"], "")
        self.assertEqual(events, ["mount", "flush", "release"])

    def test_keep_cpu_cache_for_reuse(self):
        fake = SimpleNamespace(drive=None, files=None, runtime=None)
        _, code, args = self.notebook("CPU", 2, 1, drive=False)
        code["_check_hardware"] = lambda gpu: None
        with patch.dict(sys.modules, {"google.colab": fake}), \
                patch.object(tempfile, "mkdtemp", return_value=str(self.root)), \
                patch.object(subprocess, "check_output", return_value='{"dataset_cache":"hit"}') as probe, \
                patch.object(subprocess, "run") as run:
            code["_run"](*args, True, False)
        self.assertEqual(probe.call_args.args[0][-1], "local")
        self.assertEqual(run.call_args.kwargs["env"]["SMOL_PREPARE_ONLY"], "1")
        self.assertEqual(run.call_args.kwargs["env"]["SMOL_CACHE_ROOT"], "/content/.kuavo-smol-cache")
        self.assertFalse((self.root / "input.zip").exists())

    def test_metrics_excludes_weights_and_temporary_files(self):
        output = []
        result = self.root / "result"
        result.mkdir()
        for name in ("stats.json", "metrics.jsonl", "eval-200.npz", "weights.sha256", "model.safetensors", "rgb.u8"):
            (result / name).write_bytes(b"content")
        fake = SimpleNamespace(HTML=str, display=output.append)
        with patch.dict(sys.modules, {"IPython.display": fake}):
            nb._metrics(self.root, self.root / "drive")
        archive = next((self.root / "drive/runs").glob("*.zip"))
        self.assertIn(nb.base64.b64encode(archive.read_bytes()).decode(), output[0])
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(set(z.namelist()), {"stats.json", "metrics.jsonl", "eval-200.npz", "weights.sha256"})

    def test_prepare_only_metrics(self):
        output = []
        (self.root / "setup.json").write_text('{"setup_s": 5.2}')
        fake = SimpleNamespace(HTML=str, display=output.append)
        with patch.dict(sys.modules, {"IPython.display": fake}):
            nb._metrics(self.root, None)
        self.assertIn("download=", output[0])
        with zipfile.ZipFile(next(self.root.glob("*.zip"))) as z:
            self.assertEqual(z.namelist(), ["setup.json"])
            self.assertEqual(json.loads(z.read("setup.json"))["setup_s"], 5.2)
