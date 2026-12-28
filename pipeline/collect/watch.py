"""值守录制：什么时候开始、什么时候结束由大模型判断。

下位机一直录着一小段缓冲。手臂一动就把最近的画面和关节动作交给模型，模型说任务开始了，这段才留下，
并往前补到动作起点，所以模型答得慢也不会缺开头。结束同样由模型判断，再等手臂停稳才收尾。
还没停稳又开始了下一次，就接着录在同一个包里，各次的起止分开记。
模型没有回应时按动作和静止兜底。全程只读画面和关节，不发布任何控制指令。
"""

from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
from queue import Queue
import signal
import subprocess
import sys
from threading import Thread
import time
from urllib.request import ProxyHandler, build_opener

from pipeline.collect import frames, model_client, segments
from pipeline.collect.motion import SUMMARY_COLUMNS, Motion
from pipeline.collect.recorder import RecorderError, RemoteRecorder
from pipeline.collect.runtime import ROOT, require_python, write_json
from pipeline.convert.bag_episode import CAMERA_KEYS
from web import robot_ssh

BUFFER_S = 90.0  # 空闲缓冲满这么久、机器人又没在动，就换一段新的
BUFFER_HARD_S = 180.0
ASK_ARMED_S, ASK_RECORDING_S = 3.0, 4.0
ASK_LIMIT_S = 30.0  # 手臂不动时问得越来越疏，最多隔这么久
STILL_S = 1.0
UNSEEN_S = 1.5  # 模型看完之后手臂又动了这么久以上，就要再看一眼才收尾
CLOSE_LOCAL_S, CLOSE_LIMIT_S, CLOSE_HARD_S = 8.0, 20.0, 90.0
STILL_END_S, STILL_HARD_S = 25.0, 120.0
SILENT_S = 30.0
IDLE_LIMIT_S = 3600.0
LOST_LIMIT_S = 60.0
JUDGE_TIMEOUT_S = 60.0
FAILURES = 3
PHASES = ("waiting", "running", "finished")

SYSTEM = """你在看一台 Kuavo 人形机器人的现场画面，判断一次任务演示什么时候开始、什么时候结束。录下的数据用来训练机器人策略，每段录制应当只含一次完整尝试。

材料：
- 一张拼图。每格左上角写着时间（秒）和相机。HEAD 是头部相机，画面下方两侧伸出来的是机器人自己的手臂。LEFT WRIST 和 RIGHT WRIST 是两只手腕上的相机。标着 START 的一格是本次开始时的样子。
- 关节动作表，每行一秒：两臂的最大关节速度（弧度/秒，小于 0.03 基本是静止）、两手开合量（0 张开，1 握紧）。
- 当前状态和上一次的判断。

判断：
- waiting：任务还没开始。机器人静止，或只是在站立、调姿态、回零、标定、活动手指、转头，或只有人在摆放物品。
- running：机器人已经在为这个任务动作，还没做完。手臂离开原位去够目标物就算开始。抓着东西、搬运、松手、中途停顿都算 running。
- finished：这次尝试已经告一段落。成功是任务要求的结果已经出现，并且手已离开物体。失败是抓空、掉落、碰倒之后停下来，或手臂已经收回。失败后重新再来，算下一次。

手还握着物体、还悬在目标上方、或还在做任务动作时，不要判 finished。看不清就沿用上一次的判断。

只返回 JSON：{"phase": "waiting 或 running 或 finished", "time": 开始或结束发生的时间（秒，按拼图上的时间，waiting 填 null）, "outcome": "success 或 failure 或 unsure", "reason": "一句话说明看到了什么"}"""


def clean_verdict(reply, begin, end):
    phase = reply.get("phase")
    if phase not in PHASES:
        raise model_client.ModelError(f"模型返回了无法识别的判断：{str(phase)[:40]}")
    try:
        stamp = float(reply.get("time"))
    except (TypeError, ValueError):
        stamp = None
    if stamp is None or not begin - 2 <= stamp <= end + 1:
        stamp = None
    outcome = reply.get("outcome")
    return {
        "phase": phase, "time": stamp, "outcome": outcome if outcome in segments.OUTCOMES else "unsure",
        "reason": " ".join(str(reply.get("reason") or "").split())[:200],
    }


