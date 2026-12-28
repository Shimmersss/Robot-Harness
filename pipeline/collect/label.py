"""录完以后用选定的模型切段和打标签。

先看整段录制，找出每次尝试的大致起止、任务句和结果，再逐段放大起点、终点和关键动作复核一遍。
起止时间最后贴到关节实际动起来和停下来的时刻，模型只负责判断内容。结果存成草稿，由人在网页上确认。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
from threading import Lock
import time

from pipeline.collect import frames, model_client, motion, segments
from pipeline.collect.runtime import Job, write_json
from pipeline.convert.bag_episode import CAMERA_KEYS, nearest
from web import episodes

TILE = (256, 192)
COLUMNS = 6
MAX_POINTS = 48  # 一次请求最多看多少个时刻，再长就分成几次
STEP_S = (1.0, 2.5)
GAP_S = 0.2  # 相邻对齐帧隔得比这久，导出时补不出 15 Hz
SNAP_S = 3.0
LEAD_S, TAIL_S = 0.5, 1.0
PARALLEL = 3

UNITS = {
    "attempt": "一段是一次完整的尝试：从手臂离开原位去够目标物开始，到结果已经出现、手离开物体并收回为止。失败后重新来，算下一段。",
    "step": "一段是一个连贯的小步骤，比如靠近并抓住、搬到目标上方、松手并收回。相邻步骤首尾相接，每一步用词表里对应的那一句。",
}

LAYOUT = """拼图每一列是同一时刻，从上到下是头部相机、左腕相机、右腕相机，左上角写着时间（秒）。左右按机器人自己的左右算。
关节动作表给出手臂在动的时间段，以及每只手合拢（close）和张开（open）的时刻，这些时间很准，画面只是每隔一会儿抽一张。"""

OVERVIEW = """你在把一台 Kuavo 人形机器人的录制整理成训练数据，要找出其中每一段有用的演示。

{unit}

{layout}

要求：
- 失败的尝试也要单独成段，标成 failure，不要漏掉，也不要和成功的合在一起。
- 不要把这些算进去：人在摆放或拿走物品、机器人静止等待、回零、标定、活动手指。
- task 必须从"任务句"里逐字选一句。{new_task}
- outcome：success 是任务要求的结果在画面里确实出现了，failure 是抓空、掉落、没放进去或中途放弃，看不清就填 unsure。
- hand 填真正操作物体的手，left、right 或 both。
- 没有演示就返回空列表。

只返回 JSON：{{"segments": [{{"start": 秒, "end": 秒, "task": "任务句", "hand": "left", "outcome": "success", "reason": "一句话说明依据"}}], "summary": "一句话概括这段录制"}}"""

REVIEW = """你在复核一段机器人训练数据的起止时间和结果。

{unit}

{layout}
拼图依次是起点附近、过程中、终点附近。

请核对：
- start：手臂为这个任务动起来之前一点点。
- end：结果已经出现、手已离开物体并收回。如果有人的手或身体在这之前进入画面去碰物品，end 要提前到人出现之前。
- outcome：只看画面里真实发生的结果。物体真的到了要求的位置才算 success，看不清填 unsure。
- person：这段时间里画面中有没有人的手或身体。

