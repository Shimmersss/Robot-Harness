"""在 CPU 上跑真实的 AdamW 更新，核对中断前后的参数、损失及抽样序列。"""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import torch

from pipeline.libero_smol import train


class SmallPolicy(torch.nn.Module):
    """仅用于单测，覆盖冻结权重、可训练参数、跨步缓冲区及多个随机源。"""

    def __init__(self):
        super().__init__()
        self.config = SimpleNamespace(device="cpu", max_action_dim=7)
        self.fixed = torch.nn.Linear(8, 8).requires_grad_(False)
        self.head = torch.nn.Linear(8, 7)
        self.register_buffer("count", torch.tensor(0))

    def forward(self, batch):
        if not self.training:
            raise RuntimeError("恢复后没有切换到训练模式")
        self.count.add_(1)
        x = self.fixed(batch["observation.state"])
        noise = torch.randn_like(x) * (np.random.uniform() + random.random())
        pred = self.head(x + noise) + .01 * self.count
        return (pred - batch["action"][:, 0]).square().mean(), None

    def reset(self):
        pass

    def predict_action_chunk(self, batch, noise):
        return self.head(self.fixed(batch["observation.state"]))[:, None] + noise

    def save_pretrained(self, folder):
        folder.mkdir()
        torch.save(self.state_dict(), folder/"weights.pt")


def inputs(policy, stats, main, wrist, state):
    return {"observation.state": torch.tensor(state)}


class ResumeTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root/"summary.json").write_text("{}")
        generator = np.random.default_rng(10)
        stats = dict(ids=dict(train=[0, 1], val=[2]), action=dict(mean=[0.]*7, std=[1.]*7))
        self.data = (np.zeros((3, 188, 2)), generator.random((3, 188, 8), dtype=np.float32),
                     generator.random((3, 188, 7), dtype=np.float32), stats)

    def fit(self, name, *options):
        out = self.root/name
        argv = ["train.py", "--data", str(self.root), "--out", str(out),
                "--device", "cpu", "--steps", "6", "--batch", "2", "--eval-every", "3",
                "--resume-dir", str(self.root/"states"), "--resume-every", "5", "--save-final-only",
                "--validation-windows", "1", *map(str, options)]
        log = StringIO()
        with (patch.object(sys, "argv", argv), patch.object(train, "episodes", return_value=self.data),
              patch.object(train, "load_policy", side_effect=lambda *_: SmallPolicy().eval()),
              patch.object(train, "batch_inputs", inputs), redirect_stdout(log)):
            train.main()
        records = [json.loads(line) for line in log.getvalue().splitlines() if line.startswith("{")]
        return out, records

    def test_resumed_training_matches_uninterrupted(self):
        path = self.root/"states/latest.pt"
        full, _ = self.fit("full")
        reference = torch.load(path, weights_only=True)
        self.assertEqual(reference["step"], 6)
        for step in (2, 3):
            with self.subTest(step=step):
                _, logs = self.fit(f"prefix-{step}", "--stop-after", step)
                self.assertEqual(logs[-1]["saved_step"], step)
                self.assertEqual(logs[-1]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                end, records = self.fit(f"rest-{step}", "--resume-state", path)
                self.assertEqual(records[0], dict(resumed_step=step, optimizer_states=2))
                self.assertTrue(all(r["step"] > step for r in records if "step" in r))
                actual = torch.load(path, weights_only=True)
                for key in ("sampling_rng", "python_rng", "numpy_rng"):
                    self.assertEqual(actual[key], reference[key])
                for key in ("tensors", "optimizer", "torch_rng"):
                    torch.testing.assert_close(actual[key], reference[key], rtol=0, atol=0)
                rows = [json.loads(line) for line in actual["metrics"].splitlines()]
                self.assertEqual([r["validation"]["windows"] for r in rows if "validation" in r], [1]*3)
                self.assertEqual([r["step"] for r in rows], [0, 1, 3, 6, 6])
                for row, ref in zip(rows, reference["metrics"].splitlines(), strict=True):
                    expected = json.loads(ref)
                    row.pop("elapsed_s")
                    expected.pop("elapsed_s")
                    self.assertEqual(row, expected)
                for i in (0, 3, 6):
                    with np.load(end/f"eval-{i}.npz") as got, np.load(full/f"eval-{i}.npz") as saved:
                        np.testing.assert_array_equal(got["pred"], saved["pred"])
        copied, records = self.fit("re-export", "--resume-state", path)
        self.assertEqual(records, [dict(resumed_step=6, optimizer_states=2)])
        torch.testing.assert_close(torch.load(copied/"step-6/weights.pt", weights_only=True),
                                   torch.load(full/"step-6/weights.pt", weights_only=True), rtol=0, atol=0)

    def test_contract_and_atomic_replacement(self):
        self.fit("prefix", "--stop-after", 2)
        path = self.root/"states/latest.pt"
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            self.fit("changed-steps", "--resume-state", path, "--steps", 7)
        (self.root/"summary.json").write_text('{"changed":true}')
        with self.assertRaises(ValueError):
            self.fit("changed-data", "--resume-state", path)
        with patch.object(torch, "save", side_effect=OSError("测试断写")), self.assertRaises(OSError):
            self.fit("write-error", "--stop-after", 1)
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