class Store:
    """值守过程的状态、判断记录和网页发来的操作，都落在任务目录里。"""

    def __init__(self, folder):
        self.folder = Path(folder)
        (self.folder / "sheets").mkdir(parents=True, exist_ok=True)
        self.offset = 0
        self.sheets = deque()

    def publish(self, state):
        write_json(self.folder / "job.json", state)

    def event(self, **data):
        with (self.folder / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(data, ensure_ascii=False) + "\n")

    def sheet(self, number, data):
        name = f"{number:04d}.jpg"
        (self.folder / "sheets" / name).write_bytes(data)
        self.sheets.append(name)
        if len(self.sheets) > 200:
            (self.folder / "sheets" / self.sheets.popleft()).unlink(missing_ok=True)
        return name

    def commands(self):
        try:
            with (self.folder / "commands.jsonl").open("rb") as stream:
                stream.seek(self.offset)
                lines = stream.read()
        except FileNotFoundError:
            return []
        complete = lines[:lines.rfind(b"\n") + 1]
        self.offset += len(complete)
        return [json.loads(line).get("action") for line in complete.splitlines()]


class Watch:
    def __init__(self, source, new_recorder, judge, store, options, *, pool=None, on_saved=None, autonomy=None):
        self.source, self.new_recorder, self.judge, self.store = source, new_recorder, judge, store
        self.options = options
        self.on_saved = on_saved or (lambda entry: None)
        self.autonomy = autonomy or (lambda: "")
        self.pool = pool or ThreadPoolExecutor(3)
        self.motion = Motion()
        self.images = {key: deque(maxlen=100) for key in CAMERA_KEYS}
        self.phase, self.message = "connecting", "正在连接下位机"
        self.recorder = self.pending = self.answer = self.asked = self.start_image = None
        self.tries = []  # 当前这个包里的每次尝试，空的时候只是缓冲
        self.missing = 0.0
        self.buffer_from = self.cleared = self.asked_at = self.closing_from = self.seen = self.retry_at = 0.0
        self.lost_from = None
        self.failures = self.errors = self.doubts = self.quiet = self.calls = 0
        self.model_error = ""
        self.latency = None
        self.verdicts = deque(maxlen=40)
        self.recordings = []
        self.stopping = self.done = False
        self.stop_reason = self.error = ""
        self.last_state = None
        self.last_active = source.now()

    # ---- 观察 ----

    def label(self, stamp):
        return round(stamp - self.source.origin, 1)

    def observe(self, now):
        busy = self.phase in ("connecting", "recording", "closing") or self.motion.still_for(now) < 5
        images, state = self.source.read(CAMERA_KEYS if busy else CAMERA_KEYS[:1])
        for key, (stamp, payload) in images.items():
            ring = self.images[key]
            if not ring or stamp - ring[-1][0] >= 0.45:
                ring.append((stamp, payload))
        if state:
            self.motion.add(*state)

    def picture(self, key, stamp, tolerance=0.8):
        ring = self.images[key]
        best = min(ring, key=lambda item: abs(item[0] - stamp), default=None)
        return best if best and abs(best[0] - stamp) <= tolerance else None

    def evidence(self, now):
        """拼一张图：头部 8 格按时间排开，下面一行是两只手腕 3 秒前和现在。"""
        if self.phase == "recording":
            begin = max(now - 10.5, self.tries[-1]["start"])
        else:
            begin = max(now - 30, min(now - 10.5, self.cleared - 1), self.source.origin)
        tiles, head = [], CAMERA_KEYS[0]
        stamps = [begin + (now - begin) * i / 7 for i in range(8)]
        if self.start_image and self.phase == "recording":
            stamps = stamps[1:]
            tiles.append(frames.tile(self.start_image[1], head, self.label(self.start_image[0]), mark="START"))
        for stamp in stamps:
            item = self.picture(head, stamp)
            tiles.append(frames.tile(item and item[1], head, self.label(item[0] if item else stamp)))
        for key in CAMERA_KEYS[1:]:
            for stamp in (now - 3, now):
                item = self.picture(key, stamp, 1.6)
                tiles.append(frames.tile(item and item[1], key, self.label(item[0] if item else stamp)))
        return frames.sheet(tiles, 4), begin

    def ask(self, now):
        if self.answer is not None:
            return
        picture, begin = self.evidence(now)
        rows = [[self.label(row[0]), *row[1:]] for row in self.motion.table(max(begin, now - 20), now)]
        if self.phase == "recording":
            start = self.tries[-1]["start"]
            state = f"录制中，本次开始于 {self.label(start)} 秒，已经过 {now - start:.0f} 秒"
        elif self.phase == "closing":
            state = (f"上一次尝试已在 {self.label(self.tries[-1]['end'])} 秒结束，正等手臂停稳。"
                     "新的一次已经开始就判 running 并给出它的开始时间，还没有就判 waiting")
        else:
            state = "等待开始"
        payload = {
            "任务": self.options["task"], "当前状态": state, "现在": self.label(now),
            "上一次判断": self.verdicts[-1]["reason"] if self.verdicts else None,
            "关节动作表": {"列": SUMMARY_COLUMNS, "行": rows},
        }
        program = self.autonomy()
        if program:
            payload["机器人自主程序当前阶段"] = program
        self.calls += 1
        name = self.store.sheet(self.calls, picture)
        self.asked = {"at": now, "begin": begin, "phase": self.phase, "stage": self.stage(), "sheet": name}
        self.asked_at = now
        self.answer = self.pool.submit(self.judge, payload, picture)

    def stage(self):
        return self.phase, len(self.tries), len(self.recordings)

    def silent(self, now):
        """模型连续出错，或者这一问迟迟没有回音。"""
        return self.failures >= FAILURES or self.answer is not None and now - self.asked["at"] > SILENT_S

    def harvest(self, now):
        """取回模型的判断。问的时候和现在不是同一阶段的，只记录不采用。"""
        if self.answer is None or not self.answer.done():
            return None
        future, asked, self.answer = self.answer, self.asked, None
        try:
            reply, seconds = future.result()
            verdict = clean_verdict(reply, self.label(asked["begin"]), self.label(asked["at"]))
        except model_client.ModelStopped:
            return None
        except Exception as exc:  # 任何模型问题都不能让录制中断
            self.failures += 1
            self.model_error = str(exc) or type(exc).__name__
            self.store.event(t=self.label(now), error=self.model_error, asked=asked["phase"], sheet=asked["sheet"])
            return None
        self.failures, self.model_error, self.latency = 0, "", round(seconds, 1)
        used = asked["stage"] == self.stage()
        entry = {"t": self.label(asked["at"]), "asked": asked["phase"], **verdict, "seconds": self.latency,
                 "sheet": asked["sheet"], "used": used}
        self.verdicts.append(entry)
        self.store.event(**entry)
        if verdict["time"] is not None:
            verdict["time"] += self.source.origin
        return {**verdict, "until": asked["at"]} if used else None

    # ---- 录制 ----

    def arm(self, now):
        self.phase, self.message = "starting", "正在启动缓冲录制"
        self.recorder = self.new_recorder()
        self.pending = self.pool.submit(self.recorder.start)

    def begin(self, now, event, decided_by, reason):
        """这段缓冲里有任务了。模型给的时刻只准到一两秒，往前补到手臂动起来的时候。"""
        onset = self.motion.onset(event)
        self.missing = round(max(0.0, self.buffer_from - onset), 1)
        self.attempt(now, max(onset, self.buffer_from), decided_by, reason)

    def attempt(self, now, start, decided_by, reason):
        self.tries.append({"start": start, "start_by": decided_by, "start_reason": reason})
        self.start_image = self.picture(CAMERA_KEYS[0], start - 0.3, 3.0)
        self.phase, self.asked_at = "recording", now
        self.doubts = self.quiet = 0
        self.store.event(t=self.label(now), action="begin", start=self.label(start), decided_by=decided_by, reason=reason)

    def close(self, now, end, outcome, decided_by, reason, *, seen=None, immediately=False):
        """这次尝试结束。seen 是模型看到的最后一刻，之后手臂又动了就要再看一眼。"""
        current = self.tries[-1]
        end = min(max(end, current["start"] + 1), now)
        current.update(end=end, outcome=outcome, end_by=decided_by, reason=reason)
        self.store.event(t=self.label(now), action="end", end=self.label(end), outcome=outcome,
                         decided_by=decided_by, reason=reason)
        self.phase, self.closing_from, self.cleared = "closing", now, end
        self.seen = now if seen is None else seen
        if immediately:
            self.save(now)

    def retract(self, now, verdict):
        """模型改判为还没开始，撤回这一次。包里已有做完的尝试时照常收尾。"""
        self.tries.pop()
        self.store.event(t=self.label(now), action="retract", reason=verdict["reason"])
        self.start_image, self.cleared = None, verdict["until"]
        if self.tries:
            self.phase, self.closing_from, self.seen = "closing", now, verdict["until"]
        else:
            self.phase, self.message = "armed", "模型改判为还没开始：" + verdict["reason"]

    def save(self, now):
        """结束当前 bag。没有尝试的是缓冲：有过动作就留在下位机备查，没动过才换掉。"""
        entry = None
        if self.tries:
            entry = {
                "kind": "task", "start_s": self.label(self.tries[0]["start"]), "end_s": self.label(self.tries[-1]["end"]),
                "missing_s": self.missing,
                "tries": [{"start_s": self.label(item["start"]), "end_s": self.label(item["end"]),
                           "marks": [item["start"], item["end"]],
                           **{key: item[key] for key in ("outcome", "reason", "start_by", "start_reason", "end_by")}}
                          for item in self.tries],
            }
        elif self.motion.moved_since(self.buffer_from):
            entry = {"kind": "skipped", "start_s": self.label(self.buffer_from), "end_s": self.label(now),
                     "reason": self.verdicts[-1]["reason"] if self.verdicts else "模型没有判定为任务"}
        self.phase, self.message = "saving", "正在保存" if entry else "正在换新的缓冲"
        self.entry = entry
        self.pending = self.pool.submit(self.recorder.finish, entry is not None)

    def saved(self, now):
        entry, self.entry = self.entry, None
        try:
            result = self.pending.result()
        except (RecorderError, OSError, ValueError, subprocess.SubprocessError) as exc:
            result = None
            self.errors += 1
            if entry:
                entry.update(stage="failed", error=str(exc), file=self.recorder.file)
        else:
            self.errors = 0
        if entry:
            entry["n"] = len(self.recordings) + 1
            if result is not None:
                entry.update(result, stage="saved")
                for item in entry.get("tries", ()):
                    item["marks"] = [self.recorder.bag_time(stamp) for stamp in item["marks"]]
            self.recordings.append(entry)
            self.store.event(t=self.label(now), action="saved", **{k: entry.get(k) for k in ("n", "kind", "file", "error")})
            if entry["kind"] == "task":
                self.last_active = now
                if result is not None:
                    self.on_saved(entry)
        self.start_image = self.pending = None
        self.tries, self.missing = [], 0.0
        count = sum(len(item.get("tries", ())) for item in self.recordings)
        if self.options.get("limit") and count >= self.options["limit"]:
            self.stop("已录够设定的条数")
        elif now - self.last_active > IDLE_LIMIT_S:
            self.stop(f"{IDLE_LIMIT_S / 60:.0f} 分钟没有等到任务，已自动停止")
        if self.stopping:
            self.done = True
        elif self.errors >= 3:
            self.fail(f"连续 {self.errors} 次没有保存成功")
        else:
            self.arm(now)

    def stop(self, reason):
        self.stopping = True
        self.stop_reason = self.stop_reason or reason

    def fail(self, message):
        self.error, self.done = message, True

    # ---- 各阶段 ----

    def on_connecting(self, now, verdict):
        missing = self.source.missing(self.images_ready())
        if not missing:
            self.arm(now)
        elif self.stopping:
            self.done = True
        elif now - self.source.origin > 30:
            problem = self.source.problem
            if problem:
                self.fail("连不上下位机。请在「设备现场」确认机器人已开机、连接正常后再试。原因：" + problem)
            else:
                self.fail("等不到" + "、".join(missing) + "的数据，请先在「设备现场」检查")

    def images_ready(self):
        return {key for key, ring in self.images.items() if ring}

    def on_starting(self, now, verdict):
        if self.pending is None:
            if self.stopping:
                self.done = True
            elif now >= self.retry_at:
                self.arm(now)
            return
        if not self.pending.done():
            return
        try:
            self.pending.result()
        except (RecorderError, OSError, ValueError, subprocess.SubprocessError) as exc:
            self.pending = None
            busy = getattr(exc, "busy", False)
            self.errors = 0 if busy else self.errors + 1
            self.message = "下位机正在录别的，等它结束后自动继续" if busy else f"录制没有启动，稍后重试：{exc}"
            self.retry_at = now + (10 if busy else 5)
            if self.errors >= 3:
                self.fail(f"下位机录制连续 {self.errors} 次没有启动：{exc}")
            return
        self.pending, self.errors = None, 0
        self.phase = "armed"
        self.buffer_from = now
        # 上一段收尾时就在动的话，动作起点仍要算进来。
        self.cleared = min(now, self.motion.last or now) if self.motion.still_for(now) > STILL_S else self.motion.onset(now)
        self.message = "等机器人开始，手臂一动就问模型"

    def on_armed(self, now, verdict):
        if self.stopping or not self.recorder.running():
            return self.save(now)
        run = self.motion.runs[-1] if self.motion.runs else None
        if verdict:
            if verdict["phase"] == "waiting":
                self.cleared = verdict["until"]
                self.quiet += 1
                self.message = "还没开始：" + verdict["reason"]
            else:
                running = verdict["phase"] == "running"
                event = verdict["time"] if running and verdict["time"] else run[0] if run else verdict["until"]
                self.begin(now, event, "model", verdict["reason"])
                if not running:
                    self.close(now, verdict["time"] or self.motion.last or now, verdict["outcome"], "model",
                               verdict["reason"], seen=verdict["until"])
                return
        moved = self.motion.moved_since(self.cleared)
        if moved:
            since = max(run[0], self.cleared)
            if self.silent(now) and run[1] - since >= 3:
                return self.begin(now, since, "local", "模型没有回应，按手臂动作开始")
            if now - self.asked_at >= min(8.0, ASK_ARMED_S * 1.3 ** self.quiet) and run[1] - run[0] >= 0.7:
                self.ask(now)
        age = now - self.buffer_from
        if self.answer is None and (age >= BUFFER_S and self.motion.still_for(now) >= 2 and not moved or age >= BUFFER_HARD_S):
            self.save(now)

    def on_recording(self, now, verdict):
        still, last, current = self.motion.still_for(now), self.motion.last or now, self.tries[-1]
        if verdict:
            self.quiet = self.quiet + 1 if still >= STILL_S else 0
            self.doubts = self.doubts + 1 if verdict["phase"] == "waiting" else 0
            if verdict["phase"] == "running":
                self.seen = verdict["until"]
            elif verdict["phase"] == "finished":
                return self.close(now, verdict["time"] or last, verdict["outcome"], "model", verdict["reason"],
                                  seen=verdict["until"])
            elif self.doubts >= 2 and still >= STILL_S or self.doubts >= 4:
                return self.retract(now, verdict)
        self.message = f"录制中，已录 {now - current['start']:.0f} 秒"
        # 停着不动时模型仍说在做（比如抓着东西停顿），就听模型的，最多再等到 STILL_HARD_S。
        holding = self.seen > last + STILL_S and self.doubts == 0
        interval = min(ASK_LIMIT_S, ASK_RECORDING_S * 1.5 ** self.quiet) if still >= STILL_S else ASK_RECORDING_S
        if self.stopping:
            self.close(now, last, "unsure", "manual", "手动停止值守", immediately=True)
        elif not self.recorder.running():
            self.close(now, last, "unsure", "local", f"下位机录制提前结束：{self.recorder.ended}", immediately=True)
        elif now - current["start"] >= self.options["max_seconds"]:
            self.close(now, last, "unsure", "local", f"达到最长时长 {self.options['max_seconds']} 秒", immediately=True)
        elif still >= STILL_HARD_S or still >= STILL_END_S and not holding:
            self.close(now, last, "unsure", "local", f"机器人静止超过 {still:.0f} 秒")
        elif still >= CLOSE_LOCAL_S and self.silent(now):
            self.close(now, last, "unsure", "local", f"模型没有回应，静止 {still:.0f} 秒后结束")
        elif now - self.asked_at >= interval or (
            still >= STILL_S and self.asked_at < last + STILL_S and now - self.asked_at >= 1.5
        ):
            self.ask(now)

    def on_closing(self, now, verdict):
        """等手臂停稳再收尾。新的一次已经开始就接着录，不在动作中间截断。"""
        self.message = "模型判断已结束，等手臂停稳"
        waited, previous = now - self.closing_from, self.tries[-1]
        if self.stopping or not self.recorder.running():
            return self.save(now)
        if verdict and verdict["phase"] == "running":
            if now - self.buffer_from > BUFFER_HARD_S + self.options["max_seconds"]:
                return self.save(now)  # 包太长了，后面的留给下一个包
            if verdict["time"] is not None and verdict["time"] >= previous["end"] - 1:
                return self.attempt(now, max(self.motion.onset(verdict["time"]), previous["end"]), "model", verdict["reason"])
            # 说的还是刚才那一次，结束判早了。
            self.phase, self.asked_at, self.doubts, self.quiet = "recording", now, 0, 0
            self.store.event(t=self.label(now), action="reopen", reason=verdict["reason"])
            return
        if verdict:
            self.cleared = self.seen = verdict["until"]
        still, unseen = self.motion.still_for(now) >= STILL_S, self.motion.moved_since(self.seen + UNSEEN_S)
        if waited >= 1 and still and (not unseen or self.silent(now) and waited >= CLOSE_LOCAL_S):
            self.save(now)
        elif self.silent(now) and waited >= CLOSE_LOCAL_S:
            start = max(self.motion.onset(self.motion.last), previous["end"])
            self.attempt(now, start, "local", "模型没有回应，按手臂动作开始")
        elif waited >= CLOSE_HARD_S or waited >= CLOSE_LIMIT_S and self.answer is None and now - self.seen <= ASK_RECORDING_S * 2:
            self.save(now)  # 手臂一直在动，但模型刚确认过不是新的一次
        elif waited >= 1.5 and now - self.asked_at >= ASK_RECORDING_S:
            self.ask(now)

    def on_saving(self, now, verdict):
        if self.pending.done():
            self.saved(now)

    # ---- 主循环 ----

    def command(self, action, now):
        if action == "stop":
            self.stop("手动停止值守")
        elif action == "begin" and self.phase == "armed":
            self.begin(now, now, "manual", "手动开始")
        elif action == "end" and self.phase == "recording":
            self.close(now, now, "unsure", "manual", "手动结束", immediately=True)  # 以人为准，不再问模型

    def step(self):
        now = self.source.now()
        self.observe(now)
        for action in self.store.commands():
            self.command(action, now)
        if self.source.live:
            if not self.source.problem:
                self.lost_from = None
            elif self.lost_from is None:
                self.lost_from = now
            elif now - self.lost_from > LOST_LIMIT_S and self.phase != "connecting":
                self.stop("和下位机断开超过 1 分钟")
        elif self.source.finished:
            self.stop("回放结束")
        getattr(self, "on_" + self.phase)(now, self.harvest(now))
        self.publish(now)

    def state(self, now):
        return {
            "phase": self.phase, "message": self.message, "clock": self.label(now),
            "moving": self.motion.still_for(now) < STILL_S and self.motion.last is not None,
            "started_s": self.label(self.tries[-1]["start"]) if self.tries else None,
            "asking": self.answer is not None, "calls": self.calls, "latency": self.latency,
            "model_error": self.model_error, "problem": self.source.problem,
            "verdicts": list(self.verdicts)[-12:], "sheet": self.asked["sheet"] if self.asked else None,
            "recordings": self.recordings, "stopping": self.stopping,
        }

    def publish(self, now, force=False):
        state = self.state(now)
        changed = {**state, "clock": None} != self.last_state
        if force or changed or now - getattr(self, "published", 0) >= 1:
            self.published = now
            self.last_state = json.loads(json.dumps({**state, "clock": None}))
            self.store.publish({**self.options["public"], **state, "status": "running", "updated": time.time()})

    def run(self):
        try:
            while not self.done:
                self.step()
                self.source.sleep(0.1)
        finally:
            # 出错退出时也让下位机收尾，录到的内容不丢。
            if self.pending is None and self.recorder is not None and self.phase in ("armed", "recording", "closing"):
                self.recorder.finish(True)