只返回 JSON：{{"start": 秒, "end": 秒, "outcome": "success 或 failure 或 unsure", "person": true 或 false, "reason": "一句话说明依据"}}"""


class Recording:
    """一段已导入录制的画面和关节数据。"""

    def __init__(self, root, episode_id):
        self.info = episodes.get_episode(root, episode_id)
        path = episodes.episode_path(root, episode_id)
        self.db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
        self.lock = Lock()  # 逐段复核并行取图
        self.rows = self.db.execute("SELECT stamp_ns, head, left_wrist, right_wrist FROM frames ORDER BY id").fetchall()
        self.times = [row[0] / 1e9 for row in self.rows]
        self.states = [json.loads(row[0]) for row in self.db.execute("SELECT state FROM frames ORDER BY id")]
        self.duration = self.info["duration_s"]
        self.runs = motion.runs(self.times, self.states)
        self.events = motion.hand_events(self.times, self.states)

    def column(self, stamp):
        """某一时刻三路相机的小图。附近没有对齐帧时留空。"""
        index = nearest(self.times, stamp, 0.5)
        if index is None:
            return [frames.tile(None, camera, stamp, size=TILE) for camera in CAMERA_KEYS]
        tiles = []
        for camera, image in zip(CAMERA_KEYS, self.rows[index][1:]):
            with self.lock:
                (payload,) = self.db.execute(
                    "SELECT payload FROM images WHERE camera = ? AND id = ?", (camera, image)).fetchone()
            tiles.append(frames.tile(payload, camera, self.times[index], size=TILE))
        return tiles

    def sheets(self, stamps, label):
        """每张拼图最多 6 个时刻，时刻横着排。"""
        result = []
        for first in range(0, len(stamps), COLUMNS):
            part = stamps[first:first + COLUMNS]
            columns = [self.column(stamp) for stamp in part]
            tiles = [column[row] for row in range(len(CAMERA_KEYS)) for column in columns]
            result.append((f"{label} {part[0]:.1f}–{part[-1]:.1f} 秒", frames.sheet(tiles, len(part))))
        return result

    def activity(self, begin, end):
        return {
            "手臂在动的时间段": [[round(max(a, begin), 1), round(min(b, end), 1)] for a, b in self.runs if b > begin and a < end],
            "手指事件": [e for e in self.events if begin <= e["t"] <= end],
        }

    def gaps(self):
        """整段录制里缺画面或缺指令的地方。"""
        edges = [0.0, *self.times, self.duration]
        return [(a, b) for a, b in zip(edges, edges[1:]) if b - a > GAP_S]

    def broken(self, begin, end):
        """中间缺帧的段导不出来。两头缺的不算，导出时自然少几帧。"""
        inside = [t for t in self.times if begin <= t <= end]
        return any(b - a > GAP_S for a, b in zip(inside, inside[1:]))


def windows(recording):
    """长录制在静止最久的地方断开，免得把一次尝试切成两半。"""
    if not recording.times:
        return []
    begin, end = recording.times[0], recording.times[-1]
    limit = MAX_POINTS * STEP_S[1]
    parts = []
    while end - begin > limit:
        still = [(b[0] - a[1], (a[1] + b[0]) / 2) for a, b in zip(recording.runs, recording.runs[1:])
                 if begin + limit / 3 < (a[1] + b[0]) / 2 < begin + limit]
        cut = max(still)[1] if still else begin + limit
        parts.append((begin, cut))
        begin = cut
    return [*parts, (begin, end)]


def even(begin, end, count):
    return [begin + (end - begin) * i / max(1, count - 1) for i in range(count)]


def overview(recording, options, ask):
    """逐个时间窗找出所有尝试。"""
    system = OVERVIEW.format(
        unit=UNITS[options["unit"]], layout=LAYOUT,
        new_task="实在没有合适的，可以照同样的语言和写法新写一句。" if options["allow_new"] else "",
    )
    hints = [{k: s[k] for k in ("start_s", "end_s", "outcome", "note")} for s in options["hints"]]
    found, notes, replies = [], [], []
    for begin, end in windows(recording):
        step = min(max((end - begin) / MAX_POINTS, STEP_S[0]), STEP_S[1])
        count = max(2, round((end - begin) / step) + 1)
        payload = {
            "任务句": options["tasks"], "本次要看的范围": [round(begin, 1), round(end, 1)],
            "关节动作表": recording.activity(begin, end),
            "录制时的粗略判断，仅供参考": [h for h in hints if h["end_s"] > begin and h["start_s"] < end],
        }
        reply = ask(system, payload, recording.sheets(even(begin, end, count), "全程"))
        replies.append(reply)
        items = reply.get("segments")
        if not isinstance(items, list):
            raise model_client.ModelError("模型没有给出分段列表")
        found += [item for item in items if isinstance(item, dict)]
        notes.append(" ".join(str(reply.get("summary") or "").split())[:200])
    return found, " ".join(filter(None, notes)), replies


def review(recording, options, item, ask):
    begin, end = item["start"], item["end"]
    events = [e["t"] for e in recording.events if begin <= e["t"] <= end]
    middle = sorted(events[:3] + events[-3:] if len(events) > COLUMNS else events) or even(begin, end, COLUMNS + 2)[1:-1]
    low, high = recording.times[0], recording.times[-1]
    clamp = lambda stamps: [min(max(s, low), high) for s in stamps]
    images = [
        *recording.sheets(clamp(even(begin - 1.5, begin + 1.5, COLUMNS)), "起点附近"),
        *recording.sheets(clamp(middle), "过程中"),
        *recording.sheets(clamp(even(end - 3, end + 2, COLUMNS)), "终点附近"),
    ]
    payload = {"任务": item["task"], "初步判断": {k: item[k] for k in ("start", "end", "outcome", "reason")},
               "关节动作表": recording.activity(begin - 3, end + 3)}
    return ask(REVIEW.format(unit=UNITS[options["unit"]], layout=LAYOUT), payload, images)


def number(value, fallback):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return fallback
    return value if value == value and abs(value) < 1e6 else fallback


def snap(recording, begin, end, low, high):
    """起点贴到动起来前半秒，终点贴到停下来后一秒。模型看的是抽帧，时间只准到一秒左右。

    终点最多往后挪 1.5 秒，再往后可能已经是人在复位物品。
    """
    inside = [run for run in recording.runs if run[1] > begin - 1 and run[0] < end + 1]
    if inside:
        moved, stopped = inside[0][0] - LEAD_S, inside[-1][1] + TAIL_S
        begin = moved if abs(moved - begin) <= SNAP_S else begin
        end = min(stopped, end + SNAP_S / 2) if abs(stopped - end) <= SNAP_S else end
    return max(low, begin), min(high, end)


def coarse(recording, options, found):
    """第一遍的结果：丢掉不成段的，任务句对不上词表的标出来。"""
    items = []
    for item in found:
        begin, end = number(item.get("start"), None), number(item.get("end"), None)
        if begin is None or end is None:
            continue
        begin, end = max(begin, recording.times[0]), min(end, recording.times[-1])
        if end - begin < segments.MIN_SECONDS:
            continue
        task, issues = " ".join(str(item.get("task") or "").split()), []
        if task not in options["tasks"]:
            if task and options["allow_new"]:
                issues.append("模型新写的任务句，请核对")
            else:
                task = options["tasks"][0]
                issues.append("模型没有从任务句里选，请核对任务")
        hand = item.get("hand") if item.get("hand") in ("left", "right", "both") else ""
        outcome = item.get("outcome") if item.get("outcome") in segments.OUTCOMES else "unsure"
        items.append({"start": begin, "end": end, "task": task, "hand": hand, "outcome": outcome,
                      "reason": " ".join(str(item.get("reason") or "").split())[:200], "issues": issues})
    return sorted(items, key=lambda item: item["start"])


def label(recording, options, ask, progress=lambda text: None):
    """返回 (分段, 概括, 模型原始回复)。"""
    if not recording.times:
        return [], "没有可用的对齐帧", {}
    progress("正在看整段录制")
    found, summary, replies = overview(recording, options, ask)
    items = coarse(recording, options, found)
    checks = [None] * len(items)
    if items:
        progress(f"找到 {len(items)} 段，正在逐段复核")
        with ThreadPoolExecutor(PARALLEL) as pool:
            jobs = [pool.submit(review, recording, options, item, ask) for item in items]
            for index, job in enumerate(jobs):
                try:
                    checks[index] = job.result()
                except model_client.ModelStopped:
                    raise
                except model_client.ModelError as exc:
                    items[index]["issues"].append(f"没有复核成功：{exc}")
                progress(f"找到 {len(items)} 段，已复核 {index + 1} 段")
    result = []
    for index, (item, check) in enumerate(zip(items, checks)):
        begin, end = item["start"], item["end"]
        if check:
            begin, end = number(check.get("start"), begin), number(check.get("end"), end)
            if abs(begin - item["start"]) > 6 or abs(end - item["end"]) > 6:
                begin, end = item["start"], item["end"]
                item["issues"].append("两遍判断的起止时间差太多，请核对")
            if check.get("outcome") in segments.OUTCOMES and check["outcome"] != item["outcome"]:
                item["issues"].append("两遍判断的结果不同，请核对")
                item["outcome"] = "unsure" if "unsure" not in (check["outcome"], item["outcome"]) else check["outcome"]
            if check.get("person") is True:
                item["issues"].append("画面里有人")
            item["reason"] = " ".join(str(check.get("reason") or item["reason"]).split())[:300]
        low = result[-1]["end_s"] if result else recording.times[0]
        high = min(recording.times[-1], items[index + 1]["start"]) if index + 1 < len(items) else recording.times[-1]
        if check and check.get("person") is True:
            high = min(high, end)  # 有人入镜，终点不再往后挪
        begin, end = snap(recording, max(begin, low), min(end, high), low, high)
        if end - begin < segments.MIN_SECONDS:
            continue
        if recording.broken(begin, end):
            item["issues"].append("中间缺画面或指令，导出时会跳过")
        result.append({"start_s": begin, "end_s": end, "task": item["task"], "hand": item["hand"],
                       "outcome": item["outcome"], "note": item["reason"], "issues": item["issues"]})
    return result, summary, {"overview": replies, "review": checks}


def run(folder, config):
    root = Path(config["episodes_root"])
    job = Job(folder, **config["public"], items=[{"id": i, "state": "waiting"} for i in config["episodes"]])
    choice = model_client.choose(config["profile"], config["model"], config["effort"])
    checked = model_client.probe(choice, config["timeout_s"])
    if not checked["sees_images"]:
        raise model_client.ModelError(f"{choice.model} 没有看懂测试图，请换一个能看图的模型")

    def ask(system, payload, images):
        return model_client.ask(choice, system, payload, images, timeout_s=config["timeout_s"], max_tokens=16384)[0]

    failed = 0
    for item in job.data["items"]:
        began = time.time()
        item.update(state="running", message="正在读取录制")
        job.save()
        try:
            recording = Recording(root, item["id"])
            previous = segments.load(root, item["id"]) or {}
            options = {**config, "tasks": config["tasks"] or [recording.info["task"]], "hints": previous.get("segments") or []}
            found, summary, raw = label(recording, options, ask, lambda text: (item.update(message=text), job.save()))
            write_json(Path(folder) / f"{item['id'][:16]}.json", raw)
            segments.save(root, item["id"], recording.duration, found, status="draft", summary=summary,
                          labeled_by={**config["public"], "step": "录后标注"}, labeled_at=datetime.now().isoformat(timespec="seconds"))
            item.update(state="done", segments=len(found), message=summary or f"切出 {len(found)} 段")
        except Exception as exc:  # 一段失败不影响其余录制
            failed += 1
            item.update(state="failed", message=str(exc)[:300] or type(exc).__name__)
        item["seconds"] = round(time.time() - began)
        job.save()
    job.update(status="failed" if failed == len(job.data["items"]) else "finished",
               message=f"{len(job.data['items']) - failed} 段录制已切好" + (f"，{failed} 段失败" if failed else ""))


def main():
    folder, config = Path(sys.argv[1]).resolve(), json.load(sys.stdin)
    try:
        run(folder, config)
    except Exception as exc:
        Job(folder, **config["public"], status="failed", message=str(exc) or type(exc).__name__)
        raise


if __name__ == "__main__":
    main()
