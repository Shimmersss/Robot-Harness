"""续跑的两处中断：旧录像回读失败时不得交付，封包中途断开后能从云端恢复。

只用临时目录里的小文件，云盘挂载、GPU 和仿真都用替身。
"""

import importlib
import json
import os
import subprocess
import sys
import unittest
from contextlib import chdir, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

HERE = Path(__file__).resolve().parent
LOCAL = ("evaluate", "finish_cloud", "ingest", "protocol", "restore", "vault")
STUBS = ("actors", "contactmap", "field", "movie", "sft", "torch")


class Interrupted(BaseException):
    """模拟进程被杀，不会被普通的异常处理接住。"""


class CloudCase(unittest.TestCase):
    def setUp(self):
        self.enter(redirect_stdout(StringIO()))
        # 云端脚本按同一目录下的模块名互相导入，这里照样加载，结束后还原。
        paths = [str(HERE), str(HERE.parent / "full_rl"), *sys.path]
        self.enter(patch.object(sys, "path", paths))
        self.enter(patch.dict(sys.modules, {name: MagicMock() for name in STUBS}))
        for name in LOCAL:
            sys.modules.pop(name, None)
        for name in LOCAL:
            setattr(self, name, importlib.import_module(name))
        self.p = self.protocol
        self.root = Path(self.enter(TemporaryDirectory())).resolve()
        self.cloud = self.root / "cloud"
        self.enter(patch.object(os.path, "ismount", return_value=True))
        self.p.write(self.cloud / "inputs/protocol.json", {"name": "test"})
        self.groups = list(self.p.pack_order())
        self.first = self.machine("first")

    def enter(self, context):
        value = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return value

    def machine(self, name):
        """一台新开的云端实例，只带方案和挂载好的云盘。"""
        root = self.root / name
        self.p.write(root / "inputs/protocol.json", {"name": "test"})
        (root / "vault").symlink_to(self.cloud, target_is_directory=True)
        return root

    def keys(self, group):
        return [self.p.key(*tags) for tags in self.p.group_keys(group)]

    def play(self, group, count=40, shift=0, opening=True):
        """写出一包回合和对应日志。count 小于 40 表示中途被杀，shift 让两次结果不同。"""
        if not Path("progress.jsonl").exists():
            self.evaluate.note("start", protocol=self.p.digest("inputs/protocol.json"))
        if opening:
            self.evaluate.note("opening", group=group)
        for i, key in enumerate(self.keys(group)[:count]):
            file = Path("results") / key
            file.parent.mkdir(parents=True, exist_ok=True)
            np.savez(file.with_suffix(".npz"), x=np.array([i]))
            row = dict(steps=100 + shift + i, success=i % 2 == 0, released=i % 4 == 0)
            self.p.write(file.with_suffix(".json"), row | {"movie_sha256": key})
            self.evaluate.note(
                "row",
                group=group,
                key=key,
                n=row["steps"],
                hit=row["success"],
                release=row["released"],
            )

    def seal(self, group, stop_at=None):
        """stop_at 是云盘上的相对路径，写到它时断开。"""
        real = self.vault.stage

        def stage(source, dest):
            if stop_at and Path(dest) == Path("vault") / stop_at:
                raise Interrupted
            return real(source, dest)

        with patch.object(self.vault, "stage", stage):
            if stop_at:
                with self.assertRaises(Interrupted):
                    self.evaluate.seal(group)
            else:
                self.evaluate.seal(group)

    def log_rows(self, path):
        events = [json.loads(line) for line in path.read_text().splitlines()]
        return [e["key"] for e in events if e["event"] == "row"]


