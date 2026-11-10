#!/usr/bin/env python3
"""Kuavo 训练网站的本地服务。只依赖 Python 标准库。

用法: python3 web/server.py [--host 127.0.0.1] [--port 8765]

训练命令只能由 commands.json 里的模板加上校验过的参数生成，网页不能提交任意命令。
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
PROCS = {}  # job id -> Popen，仅限本次服务启动的任务

STEP_RE = re.compile(r"\bstep['\"]?\s*[:=]\s*(\d+(?:\.\d+)?)([KkMm]?)")
LOSS_RE = re.compile(r"\bloss['\"]?\s*[:=]\s*([0-9]*\.?[0-9]+(?:[eE][-+]?\d+)?)")


def load_config():
    cfg = json.loads((WEB / "commands.json").read_text(encoding="utf-8"))
    cfg["datasets_path"] = (ROOT / cfg.get("datasets_root", "datasets")).resolve()
    cfg["runs_path"] = (ROOT / cfg.get("runs_root", "runs")).resolve()
    return cfg


def scan_datasets(cfg):
    out = []
    root = cfg["datasets_path"]
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        info_file = d / "meta" / "info.json"
        if not info_file.is_file():
            continue
        try:
            info = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        feats = info.get("features") or {}
        out.append({
            "name": d.name,
            "path": str(d),
            "robot_type": info.get("robot_type"),
            "episodes": info.get("total_episodes"),
            "frames": info.get("total_frames"),
            "fps": info.get("fps"),
            "cameras": [k for k in feats if k.startswith("observation.images")],
            "action_dim": (feats.get("action") or {}).get("shape"),
            "state_dim": (feats.get("observation.state") or {}).get("shape"),
        })
    return out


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
        known = {d["name"]: d["path"] for d in scan_datasets(cfg)}
        dataset = body.get("dataset")
        if dataset not in known:
            raise BadRequest("请选择一个已有的数据集")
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
        "dataset": dataset,
        "dataset_path": dataset_path,
        "steps": steps,
        "batch": batch,
        "out": str(cfg["runs_path"] / job_id / "output"),
    }
    argv = [a.format_map(values) for a in tpl["argv"]]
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
        kwargs = {"start_new_session": True} if os.name == "posix" else {}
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
    if len(points) > 400:
        stride = len(points) / 400
        points = [points[int(i * stride)] for i in range(400)] + [points[-1]]
    return {"job": job, "log": text[-20000:], "points": points}


class Handler(BaseHTTPRequestHandler):
    server_version = "KuavoTrain/0.1"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        try:
            cfg = load_config()
            if url.path in ("/", "/index.html"):
                data = (WEB / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            elif url.path == "/api/overview":
                templates = {
                    k: {"label": t["label"], "note": t.get("note", ""),
                        "needs_dataset": bool(t.get("needs_dataset")),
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
                self.send_json(job_detail(cfg, job_id))
            else:
                self.send_json({"error": "未找到"}, 404)
        except BadRequest as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:  # 配置文件写错等情况，直接把原因显示给页面
            self.send_json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        url = urlparse(self.path)
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):
            return self.send_json({"error": "拒绝跨站请求"}, 403)
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.send_json({"error": "只接受 JSON 请求"}, 415)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise BadRequest("请求格式错误")
            cfg = load_config()
            if url.path == "/api/preview":
                _, argv, cwd, _ = build_command(cfg, body)
                self.send_json({"argv": argv, "cwd": str(cwd)})
            elif url.path == "/api/start":
                self.send_json({"job": start_job(cfg, body)})
            elif url.path == "/api/stop":
                self.send_json({"job": stop_job(cfg, body.get("id"))})
            else:
                self.send_json({"error": "未找到"}, 404)
        except BadRequest as e:
            self.send_json({"error": str(e)}, 400)
        except ValueError:
            self.send_json({"error": "请求格式错误"}, 400)
        except Exception as e:
            self.send_json({"error": f"{type(e).__name__}: {e}"}, 500)


def main():
    parser = argparse.ArgumentParser(description="Kuavo 训练网站")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认只允许本机访问")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"训练网站已启动: http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
