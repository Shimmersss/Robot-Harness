#!/usr/bin/env python3
"""Kuavo 训练网站的本地服务。导入 bag 时需要 rosbags。

用法: python3 web/server.py [--host 127.0.0.1] [--port 8765]

训练命令只能由 commands.json 里的模板加上校验过的参数生成，网页不能提交任意命令。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from web import (aspire_preview, aspire_real, aspire_workspace, collect, episodes, live, pipeline_status, replay_diagnostics,
                 robot_control, robot_ssh, training_remote, training_view, workflow_api)
from pipeline.aspire import agent_api as aspire_agent_api
from pipeline.aspire import prompt_store as aspire_prompts
from pipeline.convert.export_dataset import ExportError, write_grip, write_groot
from web import experiments
from web.web_assets import STATIC_TYPES
from web.storage import load_config, save_storage, storage_write
from web.jobs import (BadRequest, as_int, build_command, colab_options, job_detail, list_jobs,
                      scan_datasets, start_job, stop_job)

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
ASPIRE_PROMPT_STORE = ROOT / "runs/aspire/system_prompts.json"
EXPORT_LOCK = Lock()
ROBOT_REQUEST_LOCK = Lock()


def export_dataset(cfg, body):
    name = body.get("name")
    format_name = body.get("format")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise ExportError("数据集名称须以字母或数字开头，最多 64 个字符，仅可用字母、数字、下划线和连字符")
    if format_name not in ("lerobot-v3", "lerobot-v3-grip", "groot-v2.1"):
        raise ExportError("请选择导出格式")
    root = cfg["datasets_path"]
    target = root / name
    if format_name == "lerobot-v3":
        from web.episode_export import export_recordings

        result = export_recordings(cfg, body, EXPORT_LOCK)
        if body.get("preview") is True or body.get("discard") is True:
            return result
        dataset = next(item for item in scan_datasets(cfg) if item["name"] == name)
        return {**dataset, **result}

    if target.exists() or target.is_symlink():
        raise ExportError("目标数据集已存在，请换一个名称")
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
        if format_name == "lerobot-v3-grip":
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


class Handler(BaseHTTPRequestHandler):
    server_version = "KuavoTrain/2.0"

    def log_message(self, fmt, *args):
        pass

    def send_data(self, data, content_type, status=200, *, encoding=None, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if encoding:
            self.send_header("Content-Encoding", encoding)
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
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
            if url.path.startswith("/api/aspire3/"):
                from web.aspire_lab import Lab, dispatch
                return dispatch(self, Lab(), url)
            cfg = load_config()
            if url.path in ("/", "/index.html"):
                self.send_data((WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/assets/kuavo-4-pro.png":
                image = ROOT / "docs/kuavo-basic/official/assets/kuavo_4pro-cf84d43f1c370666c6e810d2807ae3e4.png"
                if not image.is_file():  # 官方产品图不随仓库分发
                    return self.send_error(404)
                self.send_data(image.read_bytes(), "image/png")
            elif url.path in STATIC_TYPES:
                self.send_data((WEB / url.path[1:]).read_bytes(), STATIC_TYPES[url.path])
            elif url.path == "/api/health":
                self.send_json({"service": "kuavo-training", "project": str(ROOT), "version": "2.0"})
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
            elif url.path.startswith("/api/experiments/"):
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                try:
                    self.send_json(experiments.get(cfg, url.path.rsplit("/", 1)[-1], query))
                except (ValueError, OSError, ImportError) as exc:
                    self.send_json({"error": str(exc)}, 422)
            elif url.path == "/api/bags":
                self.send_json({"bags": episodes.list_bags(cfg["bags_path"])})
            elif url.path == "/api/episodes":
                self.send_json({"episodes": episodes.list_episodes(cfg["episodes_path"])})
            elif url.path in ("/api/episode", "/api/episode/analysis", "/api/episode/frames", "/api/episode/image", "/api/episode/replay"):
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                episode_id = query.get("id")
                root = cfg["episodes_path"]
                if url.path == "/api/episode":
                    self.send_json(episodes.get_episode(root, episode_id))
                elif url.path == "/api/episode/analysis":
                    self.send_json(episodes.analyze_episode(root, episode_id))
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
            max_json = 64 * 1024
            if url.path == "/api/aspire/real/meshes/upload":
                max_json = 20 * 1024 * 1024
            elif url.path.startswith(("/api/workflow/", "/api/collect/")) or url.path == "/api/datasets/export":
                max_json = 1024 * 1024
            if not 0 <= length <= max_json:
                return self.send_json({"error": "JSON 请求体过大或长度无效"}, 413)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise BadRequest("请求格式错误")
            if url.path.startswith(("/api/robot/", "/api/training/", "/api/colab/", "/api/aspire/", "/api/aspire3/", "/api/workflow/", "/api/collect/")) or url.path == "/api/storage":
                if self.client_address[0] not in ("127.0.0.1", "::1") or not re.fullmatch(
                    r"(?:127[.]0[.]0[.]1|localhost|\[::1\])(?::[0-9]+)?", self.headers.get("Host", ""),
                ):
                    return self.send_json({"error": "此设置仅在本机页面可用"}, 403)
            if url.path == "/api/colab/notebook":
                options = colab_options(body, notebook=True)
                from pipeline.libero_smol.colab_notebook import build_notebook
                return self.send_data(build_notebook(**options), "application/x-ipynb+json",
                                      attachment=f"LIBERO-SmolVLA-{options['gpu']}.ipynb")
            if url.path.startswith("/api/aspire3/"):
                from web.aspire_lab import Lab, dispatch
                return dispatch(self, Lab(), url, body)
            cfg = load_config()
            if url.path == "/api/experiments/subset":
                try:
                    from web.holdout import create_subset
                    with storage_write() as cfg:
                        return self.send_json(create_subset(cfg, body), 201)
                except (ValueError, OSError, ImportError) as exc:
                    return self.send_json({"error": str(exc)}, 422)
            if url.path == "/api/experiments/manifest":
                try:
                    return self.send_json(experiments.make_manifest(cfg, body))
                except (ValueError, OSError) as exc:
                    return self.send_json({"error": str(exc)}, 422)
            if url.path == "/api/experiments/trial":
                try:
                    with storage_write() as cfg:
                        return self.send_json(experiments.save_trial(cfg, body))
                except (ValueError, OSError) as exc:
                    return self.send_json({"error": str(exc)}, 422)
            if url.path.startswith("/api/workflow/"):
                selected, _ = live.feed.connection()
                try:
                    if url.path == "/api/workflow/replay":
                        return self.send_json(workflow_api.replay_node(ROOT, body))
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
                    if url.path in ("/api/training/sync", "/api/training/verify"):
                        name = body.get("name")
                        source = next((item for item in scan_datasets(cfg) if item["name"] == name), None)
                        if source is None:
                            raise BadRequest("请选择本机已有的数据集")
                        return self.send_json({"sync": training_remote.start_sync(
                            Path(source["path"]), name, verify_only=url.path.endswith("/verify"),
                            expected_root=body.get("datasets_path"))})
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
                    episode = episodes.review_episode(cfg["episodes_path"], body.get("id"), body.get("outcome"), body.get("annotations"))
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
