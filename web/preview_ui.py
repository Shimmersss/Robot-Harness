"""只在本机验收前端。静态白名单、虚构数据、无设备依赖，不导入真实服务。"""

import argparse
import ast
from functools import lru_cache
import gzip
import json
import math
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

if __package__:
    from .web_assets import STATIC_TYPES
else:
    from web_assets import STATIC_TYPES

WEB = Path(__file__).resolve().parent
CAMERAS = ["head_cam_h", "wrist_cam_l", "wrist_cam_r"]
ASSETS = {
    "/": WEB / "index.html",
    "/index.html": WEB / "index.html",
    "/assets/kuavo-4-pro.png": WEB.parent
    / "docs/kuavo-basic/official/assets/kuavo_4pro-cf84d43f1c370666c6e810d2807ae3e4.png",
    "/assets/kuavo-s45/meshes.bin": WEB / "assets/kuavo-s45/meshes.bin.gz",
    "/assets/kuavo-s45/model.json": WEB / "assets/kuavo-s45/model.json",
    "/assets/three/viewer.min.js": WEB / "assets/three/viewer.min.js",
    **{url: WEB / url[1:] for url in STATIC_TYPES},
}

TASK = "把桌上的橙色泡棉方块放进纸盒"
ARM_Q = [0.02, 0.12, 0.03, -0.35, 0, 0, 0]
JOINTS = (
    [0, 0, -0.21, 0.42, -0.21, 0] * 2
    + ARM_Q
    + [0.02, -0.12, 0.03, -0.35, 0, 0, 0]
    + [0, 0.15]
)
EPISODES = [
    {
        "id": f"demo-{i}",
        "file": f"{label}_{4 - i:02d}.bag",
        "task": TASK,
        "outcome": outcome,
        "duration_s": 6.0,
        "start_ns": str(1797660000000000000 - 300000000000 * i),
        "frame_count": 90,
        "dropped_frames": 0,
        "quality": "passed",
        "action_sources": {"arm": "arm", "hand": "hand"},
        "camera_profile": "swapped_wrists",
        "hand_profile": "swapped_hands",
        "quality_errors": [],
        "topics": {},
        "joints": [f"q{j}" for j in range(26)],
        "cameras": CAMERAS,
    }
    for i, (label, outcome) in enumerate(
        [
            ("foam_box", "unreviewed"),
            ("foam_box", "success"),
            ("foam_box", "success"),
            ("foam_box", "failure"),
        ]
    )
]
DATASETS = [
    {
        "name": name,
        "version": version,
        "robot_type": "kuavo",
        "fps": 15,
        "cameras": CAMERAS,
        "state_dim": [26],
        "action_dim": [26],
        "episodes": n,
        "frames": 270 * n,
    }
    for name, version, n in [
        ("foam_pick_v3", "v3.0", 12),
        ("cloth_fold_v3", "v3.0", 6),
        ("foam_pick_groot", "v2.1", 12),
    ]
]
JOB = {
    "id": "example_01",
    "template": "smolvla",
    "label": "SmolVLA",
    "params": {"dataset": "foam_pick_v3", "steps": 2000},
    "status": "finished",
    "started": 1797650000,
    "argv": ["example"],
    "cwd": "demo",
    "returncode": 0,
}
IDLE = {"status": "idle", "events": [], "running": False}
PRESETS = [
    {
        "id": "block_in_box",
        "title": "泡棉方块入盒",
        "summary": "识别橙色方块与纸盒，抓起后放入盒内。",
        "badge": "桌面",
        "prompt": TASK,
    },
    {
        "id": "bottle",
        "title": "抓取水瓶",
        "summary": "抓起水瓶，再放回桌面。",
        "badge": "抓取",
        "prompt": "用右手抓起水瓶，随后放回原处。",
    },
    {
        "id": "fold",
        "title": "整理衣物",
        "summary": "把平铺的衣服向内对折。",
        "badge": "双臂",
        "prompt": "把桌上的衣服向内对折。",
    },
]
STEPS = [
    ("robot", "连接机器人", "done", "已收到机器人反馈。", "live", "查看设备"),
    ("record", "录制演示", "done", "已保存 4 段动作。", "live", "现场操作"),
    ("download", "下载到本机", "done", "4 段录制已下载。", "recordings", "管理文件"),
    ("import", "导入与检查", "done", "4 段均通过数据检查。", "recordings", "导入录制"),
    (
        "review",
        "人工复核",
        "active",
        "已复核 3 / 4 段，其中 2 段成功。",
        "recordings",
        "继续复核",
    ),
    (
        "export",
        "导出数据集",
        "done",
        "LeRobot v3 有 2 个，GR00T v2.1 有 1 个。",
        "exports",
        "导出数据",
    ),
    (
        "sync",
        "同步到训练机",
        "active",
        "仍有 1 个数据集待同步。",
        "datasets",
        "检查同步",
    ),
    ("train", "训练", "done", "最近一次 SmolVLA 训练已完成。", "jobs", "查看任务"),
    ("result", "结果", "done", "第 2000 步，已保存检查点。", "jobs", "查看结果"),
]


