"""自动采集的离线测试。不连接机器人，不访问外部模型，不需要 Pillow 和 lerobot。"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch

from pipeline.convert.provenance import capture_profile
from pipeline.collect import export, import_bag, label, model_client, motion, runtime, segments, watch
from pipeline.collect.recorder import REMOTE, RecorderError, RemoteRecorder
from pipeline.convert.bag_episode import CAMERA_KEYS
from web import collect, episodes

OPEN = [0.0] * 6
CLOSED = [0.8] * 6


def pose(left=0.0, right=0.0, left_hand=OPEN, right_hand=OPEN):
    return [left] * 7 + list(left_hand) + [right] * 7 + list(right_hand)


class Future:
    """到了虚拟时刻才算完成。"""

    def __init__(self, clock, ready, call):
        self.clock, self.ready, self.call, self.value = clock, ready, call, None

    def done(self):
        return self.clock() >= self.ready

    def result(self):
        if self.call:
            call, self.call = self.call, None
            try:
                self.value = call(), None
            except Exception as exc:
                self.value = None, exc
        if self.value[1]:
            raise self.value[1]
        return self.value[0]


class Scene:
    """虚拟时钟下的机器人、录制器和模型。moves 是手臂在动的时间段，truth 决定模型怎么回答。"""

    live = False
    problem = ""
    origin = 0.0

    def __init__(self, moves, truth, *, length, latency=2.0, down=False, busy_until=0.0, cut_at=None):
        self.moves, self.truth, self.length, self.latency = moves, truth, length, latency
        self.down, self.busy_until, self.cut_at = down, busy_until, cut_at
        self.t = 0.0
        self.bags = []
        self.asked = []
        self.published = []
        self.sent = []

    # 画面来源
    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t = round(self.t + seconds, 3)

    @property
    def finished(self):
        return self.t >= self.length

    def read(self, cameras):
        angle = sum(min(self.t, end) - begin for begin, end in self.moves if self.t > begin)
        return {key: (self.t, b"jpeg") for key in cameras}, (self.t, pose(left=angle * 0.2))

    def missing(self, images):
        return []

    # 线程池
    def submit(self, call, *args):
        judging = getattr(call, "__name__", "") == "judge"
        return Future(self.now, self.t + (self.latency if judging else 0.5), lambda: call(*args))

    # 模型
    def judge(self, payload, picture):
        self.asked.append(payload["现在"])
        if self.down:
            raise model_client.ModelError("模型接口返回 503")
        return self.truth(payload["现在"], payload["当前状态"].startswith("录制中")), self.latency

    # 录制器
    def recorder(self):
        scene = self

        class Recorder:
            file = "task/bag.bag"
            ended = None

            def start(self):
                if scene.t < scene.busy_until:
                    raise RecorderError("已有演示在录制。", busy=True)
                self.bag = {"begin": scene.t, "end": None, "keep": None}
                scene.bags.append(self.bag)

            def running(self):
                if scene.cut_at and scene.t > scene.cut_at:
                    self.ended = "磁盘空间不足"
                return self.ended is None

            def bag_time(self, stamp):
                return round(stamp * 1e9)

            def finish(self, keep=True):
                self.bag.update(end=scene.t, keep=keep)
                return {"file": self.file, "bytes": 1, "sha256": "0" * 64} if keep else None

        return Recorder()

    # 落盘
    def publish(self, state):
        self.published.append(state)

    def event(self, **data):
        pass

    def sheet(self, number, data):
        return f"{number:04d}.jpg"

    def commands(self):
        ready = [action for at, action in self.sent if at <= self.t]
        self.sent = [(at, action) for at, action in self.sent if at > self.t]
        return ready

    def run(self, **options):
        with patch.object(watch.frames, "tile", lambda *a, **k: None), patch.object(watch.frames, "sheet", lambda *a: b"jpeg"):
            self.watch = watch.Watch(self, self.recorder, self.judge, self,
                                     {"task": "把方块放进盒子", "max_seconds": 120, "limit": 0, "public": {}, **options}, pool=self)
            self.watch.run()
        return [{**item, "bag": entry["n"], "missing_s": entry["missing_s"]}
                for entry in self.watch.recordings for item in entry.get("tries", ())]


def attempts(*items):
    """按 [(开始, 结束, 结果)] 回答。"""

    def answer(now, recording):
        for begin, end, _ in items:
            if begin <= now < end:
                return {"phase": "running", "time": begin, "reason": "在动"}
        past = [item for item in items if item[1] <= now]
        if past and recording:
            return {"phase": "finished", "time": past[-1][1], "outcome": past[-1][2], "reason": "做完了"}
        return {"phase": "waiting", "time": None, "reason": "没开始"}

    return answer


class WatchTest(unittest.TestCase):
    def test_two_attempts_become_two_recordings(self):
        scene = Scene([(10, 22), (40, 50)], attempts((10, 21, "success"), (40, 49, "failure")), length=70)
        first, second = scene.run()
        self.assertEqual((first["outcome"], second["outcome"]), ("success", "failure"))
        self.assertEqual((first["bag"], second["bag"]), (1, 2))
        self.assertAlmostEqual(first["start_s"], 10, delta=0.5)
        self.assertAlmostEqual(first["end_s"], 21, delta=0.5)
        self.assertAlmostEqual(second["start_s"], 40, delta=0.5)
        self.assertEqual({first["start_by"], first["end_by"]}, {"model"})
        self.assertTrue(23 <= scene.bags[0]["end"] < 32)  # 等手臂停稳才收尾
        self.assertTrue(all(bag["keep"] for bag in scene.bags[:2]))  # 失败的同样保留
        self.assertAlmostEqual(first["marks"][0] / 1e9, first["start_s"], delta=0.2)

    def test_slow_model_does_not_lose_the_beginning(self):
        scene = Scene([(10, 40)], attempts((10, 39, "success")), length=110, latency=20)
        item, = scene.run()
        self.assertAlmostEqual(item["start_s"], 10, delta=0.5)
        self.assertLess(scene.bags[0]["begin"], 10)
        self.assertEqual(item["missing_s"], 0)

    def test_start_is_found_inside_long_motion(self):
        """人先摆了半分钟手臂，任务接着开始，中间手臂没停过。"""
        item, = Scene([(5, 60)], attempts((40, 59, "success")), length=90).run()
        self.assertAlmostEqual(item["start_s"], 38, delta=1)
        self.assertEqual(item["start_by"], "model")

    def test_waiting_for_the_robot_ends_with_a_reason(self):
        for problem, words in (("Connection refused", ("连不上下位机", "Connection refused")), ("", ("等不到头部相机的数据",))):
            with self.subTest(problem=problem):
                scene = Scene([], attempts(), length=200)
                scene.live, scene.problem, scene.missing = True, problem, lambda images: ["头部相机"]
                scene.run()
                for word in words:
                    self.assertIn(word, scene.watch.error)
                self.assertEqual((scene.bags, scene.asked), ([], []))
                self.assertLess(scene.t, 32)

    def test_local_rules_take_over_when_model_is_down(self):
        scene = Scene([(10, 60)], None, length=100, down=True)
        item, = scene.run()
        self.assertEqual((item["start_by"], item["end_by"], item["outcome"]), ("local", "local", "unsure"))
        self.assertAlmostEqual(item["start_s"], 10, delta=0.5)
        self.assertGreater(scene.bags[0]["end"], 60)

    def test_local_rules_take_over_when_model_hangs(self):
        item, = Scene([(10, 60)], attempts(), length=130, latency=500).run()
        self.assertEqual((item["start_by"], item["end_by"]), ("local", "local"))
        self.assertAlmostEqual(item["start_s"], 10, delta=0.5)

    def test_quiet_buffer_is_replaced_and_other_motion_is_kept(self):
        scene = Scene([(120, 124)], attempts(), length=330)
        self.assertEqual(scene.run(), [])
        self.assertFalse(scene.bags[0]["keep"])  # 没人动过，才删除
        moved = next(bag for bag in scene.bags if bag["begin"] < 120 < bag["end"])
        self.assertTrue(moved["keep"])
        self.assertEqual([entry["kind"] for entry in scene.watch.recordings], ["skipped"])

    def test_restart_right_after_failure_stays_in_one_recording(self):
        scene = Scene([(10, 45)], attempts((10, 20, "failure"), (24, 44, "success")), length=70)
        first, second = scene.run()
        self.assertEqual((first["outcome"], second["outcome"]), ("failure", "success"))
        self.assertEqual(first["bag"], second["bag"])
        self.assertGreaterEqual(second["start_s"], first["end_s"])
        self.assertAlmostEqual(second["start_s"], 23, delta=1.5)
        self.assertGreater(scene.bags[0]["end"], 45)

    def test_arm_that_never_rests_does_not_block_saving(self):
        scene = Scene([(10, 200)], attempts((10, 30, "success")), length=200)
        item = scene.run()[0]
        self.assertAlmostEqual(item["end_s"], 30, delta=0.5)
        self.assertLess(scene.bags[0]["end"], 65)

    def test_premature_end_is_reopened(self):
        lied = []

        def truth(now, recording):
            if recording and now > 20 and not lied:
                lied.append(now)
                return {"phase": "finished", "time": now, "outcome": "failure"}
            return attempts((10, 40, "success"))(now, recording)

        item, = Scene([(10, 41)], truth, length=70).run()
        self.assertTrue(lied)
        self.assertEqual(item["outcome"], "success")
        self.assertAlmostEqual(item["end_s"], 40, delta=0.5)

    def test_pause_in_the_middle_is_not_cut(self):
        """抓着东西停了 40 秒，模型仍判进行中。"""
        scene = Scene([(10, 16), (56, 64)], attempts((10, 63, "success")), length=90)
        item, = scene.run()
        self.assertEqual((item["outcome"], item["end_by"]), ("success", "model"))
        self.assertLess(sum(20 < at < 56 for at in scene.asked), 8)  # 停着时少问几次

    def test_false_start_is_withdrawn(self):
        def truth(now, recording):
            return {"phase": "running", "time": now} if not recording and now < 16 else {"phase": "waiting", "time": None}

        scene = Scene([(10, 16)], truth, length=60)
        self.assertEqual(scene.run(), [])
        self.assertTrue(scene.bags[0]["keep"])

    def test_answer_for_the_previous_attempt_is_not_used(self):
        scene = Scene([], None, length=1)
        scene.run()
        scene.watch.tries, scene.watch.phase = [{"start": 0}], "recording"
        scene.watch.asked = {"at": 1, "begin": 0, "phase": "recording", "stage": scene.watch.stage(), "sheet": "x"}
        scene.watch.answer = Future(scene.now, 0, lambda: ({"phase": "finished", "time": 1}, 1.0))
        scene.watch.tries.append({"start": 1})
        self.assertIsNone(scene.watch.harvest(2))

    def test_manual_buttons(self):
        scene = Scene([(5, 30)], lambda now, recording: {"phase": "running" if recording else "waiting", "time": None}, length=80)
        scene.sent = [(8, "begin"), (20, "end"), (45, "stop")]
        item = scene.run()[0]
        self.assertEqual((item["start_by"], item["end_by"]), ("manual", "manual"))
        self.assertLess(scene.t, 50)

    def test_manual_end_is_not_overruled_by_the_model(self):
        scene = Scene([(5, 40)], attempts((5, 39, "success")), length=70)
        scene.sent = [(20, "end")]
        item = scene.run()[0]
        self.assertEqual(item["end_by"], "manual")
        self.assertAlmostEqual(item["end_s"], 20, delta=0.3)
        self.assertLess(scene.bags[0]["end"], 21)

    def test_stop_while_recording_keeps_the_bag(self):
        scene = Scene([(5, 60)], attempts((5, 60, "success")), length=80)
        scene.sent = [(20, "stop")]
        item, = scene.run()
        self.assertEqual((item["end_by"], item["outcome"]), ("manual", "unsure"))
        self.assertTrue(scene.bags[-1]["keep"])

    def test_limits(self):
        scene = Scene([(10, 200)], attempts((10, 300, "success")), length=200)
        self.assertIn("最长时长", scene.run(max_seconds=30)[0]["reason"])
        scene = Scene([(10, 20), (40, 50)], attempts((10, 19, "success"), (40, 49, "success")), length=90)
        self.assertEqual(len(scene.run(limit=1)), 1)
        self.assertLess(scene.t, 40)

    def test_remote_recording_ends_early(self):
        scene = Scene([(5, 60)], attempts((5, 60, "success")), length=70, cut_at=30)
        self.assertIn("磁盘空间不足", scene.run()[0]["reason"])

    def test_waits_when_someone_else_is_recording(self):
        item, = Scene([(30, 40)], attempts((30, 39, "success")), length=60, busy_until=15).run()
        self.assertEqual(item["outcome"], "success")

    def test_bad_reply_is_not_trusted(self):
        with self.assertRaises(model_client.ModelError):
            watch.clean_verdict({"phase": "done"}, 0, 10)
        self.assertIsNone(watch.clean_verdict({"phase": "running", "time": 99}, 0, 10)["time"])


class MotionTest(unittest.TestCase):
    def test_runs_and_hands(self):
        times = [i / 15 for i in range(15 * 20)]
        states = [pose(left=0.2 * (min(max(t, 5), 8) - 5) + 0.2 * (min(max(t, 12), 14) - 12),
                       left_hand=CLOSED if 7 < t < 13 else OPEN) for t in times]
        first, second = motion.runs(times, states)
        self.assertAlmostEqual(first[0], 5, delta=0.7)
        self.assertAlmostEqual(first[1], 8, delta=0.7)
        self.assertAlmostEqual(second[0], 12, delta=0.7)
        self.assertEqual([(e["hand"], e["event"], round(e["t"])) for e in motion.hand_events(times, states)],
                         [("left", "close", 7), ("left", "open", 13)])


class RemoteTest(unittest.TestCase):
    """用假的 record_episode.sh 实际运行发到下位机的那段脚本。"""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        tools = home / "tools"
        (home / "kuavo_vla/record").mkdir(parents=True)
        tools.mkdir()
        (home / "kuavo_vla/record/record_episode.sh").write_text(
            'bag="$HOME/kuavo_vla/bags/$1/$1_test.bag"\n'
            '[ -e "$HOME/busy" ] && { echo "已有演示在录制。" >&2; exit 1; }\n'
            'mkdir -p "$(dirname "$bag")"\nprintf "录制文件：%s\\n" "$bag"\n'
            'head -c 9000 /dev/zero > "$bag.active"\n'
            'trap \'mv "$bag.active" "$bag"; exit 0\' INT\n'
            'if [ -e "$HOME/short" ]; then sleep 1; mv "$bag.active" "$bag"; exit 0; fi\n'
            "while :; do sleep 0.1; done\n", encoding="utf-8")
        (tools / "rosbag").write_text("#!/bin/sh\necho 'duration: 1.0'\n")
        (tools / "rosbag").chmod(0o755)
        self.home = home
        self.env = patch.dict(os.environ, {"HOME": str(home), "PATH": f"{tools}:{os.environ['PATH']}"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def recorder(self):
        recorder = RemoteRecorder({"target": "robot@test", "port": 22, "interface": ""}, "task", 30)
        recorder.command = lambda: [sys.executable, "-u", "-c", REMOTE, "task", "30"]
        return recorder

    def test_finish_keeps_and_discard_removes(self):
        bag = self.home / "kuavo_vla/bags/task/task_test.bag"
        recorder = self.recorder()
        recorder.start()
        self.assertTrue(recorder.running())
        self.assertAlmostEqual(recorder.bag_time(time.monotonic()) / 1e9, time.time(), delta=0.5)
        saved = recorder.finish()
        self.assertEqual((saved["file"], saved["bytes"]), ("task/task_test.bag", 9000))
        self.assertTrue(bag.is_file())
        bag.unlink()
        recorder = self.recorder()
        recorder.start()
        self.assertIsNone(recorder.finish(keep=False))
        self.assertFalse(bag.exists())

    def test_lost_connection_still_saves(self):
        recorder = self.recorder()
        recorder.start()
        recorder.close()
        self.assertTrue((self.home / "kuavo_vla/bags/task/task_test.bag").is_file())

    def test_busy_and_early_end(self):
        (self.home / "busy").touch()
        with self.assertRaises(RecorderError) as caught:
            self.recorder().start()
        self.assertTrue(caught.exception.busy)
        (self.home / "busy").unlink()
        (self.home / "short").touch()
        recorder = self.recorder()
        recorder.start()
        limit = time.monotonic() + 5
        while recorder.running() and time.monotonic() < limit:
            time.sleep(0.05)
        self.assertFalse(recorder.running())
        self.assertEqual(recorder.finish()["bytes"], 9000)

    def test_name_is_checked(self):
        with self.assertRaises(RecorderError):
            RemoteRecorder({"target": "robot@test"}, "../x", 30)


class ModelClientTest(unittest.TestCase):
    def setUp(self):
        outer = self
        self.requests, self.replies = [], []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                outer.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                status, body = outer.replies.pop(0)
                if status == "hang":
                    time.sleep(1.5)
                    status, body = 200, ""
                try:
                    self.reply(status, body)
                except BrokenPipeError:
                    pass  # 超时和取消的用例会先断开

            def reply(self, status, body):
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if status == 200 else "application/json")
                self.end_headers()
                if status == 200:
                    for part in (body[:7], body[7:]):
                        chunk = json.dumps({"choices": [{"delta": {"content": part}}]}, ensure_ascii=False)
                        self.wfile.write(f"data: {chunk}\n\n".encode())
                    self.wfile.write(b"data: [DONE]\n\n")
                else:
                    self.wfile.write(json.dumps({"error": {"message": body}}).encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.choice = model_client.Choice(f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions", "m", "k", "high")

    def ask(self, *replies, **options):
        self.replies[:] = replies
        return model_client.ask(self.choice, "系统", {"问": 1}, [("图", b"\xff\xd8")], timeout_s=options.pop("timeout_s", 10), **options)[0]

    def test_unsupported_parameters_are_dropped(self):
        reply = self.ask((400, "temperature is not supported"), (400, "unsupported reasoning_effort"), (200, '```json\n{"a": 1}\n```'))
        self.assertEqual(reply, {"a": 1})
        self.assertNotIn("temperature", self.requests[-1])
        self.assertNotIn("reasoning_effort", self.requests[-1])
        self.assertEqual(self.requests[0]["reasoning_effort"], "high")

    def test_retry_and_repair(self):
        self.assertEqual(self.ask((503, "busy"), (200, "好的"), (200, '<think>{"b": 0}</think>{"b": 2}')), {"b": 2})
        self.assertIn("只返回要求的 JSON", self.requests[-1]["messages"][-1]["content"])

    def test_errors_do_not_leak_the_key(self):
        with self.assertRaises(model_client.ModelError) as caught:
            self.ask((401, "bad key"))
        self.assertIn("401", str(caught.exception))
        self.assertNotIn("key='k'", repr(self.choice))

    def test_timeout_and_cancel(self):
        with self.assertRaises(model_client.ModelError):
            self.ask(("hang", ""), timeout_s=0.5)
        with self.assertRaises(model_client.ModelStopped):
            self.ask(("hang", ""), stop=lambda: True)


def make_episode(root, name="a", *, seconds=40, moves=((5, 15), (22, 32)), gap=None):
    """写一段合成录制，手臂在 moves 里动，每次动作中间合一次手。"""
    episode_id = name * 64
    root.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(root / f"{episode_id}.sqlite3") as db:
        db.executescript(episodes.SCHEMA)
        times = [n / 15 for n in range(int(seconds * 15)) if not (gap and gap[0] < n / 15 < gap[1])]
        for i, t in enumerate(times):  # 真实索引缺帧时编号仍连续，只有时间会跳
            angle = sum(min(t, end) - begin for begin, end in moves if t > begin) * 0.1
            hand = CLOSED if any(begin + 3 < t < end - 3 for begin, end in moves) else OPEN
            state = json.dumps(pose(left=angle, left_hand=hand))
            db.execute("INSERT INTO frames VALUES (?, ?, ?, ?, ?, ?, ?)", (i, round(t * 1e9), i, i, i, state, state))
            db.executemany("INSERT INTO images VALUES (?, ?, 'image/jpeg', x'ffd8')", [(camera, i) for camera in CAMERA_KEYS])
        info = {"id": episode_id, "bag_sha256": name * 64, "file": f"{name}.bag", "task": "put it in", "start_ns": "0",
                "duration_s": float(seconds), "quality": "passed", "camera_profile": "swapped_wrists", "hand_profile": "swapped_hands"}
        db.execute("INSERT INTO episode (metadata) VALUES (?)", (json.dumps(info),))
    db.close()
    return episode_id


class LabelTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def label(self, found, check=None, *, allow_new=False, tasks=("put it in",), **episode):
        recording = label.Recording(self.root, make_episode(self.root, **episode))
        self.addCleanup(recording.db.close)

        def ask(system, payload, images):
            self.assertTrue(images)
            if "任务句" in payload:
                return {"segments": found, "summary": "概括"}
            return check(payload["初步判断"]) if check else payload["初步判断"]

        options = {"tasks": list(tasks), "allow_new": allow_new, "unit": "attempt", "hints": []}
        with patch.object(label.frames, "tile", lambda *a, **k: None), patch.object(label.frames, "sheet", lambda *a: b"jpeg"):
            return label.label(recording, options, ask)[0]

    def test_boundaries_follow_the_arm(self):
        items = self.label([
            {"start": 6.5, "end": 14.2, "task": "put it in", "hand": "left", "outcome": "success", "reason": "放进去了"},
            {"start": 21, "end": 34, "task": "put it in", "hand": "left", "outcome": "failure", "reason": "掉了"},
        ])
        self.assertEqual([item["outcome"] for item in items], ["success", "failure"])
        self.assertAlmostEqual(items[0]["start_s"], 4.5, delta=0.8)
        self.assertAlmostEqual(items[0]["end_s"], 15.7, delta=0.8)
        self.assertAlmostEqual(items[1]["end_s"], 33, delta=0.8)

    def test_doubtful_answers_are_marked(self):
        item, = self.label(
            [{"start": 5, "end": 15, "task": "别的任务", "outcome": "success"}],
            lambda first: {**first, "outcome": "failure", "person": True}, gap=(9, 9.6))
        self.assertEqual((item["task"], item["outcome"]), ("put it in", "unsure"))
        self.assertEqual(len(item["issues"]), 4)  # 任务句、结果不一致、有人、缺帧

    def test_new_sentence_needs_permission(self):
        item, = self.label([{"start": 5, "end": 15, "task": "open the box", "outcome": "success"}], allow_new=True)
        self.assertEqual(item["task"], "open the box")
        self.assertIn("新写", item["issues"][0])

    def test_nonsense_is_ignored(self):
        self.assertEqual(self.label([{"start": "x", "end": 3}, {"start": 500, "end": 600}, {"start": 3, "end": 3.2}, 7]), [])

    def test_long_recordings_split_where_the_arm_is_still(self):
        recording = label.Recording(self.root, make_episode(self.root, seconds=200, moves=((10, 60), (100, 180))))
        self.addCleanup(recording.db.close)
        first, second = label.windows(recording)
        self.assertEqual(first[1], second[0])
        self.assertTrue(60 < first[1] < 100)


class SegmentTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.item = {"start_s": 1, "end_s": 5, "task": "put it in", "outcome": "success", "hand": "left"}

    def test_checks(self):
        for change in ({"end_s": 1.5}, {"start_s": -1}, {"end_s": 99}, {"task": ""}, {"task": "a\nb"}, {"outcome": "ok"}, {"start_s": "x"}):
            with self.subTest(change), self.assertRaises(segments.SegmentError):
                segments.clean([{**self.item, **change}], 10)

    def test_confirmed_version_survives_relabeling(self):
        episode_id = "a" * 64
        segments.save(self.root, episode_id, 10, [self.item], status="draft", labeled_by={"model": "m"})
        segments.save(self.root, episode_id, 10, [self.item], status="confirmed")
        self.assertEqual(segments.load(self.root, episode_id)["labeled_by"], {"model": "m"})
        segments.save(self.root, episode_id, 10, [], status="draft")
        kept = [json.loads(path.read_text()) for path in sorted((self.root / "segments/history").glob("*.json"))]
        self.assertEqual([item["status"] for item in kept], ["draft", "confirmed"])
        self.assertEqual(segments.catalog(self.root)[episode_id]["total"], 0)


class ExportTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.id = make_episode(self.root, gap=(25, 25.6))
        item = {"task": "put it in", "hand": "left"}
        self.items = [{**item, "start_s": 4.5, "end_s": 16, "outcome": "success"}, {**item, "start_s": 21, "end_s": 33, "outcome": "failure"}]

    def test_only_confirmed_and_requested(self):
        segments.save(self.root, self.id, 40, self.items, status="draft")
        self.assertEqual(export.chosen(self.root, [self.id], ["success"], True), [])
        segments.save(self.root, self.id, 40, self.items, status="confirmed")
        self.assertEqual([entry[1] for entry in export.chosen(self.root, [self.id], ["success"], True)], [0])
        self.assertEqual([entry[1] for entry in export.chosen(self.root, [self.id], ["failure"], True)], [1])

    def test_segment_is_resampled_and_gaps_are_refused(self):
        with sqlite3.connect(self.root / f"{self.id}.sqlite3") as db:
            plan = export.segment_plan(db, self.items[0])
            self.assertAlmostEqual(len(plan.indices), 11.5 * 15, delta=2)
            self.assertAlmostEqual(plan.rows[plan.indices[0]][1] / 1e9, 4.5, delta=0.1)
            with self.assertRaises(export.ExportError):
                export.segment_plan(db, self.items[1])
        db.close()

    def test_hand_channels_match_the_deployed_profile(self):
        used = json.loads((runtime.ROOT / "pipeline/deploy/groot/profiles/foam-box-20261207.json").read_text())["hand_channel_mapping"]
        self.assertEqual(capture_profile({"hand_profile": "swapped_hands"})["hand_channel_mapping"], used)


class ImportTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.id = make_episode(self.root)

    def load(self, tries, lead_ms=0):
        info = {**episodes.get_episode(self.root, self.id), "quality_errors": [], "camera_timing": {"cameras": {
            "wrist_cam_r": {"metadata": {"arrival_minus_header": {"median_ms": -lead_ms}}}}}}
        request = {"root": str(self.root), "inbox": str(self.root / "bags"), "file": "robot/x/a.bag", "task": "put it in",
                   "camera_profile": "swapped_wrists", "hand_profile": "swapped_hands", "model": "m", "tries": tries}
        with patch.object(import_bag.episodes, "import_bag", return_value=(info, True)) as called:
            reply = import_bag.load(request)
        self.assertEqual(called.call_args.args[1:3], ((self.root / "bags").resolve(), "robot/x/a.bag"))
        return reply

    def test_every_attempt_becomes_a_draft_segment(self):
        reply = self.load([
            {"marks": [5.4e9, 14.6e9], "outcome": "failure", "reason": "掉了"},
            {"marks": [21.5e9, 31.8e9], "outcome": "success", "reason": "放进去了"},
        ])
        record = segments.load(self.root, reply["episode_id"])
        first, second = record["segments"]
        self.assertEqual((record["status"], first["outcome"], second["outcome"]), ("draft", "failure", "success"))
        self.assertAlmostEqual(first["start_s"], 4.5, delta=0.8)
        self.assertAlmostEqual(second["end_s"], 33, delta=0.8)

    def test_existing_labels_are_not_replaced(self):
        item = {"start_s": 1, "end_s": 5, "task": "put it in", "outcome": "success"}
        segments.save(self.root, self.id, 40, [item], status="confirmed")
        self.load([{"marks": [5e9, 15e9], "outcome": "failure", "reason": ""}])
        self.assertEqual(segments.load(self.root, self.id)["status"], "confirmed")

    def test_camera_clock_running_ahead_is_reported(self):
        self.assertEqual(self.load([], lead_ms=8)["problems"], [])
        self.assertIn("右腕相机的时间戳比实际收图快 993 毫秒", self.load([], lead_ms=993)["problems"][0])


class ApiTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.cfg = {"runs_path": base / "runs", "datasets_path": base / "datasets", "episodes_path": base / "datasets/raw-episodes",
                    "bags_path": base / "bags", "nvidia_converter": base / "none.py"}
        self.id = make_episode(self.cfg["episodes_path"])
        settings = patch.object(collect.model_client.agent_api, "profile_settings", lambda *a, **k: ("http://127.0.0.1:1/v1/chat/completions", "m", "secret"))
        settings.start()
        self.addCleanup(settings.stop)
        self.started = []

        def spawn(purpose, module, folder, config, low_priority=True):
            self.started.append((module, config))
            runtime.write_json(folder / "job.json", {"id": folder.name, "pid": os.getpid(), "status": "running", **config["public"]})
            return type("Process", (), {"poll": lambda self: None})()

        for name, value in (("spawn", spawn), ("require_python", lambda purpose: sys.executable)):
            fake = patch.object(collect.runtime, name, value)
            fake.start()
            self.addCleanup(fake.stop)

    def post(self, path, **body):
        return collect.handle_post(self.cfg, "/api/collect/" + path, {"target": "robot@test", "password": "pw"}, 8765, body)

    def test_watch_start(self):
        job = self.post("watch", profile="p", task="put the foam block in the box", max_seconds=60)
        config = self.started[0][1]
        self.assertEqual(config["name"], "put-the-foam-block-in-the-box")
        self.assertNotIn("connection", job)
        self.assertNotIn("secret", json.dumps(config))
        self.assertNotIn("pw", json.dumps(config["public"]))
        with self.assertRaises(collect.CollectError):
            self.post("watch", profile="p", task="again")
        self.post("command", action="stop")
        commands = watch.Store(collect.jobs_root(self.cfg) / job["id"])
        self.assertEqual(commands.commands(), ["stop"])
        self.assertEqual(commands.commands(), [])

    def test_bad_requests(self):
        for path, body in (
            ("watch", {"profile": "p", "task": ""}), ("watch", {"profile": "p", "task": "x", "max_seconds": 5}),
            ("watch", {"profile": "p", "task": "x", "effort": "ultra"}), ("command", {"action": "begin"}),
            ("label", {"profile": "p", "tasks": [], "unit": "attempt", "episodes": []}),
            ("export", {"name": "../x", "outcomes": ["success"], "episodes": [self.id]}),
            ("export", {"name": "x", "outcomes": [], "episodes": [self.id]}),
            ("export", {"name": "x", "outcomes": ["success"], "episodes": [self.id], "groot": True}),
        ):
            with self.subTest(path=path, body=body), self.assertRaises(collect.CollectError):
                self.post(path, **body)
        with self.assertRaises(episodes.EpisodeNotFound):
            self.post("label", profile="p", tasks=[], unit="attempt", episodes=["b" * 64])
        with self.assertRaises(episodes.EpisodeNotFound):
            collect.handle_get(self.cfg, "/api/collect/sheet", {"job": "watch-20261225-000000", "name": "../../x.jpg"})

    def test_segments_round_trip(self):
        detail, _ = collect.handle_get(self.cfg, "/api/collect/segments", {"id": self.id})
        self.assertIsNone(detail["record"])
        self.assertEqual(len(detail["runs"]), 2)
        item = {"start_s": 4, "end_s": 16, "task": "put it in", "outcome": "success"}
        saved = self.post("segments", id=self.id, segments=[item], status="confirmed")
        with self.assertRaises(collect.CollectError):  # 别处已改过，不能盖掉
            self.post("segments", id=self.id, segments=[], status="draft", updated="旧")
        self.post("segments", id=self.id, segments=[], status="draft", updated=saved["updated"])
        listing, _ = collect.handle_get(self.cfg, "/api/collect/recordings", {})
        self.assertEqual(listing["episodes"][0]["labels"]["total"], 0)

    def test_dead_job_is_reported(self):
        folder = collect.jobs_root(self.cfg) / "label-20261225-120000"
        runtime.write_json(folder / "job.json", {"id": folder.name, "pid": 2**22 + 5, "status": "running", "items": []})
        self.assertEqual(collect.latest(self.cfg, "label")["status"], "failed")
        self.assertFalse(collect.busy(self.cfg))


if __name__ == "__main__":
    unittest.main()