class Importer:
    """录完在后台下载并导入，不耽误下一段值守。"""

    def __init__(self, config, store):
        self.config, self.store = config, store
        self.queue = Queue()
        self.thread = Thread(target=self.work, daemon=True)
        self.thread.start()

    def put(self, entry):
        entry["stage"] = "waiting"
        self.queue.put(entry)

    def finish(self):
        self.queue.put(None)
        self.thread.join()

    def work(self):
        while (entry := self.queue.get()) is not None:
            try:
                entry["stage"] = "downloading"
                saved = robot_ssh.download_bag(self.config["connection"], Path(self.config["inbox"]), entry["file"])
                if Path(saved["file"]).parent.name != entry["sha256"]:
                    raise ValueError("下载的 bag 和下位机上的 SHA-256 不一致")
                entry.update(local=saved["file"], stage="importing")
                entry.update(self.load(entry), stage="ready")
            except Exception as exc:  # 单条失败不影响后面的录制，bag 仍在下位机
                entry.update(stage="failed", error=str(exc)[:400] or type(exc).__name__)
            self.store.event(action="import", n=entry["n"], stage=entry["stage"], error=entry.get("error"))

    def load(self, entry):
        request = {
            "root": self.config["episodes"], "inbox": self.config["inbox"], "file": entry["local"],
            "task": self.config["task"], "camera_profile": self.config["camera_profile"],
            "hand_profile": self.config["hand_profile"],
            "model": self.config["public"]["model"],
            "tries": [{key: item[key] for key in ("marks", "outcome", "reason")} for item in entry["tries"]],
        }
        result = subprocess.run(
            [require_python("import"), "-m", "pipeline.collect.import_bag"], cwd=ROOT,
            input=json.dumps(request), capture_output=True, text=True, timeout=1800,
        )
        reply = json.loads(result.stdout.strip().splitlines()[-1]) if result.stdout.strip() else {}
        if result.returncode or "episode_id" not in reply:
            raise ValueError(reply.get("error") or result.stderr.strip()[-300:] or "导入失败")
        return reply


