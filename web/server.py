#!/usr/bin/env python3
"""Kuavo 训练网站的本地服务。导入 bag 时需要 rosbags。

用法: python3 web/server.py [--host 127.0.0.1] [--port 8765]

训练命令只能由 commands.json 里的模板加上校验过的参数生成，网页不能提交任意命令。
"""
import argparse
from contextlib import contextmanager
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Lock
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
ASPIRE_PROMPT_STORE = ROOT / "runs/aspire/system_prompts.json"
if not __package__:
    sys.path.insert(0, str(ROOT))

from web import (aspire_preview, aspire_real, aspire_workspace, collect, episodes, live, pipeline_status, replay_diagnostics,
                 robot_control, robot_ssh, training_remote, training_view, workflow_api)
from pipeline.aspire import agent_api as aspire_agent_api
from pipeline.aspire import prompt_store as aspire_prompts
from pipeline.convert.export_dataset import ExportError, write_grip, write_groot, write_lerobot
from pipeline.gr00t import training as groot_training

PROCS = {}  # job id -> Popen，仅限本次服务启动的任务
EXPORT_LOCK = Lock()
ROBOT_REQUEST_LOCK = Lock()
STORAGE_LOCK = Lock()
STORAGE_SETTINGS = WEB / "storage.local.json"
STORAGE_WRITERS = 0

STEP_RE = re.compile(r"\bstep['\"]?\s*[:=]\s*(\d+(?:\.\d+)?)([KkMm]?)")
LOSS_RE = re.compile(r"\bloss['\"]?\s*[:=]\s*([0-9]*\.?[0-9]+(?:[eE][-+]?\d+)?)")


def load_config():
    cfg = json.loads((WEB / "commands.json").read_text(encoding="utf-8"))
    try:
        stored = json.loads(STORAGE_SETTINGS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        stored = {}
    for key in ("datasets_root", "runs_root"):
        if key in stored:
            cfg[key] = stored[key]
    cfg["datasets_path"] = (ROOT / cfg.get("datasets_root", "datasets")).resolve()
    cfg["runs_path"] = (ROOT / cfg.get("runs_root", "runs")).resolve()
    cfg["bags_path"] = Path(os.environ.get("KUAVO_BAGS_DIR", "~/Downloads/kuavo-bags")).expanduser().resolve()
    cfg["episodes_path"] = cfg["datasets_path"] / "raw-episodes"
    cfg["nvidia_converter"] = Path(os.environ.get(
        "KUAVO_NVIDIA_CONVERTER", ROOT / ".venv" / "kuavo-upstream" / "convert_v3_to_v2.py",
    )).expanduser().resolve()
    return cfg


@contextmanager
def storage_write():
    global STORAGE_WRITERS
    with STORAGE_LOCK:
        cfg = load_config()
        STORAGE_WRITERS += 1
    try:
        yield cfg
    finally:
        with STORAGE_LOCK:
            STORAGE_WRITERS -= 1


def save_storage(body):
    with STORAGE_LOCK:
        cfg = load_config()
        if STORAGE_WRITERS or collect.busy(cfg) or any(job["status"] == "running" for job in list_jobs(cfg)):
            raise BadRequest("请等本地训练、采集、导出或录制导入结束后再切换目录。")
        defaults = json.loads((WEB / "commands.json").read_text(encoding="utf-8"))
        roots = {}
        reset = body.get("reset") is True
        for key, fallback, label in (("datasets_root", "datasets", "数据集"), ("runs_root", "runs", "训练输出")):
            value = defaults.get(key, fallback) if reset else body.get(key)
            if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
                raise BadRequest(f"请输入有效的{label}目录。")
            try:
                path = (ROOT / Path(value.strip()).expanduser()).resolve()
                path.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=path, prefix=".kuavo-write-check-"):
                    pass
            except (OSError, RuntimeError, ValueError) as exc:
                raise BadRequest(f"{label}目录不可用：{exc}") from exc
            roots[key] = str(path)
        if reset:
            STORAGE_SETTINGS.unlink(missing_ok=True)
        else:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=WEB, prefix=".storage-", delete=False) as file:
                pending = Path(file.name)
                try:
                    json.dump(roots, file, ensure_ascii=False, indent=2)
                    file.flush()
                    pending.replace(STORAGE_SETTINGS)
                finally:
                    pending.unlink(missing_ok=True)
        return {"datasets_path": roots["datasets_root"], "runs_path": roots["runs_root"]}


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
        out.append({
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
        })
    return out


