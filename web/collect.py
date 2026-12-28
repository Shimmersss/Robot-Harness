"""「自动采集」页面的接口：值守录制、切段打标签、多段导出。

任务各自在独立进程里运行，这里只负责检查参数、启动和读取进度，不占用训练台，也不控制机器人。
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import signal
from threading import Lock
import time

from pipeline.collect import label, model_client, runtime, segments
from pipeline.convert.bag_episode import CAMERA_PROFILES, HAND_PROFILES
from web import episodes

KINDS = ("watch", "label", "export")
ACTIVE = ("running", "finishing")
EFFORTS = ("default", "minimal", "low", "medium", "high", "xhigh", "auto_max")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
JOB = re.compile(r"(?:watch|label|export)-\d{8}-\d{6}")
START_LOCK = Lock()
PROCESSES = {}


class CollectError(ValueError):
    pass


def jobs_root(cfg):
    return cfg["runs_path"] / "collect"


def read_job(folder):
    """读一个任务的进度。进程没了却没有收尾的，按中断处理。"""
    job = runtime.read_json(folder / "job.json")
    if job and job.get("status") in ACTIVE:
        process = PROCESSES.get(folder.name)
        running = process.poll() is None if process else runtime.alive(job.get("pid"), folder)
        if not running:
            # 刚退出的进程可能正好写完最后一次进度。
            job = runtime.read_json(folder / "job.json", job)
            if job["status"] in ACTIVE:
                job.update(status="failed", message="任务进程已退出，没有正常结束。录制包仍在下位机，可从「录制与回放」下载")
    return job


def latest(cfg, kind):
    folders = sorted((f for f in jobs_root(cfg).glob(f"{kind}-*") if JOB.fullmatch(f.name)), reverse=True)
    return next((job for job in map(read_job, folders[:3]) if job), None)


def state(cfg):
    return {"jobs": {kind: latest(cfg, kind) for kind in KINDS}}


def busy(cfg):
    return any(job and job["status"] in ACTIVE for job in state(cfg)["jobs"].values())


def recordings(cfg):
    """已导入的录制和切段概况，以及本机缺不缺依赖。"""
    root = cfg["episodes_path"]
    labels = segments.catalog(root)
    keep = ("id", "file", "task", "duration_s", "start_ns", "quality", "camera_profile", "hand_profile", "outcome")
    items = [{**{key: item.get(key) for key in keep}, "labels": labels.get(item["id"])}
             for item in episodes.list_episodes(root)]
    missing = {purpose: runtime.HINTS[purpose] for purpose in runtime.NEEDS if runtime.find_python(purpose) is None}
    return {"episodes": items, "missing": missing}


def detail(cfg, episode_id):
    """切段编辑器要用的内容：分段、动作区间、手指开合和缺帧的位置。"""
    root = cfg["episodes_path"]
    recording = label.Recording(root, episode_id)
    try:
        return {
            "id": episode_id, "file": recording.info["file"], "task": recording.info["task"],
            "duration_s": recording.duration, "times": [round(t, 3) for t in recording.times],
            "runs": recording.runs, "events": recording.events,
            "gaps": recording.gaps(),
            "record": segments.load(root, episode_id),
        }
    finally:
        recording.db.close()


def save_segments(cfg, body):
    root, episode_id = cfg["episodes_path"], body.get("id")
    info = episodes.get_episode(root, episode_id)
    current = segments.load(root, episode_id) or {}
    if body.get("updated") != current.get("updated"):
        raise CollectError("这段录制的切段刚被别处改过，请重新打开再改")
    return segments.save(root, episode_id, info["duration_s"], body.get("segments"), status=body.get("status"))


def sheet(cfg, job_id, name):
    if not JOB.fullmatch(job_id or "") or not re.fullmatch(r"\d{4,8}[.]jpg", name or ""):
        raise episodes.EpisodeNotFound("画面不存在")
    path = jobs_root(cfg) / job_id / "sheets" / name
    if not path.is_file():
        raise episodes.EpisodeNotFound("画面已清理")
    return path.read_bytes()


def text(value, label, low, high):
    if not isinstance(value, str) or not low <= len(value.strip()) <= high or any(ord(c) < 32 for c in value.strip()):
        raise CollectError(f"{label}须为 {low} 到 {high} 个字符，不能换行")
    return value.strip()


def whole(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise CollectError(f"{label}须为 {low} 到 {high} 的整数")
    return value


def model_options(body):
    """检查模型选择，返回 (传给子进程的参数, 可以显示的说明)。密钥由子进程自己读取。"""
    effort = body.get("effort", "low")
    if effort not in EFFORTS:
        raise CollectError("思考档位无效")
    model = text(body.get("model") or "", "模型名称", 0, 160)
    try:
        choice = model_client.choose(body.get("profile") or "", model, effort)
    except (ValueError, RuntimeError) as exc:
        raise CollectError(str(exc)) from exc
    return ({"profile": body["profile"], "model": model, "effort": effort},
            {"model": choice.model, "effort": effort})


def probe(body):
    options, _ = model_options(body)
    try:
        return model_client.probe(model_client.choose(**options), 90)
    except model_client.ModelError as exc:
        raise CollectError(str(exc)) from exc


def chosen_episodes(cfg, body):
    ids = body.get("episodes")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 500 or len(set(map(str, ids))) != len(ids):
        raise CollectError("请先选中录制")
    for episode_id in ids:
        episodes.episode_path(cfg["episodes_path"], episode_id)
    return ids


def start(cfg, kind, module, config, public):
    with START_LOCK:
        if (job := latest(cfg, kind)) and job["status"] in ACTIVE:
            raise CollectError("上一个同类任务还没结束")
        folder = jobs_root(cfg) / f"{kind}-{datetime.now():%Y%m%d-%H%M%S}"
        if folder.exists():
            raise CollectError("操作太快，请稍后再试")
        config["public"] = {"kind": kind, **public}
        process = runtime.spawn(kind, module, folder, config, low_priority=kind != "watch")
        PROCESSES[folder.name] = process
        # 子进程启动要一两秒，等它写出第一条进度再返回。
        limit = time.monotonic() + 15
        while time.monotonic() < limit and process.poll() is None and not (folder / "job.json").is_file():
            time.sleep(0.05)
    job = read_job(folder)
    if job is None:
        raise CollectError("任务没有启动：" + (folder / "log.txt").read_text(encoding="utf-8", errors="replace")[-400:])
    return job


def start_watch(cfg, selected, port, body):
    options, public = model_options(body)
    task = text(body.get("task"), "任务描述", 1, 500)
    camera_profile, hand_profile = body.get("camera_profile", "swapped_wrists"), body.get("hand_profile", "swapped_hands")
    if camera_profile not in CAMERA_PROFILES or hand_profile not in HAND_PROFILES:
        raise CollectError("相机或灵巧手映射无效")
    config = {
        **options, "task": task, "camera_profile": camera_profile, "hand_profile": hand_profile,
        "max_seconds": whole(body.get("max_seconds", 300), "单条最长秒数", 10, 1800),
        "limit": whole(body.get("limit", 0), "录制条数", 0, 1000),
        "name": re.sub(r"[^A-Za-z0-9]+", "-", task).strip("-").lower()[:48].strip("-") or "auto",
        "episodes": str(cfg["episodes_path"]), "inbox": str(cfg["bags_path"]),
    }
    if body.get("replay"):
        config["replay"] = str(episodes.episode_path(cfg["episodes_path"], body["replay"]))
    else:
        if not selected or not selected.get("target"):
            raise CollectError("请先在「设备现场」选择下位机连接")
        runtime.require_python("import")
        config.update(connection=selected, autonomy_url=f"http://127.0.0.1:{port}/api/aspire/real/job")
    return start(cfg, "watch", "pipeline.collect.watch", config,
                 {**public, "task": task, "limit": config["limit"], "max_seconds": config["max_seconds"],
                  "replay": body.get("replay") or None})


def command(cfg, body):
    action = body.get("action")
    if action not in ("begin", "end", "stop"):
        raise CollectError("操作无效")
    job = latest(cfg, "watch")
    if not job or job["status"] != "running":
        raise CollectError("现在没有在值守")
    with (jobs_root(cfg) / job["id"] / "commands.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"action": action}) + "\n")
    return job


def start_label(cfg, body):
    options, public = model_options(body)
    tasks = body.get("tasks")
    if not isinstance(tasks, list) or len(tasks) > 100:
        raise CollectError("任务句列表无效")
    tasks = list(dict.fromkeys(text(task, "任务句", 1, 500) for task in tasks))
    if body.get("unit") not in label.UNITS:
        raise CollectError("切法无效")
    ids = chosen_episodes(cfg, body)
    return start(cfg, "label", "pipeline.collect.label", {
        **options, "episodes_root": str(cfg["episodes_path"]), "episodes": ids, "tasks": tasks,
        "allow_new": body.get("allow_new") is True, "unit": body["unit"], "timeout_s": 900,
    }, public)


def start_export(cfg, body):
    name = body.get("name")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise CollectError("数据集名称须以字母或数字开头，最多 64 个字符，仅可用字母、数字、下划线和连字符")
    groot = body.get("groot") is True
    for item in [name] + ([f"{name}-groot"] if groot else []):
        if (cfg["datasets_path"] / item).exists():
            raise CollectError(f"数据集 {item} 已存在，请换一个名称")
    outcomes = body.get("outcomes")
    if not isinstance(outcomes, list) or not outcomes or not set(outcomes) <= set(segments.OUTCOMES):
        raise CollectError("请选择要导出成功还是失败的段")
    if groot and not cfg["nvidia_converter"].is_file():
        raise CollectError("缺少 NVIDIA 转换器，请按 web/README.md 安装，或先只生成 LeRobot v3")
    ids = chosen_episodes(cfg, body)
    return start(cfg, "export", "pipeline.collect.export", {
        "episodes_root": str(cfg["episodes_path"]), "datasets": str(cfg["datasets_path"]), "runs": str(cfg["runs_path"]),
        "converter": str(cfg["nvidia_converter"]), "name": name, "episodes": ids, "outcomes": outcomes,
        "confirmed_only": body.get("include_drafts") is not True, "groot": groot,
        "head_rotation": 0 if body.get("keep_head") is True else 180,
    }, {"name": name, "outcomes": outcomes})


def cancel(cfg, body):
    """停止切段或导出。已经切好的录制保留，没写完的数据集不会出现。"""
    kind = body.get("kind")
    if kind not in ("label", "export"):
        raise CollectError("操作无效")
    job = latest(cfg, kind)
    if not job or job["status"] not in ACTIVE:
        raise CollectError("任务已经结束")
    folder = jobs_root(cfg) / job["id"]
    if runtime.alive(job.get("pid"), folder):
        os.killpg(os.getpgid(job["pid"]), signal.SIGTERM)
        limit = time.monotonic() + 10
        while time.monotonic() < limit and runtime.alive(job["pid"], folder):
            time.sleep(0.1)
    job.update(status="stopped", message="已停止")
    for item in job.get("items", []):
        if item["state"] in ("waiting", "running"):
            item.update(state="stopped", message="")
    runtime.write_json(folder / "job.json", job)
    return job


def handle_get(cfg, path, query):
    """返回 (JSON 或图片字节, 类型)。"""
    if path == "/api/collect/state":
        return state(cfg), None
    if path == "/api/collect/recordings":
        return recordings(cfg), None
    if path == "/api/collect/segments":
        return detail(cfg, query.get("id")), None
    if path == "/api/collect/sheet":
        return sheet(cfg, query.get("job"), query.get("name")), "image/jpeg"
    raise episodes.EpisodeNotFound("未找到")


def handle_post(cfg, path, selected, port, body):
    if path == "/api/collect/watch":
        return start_watch(cfg, selected, port, body)
    if path == "/api/collect/command":
        return command(cfg, body)
    if path == "/api/collect/probe":
        return probe(body)
    if path == "/api/collect/label":
        return start_label(cfg, body)
    if path == "/api/collect/segments":
        return save_segments(cfg, body)
    if path == "/api/collect/export":
        return start_export(cfg, body)
    if path == "/api/collect/cancel":
        return cancel(cfg, body)
    raise episodes.EpisodeNotFound("未找到")