# 自动采集：一次值守录到两次尝试，第一段录制已切好并确认，第二段还是草稿。
SEGMENT = {
    "start_s": 0.6,
    "end_s": 5.4,
    "task": TASK,
    "hand": "right",
    "outcome": "success",
    "note": "方块已落进纸盒，手已松开并收回。",
    "source": "model",
}
LABELS = {
    "demo-1": {"status": "confirmed", "total": 1, "success": 1, "failure": 0, "unsure": 0},
    "demo-3": {"status": "draft", "total": 1, "success": 0, "failure": 1, "unsure": 0},
}
WATCH = {
    "id": "watch-20260101-000000",
    "status": "finished",
    "message": "已录够设定的条数",
    "task": TASK,
    "model": "示例模型",
    "effort": "low",
    "sheet": None,
    "verdicts": [
        {"t": 12.4, "phase": "running", "reason": "右手伸向桌上的方块", "seconds": 3.1},
        {"t": 27.9, "phase": "finished", "reason": "方块已在盒内，手已松开", "seconds": 2.8},
    ],
    "recordings": [
        {
            "n": n,
            "kind": "task",
            "start_s": start,
            "end_s": start + 15.2,
            "missing_s": 0,
            "stage": "ready",
            "episode_id": episode,
            "problems": [],
            "tries": [
                {
                    "start_s": start,
                    "end_s": start + 15.2,
                    "outcome": outcome,
                    "start_by": "model",
                    "start_reason": "右手伸向桌上的方块",
                    "end_by": "model",
                    "reason": reason,
                }
            ],
        }
        for n, start, episode, outcome, reason in (
            (1, 11.8, "demo-1", "success", "方块已在盒内，手已松开"),
            (2, 48.3, "demo-3", "failure", "方块从手里滑落"),
        )
    ],
}


def collect_segments(episode_id):
    """切段编辑器的示例，与 /api/episode/frames 的 90 帧一致。"""
    label = LABELS.get(episode_id)
    segment = dict(SEGMENT, outcome="failure") if episode_id == "demo-3" else SEGMENT
    return {
        "id": episode_id,
        "file": next((e["file"] for e in EPISODES if e["id"] == episode_id), ""),
        "task": TASK,
        "duration_s": 6.0,
        "times": [round(i / 15, 3) for i in range(90)],
        "runs": [[1.0, 2.3], [2.7, 5.0]],
        "events": [
            {"t": 2.4, "hand": "right", "event": "close"},
            {"t": 4.6, "hand": "right", "event": "open"},
        ],
        "gaps": [],
        "record": label
        and {
            "status": label["status"],
            "segments": [segment],
            "summary": "一次抓取和放置。",
            "labeled_by": {"model": "示例模型", "step": "录后标注"},
            "updated": "2026-01-01T00:00:00",
        },
    }


