"""ASPIRE 的本地任务、执行证据与技能记录。"""

import json
import os
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Lock, Thread

from pipeline.aspire.agent_api import model_configuration, model_settings, model_status
from web import aspire_preview, episodes


MODES = {
    "sim": ("仿真 RGB-D 检查", aspire_preview.RUN_FOLDER),
    "replay": ("Release Bag 离线回放", "kuavo/kuavo-bag/00-recorded-demonstration/0000"),
    "compare": ("瓶子感知规则对比", "kuavo/mujoco/00-bottle-perception/0000"),
    "repair": ("智能体自动改代码", "kuavo/mujoco/00-bottle-repair/0000"),
    "evolution": ("进化搜索", "kuavo/mujoco/00-bottle-evolution/0000"),
}
BAG = "pick_up_the_water_bottle_trial_20261112-201918-816113816.bag"
BAG_ID = "6e8cfb6cef6f2158d4f4988007ef5d19b75e9aed494e25c83b8cf79f790160a1"
DOG_FRAMES = (2, 179, 419, 583, 673, 703, 778, 853)
GUIDES = {
    "localize": "目标定位",
    "grasp": "抓取策略",
    "transport": "搬运策略",
    "manipulation": "操作策略",
    "task-exploration": "任务探索",
}
TASK_LOCK = Lock()
task = {"status": "idle"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def get_run(root, mode, run_id):
    if not isinstance(mode, str) or mode not in MODES or not isinstance(run_id, str) or not aspire_preview.RUN_ID.fullmatch(run_id):
        raise aspire_preview.PreviewNotFound("运行记录不存在")
    run = root / "runs/aspire" / mode / MODES[mode][1] / run_id
    if not run.is_dir() or run.resolve() != run:
        raise aspire_preview.PreviewNotFound("运行记录不存在")
    return run


def runs(root):
    result = []
    for mode, (label, folder) in MODES.items():
        for path in (root / "runs/aspire" / mode / folder).glob("run-*"):
            try:
                run = get_run(root, mode, path.name)
                identity = read_json(aspire_preview.artifact(run, "run.json"))
                outcome = read_json(aspire_preview.artifact(run, "outcome.json"))
                if identity.get("status") == "finalized":
                    result.append({
                        "mode": mode, "run": run.name, "label": label,
                        "started_at": identity["started_at"], "ok": outcome["program_ok"],
                    })
            except (OSError, ValueError, KeyError):
                continue
    return sorted(result, key=lambda entry: entry["run"], reverse=True)


def trace(root, mode, run_id):
    run = get_run(root, mode, run_id)
    outcome = read_json(aspire_preview.artifact(run, "outcome.json"))
    events = aspire_preview.artifact(run, "trace/events.jsonl").read_text(encoding="utf-8")
    calls = []
    for folder in sorted((run / "trace/calls").glob("call-*")):
        if folder.resolve() != folder:
            continue
        details = {}
        for name in ("input", "output", "error"):
            try:
                details[name] = read_json(aspire_preview.artifact(run, f"trace/calls/{folder.name}/{name}.json"))
            except aspire_preview.PreviewNotFound:
                continue
        calls.append({"name": folder.name, **details})
    result = read_json(aspire_preview.artifact(run, "source/program-result.json"))
    return {
        "outcome": outcome, "result": result,
        "events": [json.loads(line) for line in events.splitlines()], "calls": calls,
    }


def catalog(root):
    reviews = root / "runs/aspire/review"
    try:
        episode = episodes.get_episode(reviews, BAG_ID)
        samples = [episodes.read_frames(reviews, BAG_ID, index, 1)[0] for index in DOG_FRAMES]
        review = {
            "file": episode["file"], "frame_count": episode["frame_count"],
            "samples": [{"frame": sample["index"], "time_s": sample["time_s"]} for sample in samples],
        }
    except episodes.EpisodeNotFound:
        review = None
    return {
        "runs": runs(root), "review": review, "task": task_status(), "guides": GUIDES,
        "skills": read_skills(root), "model": model_status(),
    }


def task_status():
    with TASK_LOCK:
        return dict(task)


def review_image(root, frame, camera):
    return episodes.read_image(root / "runs/aspire/review", BAG_ID, frame, camera)


def guide(root, key):
    if key not in GUIDES:
        raise aspire_preview.PreviewNotFound("技能资料不存在")
    path = root / ".venv/aspire-upstream/.claude/skills/iterative-debugging/skills" / f"{key}.md"
    if not path.is_file():
        raise aspire_preview.PreviewNotFound("本机缺少 ASPIRE 上游源码")
    return {"title": GUIDES[key], "text": path.read_text(encoding="utf-8")}


def read_skills(root):
    path = root / "runs/aspire/skills.json"
    return read_json(path) if path.is_file() else []


def save_skill(root, body):
    title, note = body.get("title"), body.get("note")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 80:
        raise ValueError("技能标题须为 1–80 个字")
    if not isinstance(note, str) or not 1 <= len(note.strip()) <= 2000:
        raise ValueError("复核笔记须为 1–2000 个字")
    mode, run_id = body.get("mode"), body.get("run")
    run = get_run(root, mode or "", run_id or "")
    outcome = read_json(aspire_preview.artifact(run, "outcome.json"))
    skill = {
        "title": title.strip(), "note": note.strip(), "mode": mode, "run": run_id,
        "task_success": outcome["task_success"],
    }
    directory = root / "runs/aspire"
    with TASK_LOCK:
        skills = read_skills(root)
        if skill not in skills:
            with NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8", delete=False) as stream:
                pending = directory / stream.name
                try:
                    json.dump([skill, *skills], stream, ensure_ascii=False, indent=2)
                    stream.flush()
                    pending.replace(directory / "skills.json")
                finally:
                    pending.unlink(missing_ok=True)
    return skill


def launch(root, mode, use_model=False):
    if not isinstance(mode, str) or mode not in MODES:
        raise ValueError("请选择已配置的 ASPIRE 任务")
    upstream = root / ".venv/aspire-upstream/src"
    if not (upstream / "cap_harness/artifacts.py").is_file():
        raise ValueError("本机缺少 ASPIRE 上游源码")
    model_required = mode == "repair" or (mode == "evolution" and use_model)
    model_env = {}
    if model_required:
        model_env = model_configuration()
        model_settings(model_env)
    if mode in ("sim", "compare", "repair", "evolution"):
        source = root / ".venv/kuavo-assets/xml/scene.xml"
        mesa = "/usr/share/glvnd/egl_vendor.d/50_mesa.json"
        if not os.path.isfile(mesa):
            raise ValueError("本机缺少 Mesa CPU 渲染环境")
        module = {"sim": "sim_observe", "compare": "sim_compare"}.get(mode, "sim_search")
        params = ["--mode", mode] if module == "sim_search" else []
        if mode == "evolution" and use_model:
            params.append("--model")
    else:
        source = root / "datasets/aspire" / BAG
        module = "replay"
        params = ["--task", "pick up the water bottle", "--review-root", "runs/aspire/review"]
    if not source.is_file():
        raise ValueError("本机缺少任务输入文件")
    argv = [sys.executable, "-m", "pipeline.aspire." + module, str(source), *params]
    environment = {
        "PATH": os.defpath, "PYTHONPATH": str(upstream), "PYTHONDONTWRITEBYTECODE": "1",
        "LANG": "C.UTF-8", "MUJOCO_GL": "egl", "LIBGL_ALWAYS_SOFTWARE": "1",
        "__EGL_VENDOR_LIBRARY_FILENAMES": "/usr/share/glvnd/egl_vendor.d/50_mesa.json",
        "CUDA_VISIBLE_DEVICES": "",
        **model_env,
    }

    def execute():
        try:
            proc = subprocess.run(
                argv, cwd=root, env=environment, capture_output=True, text=True, timeout=180,
            )
            result = {
                "status": "finished" if proc.returncode == 0 else "failed",
                "mode": mode, "log": (proc.stderr + proc.stdout)[-2500:],
            }
        except (OSError, subprocess.TimeoutExpired) as exc:
            result = {"status": "failed", "mode": mode, "log": str(exc)}
        with TASK_LOCK:
            task.update(result)

    with TASK_LOCK:
        if task["status"] == "running":
            raise ValueError("已有 ASPIRE 本地任务在运行")
        task.update(status="running", mode=mode, log="")
        Thread(target=execute, daemon=True).start()
        return dict(task)