class RerunOnSameMachine(CloudCase):
    def restored(self, groups):
        fresh = self.machine("fresh")
        self.restore.run(fresh, self.cloud)
        info = self.p.read(fresh / "restored.json")
        self.assertEqual((info["groups"], info["rows"]), (groups, 40 * len(groups)))
        self.assertEqual(
            self.p.digest(fresh / "progress.jsonl"),
            self.p.digest(self.first / "progress.jsonl"),
        )

    def test_killed_pack_is_run_again(self):
        a, b = self.groups[:2]
        with chdir(self.first):
            self.play(a, count=17, shift=500)
            self.play(a, count=1, shift=700)
            self.play(a)
            self.seal(a)
            self.play(b)
            self.seal(b)
        self.restored([a, b])

    def test_rerun_rows_do_not_hide_a_log_left_behind(self):
        a, b = self.groups[:2]
        with chdir(self.first):
            # 作废的 40 行加上第一包，行数恰好等于两包，但第二包其实还没进总日志。
            self.play(a, shift=500)
            self.play(a)
            self.seal(a)
            self.play(b)
            self.seal(b, stop_at="progress.jsonl")
        self.assertEqual(len(self.log_rows(self.cloud / "progress.jsonl")), 80)
        self.restored([a, b])

    def test_unexplained_duplicate_rows_are_refused(self):
        a = self.groups[0]
        with chdir(self.first):
            self.play(a)
            self.play(a, opening=False)
            self.seal(a)
        with self.assertRaises(ValueError):
            self.restore.run(self.machine("fresh"), self.cloud)

    def test_last_attempt_must_match_the_sealed_results(self):
        a = self.groups[0]
        with chdir(self.first):
            self.play(a, shift=500)
            self.play(a)
            # 日志以重跑为准，封存的却是另一次的回合。
            key = self.keys(a)[3]
            file = Path(f"results/{key}.json")
            self.p.write(file, self.p.read(file) | {"steps": 603})
            self.seal(a)
        with self.assertRaises(ValueError):
            self.restore.run(self.machine("fresh"), self.cloud)


class SealInterruption(CloudCase):
    def check_restored(self, groups):
        fresh = self.machine("fresh")
        self.restore.run(fresh, self.cloud)
        info = self.p.read(fresh / "restored.json")
        self.assertEqual(info["groups"], groups)
        # continue_run.sh 要求这三个摘要相同才会继续。
        logs = [self.p.digest(d / "progress.jsonl") for d in (fresh, self.cloud)]
        self.assertEqual(logs, [info["log_sha256"]] * 2)
        expected = [k for g in groups for k in self.keys(g)]
        self.assertEqual(self.log_rows(fresh / "progress.jsonl"), expected)
        for key in expected:
            for ext in (".json", ".npz"):
                name = f"results/{key}{ext}"
                self.assertEqual(
                    self.p.digest(fresh / name), self.p.digest(self.first / name)
                )
        return fresh

    def test_receipt_saved_but_log_behind(self):
        a, b = self.groups[:2]
        with chdir(self.first):
            self.play(a)
            self.seal(a)
            self.play(b)
            self.seal(b, stop_at="progress.jsonl")
        self.assertTrue((self.cloud / f"saved/{b}.json").is_file())
        self.assertEqual(self.log_rows(self.cloud / "progress.jsonl"), self.keys(a))
        fresh = self.check_restored([a, b])
        # 接着补下一包，再换一台实例仍能恢复。
        c = self.groups[2]
        with chdir(fresh):
            self.play(c)
            self.seal(c)
        again = self.machine("again")
        self.restore.run(again, self.cloud)
        self.assertEqual(self.p.read(again / "restored.json")["groups"], [a, b, c])

    def test_first_pack_without_any_cloud_log(self):
        a = self.groups[0]
        with chdir(self.first):
            self.play(a)
            self.seal(a, stop_at="progress.jsonl")
        self.assertFalse((self.cloud / "progress.jsonl").exists())
        self.check_restored([a])

    def test_unpublished_pack_is_not_restored(self):
        a, b = self.groups[:2]
        with chdir(self.first):
            self.play(a)
            self.seal(a)
            self.play(b)
            self.seal(b, stop_at=f"saved/{b}.json")
        self.assertTrue((self.cloud / f"saved/{b}.tar").is_file())
        self.check_restored([a])

    def test_log_from_another_run_is_refused(self):
        a, b = self.groups[:2]
        with chdir(self.first):
            self.play(a)
            self.seal(a)
            self.play(b)
            self.seal(b, stop_at="progress.jsonl")
        log = self.cloud / "progress.jsonl"
        lines = log.read_text().splitlines()
        event = json.loads(lines[-2])
        self.assertEqual(event["event"], "row")
        lines[-2] = json.dumps(event | {"n": event["n"] + 1})
        log.write_text("\n".join(lines) + "\n")
        before = self.p.digest(log)
        with self.assertRaises(ValueError):
            self.restore.run(self.machine("fresh"), self.cloud)
        self.assertEqual(self.p.digest(log), before)

    def test_damaged_log_copy_is_refused(self):
        a = self.groups[0]
        with chdir(self.first):
            self.play(a)
            self.seal(a, stop_at="progress.jsonl")
        for copy in self.cloud.glob("saved/*.jsonl"):
            copy.write_text(copy.read_text() + "{}\n")
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.restore.run(self.machine("fresh"), self.cloud)
        self.assertFalse((self.cloud / "progress.jsonl").exists())