def illustration(camera, frame):
    """动态示意图不引用实拍素材。"""
    # 头图在真实接口中倒置，前端在实时页和录制回放统一做显示旋转。
    rotation = "rotate(180 320 210)" if camera == "head_cam_h" else ""
    x = 130 + min(1, max(0, (frame - 20) / 45)) * 270
    y = (
        226 - 84 * max(0, math.sin(math.pi * (frame - 15) / 60))
        if 15 <= frame <= 75
        else 226
    )
    title = {"wrist_cam_l": "左腕", "wrist_cam_r": "右腕"}.get(camera, "头部")
    view = {
        "左腕": "translate(-40 -90) scale(1.5)",
        "右腕": "translate(-280 -90) scale(1.5)",
    }.get(title, "")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
        <defs><pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse"><path d="M32 0H0V32" fill="none" stroke="#546369" stroke-width="1"/></pattern></defs>
        <g transform="{rotation}"><rect width="640" height="420" fill="#25353c"/><g transform="{view}">
        <path d="M-40 96H680V400H-40Z" fill="url(#grid)" stroke="#869499"/>
        <path d="M330 160h196l-28 92H302Z" stroke="#f1dfb9" stroke-width="6" fill="#826245"/>
        <path d="M330 160h196l-12 38H318Z" fill="#674e34"/>
        <g transform="translate({x} {y})"><path fill="#fa772f" d="M0 0h59v52H0Z"/>
        <path fill="#ffab6d" d="M0 0l24-24h59L59 0Z"/><path fill="#d54b16" d="M59 0l24-24v52L59 52Z"/></g>
        <path d="M302 252H498L526 160V236L498 331H302Z" fill="#c69a69" stroke="#edd6b2" stroke-width="4"/>
        <path d="M498 252V330L526 236V160Z" fill="#a07445"/>
        </g><text x="24" y="50" font-family="sans-serif" font-size="22" fill="#f1f8ff">{title} · 示例画面</text></g></svg>'''.encode()


def _template_cards():
    """预览页只需要模板显示字段，不返回本机路径或可执行命令。"""
    definitions = json.loads((WEB / "commands.json").read_text())["templates"]
    fields = (
        "label",
        "note",
        "needs_dataset",
        "dataset_version",
        "default_steps",
        "default_batch",
    )
    cards = {}
    for name, item in definitions.items():
        card = {key: item[key] for key in fields if key in item}
        card["options"] = {
            key: {"label": value["label"], "default": bool(value.get("default"))}
            for key, value in (item.get("options") or {}).items()
        }
        cards[name] = card
    return cards


@lru_cache(maxsize=1)
def _workflow_catalog():
    """仅解析仓库随附的两个常量。隔离预览不导入工作流引擎、模型或设备后端。"""
    def read_list(filename, name):
        source = WEB.parent / "pipeline" / "workflow" / filename
        for item in ast.parse(source.read_text(encoding="utf-8")).body:
            if isinstance(item, ast.AnnAssign) and getattr(item.target, "id", None) == name:
                return ast.literal_eval(item.value)
        raise ValueError(f"未找到内置定义 {name}")

    return {
        "node_catalog": read_list("nodes.py", "NODE_CATALOG"),
        "templates": read_list("templates.py", "BUILTIN_TEMPLATES"),
        "workflows": [], "profiles": [], "runs": [], "active_runs": [], "meshes": [], "replay_rounds": [],
    }


@lru_cache(maxsize=1)
def _lab_examples():
    """用纯数学曲线构造显示样例，所有分数按返回给浏览器的同一批帧计算。"""
    groups = {"left_arm": (0, 7), "left_hand": (7, 13), "right_arm": (13, 20), "right_hand": (20, 26)}
    frames, horizon = 90, 16

    def pose(frame, episode):
        t = max(0, frame) / (frames - 1)
        reach = math.sin(t * math.pi) ** 2
        lift = math.sin(max(0, (t - .35) / .65) * math.pi) ** 2
        grip = min(1, max(0, min(t - .27, .83 - t)) * 11)
        vector = []
        for side in (1, -1):
            weight = 1 if side == (1, -1, 1)[episode] else .32
            extension = weight * (.8 * reach + .19 * lift)
            vector.extend([-.24-extension, side*(.22+.13*lift), side*.12*reach,
                           -.59-.72*weight*lift, .12*lift, -.28*extension, side*.07*reach])
            vector.extend(.12 + weight * grip * scale for scale in (.5, .14, .68, .75, .7, .65))
        return vector

    def error(reference, predicted, start=0, end=frames):
        return {key: sum(abs(reference[i][j] - predicted[i][j])
                         for i in range(start, end) for j in range(a, b)) / ((end-start) * (b-a))
                for key, (a, b) in groups.items()}

    reports, traces = [], {}
    for step, noise in ((6000, .031), (4000, .046), (2000, .074)):
        report_id = f"example-{step}"
        episodes = []
        for number, label in enumerate(("左侧", "右侧", "中心")):
            clip_id = f"0:{number}"
            record = [pose(i, number) for i in range(frames)]
            state = [pose(i - 2, number) for i in range(frames)]
            hold = [state[i // horizon * horizon] for i in range(frames)]
            pred = [[value + noise * math.sin(i / 9 + j * .7 + number + 1)
                     for j, value in enumerate(row)] for i, row in enumerate(record)]
            phases = [
                {"name": title, "start": a, "end": b, "valid_frames": b-a,
                 "mae": error(record, pred, a, b), "baseline": error(record, hold, a, b)}
                for title, a, b in (("伸手", 0, 25), ("闭手", 25, 37), ("搬运", 37, 66), ("松手", 66, frames))
            ]
            traces[report_id, clip_id] = {
                "fps": 15, "groups": groups, "record": record, "state": state, "pred": pred, "hold": hold,
                "valid": [True] * frames, "phases": phases, "phase_source": "markers",
            }
            episodes.append({
                "id": clip_id, "dataset": "example", "episode": number, "clip": f"示例 {number+1} · {label}",
                "frames": frames, "valid_frames": frames, "valid_windows": math.ceil(frames/horizon),
                "invalid_windows": 0, "holdout": number < 2, "has_trace": True, "has_prediction": True,
                "mae": error(record, pred), "baseline": error(record, hold), "source_overlap": [],
            })

        def average(rows):
            return {key: sum(row["mae"][key] for row in rows) / len(rows) for key in groups}

        reports.append({
            "id": report_id, "label": f"示例模型 · 第 {step:,} 步", "scope": "manifest",
            "protocol": "synthetic-preview", "step": step, "model": "示例模型",
            "frames": frames * len(episodes), "episodes": episodes, "horizon": horizon,
            "denoising_steps": 4, "infer_ms_mean": None, "missing": [],
            "overall_mae": average(episodes), "holdout_mae": average(episodes[:2]),
        })
    return {"reports": reports, "warnings": ["隔离预览使用合成曲线，数值仅用于演示。"]}, traces


def fixture(path, query, mode):
    if path == "/api/aspire3/catalog":
        return {"preview": True, "jobs": [], "missing": [], "defaults": {}, "bounds": {}}
    if path == "/api/aspire3/skills":
        return {"skills": []}
    if path == "/api/experiments/history":
        return {"reports": [], "warnings": []} if mode == "empty" else _lab_examples()[0]
    if path == "/api/experiments/trajectory":
        key = query.get("report", [""])[0], query.get("episode", [""])[0]
        return None if mode == "empty" else _lab_examples()[1].get(key)
    if path == "/api/workflow/catalog":
        return _workflow_catalog()
    if path == "/api/workflow/get":
        template_id = query.get("id", [""])[0]
        return next(({"workflow": item} for item in _workflow_catalog()["templates"]
                     if item["id"] == template_id), None)
    empty = mode == "empty"
    offline = mode == "offline" or empty
    gpus = [] if offline else ["示例 GPU, 24576, 6144"]
    overview = {
        "env": {
            "python": "3.12",
            "platform": "本地预览",
            "gpus": [],
            "lerobot_train": None,
        },
        "datasets": [] if empty else DATASETS,
        "jobs": [] if empty else [JOB],
        "datasets_path": "datasets",
        "runs_path": "runs",
        "templates": _template_cards(),
        "preview": True,
    }
    robot = (
        None
        if offline
        else {"target": "示例设备", "port": 22, "interface": "", "configured": True}
    )
    model = {
        "ready": not offline,
        "model": "示例模型",
        "message": "仅供预览" if not offline else "等待配置",
    }
    snap = (
        None
        if offline
        else {
            "ok": True,
            "captured_at": "示例",
            "motor_faults": [],
            "head_q": [0, 0.15],
            "n_joints": 28,
            "left_arm_q": ARM_Q,
            "right_arm_q": JOINTS[19:26],
            "image_url": "/api/live/image?camera=head_snapshot",
            "wrist_left_url": "/api/live/image?camera=wrist_cam_r",
            "wrist_right_url": "/api/live/image?camera=wrist_cam_l",
        }
    )
    steps = [
        dict(zip(("key", "title", "state", "detail", "tab", "action"), row))
        for row in STEPS
    ]
    if empty:
        for step in steps:
            step.update(state="todo", detail="还没有记录。")
    if offline:
        steps[0].update(
            state="error" if not empty else "todo", detail="未收到机器人信号。"
        )
    if path == "/api/live":
        telemetry = {
            "joints": JOINTS,
            "hardware_ready": 1,
            "motor_errors": [0] * 28,
            "hands": [0] * 12,
            "arm_command": [0] * 14,
            "hand_command": [0] * 12,
        }
        return {
            "state": "offline" if offline else "connected",
            "ros": {"age": 0.2, "topics": {}},
            "error": "设备离线，预览已暂停。" if offline else "",
            "data": {}
            if offline
            else {k: {"value": v, "age": 0.2} for k, v in telemetry.items()},
            "cameras": {}
            if offline
            else {k: {"serial": 1, "age": 0.2} for k in CAMERAS},
        }
    if path == "/api/episode/frames":
        return {
            "frames": [
                {
                    "time_s": i / 15,
                    "state": [math.sin(i / 11) * 0.2] * 26,
                    "action": [math.sin((i + 1) / 11) * 0.2] * 26,
                }
                for i in range(90)
            ]
        }
    if path == "/api/episode/replay":
        return {"poses": [JOINTS] * 90, "events": [], "motor_samples": 90}
    if path in ("/api/job", "/api/training/job"):
        return {
            "job": JOB,
            "log": "示例任务已完成",
            "checkpoint": "demo/2000",
            "checkpoint_step": 2000,
            "summary": {
                "steps": 2000,
                "total_steps": 2000,
                "latest_loss": 0.018,
                "learning_rate": 1e-5,
            },
            "points": [
                [n * 50, round(0.25 * math.exp(-n / 9) + 0.015, 4)] for n in range(41)
            ],
        }
    return {
        "/api/overview": overview,
        "/api/experiments/candidates": {"datasets": [
            {**item, "dim": item["action_dim"][0]} for item in overview["datasets"] if item["version"] == "v2.1"
        ]},
        "/api/experiments/archive": {"groups": [], "warnings": []},
        "/api/experiments/coverage": {"groups": [], "unassigned": [], "shared_sessions": []},
        "/api/experiments/trials": {"rows": [], "stages": {}, "clips": [], "legacy": [],
                                    "models": [], "pairs": [], "advice": [], "counts": {"total": 0}},
        "/api/pipeline": {"steps": steps, "result": None},
        "/api/robot/connection": {"default": None, "selected": robot, "revision": 0},
        "/api/robot/execution": {"job": None},
        "/api/bags": {"bags": []},
        "/api/episodes": {"episodes": [] if empty else EPISODES},
        "/api/training/settings": {
            "configured": not offline,
            "ssh": "训练机示例",
            "dir": "demo",
            "ssh_port": 22,
            "remote_port": 8765,
        },
        "/api/training/jobs": {"jobs": overview["jobs"], "gpus": gpus},
        "/api/training/overview": dict(
            overview, gpus=gpus, datasets=overview["datasets"][:2]
        ),
        "/api/aspire/real/overview": {
            "model": model,
            "robot": robot,
            "calibration": {"camera": {"ready": False}, "hand": {}},
            "job": IDLE,
            "presets": PRESETS,
            "snapshot": snap,
            "runs": [],
            "memory": [],
            "capabilities": {"foam_collection": False},
        },
        "/api/aspire/real/job": {"job": IDLE},
        "/api/aspire/workspace": {
            "model": model,
            "review": None,
            "runs": [],
            "guides": {},
            "skills": [],
            "task": IDLE,
        },
        "/api/aspire/models": {"profiles": [], "status": model},
        "/api/aspire/task": {"task": IDLE},
        "/api/aspire/real/calibration": {"captures": [], "camera": {}, "hand": {}},
        "/api/aspire/real/calibration/tool": {
            "captures": [],
            "backups": [],
            "camera": {},
            "hand": {},
        },
        "/api/collect/state": {
            "jobs": {"watch": None if offline else WATCH, "label": None, "export": None}
        },
        "/api/collect/recordings": {
            "episodes": []
            if empty
            else [dict(e, labels=LABELS.get(e["id"])) for e in EPISODES],
            "missing": {},
        },
        "/api/collect/segments": collect_segments(query.get("id", [""])[0]),
        "/api/aspire/prompts": {"prompts": []},
        "/api/aspire": {"run": "demo"},
        "/api/aspire/media": {"points": [], "frame": 0},
    }.get(path)


class Preview(BaseHTTPRequestHandler):
    def send(self, data, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; form-action 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        asset = ASSETS.get(url.path)
        if asset and asset.is_file():
            data = asset.read_bytes()
            if asset.suffix == ".gz":
                return self.send(gzip.decompress(data), "application/octet-stream")
            if asset.name == "index.html":
                data = data.replace(b"<html ", b'<html data-preview="true" ', 1)
                data = data.replace(
                    b'id="preview-flag" hidden', b'id="preview-flag"', 1
                )
            return self.send(
                data, mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
            )
        if url.path == "/favicon.ico":
            return self.send(b"", "image/x-icon", 204)
        if url.path in ("/api/live/image", "/api/episode/image"):
            n = query.get("frame", ["0"])[0]
            camera = query.get("camera", [""])[0]
            # 实时请求用 ROS 通道名，回放用按导入配置映射后的物理侧。
            if url.path == "/api/live/image":
                camera = {
                    "wrist_cam_l": "wrist_cam_r",
                    "wrist_cam_r": "wrist_cam_l",
                }.get(camera, camera)
            return self.send(
                illustration(
                    camera,
                    int(n) if n.isdecimal() and len(n) < 5 else 0,
                ),
                "image/svg+xml",
            )
        result = fixture(url.path, query, self.server.mode)
        if result is None:
            return self.send(b'{"error":"No preview fixture"}', "application/json", 404)
        return self.send(json.dumps(result).encode(), "application/json")

    def do_POST(self):
        # 不读取、不回显表单或连接凭据，不转发到实际服务。
        self.send(
            json.dumps({"error": "此处是隔离预览，写入和执行操作均已关闭。"}).encode(),
            "application/json",
            403,
        )

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18761)
    parser.add_argument(
        "--mode", choices=("sample", "empty", "offline"), default="sample"
    )
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Preview) as http:
        http.mode = args.mode
        print(f"本机隔离预览 http://127.0.0.1:{http.server_address[1]}/", flush=True)
        http.serve_forever()