def autonomy_reader(url):
    """自主任务在跑时，把它的阶段也告诉模型。读不到就当没有。"""
    if not url:
        return lambda: ""
    opener = build_opener(ProxyHandler({}))

    def read():
        try:
            with opener.open(url, timeout=1) as response:
                job = json.loads(response.read(1024 * 1024)).get("job") or {}
        except (OSError, ValueError):
            return ""
        return str(job.get("message") or "")[:120] if job.get("status") == "running" else ""

    return read


def main():
    from pipeline.collect.sources import LiveSource, ReplayRecorder, ReplaySource

    folder = Path(sys.argv[1]).resolve()
    config = json.load(sys.stdin)
    store = Store(folder)
    config["public"] = {**config["public"], "id": folder.name, "pid": os.getpid(), "started": time.time()}
    store.publish({**config["public"], "status": "running", "phase": "connecting", "message": "正在检查模型"})
    choice = model_client.choose(config["profile"], config["model"], config["effort"])
    watch = importer = None
    error = ""
    try:
        # 看不了图的模型会一直瞎猜，开始前先用一张测试图挡住。
        checked = model_client.probe(choice, JUDGE_TIMEOUT_S)
        store.event(action="probe", **checked)
        if not checked["sees_images"]:
            raise model_client.ModelError(f"{choice.model} 没有看懂测试图，不能用来判断起停，请换一个能看图的模型")
        config["public"]["probe_s"] = checked["seconds"]

        def judge(payload, picture):
            return model_client.ask(choice, SYSTEM, payload, [("现场拼图", picture)],
                                    timeout_s=JUDGE_TIMEOUT_S, stop=lambda: watch.stopping)

        if config.get("replay"):
            source, new_recorder = ReplaySource(config["replay"]), ReplayRecorder
        else:
            source = LiveSource(config["connection"], config["camera_profile"], config["hand_profile"])
            seconds = BUFFER_HARD_S + 2 * config["max_seconds"] + 60
            new_recorder = lambda: RemoteRecorder(config["connection"], config["name"], seconds)
            importer = Importer(config, store)
        watch = Watch(source, new_recorder, judge, store, config, on_saved=importer and importer.put,
                      autonomy=None if config.get("replay") else autonomy_reader(config.get("autonomy_url")))
        for name in (signal.SIGTERM, signal.SIGINT):
            signal.signal(name, lambda *_: watch.stop("手动停止值守"))
        watch.run()
        error = watch.error
    except Exception as exc:
        error = str(exc) or type(exc).__name__
    state = watch.state(watch.source.now()) if watch else {}
    public = {**config["public"], **state, "phase": "stopped"}
    if importer:
        store.publish({**public, "status": "finishing", "message": "正在下载和导入剩下的录制", "updated": time.time()})
        importer.finish()
    message = error or (watch.stop_reason if watch else "") or "值守已结束"
    store.publish({**public, "status": "failed" if error else "finished", "message": message, "error": error,
                   "ended": time.time(), "updated": time.time()})
    print(datetime.now().isoformat(timespec="seconds"), message, flush=True)
    os._exit(1 if error else 0)  # 不等还卡在网络里的模型请求


if __name__ == "__main__":
    main()
