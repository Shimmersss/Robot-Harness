"""训练模板解析、提交和历史记录。执行与取消由 job_runner 负责。"""

import json
import math
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

from pipeline.gr00t import training as groot_training
from web import job_runner
from web.job_runner import refresh_job

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
STEP_RE = re.compile(r"\bstep['\"]?\s*[:=]\s*(\d+(?:\.\d+)?)([KkMm]?)")
LOSS_RE = re.compile(r"\bloss['\"]?\s*[:=]\s*([0-9]*\.?[0-9]+(?:[eE][-+]?\d+)?)")


def scan_datasets(cfg):
    out = []
    root = cfg["datasets_path"]
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        info_file = d / "meta" / "info.json"
        if d.name.startswith(".") or not info_file.is_file():
            continue
        try:
            info = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        feats = info.get("features") or {}
        out.append(
            {
                "name": d.name,
                "path": str(d),
                "version": info.get("codebase_version"),
                "robot_type": info.get("robot_type"),
                "episodes": info.get("total_episodes"),
                "frames": info.get("total_frames"),
                "fps": info.get("fps"),
                "cameras": [k for k in feats if k.startswith("observation.images")],
                "action_dim": (feats.get("action") or {}).get("shape"),
                "state_dim": (feats.get("observation.state") or {}).get("shape"),
            }
        )
    return out


class BadRequest(Exception):
    pass


def as_int(value, name, lo, hi):
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise BadRequest(f"{name} 必须是整数")
    if not lo <= n <= hi:
        raise BadRequest(f"{name} 必须在 {lo} 到 {hi} 之间")
    return n


def build_command(cfg, body, job_id="<任务编号>"):
    """按模板和校验过的参数生成 argv 和工作目录。"""
    name = body.get("template")
    tpl = cfg["templates"].get(name) if isinstance(name, str) else None
    if not tpl:
        raise BadRequest("未知的训练模板")
    steps = as_int(body.get("steps"), "步数", 1, 5_000_000)
    batch = as_int(body.get("batch"), "批量", 1, 1024)

    dataset, dataset_path = "", ""
    if tpl.get("needs_dataset"):
        version = tpl.get("dataset_version")
        known = {d["name"]: d["path"] for d in scan_datasets(cfg) if not version or d["version"] == version}
        dataset = body.get("dataset")
        if not isinstance(dataset, str) or dataset not in known:
            raise BadRequest(f"请选择一个已有的 {version} 数据集" if version else "请选择一个已有的数据集")
        dataset_path = known[dataset]

    cwd = tpl.get("cwd") or ""
    if tpl.get("requires_cwd") and not cwd:
        raise BadRequest(f"先在 web/commands.json 里给模板 {name} 填写 cwd（模型仓库路径）")
    cwd_path = Path(cwd).expanduser() if cwd else ROOT
    if not cwd_path.is_dir():
        raise BadRequest(f"工作目录不存在: {cwd_path}")

    values = {
        "python": sys.executable,
        "web": str(WEB),
        "pipeline": str(ROOT / "pipeline"),
        "dataset": dataset,
        "dataset_path": dataset_path,
        "steps": steps,
        "batch": batch,
        "out": str(cfg["runs_path"] / job_id / "output"),
    }
    runtime = tpl.get("runtime")
    if runtime not in (None, "groot"):
        raise BadRequest(f"模板 {name} 的 runtime 无效")
    if runtime == "groot":
        try:
            groot_training.validate_dataset(Path(dataset_path))
        except groot_training.TrainingSetupError as e:
            raise BadRequest(str(e)) from e
        cwd_path, groot_python, groot_model = groot_training.runtime(ROOT)
        values.update(
            groot_python=str(groot_python),
            groot_model=str(groot_model),
            groot_modality=str(groot_training.MODALITY_CONFIG),
            save_steps=min(steps, 1000),
        )
    argv = [a.format_map(values) for a in tpl["argv"]]
    if runtime == "groot":
        optimizer = os.environ.get("KUAVO_GROOT_OPTIM", "adamw_torch")
        if optimizer not in ("adamw_torch", "adamw_bnb_8bit"):
            raise BadRequest("KUAVO_GROOT_OPTIM 须为 adamw_torch 或 adamw_bnb_8bit")
        launcher = groot_training.MODALITY_CONFIG.with_name("launch_finetune.py")
        argv[2:4] = [str(launcher), optimizer]
    chosen = body.get("options") or {}
    for key, opt in (tpl.get("options") or {}).items():
        on = bool(chosen.get(key, opt.get("default", False)))
        argv += opt.get("on" if on else "off", [])
    params = {"steps": steps, "batch": batch, "dataset": dataset}
    return tpl, argv, cwd_path, params