def export_dataset(cfg, body):
    name = body.get("name")
    format_name = body.get("format")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise ExportError("数据集名称须以字母或数字开头，最多 64 个字符，仅可用字母、数字、下划线和连字符")
    if format_name not in ("lerobot-v3", "lerobot-v3-grip", "groot-v2.1"):
        raise ExportError("请选择导出格式")
    root = cfg["datasets_path"]
    target = root / name
    if target.exists() or target.is_symlink():
        raise ExportError("目标数据集已存在，请换一个名称")

    if format_name == "lerobot-v3":
        episode_id = body.get("source")
        episode_file = episodes.episode_path(cfg["episodes_path"], episode_id)
        episode = episodes.get_episode(cfg["episodes_path"], episode_id)
        if episode["quality"] != "passed":
            raise ExportError("这段录制未通过数据连续性检查")
    else:
        source_name = body.get("source")
        source = next((item for item in scan_datasets(cfg)
                       if item["version"] == "v3.0" and item["name"] == source_name), None)
        if source is None:
            raise ExportError("请选择现有的 LeRobot v3 数据集")
        if format_name == "lerobot-v3-grip" and source["state_dim"] != [26]:
            raise ExportError("只能从 26 维的 LeRobot v3 数据集压缩手部维度")

    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix=".export-") as staging:
        pending = Path(staging) / name
        if format_name == "lerobot-v3":
            write_lerobot(episode_file, pending, name, episode["task"], {
                "bag_sha256": episode.get("bag_sha256", episode_id),
                "episode_id": episode_id,
                "bag_file": episode["file"],
                "outcome": episode["outcome"],
                "camera_profile": episode.get("camera_profile"),
                "camera_topics": episode.get("camera_topics"),
                "hand_profile": episode.get("hand_profile"),
                "hand_mapping": episode.get("hand_mapping"),
            })
        elif format_name == "lerobot-v3-grip":
            write_grip(Path(source["path"]), pending)
        else:
            write_groot(Path(source["path"]), pending, cfg["nvidia_converter"])
        with EXPORT_LOCK:
            if target.exists() or target.is_symlink():
                raise ExportError("目标数据集已存在，请换一个名称")
            pending.rename(target)
    return next(item for item in scan_datasets(cfg) if item["name"] == name)


