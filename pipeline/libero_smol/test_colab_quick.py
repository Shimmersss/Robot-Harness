"""L4 一键任务的本地流程测试，不连接 Colab 或发起浏览器、SSH 请求。"""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pipeline.libero_smol import colab_job as job


IDLE = "[colab] No active sessions found on server.\n"
ACTIVE = "[colab] test | Hardware: L4 | Shape: Standard | Variant: GPU\n"


def meter(active):
    return f"Current balance: 20.00 compute units\nUsage rate: {active:.2f}/hr\nActive assignments: {active}\n"


class QuickTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.out = self.root/"output"
        self.log = self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(StringIO()))
        self.browser = Mock()
        self.enterContext(patch.dict(sys.modules, {
            "pipeline.libero_smol.colab_shortcut": SimpleNamespace(open_web=self.browser)
        }))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("禁止启动外部进程")))
        self.command = self.enterContext(patch.object(subprocess, "run", side_effect=AssertionError("未预期的命令")))

    def options(self, *args):
        return job.parse_args(["--out", str(self.out), "--one-click", *args])

    def test_fixed_plan_and_normal_defaults(self):
        ordinary = job.parse_args(["--out", str(self.out)])
        self.assertFalse(ordinary.one_click)
        self.assertEqual((ordinary.gpu, ordinary.steps, ordinary.resume_every), ("T4", 1200, 400))
        opts = self.options("--resume")
        self.assertEqual((opts.gpu, opts.steps, opts.batch, opts.resume_every), ("L4", 200, 12, 100))
        self.assertTrue(opts.drive and opts.resume)
        for conflict in ("--no-drive", "--verify-only", "--steps 201", "--gpu CPU", "--gpu T4",
                         "--batch 1", "--resume-every 1", "--validation-windows 1", "--stop-after 1",
                         "--prepare-only", "--model-source compare"):
            with self.subTest(conflict=conflict), self.assertRaises(SystemExit):
                self.options(*conflict.split())
        self.command.assert_not_called()

    def test_existing_or_unknown_session_never_touched(self):
        for i, (count, sessions) in enumerate(((1, ACTIVE), (1, IDLE), (0, ACTIVE), (0, ""))):
            self.out = self.root/str(i)
            with self.subTest(i=i), patch.object(job, "cli", side_effect=[meter(count), sessions]) as cli:
                with self.assertRaisesRegex(RuntimeError, "不会接管"):
                    job.run(self.options())
                self.assertEqual([c.args for c in cli.call_args_list], [("usage",), ("sessions",)])
        self.browser.assert_not_called()

    def test_only_explicit_unavailable_opens_web_after_recheck(self):
        for i, reason in enumerate(("HTTP 503", "Allocation refused", "Backend rejected accelerator 'L4'")):
            self.out = self.root/str(i)
            self.command.reset_mock()
            self.browser.reset_mock()
            self.command.side_effect = [
                subprocess.CompletedProcess([], 0, meter(0), ""),
                subprocess.CompletedProcess([], 0, IDLE, ""),
                subprocess.CompletedProcess([], 1, "", reason + " private-url"),
                subprocess.CompletedProcess([], 0, IDLE, ""),
                subprocess.CompletedProcess([], 0, meter(0), ""),
            ]
            with self.subTest(reason=reason), self.assertRaisesRegex(RuntimeError, "本机训练未完成"):
                job.run(self.options(*(["--resume"] if i else [])))
            self.browser.assert_called_once_with(resume=bool(i))
            actions = [c.args[0] for c in self.command.call_args_list]
            self.assertEqual([a[1] for a in actions], ["usage", "sessions", "new", "sessions", "usage"])
            self.assertEqual(actions[2][-2:], ["--gpu", "L4"])
            self.assertEqual(self.command.call_args_list[2].kwargs["env"]["COLAB_CLI_ASSIGN_RETRIES"], "0")
            self.assertNotIn("private-url", self.log.getvalue())
            self.assertTrue(json.loads((self.out/"colab.json").read_bytes())["web_fallback"])

    def test_no_fallback_on_uncertain_allocation(self):
        for i, tail in enumerate((
            [RuntimeError("auth"), IDLE],
            [subprocess.TimeoutExpired("new", 5), IDLE],
            [job.AllocationUnavailableError(), ACTIVE, meter(1)],
            [job.AllocationUnavailableError(), IDLE, meter(1)],
            [job.AllocationUnavailableError(), "", meter(0)],
        )):
            self.out = self.root/str(i)
            with self.subTest(i=i), patch.object(job, "cli", side_effect=[meter(0), IDLE, *tail]) as cli:
                with self.assertRaises((RuntimeError, subprocess.TimeoutExpired)):
                    job.run(self.options())
                self.assertNotIn("stop", [c.args[0] for c in cli.call_args_list])
        self.browser.assert_not_called()

    def test_ordinary_allocation_refusal_never_opens_web(self):
        opts = job.parse_args(["--out", str(self.out), "--gpu", "L4"])
        with patch.object(job, "cli", side_effect=[meter(0), IDLE, job.AllocationUnavailableError(), IDLE]) as cli:
            with self.assertRaises(job.AllocationUnavailableError):
                job.run(opts)
        self.assertEqual(cli.call_args_list[2].args, ("new", "-s", "colab", "--gpu", "L4"))
        self.browser.assert_not_called()

    def test_cancel_reclaims_only_its_own_assignment(self):
        own = ACTIVE.replace("[colab]", "[kuavo-l4-fixture]")
        with (patch.object(job.secrets, "token_hex", return_value="fixture"),
              patch.object(job, "cli", side_effect=[meter(0), IDLE, SystemExit(130), own+ACTIVE, ""]) as cli):
            with self.assertRaises(SystemExit):
                job.run(self.options())
            self.assertEqual(cli.call_args_list[-1].args, ("stop", "-s", "kuavo-l4-fixture"))
        self.browser.assert_not_called()

    def test_wrong_hardware_is_released_before_authorization(self):
        for i, result in enumerate((b"NVIDIA A100\n", b"NVIDIA L4\nNVIDIA L4\n", b"")):
            self.out = self.root/str(i)
            self.command.side_effect = [subprocess.CompletedProcess([], 0, result)]
            with (self.subTest(result=result), patch.object(job, "mount_drive") as mount,
                  patch.object(job, "cli", side_effect=[meter(0), IDLE, "", meter(1), "", meter(0)]) as cli):
                with self.assertRaisesRegex(RuntimeError, "单卡 L4"):
                    job.run(self.options())
                self.assertIn("nvidia-smi", self.command.call_args.args[0][-1])
                mount.assert_not_called()
                calls = [c.args for c in cli.call_args_list]
                self.assertNotEqual(calls[2][2], "colab")
                self.assertEqual(calls[4], ("stop", "-s", calls[2][2]))
        self.browser.assert_not_called()

    def test_validated_l4_mounts_only_its_own_session(self):
        self.command.side_effect = [subprocess.CompletedProcess([], 0, b"NVIDIA L4\n"),
                                    subprocess.CompletedProcess([], 0, b"")]
        with (patch.object(job, "mount_drive") as mount, patch.object(job, "flush_drive") as flush,
              patch.object(job, "upload", side_effect=RuntimeError("interrupt")),
              patch.object(job, "cli", side_effect=[meter(0), IDLE, "", meter(1), "", meter(0)]) as cli):
            with self.assertRaisesRegex(RuntimeError, "interrupt"):
                job.run(self.options())
            session = cli.call_args_list[2].args[2]
            mount.assert_called_once_with(session)
            flush.assert_called_once_with(session)
            self.assertEqual(cli.call_args_list[4].args, ("stop", "-s", session))
            self.browser.assert_not_called()