class RestartFirstMachine(CloudCase):
    """首台实例没有做过恢复，封存过一包后评测退出，在原地重启。"""

    def setUp(self):
        super().setUp()
        self.a, self.b = self.groups[:2]
        self.log = self.first / "progress.jsonl"
        with chdir(self.first):
            self.play(self.a)
            self.seal(self.a)
            self.play(self.b, count=5, shift=500)

    def restart(self):
        self.restore.run(Path("."), Path("vault"))

    def test_local_log_ahead_of_cloud_is_kept(self):
        local, cloud = self.log.read_bytes(), self.p.digest(self.cloud / self.log.name)
        with chdir(self.first):
            self.restart()
            self.assertEqual(self.log.read_bytes(), local)
            self.assertEqual(self.p.digest(self.cloud / self.log.name), cloud)
            history = self.cloud / "resumes/0040/progress.jsonl"
            self.assertEqual(self.p.digest(history), cloud)
            self.assertEqual(self.restore.archived(Path(".")), [self.a])
            self.assertTrue(self.evaluate.resume(self.a))
            self.assertFalse(self.evaluate.resume(self.b))
            self.play(self.b)
            self.seal(self.b)
        fresh = self.machine("fresh")
        self.restore.run(fresh, self.cloud)
        info = self.p.read(fresh / "restored.json")
        self.assertEqual((info["groups"], info["rows"]), ([self.a, self.b], 80))

    def refuse(self, content):
        self.log.write_bytes(content)
        with chdir(self.first), self.assertRaisesRegex(ValueError, "拒绝覆盖"):
            self.restart()
        self.assertEqual(self.log.read_bytes(), content)
        self.assertFalse((self.first / "restored.json").exists())

    def test_log_of_another_run_is_refused(self):
        lines = self.log.read_bytes().splitlines(keepends=True)
        self.refuse(b"".join(lines[:3] + lines[4:]))

    def test_local_log_behind_cloud_is_refused(self):
        lines = self.log.read_bytes().splitlines(keepends=True)
        self.refuse(b"".join(lines[:20]))