def env_info():
    info = {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "lerobot_train": shutil.which("lerobot-train"),
        "gpus": [],
    }
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            res = subprocess.run(
                [smi, "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=5,
            )
            info["gpus"] = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        except (OSError, subprocess.SubprocessError):
            pass
    return info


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
            groot_python=str(groot_python), groot_model=str(groot_model),
            groot_modality=str(groot_training.MODALITY_CONFIG), save_steps=min(steps, 1000),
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
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[A-Za-z0-9_]+", job_id or ""):
        raise BadRequest("任务编号无效")
    d = cfg["runs_path"] / job_id
    if not d.is_dir():
        raise BadRequest("任务不存在")
    return d


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except (OSError, TypeError):
        return False
    return True


def refresh_job(d):
    """读取任务记录，并按进程的实际情况更新状态。"""
    f = d / "job.json"
    job = json.loads(f.read_text(encoding="utf-8"))
    if job["status"] != "running":
        return job
    proc = PROCS.get(job["id"])
    if proc is not None:
        code = proc.poll()
        if code is None:
            return job
        job["status"] = "finished" if code == 0 else "failed"
        job["returncode"] = code
        PROCS.pop(job["id"], None)
    elif pid_alive(job.get("pid")):
        return job  # 服务重启前启动的任务，仍在运行
    else:
        job["status"] = "lost"  # 服务重启期间结束，退出码未知
    job["ended"] = time.time()
    f.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    return job


def list_jobs(cfg):
    root = cfg["runs_path"]
    if not root.is_dir():
        return []
    jobs = []
    for d in sorted(root.iterdir(), reverse=True):
        if (d / "job.json").is_file():
            try:
                jobs.append(refresh_job(d))
            except (OSError, ValueError, KeyError):
                continue
    return jobs


def start_job(cfg, body):
    name = body.get("template")
    job_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{name}"
    tpl, argv, cwd, params = build_command(cfg, body, job_id)
    kwargs = {"start_new_session": True} if os.name == "posix" else {}
    if tpl.get("runtime") == "groot":
        try:
            groot_training.check_runtime(*groot_training.runtime(ROOT))
        except groot_training.TrainingSetupError as e:
            raise BadRequest(str(e)) from e
        kwargs["env"] = {
            **os.environ,
            "HF_HOME": str(cfg["runs_path"] / ".groot-cache" / "huggingface"),
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "WANDB_MODE": "disabled",
        }
    for tool in tpl.get("requires_paths") or []:
        path = Path(os.path.expandvars(tool)).expanduser()
        if not path.exists():
            raise BadRequest(f"本机缺少训练环境：{path}。{tpl.get('requires_hint', '')}".strip())
    d = cfg["runs_path"] / job_id
    if d.exists():
        raise BadRequest("同一秒内已启动过同类任务，请稍后再试")
    d.mkdir(parents=True)
    job = {
        "id": job_id, "template": name, "label": tpl["label"], "argv": argv,
        "cwd": str(cwd), "params": params, "started": time.time(), "status": "running",
    }
    log = open(d / "log.txt", "wb")
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, **kwargs)
    except OSError as e:
        log.write(f"无法启动命令: {e}\n".encode("utf-8"))
        job.update(status="failed", ended=time.time(), error=str(e))
    else:
        job["pid"] = proc.pid
        PROCS[job_id] = proc
    finally:
        log.close()
    (d / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    return job


def stop_job(cfg, job_id):
    d = job_dir(cfg, job_id)
    job = refresh_job(d)
    if job["status"] != "running":
        return job
    proc = PROCS.pop(job_id, None)
    try:
        if os.name == "posix":
            os.killpg(job["pid"], signal.SIGTERM)
        elif proc is not None:
            proc.terminate()
    except OSError:
        pass
    if proc is not None:
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    job.update(status="stopped", ended=time.time())
    (d / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    return job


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
                    history = json.loads((latest / spec["history"]).read_text(encoding="utf-8"))["log_history"]
                    saved_points = [[e["step"], e["loss"]] for e in history if "step" in e and "loss" in e]
                except (OSError, ValueError, KeyError, TypeError):
                    saved_points = []
                if job["status"] != "running" and saved_points:
                    points = saved_points
    if len(points) > 400:
        stride = len(points) / 400
        points = [points[int(i * stride)] for i in range(400)] + [points[-1]]
    return {"job": job, "log": text[-20000:], "points": points, "checkpoint": checkpoint,
            "checkpoint_step": checkpoint_step, "expects_checkpoint": bool(spec)}


class Handler(BaseHTTPRequestHandler):
    server_version = "KuavoTrain/0.1"

    def log_message(self, fmt, *args):
        pass

    def send_data(self, data, content_type, status=200, *, encoding=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if encoding:
            self.send_header("Content-Encoding", encoding)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_data(data, "application/json; charset=utf-8", status)

    def send_video(self, path):
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            requested = self.headers.get("Range")
            start, end = 0, size - 1
            if requested:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested, flags=re.ASCII)
                if match and match[1]:
                    start = int(match[1])
                    if match[2]:
                        end = min(end, int(match[2]))
                elif match and match[2]:
                    suffix = int(match[2])
                    start = max(0, size - suffix)
                else:
                    start = size
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            length = end - start + 1
            self.send_response(206 if requested else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            if requested:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            stream.seek(start)
            while length:
                chunk = stream.read(min(length, 65536))
                if not chunk:
                    return
                self.wfile.write(chunk)
                length -= len(chunk)

    def do_GET(self):
        url = urlparse(self.path)
        try:
            cfg = load_config()
            if url.path in ("/", "/index.html"):
                self.send_data((WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/assets/kuavo-4-pro.png":
                image = ROOT / "docs/kuavo-basic/official/assets/kuavo_4pro-cf84d43f1c370666c6e810d2807ae3e4.png"
                if not image.is_file():  # 官方产品图不随仓库分发
                    return self.send_error(404)
                self.send_data(image.read_bytes(), "image/png")
            elif url.path in ("/recordings.js", "/exports.js", "/live.js", "/robot.js", "/pose.js", "/pipeline.js", "/aspire.js", "/workbench.js", "/workflow.js", "/collect.js"):
                self.send_data((WEB / url.path[1:]).read_bytes(), "text/javascript; charset=utf-8")
            elif url.path in ("/workbench.css", "/data-panel.css", "/live-panel.css", "/task-panel.css", "/workflow-panel.css", "/collect-panel.css"):
                self.send_data((WEB / url.path[1:]).read_bytes(), "text/css; charset=utf-8")
            elif url.path == "/icons.svg":
                self.send_data((WEB / "icons.svg").read_bytes(), "image/svg+xml")
            elif url.path == "/api/health":
                self.send_json({"service": "kuavo-training", "project": str(ROOT)})
            elif url.path == "/api/aspire":
                self.send_json(aspire_preview.latest(ROOT / "runs/aspire/sim"))
            elif url.path == "/api/aspire/workspace":
                self.send_json(aspire_workspace.catalog(ROOT))
            elif url.path == "/api/aspire/task":
                self.send_json({"task": aspire_workspace.task_status()})
            elif url.path in ("/api/aspire/trace", "/api/aspire/review-image", "/api/aspire/guide"):
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                if url.path.endswith("/trace"):
                    self.send_json(aspire_workspace.trace(ROOT, query.get("mode", ""), query.get("run", "")))
                elif url.path.endswith("/guide"):
                    self.send_json(aspire_workspace.guide(ROOT, query.get("key", "")))
                else:
                    frame = as_int(query.get("frame"), "帧号", 0, 2**31 - 1)
                    mime, payload = aspire_workspace.review_image(ROOT, frame, query.get("camera", ""))
                    self.send_data(payload, mime)
            elif url.path == "/api/aspire/media":
                query = parse_qs(url.query)
                payload, mime = aspire_preview.read_media(
                    ROOT / "runs/aspire/sim", query.get("run", [""])[0], query.get("view", [""])[0],
                )
                self.send_data(payload, mime)
            elif url.path == "/api/aspire/isaac-video":
                run_id = parse_qs(url.query).get("run", [""])[0]
                self.send_video(aspire_workspace.replay_video(ROOT, run_id))
            elif url.path == "/api/aspire/cube-grid":
                query = parse_qs(url.query)
                run_id = query.get("run", [""])[0]
                mode = query.get("mode", ["cube_loop"])[0]
                self.send_data(aspire_workspace.cube_summary_grid(ROOT, run_id, mode=mode), "image/jpeg")
            elif url.path == "/api/aspire/models":
                self.send_json(aspire_agent_api.list_model_profiles())
            elif url.path == "/api/aspire/real/overview":
                selected, _ = live.feed.connection()
                self.send_json(aspire_real.overview(ROOT, selected))
            elif url.path == "/api/aspire/real/job":
                self.send_json({"job": aspire_real.job_status()})
            elif url.path == "/api/aspire/real/run":
                run_id = parse_qs(url.query).get("id", [""])[0]
                try:
                    self.send_json(aspire_real.load_run_detail(ROOT, run_id))
                except FileNotFoundError as exc:
                    self.send_json({"error": str(exc)}, 404)
            elif url.path == "/api/aspire/real/stream":
                query = parse_qs(url.query)
                try:
                    self.send_json(aspire_real.read_live_stream(
                        ROOT, query.get("id", [""])[0], query.get("round", ["0"])[0],
                        query.get("r", ["0"])[0], query.get("c", ["0"])[0],
                    ))
                except FileNotFoundError as exc:
                    self.send_json({"error": str(exc)}, 404)
            elif url.path == "/api/aspire/prompts":
                self.send_json(aspire_prompts.list_prompts(ASPIRE_PROMPT_STORE))
            elif url.path == "/api/workflow/catalog":
                self.send_json(workflow_api.catalog(ROOT))
            elif url.path == "/api/workflow/get":
                wf_id = parse_qs(url.query).get("id", [""])[0]
                try:
                    self.send_json({"workflow": workflow_api.get_workflow(ROOT, wf_id)})
                except FileNotFoundError as exc:
                    self.send_json({"error": str(exc)}, 404)
            elif url.path == "/api/workflow/run_status":
                rid = parse_qs(url.query).get("run_id", [""])[0]
                try:
                    self.send_json(workflow_api.get_run_status(ROOT, rid))
                except FileNotFoundError as exc:
                    self.send_json({"error": str(exc)}, 404)
            elif url.path == "/api/workflow/image":
                query = parse_qs(url.query)
                rid = query.get("run_id", [""])[0]
                p = query.get("path", [""])[0]
                try:
                    payload, mime = workflow_api.read_run_image(ROOT, rid, p)
                    self.send_data(payload, mime)
                except FileNotFoundError as exc:
                    self.send_json({"error": str(exc)}, 404)
            elif url.path == "/api/aspire/real/image":
                query = parse_qs(url.query)
                run_id = query.get("run", [""])[0]
                rel = query.get("path", [""])[0]
                try:
                    payload, mime = aspire_real.read_run_image(ROOT, run_id, rel)
                    self.send_data(payload, mime)
                except FileNotFoundError as exc:
                    self.send_json({"error": str(exc)}, 404)
            elif url.path == "/api/aspire/real/calibration/tool":
                self.send_json(aspire_real.calibration_tool_state(ROOT))
            elif url.path == "/api/aspire/real/calibration/capture":
                cid = parse_qs(url.query).get("id", [""])[0]
                try:
                    self.send_json(aspire_real.load_bimanual_capture(ROOT, cid))
                except FileNotFoundError as exc:
                    self.send_json({"error": str(exc)}, 404)
            elif url.path == "/api/aspire/real/calibration/image":
                query = parse_qs(url.query)
                cid = query.get("id", [""])[0]
                fname = query.get("file", [""])[0]
                upright = query.get("upright", ["0"])[0] in ("1", "true", "yes")
                try:
                    payload, mime = aspire_real.read_calibration_image(ROOT, cid, fname, upright=upright)
                    self.send_data(payload, mime)
                except FileNotFoundError as exc:
                    self.send_json({"error": str(exc)}, 404)
            elif url.path == "/assets/kuavo-s45/meshes.bin":
                asset = WEB / "assets/kuavo-s45/meshes.bin.gz"
                self.send_data(asset.read_bytes(), "application/octet-stream", encoding="gzip")
            elif url.path in ("/assets/three/viewer.min.js", "/assets/kuavo-s45/model.json"):
                asset = WEB / url.path.lstrip("/")
                mime = {".js": "text/javascript; charset=utf-8", ".json": "application/json"}
                self.send_data(asset.read_bytes(), mime[asset.suffix])
            elif url.path == "/api/overview":
                templates = {
                    k: {"label": t["label"], "note": t.get("note", ""),
                        "needs_dataset": bool(t.get("needs_dataset")),
                        "dataset_version": t.get("dataset_version"),
                        "default_steps": t.get("default_steps", 20000),
                        "default_batch": t.get("default_batch", 32),
                        "options": {ok: {"label": o["label"], "default": bool(o.get("default"))}
                                    for ok, o in (t.get("options") or {}).items()}}
                    for k, t in cfg["templates"].items()
                }
                self.send_json({
                    "env": env_info(), "templates": templates,
                    "datasets_path": str(cfg["datasets_path"]),
                    "runs_path": str(cfg["runs_path"]),
                    "datasets": scan_datasets(cfg), "jobs": list_jobs(cfg),
                })
            elif url.path == "/api/job":
                job_id = (parse_qs(url.query).get("id") or [""])[0]
                self.send_json(training_view.add_summary(job_detail(cfg, job_id)))
            elif url.path == "/api/training/settings":
                self.send_json(training_remote.public_settings())
            elif url.path == "/api/training/sync":
                name = (parse_qs(url.query).get("name") or [""])[0]
                self.send_json({"sync": training_remote.sync_status(name)})
            elif url.path == "/api/pipeline":
                self.send_json(pipeline_status.collect(cfg, scan_datasets(cfg), list_jobs(cfg)))
            elif url.path in ("/api/training/jobs", "/api/training/job", "/api/training/overview"):
                try:
                    if url.path.endswith("/jobs"):
                        remote = training_remote.overview()
                        self.send_json({"jobs": remote["jobs"], "gpus": remote["env"]["gpus"]})
                    elif url.path.endswith("/overview"):
                        remote = training_remote.overview()
                        self.send_json({key: remote[key] for key in ("templates", "datasets", "jobs", "datasets_path")}
                                       | {"gpus": remote["env"]["gpus"]})
                    else:
                        job_id = (parse_qs(url.query).get("id") or [""])[0]
                        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[A-Za-z0-9_]+", job_id):
                            raise BadRequest("任务编号无效")
                        result = training_view.remote_api("job", {"id": job_id})
                        self.send_json(training_view.add_summary(result))
                except BadRequest:
                    raise
                except (OSError, ValueError, KeyError, training_remote.RemoteError) as exc:
                    self.send_json({"error": str(exc) or "训练机转发未连通或未返回任务"}, 503)
            elif url.path == "/api/live":
                query = parse_qs(url.query)
                requested = query.get("cameras", [""])[0].split(",")
                status = live.feed.status(tuple(key for key in live.CAMERA_KEYS if key in requested))
                self.send_json({**status, "revision": live.feed.connection()[1]})
            elif url.path == "/api/robot/connection":
                selected, revision = live.feed.connection()
                self.send_json({
                    "selected": robot_ssh.public_profile(selected),
                    "revision": revision,
                    "default": robot_ssh.public_profile(robot_ssh.default_profile()),
                })
            elif url.path == "/api/robot/execution":
                self.send_json({"job": robot_control.status()})
            elif url.path == "/api/live/image":
                query = parse_qs(url.query)
                serial = as_int(query.get("serial", [""])[0], "serial", 1, 2**63 - 1)
                frame = live.feed.frame(query.get("camera", [""])[0], serial)
                if frame:
                    self.send_data(frame[1], frame[0])
                else:
                    self.send_json({"error": "当前相机帧已更新或暂不可用"}, 404)
            elif url.path == "/api/bags":
                self.send_json({"bags": episodes.list_bags(cfg["bags_path"])})
            elif url.path == "/api/episodes":
                self.send_json({"episodes": episodes.list_episodes(cfg["episodes_path"])})
            elif url.path in ("/api/episode", "/api/episode/frames", "/api/episode/image", "/api/episode/replay"):
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                episode_id = query.get("id")
                root = cfg["episodes_path"]
                if url.path == "/api/episode":
                    self.send_json(episodes.get_episode(root, episode_id))
                elif url.path == "/api/episode/replay":
                    self.send_json(replay_diagnostics.replay_index(root, cfg["bags_path"], episode_id))
                elif url.path == "/api/episode/frames":
                    offset = as_int(query.get("offset", 0), "offset", 0, 2**63 - 1)
                    limit = as_int(query.get("limit", 100), "limit", 1, 1000)
                    self.send_json({"frames": episodes.read_frames(root, episode_id, offset, limit)})
                else:
                    frame = as_int(query.get("frame"), "frame", 0, 2**63 - 1)
                    mime, data = episodes.read_image(root, episode_id, frame, query.get("camera"))
                    self.send_data(data, mime)
            elif url.path.startswith("/api/collect/"):
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                result, mime = collect.handle_get(cfg, url.path, query)
                self.send_data(result, mime) if mime else self.send_json(result)
            else:
                self.send_json({"error": "未找到"}, 404)
        except (episodes.EpisodeNotFound, aspire_preview.PreviewNotFound) as e:
            self.send_json({"error": str(e)}, 404)
        except (BadRequest, episodes.InvalidBag) as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:  # 配置文件写错等情况，直接把原因显示给页面
            self.send_json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        url = urlparse(self.path)
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):
            return self.send_json({"error": "拒绝跨站请求"}, 403)
        content_type = self.headers.get("Content-Type") or ""
        if url.path == "/api/bags/upload":
            if content_type != "application/octet-stream":
                return self.send_json({"error": "只接受原始 .bag 文件"}, 415)
            try:
                length = as_int(self.headers.get("Content-Length"), "文件大小", 1, 2**63 - 1)
                name = parse_qs(url.query).get("file", [""])[0]
                self.connection.settimeout(30)
                path = episodes.upload_bag(load_config()["bags_path"], name, length, self.rfile)
                return self.send_json({"file": path}, 201)
            except (BadRequest, episodes.InvalidBag, OSError, ValueError) as e:
                return self.send_json({"error": str(e)}, 422)
        if not content_type.startswith("application/json"):
            return self.send_json({"error": "只接受 JSON 请求"}, 415)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            max_json = 20 * 1024 * 1024 if url.path == "/api/aspire/real/meshes/upload" else (1024 * 1024 if url.path.startswith(("/api/workflow/", "/api/collect/")) else 64 * 1024)
            if not 0 <= length <= max_json:
                return self.send_json({"error": "JSON 请求体过大或长度无效"}, 413)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise BadRequest("请求格式错误")
            cfg = load_config()
            if url.path.startswith(("/api/robot/", "/api/training/", "/api/aspire/", "/api/workflow/", "/api/collect/")) or url.path == "/api/storage":
                if self.client_address[0] not in ("127.0.0.1", "::1") or not re.fullmatch(
                    r"(?:127[.]0[.]0[.]1|localhost|\[::1\])(?::[0-9]+)?", self.headers.get("Host", ""),
                ):
                    return self.send_json({"error": "此设置仅在本机页面可用"}, 403)
            if url.path.startswith("/api/workflow/"):
                selected, _ = live.feed.connection()
                try:
                    if url.path == "/api/workflow/save":
                        return self.send_json(workflow_api.save_workflow(ROOT, body))
                    if url.path == "/api/workflow/delete":
                        return self.send_json(workflow_api.delete_workflow(ROOT, body.get("id", "")))
                    if url.path == "/api/workflow/validate":
                        return self.send_json(workflow_api.validate_workflow_def(body))
                    if url.path == "/api/workflow/run":
                        return self.send_json(workflow_api.start_workflow_run(ROOT, selected, body), 202)
                    if url.path == "/api/workflow/test_node":
                        return self.send_json(workflow_api.test_node_run(ROOT, selected, body))
                    if url.path == "/api/workflow/resume_gate":
                        return self.send_json(workflow_api.resume_human_gate(body))
                    if url.path == "/api/workflow/stop":
                        return self.send_json(workflow_api.stop_workflow_run(body))
                    return self.send_json({"error": "未找到"}, 404)
                except (ValueError, RuntimeError, FileNotFoundError) as exc:
                    return self.send_json({"error": str(exc)}, 422)
            if url.path == "/api/aspire/start":
                try:
                    task = aspire_workspace.launch(ROOT, body.get("mode", ""), body.get("use_model") is True)
                except ValueError as error:
                    raise BadRequest(str(error)) from error
                return self.send_json(task, 202)
            if url.path == "/api/aspire/skills":
                return self.send_json(aspire_workspace.save_skill(ROOT, body), 201)
            if url.path.startswith("/api/aspire/models/"):
                try:
                    if url.path == "/api/aspire/models/save":
                        return self.send_json(aspire_agent_api.save_model_profile(body))
                    if url.path == "/api/aspire/models/select":
                        return self.send_json(aspire_agent_api.select_model_profile(body.get("id", "")))
                    if url.path == "/api/aspire/models/delete":
                        return self.send_json(aspire_agent_api.delete_model_profile(body.get("id", "")))
                    if url.path == "/api/aspire/models/detect":
                        return self.send_json(aspire_agent_api.detect_models_for_profile(body))
                    return self.send_json({"error": "未找到"}, 404)
                except (ValueError, RuntimeError) as exc:
                    return self.send_json({"error": str(exc)}, 422)
            if url.path in ("/api/aspire/prompts/save", "/api/aspire/prompts/reset"):
                try:
                    if url.path.endswith("/save"):
                        return self.send_json(aspire_prompts.save_prompt(
                            body.get("key", ""), body.get("text", ""), body.get("note", ""), ASPIRE_PROMPT_STORE,
                        ))
                    return self.send_json(aspire_prompts.reset_prompt(body.get("key", ""), ASPIRE_PROMPT_STORE))
                except (ValueError, RuntimeError, OSError) as exc:
                    return self.send_json({"error": str(exc)}, 422)
            if url.path.startswith("/api/aspire/real/"):
                selected, _ = live.feed.connection()
                try:
                    if url.path == "/api/aspire/real/snapshot":
                        return self.send_json(aspire_real.capture_readonly_snapshot(ROOT, selected))
                    if url.path == "/api/aspire/real/start":
                        return self.send_json(aspire_real.start_real_loop(ROOT, selected, body), 202)
                    if url.path == "/api/aspire/real/stop":
                        return self.send_json(aspire_real.stop_real_loop(body))
                    if url.path == "/api/aspire/real/guidance":
                        return self.send_json(aspire_real.enqueue_live_guidance(body))
                    if url.path == "/api/aspire/real/posture":
                        return self.send_json(aspire_real.run_arm_posture(ROOT, selected, body), 202)
                    if url.path == "/api/aspire/real/calibration":
                        return self.send_json(aspire_real.update_hand_calibration(ROOT, body))
                    if url.path == "/api/aspire/real/calibration/solve":
                        return self.send_json(aspire_real.solve_calibration_candidate(ROOT, body))
                    if url.path == "/api/aspire/real/calibration/apply":
                        return self.send_json(aspire_real.apply_calibration_candidate(ROOT, body))
                    if url.path == "/api/aspire/real/calibration/rollback":
                        return self.send_json(aspire_real.rollback_camera_calibration(ROOT, body))
                    if url.path == "/api/aspire/real/calibration/capture_live":
                        return self.send_json(aspire_real.start_bimanual_capture_job(ROOT, selected, body), 202)
                    if url.path == "/api/aspire/real/memory/add":
                        return self.send_json({
                            "memory": aspire_real.add_reflection_memory(ROOT, body),
                            "memory_changelog": aspire_real.list_reflection_changelog(ROOT),
                        })
                    if url.path == "/api/aspire/real/memory/update":
                        return self.send_json({
                            "memory": aspire_real.update_reflection_memory(ROOT, body),
                            "memory_changelog": aspire_real.list_reflection_changelog(ROOT),
                        })
                    if url.path == "/api/aspire/real/memory/delete":
                        return self.send_json({
                            "memory": aspire_real.delete_reflection_memory(ROOT, body.get("id", "")),
                            "memory_changelog": aspire_real.list_reflection_changelog(ROOT),
                        })
                    if url.path == "/api/aspire/real/meshes/upload":
                        return self.send_json(aspire_real.upload_mesh_asset(ROOT, body), 201)
                    if url.path == "/api/aspire/real/meshes/delete":
                        return self.send_json(aspire_real.delete_mesh_asset(ROOT, body.get("id", "")))
                    if url.path == "/api/aspire/real/sam/config":
                        return self.send_json(aspire_real.save_sam_settings(body))
                    if url.path == "/api/aspire/real/sam/test":
                        return self.send_json(aspire_real.test_sam_settings(body))
                    return self.send_json({"error": "未找到"}, 404)
                except (ValueError, RuntimeError, OSError) as exc:
                    return self.send_json({"error": str(exc)}, 422)
            if url.path == "/api/storage":
                return self.send_json(save_storage(body))
            if url.path.startswith("/api/collect/"):
                selected, _ = live.feed.connection()
                try:
                    return self.send_json(collect.handle_post(cfg, url.path, selected, self.server.server_port, body))
                except (episodes.EpisodeNotFound, episodes.InvalidBag):
                    raise
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    return self.send_json({"error": str(exc)}, 422)
            if url.path.startswith("/api/training/"):
                try:
                    if url.path == "/api/training/settings":
                        return self.send_json(training_remote.save_settings(body))
                    if url.path == "/api/training/sync":
                        name = body.get("name")
                        source = next((item for item in scan_datasets(cfg) if item["name"] == name), None)
                        if source is None:
                            raise BadRequest("请选择本机已有的数据集")
                        return self.send_json({"sync": training_remote.start_sync(Path(source["path"]), name)})
                    route = {"/api/training/preview": "preview", "/api/training/start": "start",
                             "/api/training/stop": "stop"}.get(url.path)
                    if route is None:
                        return self.send_json({"error": "未找到"}, 404)
                    result = training_remote.api(route, body=body, timeout=30)
                    training_remote.CACHE.pop("overview", None)
                    return self.send_json(result)
                except (ValueError, training_remote.RemoteError) as exc:
                    return self.send_json({"error": str(exc)}, 422)
            if url.path.startswith("/api/robot/"):
                try:
                    if url.path == "/api/robot/connection":
                        with ROBOT_REQUEST_LOCK:
                            job = robot_control.status()
                            if job and job["state"] == "running":
                                raise ValueError("现场操作执行中，请等待结束后再切换连接")
                            prev_selected, _ = live.feed.connection()
                            selected = {} if body.get("default") is True else robot_ssh.profile(body, previous=prev_selected)
                            revision = live.feed.select(selected)
                            save_robot_connection(selected)
                        return self.send_json({"selected": robot_ssh.public_profile(selected), "revision": revision})
                    if url.path == "/api/robot/execute":
                        with ROBOT_REQUEST_LOCK:
                            selected, revision = live.feed.connection()
                            if body.get("revision") != revision:
                                return self.send_json({"error": "下位机连接已切换，请刷新页面后重试"}, 409)
                            job = robot_control.start(selected, body)
                        return self.send_json({"job": job})
                    selected, revision = live.feed.connection()
                    if body.get("revision") != revision:
                        return self.send_json({"error": "下位机连接已切换，请刷新页面后重试"}, 409)
                    if url.path == "/api/robot/command":
                        self.send_json({"command": robot_ssh.command(selected, body.get("action"), body.get("quest_ip"), body.get("task"), body.get("headless"))})
                    elif url.path == "/api/robot/status":
                        self.send_json({"status": robot_ssh.read_status(selected)})
                    elif url.path == "/api/robot/bags":
                        self.send_json({"bags": robot_ssh.list_bags(selected)})
                    elif url.path == "/api/robot/download":
                        self.send_json(robot_ssh.download_bag(selected, cfg["bags_path"], body.get("file")))
                    else:
                        self.send_json({"error": "未找到"}, 404)
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    self.send_json({"error": str(exc)}, 422)
            elif url.path == "/api/preview":
                _, argv, cwd, _ = build_command(cfg, body)
                self.send_json({"argv": argv, "cwd": str(cwd)})
            elif url.path == "/api/start":
                with storage_write() as cfg:
                    job = start_job(cfg, body)
                self.send_json({"job": job})
            elif url.path == "/api/stop":
                with storage_write() as cfg:
                    job = stop_job(cfg, body.get("id"))
                self.send_json({"job": job})
            elif url.path == "/api/episodes/import":
                with storage_write() as cfg:
                    episode, created = episodes.import_bag(
                        cfg["episodes_path"],
                        cfg["bags_path"],
                        body.get("file"),
                        body.get("task"),
                        camera_profile=body.get("camera_profile"),
                        hand_profile=body.get("hand_profile"),
                    )
                self.send_json(episode, 201 if created else 200)
            elif url.path == "/api/episodes/review":
                with storage_write() as cfg:
                    episode = episodes.review_episode(cfg["episodes_path"], body.get("id"), body.get("outcome"))
                self.send_json(episode)
            elif url.path == "/api/datasets/export":
                try:
                    with storage_write() as cfg:
                        exported = export_dataset(cfg, body)
                except episodes.EpisodeNotFound:
                    raise
                except (ValueError, RuntimeError, OSError, ImportError, subprocess.SubprocessError) as e:
                    raise ExportError(str(e)) from e
                self.send_json(exported, 201)
            else:
                self.send_json({"error": "未找到"}, 404)
        except (episodes.EpisodeNotFound, aspire_preview.PreviewNotFound) as e:
            self.send_json({"error": str(e)}, 404)
        except (episodes.InvalidBag, ExportError) as e:
            self.send_json({"error": str(e)}, 422)
        except BadRequest as e:
            self.send_json({"error": str(e)}, 400)
        except ValueError:
            self.send_json({"error": "请求格式错误"}, 400)
        except Exception as e:
            self.send_json({"error": f"{type(e).__name__}: {e}"}, 500)


ROBOT_SETTINGS = WEB / "robot.local.json"


def save_robot_connection(selected):
    """永久保存网页上选择的下位机连接（含可选密码，文件权限 0600，已被 .gitignore 忽略）。恢复默认时删除记录。"""
    clean = robot_ssh.persisted_profile(selected)
    if not clean:
        ROBOT_SETTINGS.unlink(missing_ok=True)
        return
    pending = ROBOT_SETTINGS.with_suffix(".tmp")
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(clean, stream, ensure_ascii=False, indent=2)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise
    os.chmod(pending, 0o600)
    pending.replace(ROBOT_SETTINGS)


def restore_robot_connection():
    try:
        selected = robot_ssh.profile(json.loads(ROBOT_SETTINGS.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return
    except (OSError, ValueError, AttributeError) as exc:
        print(f"忽略无效的下位机连接记录 {ROBOT_SETTINGS.name}：{exc}", flush=True)
        return
    live.feed.select(selected)


def main():
    parser = argparse.ArgumentParser(description="Kuavo 训练网站")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认只允许本机访问")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    restore_robot_connection()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"训练网站已启动: http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