def job_dir(cfg, job_id):
    if not isinstance(job_id, str) or not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[A-Za-z0-9_]+", job_id):
        raise BadRequest("任务编号无效")
    d = cfg["runs_path"] / job_id
    if not d.is_dir() or d.is_symlink():
        raise BadRequest("任务不存在")
    return d


def list_jobs(cfg):
    root = cfg["runs_path"]
    if not root.is_dir():
        return []
    jobs = []
    for d in sorted(root.iterdir(), reverse=True):
        if not d.is_symlink() and (d / "job.json").is_file():
            try:
                jobs.append(refresh_job(d))
            except (OSError, ValueError, KeyError):
                continue
    return sorted(jobs, key=lambda j: j.get("submitted") or j.get("started") or 0, reverse=True)


def start_job(cfg, body):
    name = body.get("template")
    job_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{name}_{secrets.token_hex(4)}"
    tpl, argv, cwd, params = build_command(cfg, body, job_id)
    env = None
    if name == "smolvla":
        try:
            subprocess.run(
                ["bash", str(ROOT / "pipeline/smolvla/train_short.sh"), "--check"],
                check=True,
                capture_output=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise BadRequest(
                "找不到 LeRobot 环境，激活环境或设置 LEROBOT_ENV。" + tpl.get("requires_hint", "")
            ) from exc
    if tpl.get("runtime") == "groot":
        try:
            groot_training.check_runtime(*groot_training.runtime(ROOT))
        except groot_training.TrainingSetupError as e:
            raise BadRequest(str(e)) from e
        env = {
            **os.environ,
            "HF_HOME": str(cfg["runs_path"] / ".groot-cache" / "huggingface"),
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "WANDB_MODE": "disabled",
        }
    for tool in tpl.get("requires_paths") or []:
        path = Path(os.path.expandvars(tool)).expanduser()
        if not path.exists():
            raise BadRequest(f"本机缺少训练环境：{path}。{tpl.get('requires_hint', '')}".strip())
    job = {
        "id": job_id,
        "template": name,
        "label": tpl["label"],
        "argv": argv,
        "cwd": str(cwd),
        "params": params,
    }
    if params["dataset"]:
        job["dataset_path"] = str(cfg["datasets_path"] / params["dataset"])
        digest = body.get("expected_sha256")
        if digest:
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise BadRequest("数据集摘要格式错误")
            job["expected_sha256"] = digest
    return job_runner.start(cfg["runs_path"] / job_id, job, env)


def stop_job(cfg, job_id):
    return job_runner.cancel(job_dir(cfg, job_id))


def read_tail(path, max_bytes):
    if not path.is_file():
        return ""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - max_bytes))
        return f.read().decode("utf-8", errors="replace")


def job_detail(cfg, job_id):
    d = job_dir(cfg, job_id)
    job = refresh_job(d)
    text = read_tail(d / "log.txt", 4_000_000)
    points = []
    for i, line in enumerate(text.splitlines()):
        m = LOSS_RE.search(line)
        if not m:
            continue
        s = STEP_RE.search(line)
        if s:
            step = float(s.group(1)) * {"k": 1e3, "m": 1e6}.get(s.group(2).lower(), 1)
        else:
            step = len(points) + 1
        points.append([step, float(m.group(1))])
    checkpoint, checkpoint_step = None, None
    spec = (cfg["templates"].get(job["template"]) or {}).get("checkpoints")
    if spec:
        # 例：GR00T 为 output/checkpoint-20，LeRobot 为 output/checkpoints/000200/pretrained_model。
        pattern = re.compile(spec["step"])
        candidates = []
        for path in d.glob(spec["glob"]):
            match = pattern.search(path.relative_to(d).as_posix())
            if match and path.is_dir() and (not spec.get("marker") or (path / spec["marker"]).is_file()):
                candidates.append((int(match[1]), path))
        if candidates:
            checkpoint_step, latest = max(candidates)
            checkpoint = str(latest)
            if spec.get("history"):
                try:
                    history = json.loads((latest / spec["history"]).read_text(encoding="utf-8"))[
                        "log_history"
                    ]
                    saved_points = [[e["step"], e["loss"]] for e in history if "step" in e and "loss" in e]
                except (OSError, ValueError, KeyError, TypeError):
                    saved_points = []
                if job["status"] != "running" and saved_points:
                    points = saved_points
    points = [
        [a, b]
        for a, b in points
        if all(type(value) in (int, float) and math.isfinite(value) for value in (a, b))
    ]
    if len(points) > 400:
        stride = len(points) / 400
        points = [points[int(i * stride)] for i in range(400)] + [points[-1]]
    return {
        "job": job,
        "log": text[-20000:],
        "points": points,
        "checkpoint": checkpoint,
        "checkpoint_step": checkpoint_step,
        "expects_checkpoint": bool(spec),
    }