class OldMovieDelivery(CloudCase):
    def setUp(self):
        super().setUp()
        self.group = self.groups[0]
        self.enter(chdir(self.first))
        p, g = self.p, self.group
        names = {k: Path("movie") / (k + ".mp4") for k in self.keys(g)}
        for key, file in names.items():
            source = self.cloud / "study" / file
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(key.encode())
            p.write(
                file.with_suffix(".json"),
                dict(video_sha256=p.digest(source), size=source.stat().st_size),
            )
        p.write(f"saved/decoded-{g}.json", {"hashes": dict.fromkeys(names, "")})
        p.write(
            f"saved/study-{g}.json",
            {f"study/{f}": p.digest(self.cloud / "study" / f) for f in names.values()},
        )
        p.write(
            "restored.json",
            dict(
                protocol=p.digest("inputs/protocol.json"),
                groups=[g],
                videos={g: p.digest(f"saved/study-{g}.json")},
            ),
        )
        Path("evaluate.exit").write_text("0")
        Path("progress.jsonl").write_text('{"event":"done","trials":1440}\n')
        for d in (Path("."), self.cloud):
            p.write(d / "raw-ready.json", {})
        p.write(self.cloud / "study/analysis.json", {"n": 1440})
        # 只留一包，其余结束信号都已就绪，唯一的变量是旧录像。
        self.enter(patch.object(p, "pack_order", lambda: iter([g])))
        world = SimpleNamespace(close=lambda: None)
        self.enter(patch.object(self.finish_cloud.movie, "world", return_value=world))
        self.waits = 0
        self.on_wait = lambda: None
        self.enter(patch.object(self.finish_cloud.time, "sleep", self.sleep))

    def sleep(self, seconds):
        self.waits += 1
        self.assertLess(self.waits, 50, "一直在等")
        self.on_wait()

    def fetch(self):
        """和 continue_run.sh 一样，回读结束后写退出码。"""
        try:
            self.restore.fetch_movies(Path("."), self.cloud)
            code = "0"
        except (OSError, ValueError):
            code = "1"
        Path("oldmovies.exit").write_text(code + "\n")
        return code

    def assert_refused(self):
        with self.assertRaises((OSError, RuntimeError, ValueError)):
            self.finish_cloud.run()
        self.assertFalse(Path("pull.ok").exists())
        self.assertFalse(Path("delivery.json").exists())
        self.assertFalse((self.cloud / "delivery.json").exists())

    def test_complete_readback_is_delivered(self):
        self.assertEqual(self.fetch(), "0")
        self.finish_cloud.run()
        self.assertTrue(Path("pull.ok").exists())
        self.assertEqual(self.p.read(self.cloud / "delivery.json")["videos"], 40)

    def test_failed_readback_blocks_delivery(self):
        (self.cloud / f"study/movie/{self.keys(self.group)[-1]}.mp4").unlink()
        self.assertEqual(self.fetch(), "1")
        self.assert_refused()

    def test_delivery_waits_for_running_readback(self):
        Path("oldmovies.pid").write_text(str(os.getpid()))
        self.on_wait = lambda: self.waits == 3 and self.fetch()
        self.finish_cloud.run()
        self.assertGreaterEqual(self.waits, 3)
        self.assertTrue(Path(f"saved/{self.group}.movies-ready").exists())
        self.assertTrue(Path("pull.ok").exists())

    def test_readback_killed_without_exit_code_blocks_delivery(self):
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        Path("oldmovies.pid").write_text(str(ended.pid))
        self.assert_refused()

    def test_readback_never_started_is_done_before_delivery(self):
        # 首台实例原地重启时没有后台回读，由交付程序补做。
        self.finish_cloud.run()
        self.assertTrue(Path(f"saved/{self.group}.movies-ready").exists())
        self.assertTrue(Path("pull.ok").exists())

    def test_readback_never_started_still_checks_the_cloud(self):
        self.fetch()
        Path("oldmovies.exit").unlink()
        (self.cloud / f"study/movie/{self.keys(self.group)[5]}.mp4").unlink()
        self.assert_refused()

    def test_missing_ready_mark_blocks_delivery(self):
        self.fetch()
        Path(f"saved/{self.group}.movies-ready").unlink()
        self.assert_refused()

    def test_movie_lost_after_readback_blocks_delivery(self):
        self.fetch()
        Path(f"movie/{self.keys(self.group)[0]}.mp4").unlink()
        self.assert_refused()


if __name__ == "__main__":
    unittest.main()
