"""Web 通用真机 ASPIRE 进化工作台后端（顶层零重型依赖，自动兼容精简 venv 与 uv 环境）。

职责：
- 汇总多模态 DeepSeek-V4.1-Flash 就绪态、当前下位机 SSH 连接、手眼与手部标定参数、只读体检快照与历史真机进化运行；
- 驱动通用多模态闭环（支持任意自然语言任务与叠衣服多步折衣，提供零运动 Dry-Run 预演与带人工确认门禁的真机执行）：
  若当前 Web 进程 Python 已安装 `mujoco/scipy/cv2`，直接进程内运行；否则自动通过 `uv run` 子进程调用
  `pipeline.aspire.real_robot_runner` 并流式同步进度与安全停止信号；
- 兼容展示历史真机运行目录（含 `runs/aspire/real_loop/live_deepseek_01` 与新版 `run_summary.json` 目录）；
- 提供一键只读体检采图、标定复位/硬限幅微调、以及调用 `pipeline/operate/raise_arms_to_grasp.py` 安全举臂/放回垂臂。
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from threading import Lock, Thread
import time
from typing import Any

from pipeline.aspire.agent_api import model_status
from web import robot_ssh

DEFAULT_CAMERA_CAL_PATH = Path("runs/aspire/calibration/head_camera_to_base_calibrated.json")
DEFAULT_HAND_CAL_PATH = Path("runs/aspire/calibration/hand_tcp_calibrated.json")
DEFAULT_MEMORY_PATH = Path("runs/aspire/reflection_memory.json")
DEFAULT_PINCH_LOCAL = {
    "left": [0.015, -0.040, -0.138],
    "right": [0.015, 0.040, -0.138],
}
PINCH_MAX_DELTA_M = 0.045
RAY_BOUNDS_M = (0.0, 0.045)
GRASP_Z_BOUNDS_M = (0.014, 0.045)

RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
REL_IMG_RE = re.compile(r"^[A-Za-z0-9_./-]+[.](?:jpg|jpeg|png)$")

STATE_LOCK = Lock()
JOB_STATE: dict[str, Any] = {
    "status": "idle",
    "kind": None,
    "run_id": None,
    "dry_run": True,
    "task_prompt": "",
    "arm": "auto",
    "round": 0,
    "max_rounds": 3,
    "stage": "idle",
    "message": "待命：建议先点击「只读体检 & 拍场景」或运行「仅规划预演（Dry-Run）」。",
    "events": [],
    "error": "",
    "stop_requested": False,
    "stop_file": None,
    "started_at": None,
    "finished_at": None,
}
LATEST_SNAPSHOT: dict[str, Any] | None = None

TASK_PRESETS: list[dict[str, Any]] = [
    {
        "id": "fold_clothes",
        "title": "双臂叠衣服（多步长程）",
        "badge": "柔性多步",
        "summary": "先捏起左/右衣袖或衣角向中心翻折，再进行底边对折与抚平，每步由 DeepSeek 看新图决策。",
        "prompt": "将桌面上铺开的衣物按步骤折叠整齐：优先使用 pinch_and_fold 原语依次将左侧衣袖/衣边和右侧衣袖/衣边向中心折回，再将下摆向上对折，必要时用 smooth_press 轻压抚平，确认叠放整齐后输出 done。",
        "default_arm": "auto",
        "default_max_rounds": 5,
    },
    {
        "id": "block_in_box",
        "title": "橙色泡棉方块入盒",
        "badge": "已实机验证",
        "summary": "直腕三指抓取桌面橙色方块投入敞口纸盒；若碰盒沿弹落自动切换手臂重试并视觉终验。",
        "prompt": "把桌面上的橙色泡棉方块抓起并稳妥放入桌面上的敞口瓦楞纸盒中；如果投递落偏或弹落，根据最新实拍自动切换合适手臂重试，亲眼确认方块已落在盒内且桌面已空后输出 done。",
        "default_arm": "auto",
        "default_max_rounds": 3,
    },
    {
        "id": "custom_pick_place",
        "title": "任意物体抓取与整理",
        "badge": "通用开放词",
        "summary": "纯靠 DeepSeek-V4.1-Flash 多模态视觉识别任意目标与落点，零 GPU 占用、无需 Cosmos 服务。",
        "prompt": "根据头部实拍识别桌面上的目标物体，用 pick_and_place 原语抓取并平稳放置到指定目标区域，完成后通过下一轮头部实拍视觉验收。",
        "default_arm": "auto",
        "default_max_rounds": 3,
    },
]

# 纯只读下位机健康体检与头图抓拍脚本（含在远端直接转正 180° 避免本机依赖 PIL）
_REMOTE_SNAPSHOT_SCRIPT = r"""
import base64, io, json
import numpy as np
import rospy
from sensor_msgs.msg import CompressedImage, Image, JointState
from std_msgs.msg import Float64MultiArray
from kuavo_msgs.msg import sensorsData

rospy.init_node("aspire_web_readonly_snap", anonymous=True)

def wait(topic, cls, timeout=4.0):
    try:
        return rospy.wait_for_message(topic, cls, timeout=timeout)
    except Exception:
        return None

sd = wait("/sensors_data_raw", sensorsData, 4.0)
err = wait("/sensor_data_motor/motor_error_code", Float64MultiArray, 4.0)
dh = wait("/dexhand/state", JointState, 4.0)
rgb = wait("/head_camera/color/image_raw/compressed", CompressedImage, 4.0)
dep = wait("/head_camera/depth/image_raw", Image, 4.0)
# 实机 swapped_wrists: ROS /right_wrist_camera = 物理左腕, /left_wrist_camera = 物理右腕
wrist_l = wait("/right_wrist_camera/color/image_raw/compressed", CompressedImage, 2.5)
wrist_r = wait("/left_wrist_camera/color/image_raw/compressed", CompressedImage, 2.5)

out = {
    "has_sensors": sd is not None,
    "has_error_code": err is not None,
    "has_dexhand": dh is not None,
    "has_rgb": rgb is not None,
    "has_depth": dep is not None,
    "has_wrist_left": wrist_l is not None,
    "has_wrist_right": wrist_r is not None,
    "motor_faults": [],
}
if sd is not None:
    q = list(sd.joint_data.joint_q)
    out["left_arm_q"] = [round(float(x), 4) for x in q[12:19]]
    out["right_arm_q"] = [round(float(x), 4) for x in q[19:26]]
    out["head_q"] = [round(float(x), 4) for x in q[26:28]]
if err is not None:
    out["motor_faults"] = [(i, int(round(float(v)))) for i, v in enumerate(err.data) if abs(float(v)) > 0.5]
if dh is not None:
    out["dexhand_pos"] = [round(float(x), 1) for x in dh.position[:12]]
if rgb is not None:
    raw = bytes(rgb.data)
    out["rgb_b64"] = base64.b64encode(raw).decode("ascii")
    try:
        from PIL import Image as PILImage
        im = PILImage.open(io.BytesIO(raw)).convert("RGB").rotate(180)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=90)
        out["upright_b64"] = base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        out["upright_b64"] = out["rgb_b64"]
if wrist_l is not None:
    out["wrist_left_b64"] = base64.b64encode(bytes(wrist_l.data)).decode("ascii")
if wrist_r is not None:
    out["wrist_right_b64"] = base64.b64encode(bytes(wrist_r.data)).decode("ascii")
out["ok"] = all([out["has_sensors"], out["has_error_code"], out["has_rgb"], out["has_depth"]])
print("__ASPIRE_SNAP__" + json.dumps(out, ensure_ascii=False))
"""


def _real_loop_root(root: Path) -> Path:
    return root / "runs/aspire/real_loop"


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _resolve_robot_profile(selected: dict[str, Any] | None) -> dict[str, Any] | None:
    if selected:
        return dict(selected)
    return robot_ssh.default_profile()


def _load_hand_cal_dict(hand_path: Path) -> dict[str, Any]:
    data = _read_json_safe(hand_path) or {}
    return {
        "left_pinch_local": [round(float(v), 5) for v in data.get("left_pinch_local", DEFAULT_PINCH_LOCAL["left"])],
        "right_pinch_local": [round(float(v), 5) for v in data.get("right_pinch_local", DEFAULT_PINCH_LOCAL["right"])],
        "surface_ray_offset_m": round(float(data.get("surface_ray_offset_m", 0.026)), 5),
        "grasp_z_above_table_m": round(float(data.get("grasp_z_above_table_m", 0.020)), 5),
        "history": list(data.get("history", [])),
    }


def _save_hand_cal_dict(hand_path: Path, data: dict[str, Any]) -> None:
    hand_path.parent.mkdir(parents=True, exist_ok=True)
    hand_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def calibration_summary(root: Path) -> dict[str, Any]:
    cam_path = root / DEFAULT_CAMERA_CAL_PATH
    hand_path = root / DEFAULT_HAND_CAL_PATH
    cam_data = _read_json_safe(cam_path)
    hand_dict = _load_hand_cal_dict(hand_path)
    cam_info: dict[str, Any] = {"ready": cam_data is not None, "path": str(DEFAULT_CAMERA_CAL_PATH)}
    if cam_data:
        for key in (
            "method",
            "depth_scale",
            "table_z_base_m",
            "table_std_mm",
            "table_z_std_mm",
            "pitch_down_deg",
            "yaw_deg",
            "roll_deg",
            "origin_in_base",
            "updated_utc",
        ):
            if key in cam_data:
                cam_info[key] = cam_data[key]
        if "table_std_mm" not in cam_info and "table_z_std_mm" in cam_info:
            cam_info["table_std_mm"] = cam_info["table_z_std_mm"]
    return {
        "camera": cam_info,
        "hand": hand_dict,
        "hand_path": str(DEFAULT_HAND_CAL_PATH),
    }


def _scan_legacy_round(run_dir: Path, rdir: Path, idx: int) -> dict[str, Any]:
    dec = _read_json_safe(rdir / "deepseek_decision.json") or _read_json_safe(rdir / "decision.json") or {}
    scene = _read_json_safe(rdir / "scene.json") or {}
    plan = _read_json_safe(rdir / "plan_step7_blind.json") or _read_json_safe(rdir / "plan.json") or {}
    exec_rep = _read_json_safe(rdir / "exec/step7_report.json") or _read_json_safe(rdir / "exec/report.json") or {}

    def _rel(p: Path) -> str | None:
        return str(p.relative_to(run_dir)) if p.is_file() else None

    plan_summary = {k: v for k, v in plan.items() if k != "keyframes"} if plan else None
    return {
        "round": idx,
        "task_stage": dec.get("task_stage") or f"第 {idx} 轮实机闭环",
        "diagnosis": dec.get("diagnosis") or ("已执行实机抓放" if exec_rep else ""),
        "action": dec.get("action") or ("execute_grasp" if plan else "verify"),
        "stop_reason": dec.get("stop_reason", ""),
        "preview_image": _rel(rdir / "scene_preview.jpg") or _rel(rdir / "scene_grid.jpg"),
        "grid_image": _rel(rdir / "scene_grid.jpg"),
        "summary_grid_image": _rel(rdir / "exec/summary_grid.jpg"),
        "wrist_grasp_image": _rel(rdir / "exec/6_wrist_grasp_up.jpg"),
        "final_head_image": _rel(rdir / "exec/5_final_up.jpg"),
        "scene": scene or None,
        "plan_summary": plan_summary,
        "execution": exec_rep or None,
        "decision": dec or None,
    }


def load_run_detail(root: Path, run_id: str) -> dict[str, Any]:
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id) or run_id.startswith("_"):
        raise FileNotFoundError("运行记录编号无效")
    base = _real_loop_root(root).resolve()
    run_dir = (base / run_id).resolve()
    if not run_dir.is_dir() or base not in run_dir.parents:
        raise FileNotFoundError("真机运行记录不存在")

    summary = _read_json_safe(run_dir / "run_summary.json")
    if summary and isinstance(summary.get("history"), list):
        rounds = []
        for entry in summary["history"]:
            e = dict(entry)
            ex = e.get("execution") or {}
            for img_key, path_key in (
                ("summary_grid_image", "summary_grid_path"),
                ("wrist_grasp_image", "wrist_grasp_path"),
                ("final_head_image", "final_head_path"),
            ):
                p_str = ex.get(path_key)
                if p_str:
                    p = Path(p_str)
                    if not p.is_absolute():
                        p = (root / p).resolve()
                    if p.is_file() and run_dir in p.parents:
                        e[img_key] = str(p.relative_to(run_dir))
            rounds.append(e)
        return {
            "run_id": run_id,
            "timestamp": summary.get("timestamp_utc") or datetime.fromtimestamp(run_dir.stat().st_mtime).isoformat(),
            "task_prompt": summary.get("task_prompt") or "桌面抓取与放盒",
            "status": summary.get("status", "finished"),
            "dry_run": bool(summary.get("dry_run", False)),
            "rounds_executed": len(rounds),
            "rounds": rounds,
        }

    round_dirs = sorted([p for p in run_dir.glob("round_*") if p.is_dir()])
    rounds = [_scan_legacy_round(run_dir, rd, i + 1) for i, rd in enumerate(round_dirs)]
    last_action = rounds[-1].get("action") if rounds else ""
    status = "done_verified_by_model" if last_action == "done" else ("finished" if rounds else "empty")
    return {
        "run_id": run_id,
        "timestamp": datetime.fromtimestamp(run_dir.stat().st_mtime).isoformat(),
        "task_prompt": "橙色泡棉方块入盒（多模态 DeepSeek-V4.1-Flash 真机实测）",
        "status": status,
        "dry_run": False,
        "rounds_executed": len(rounds),
        "rounds": rounds,
    }


def list_real_runs(root: Path) -> list[dict[str, Any]]:
    base = _real_loop_root(root)
    if not base.is_dir():
        return []
    entries: list[tuple[float, dict[str, Any]]] = []
    for child in base.iterdir():
        if not child.is_dir() or child.name.startswith("_") or not RUN_ID_RE.fullmatch(child.name):
            continue
        if not (child / "run_summary.json").is_file() and not any(child.glob("round_*")):
            continue
        try:
            detail = load_run_detail(root, child.name)
        except FileNotFoundError:
            continue
        entries.append(
            (
                child.stat().st_mtime,
                {
                    "run_id": detail["run_id"],
                    "timestamp": detail["timestamp"],
                    "task_prompt": detail["task_prompt"],
                    "status": detail["status"],
                    "dry_run": detail["dry_run"],
                    "rounds_executed": detail["rounds_executed"],
                },
            )
        )
    entries.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in entries[:30]]


def read_run_image(root: Path, run_id: str, rel_path: str) -> tuple[bytes, str]:
    if run_id == "_latest_snapshot":
        base = (_real_loop_root(root) / "_latest_snapshot").resolve()
    else:
        if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id) or run_id.startswith("_"):
            raise FileNotFoundError("运行记录编号无效")
        base = (_real_loop_root(root) / run_id).resolve()

    if not isinstance(rel_path, str) or not REL_IMG_RE.fullmatch(rel_path) or ".." in rel_path.split("/"):
        raise FileNotFoundError("图像路径无效")
    target = (base / rel_path).resolve()
    if not target.is_file() or base not in target.parents:
        raise FileNotFoundError("图像文件不存在")
    mime = "image/png" if target.suffix.lower() == ".png" else "image/jpeg"
    return target.read_bytes(), mime


def job_status() -> dict[str, Any]:
    with STATE_LOCK:
        return {k: v for k, v in JOB_STATE.items() if k != "stop_file"} | {"events": list(JOB_STATE["events"])}


def list_reflection_memory(root: Path) -> list[dict[str, Any]]:
    path = root / DEFAULT_MEMORY_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict) and x.get("lesson")]
    except (OSError, ValueError):
        pass
    return []


def save_reflection_memory_list(root: Path, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    path = root / DEFAULT_MEMORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    trimmed = items[:30]
    path.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")
    return trimmed


def add_reflection_memory(root: Path, body: dict[str, Any]) -> list[dict[str, Any]]:
    lesson = str(body.get("lesson") or "").strip()
    if not 4 <= len(lesson) <= 300:
        raise ValueError("经验教训须为 4–300 个字符")
    root_cause = str(body.get("root_cause") or "").strip()[:240]
    task_tag = str(body.get("task_tag") or "人工补充").strip()[:60]
    items = list_reflection_memory(root)
    if not any(str(it.get("lesson", "")).strip() == lesson for it in items):
        items.insert(
            0,
            {
                "id": f"mem_{int(time.time() * 1000)}_{len(items)}",
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "task_tag": task_tag,
                "root_cause": root_cause,
                "lesson": lesson,
                "source": "human",
            },
        )
    return save_reflection_memory_list(root, items)


def delete_reflection_memory(root: Path, lesson_id: str) -> list[dict[str, Any]]:
    lid = str(lesson_id or "").strip()
    items = [it for it in list_reflection_memory(root) if it.get("id") != lid]
    return save_reflection_memory_list(root, items)


def overview(root: Path, selected_robot: dict[str, Any] | None) -> dict[str, Any]:
    profile = _resolve_robot_profile(selected_robot)
    snap = dict(LATEST_SNAPSHOT) if LATEST_SNAPSHOT else None
    if snap is None:
        snap_meta = _read_json_safe(_real_loop_root(root) / "_latest_snapshot/snapshot.json")
        if snap_meta:
            snap = snap_meta
    return {
        "model": model_status(),
        "robot": {
            "configured": profile is not None,
            "target": profile["target"] if profile else None,
            "port": profile["port"] if profile else None,
            "interface": profile["interface"] if profile else "",
        },
        "calibration": calibration_summary(root),
        "presets": TASK_PRESETS,
        "snapshot": snap,
        "job": job_status(),
        "runs": list_real_runs(root),
        "memory": list_reflection_memory(root),
    }


def capture_readonly_snapshot(root: Path, selected_robot: dict[str, Any] | None) -> dict[str, Any]:
    """执行纯只读下位机健康体检并抓拍头部实拍图（零运动、零重型本机依赖）。"""
    global LATEST_SNAPSHOT
    ssh_cmd = robot_ssh.ssh_args(selected_robot)
    ssh_env = robot_ssh.ssh_env(selected_robot)
    script_b64 = base64.b64encode(_REMOTE_SNAPSHOT_SCRIPT.encode("utf-8")).decode("ascii")
    ros_setup = (
        "source /opt/ros/noetic/setup.bash && "
        "{ source ~/kuavo-ros-opensource/devel/setup.bash 2>/dev/null || true; }"
    )
    remote_cmd = (
        f"bash -lc {shlex.quote(ros_setup + ' && python3 -c ' + shlex.quote(f'import base64; exec(base64.b64decode({script_b64!r}).decode())'))}"
    )
    proc = subprocess.run([*ssh_cmd, remote_cmd], capture_output=True, text=True, timeout=25, env=ssh_env)
    if proc.returncode != 0:
        raise RuntimeError(f"下位机只读体检失败：{(proc.stderr or proc.stdout).strip()[-500:]}")
    marker = "__ASPIRE_SNAP__"
    idx = proc.stdout.rfind(marker)
    if idx < 0:
        raise RuntimeError(f"下位机未返回体检数据：{proc.stdout[-400:]}")
    data = json.loads(proc.stdout[idx + len(marker) :].strip())

    snap_dir = _real_loop_root(root) / "_latest_snapshot"
    snap_dir.mkdir(parents=True, exist_ok=True)
    has_img = False
    has_wl = False
    has_wr = False
    if data.get("upright_b64"):
        (snap_dir / "head_rgb_upright.jpg").write_bytes(base64.b64decode(data["upright_b64"]))
        has_img = True
    if data.get("wrist_left_b64"):
        (snap_dir / "wrist_left.jpg").write_bytes(base64.b64decode(data["wrist_left_b64"]))
        has_wl = True
    if data.get("wrist_right_b64"):
        (snap_dir / "wrist_right.jpg").write_bytes(base64.b64decode(data["wrist_right_b64"]))
        has_wr = True
    stamp = int(time.time())
    summary = {
        "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "stamp": stamp,
        "ok": bool(data.get("ok")),
        "motor_faults": data.get("motor_faults", []),
        "left_arm_q": data.get("left_arm_q"),
        "right_arm_q": data.get("right_arm_q"),
        "head_q": data.get("head_q"),
        "dexhand_pos": data.get("dexhand_pos"),
        "has_sensors": bool(data.get("has_sensors")),
        "has_rgb": bool(data.get("has_rgb")),
        "has_depth": bool(data.get("has_depth")),
        "has_wrist_left": has_wl,
        "has_wrist_right": has_wr,
        "image_url": f"/api/aspire/real/image?run=_latest_snapshot&path=head_rgb_upright.jpg&t={stamp}" if has_img else None,
        "wrist_left_url": f"/api/aspire/real/image?run=_latest_snapshot&path=wrist_left.jpg&t={stamp}" if has_wl else None,
        "wrist_right_url": f"/api/aspire/real/image?run=_latest_snapshot&path=wrist_right.jpg&t={stamp}" if has_wr else None,
    }
    (snap_dir / "snapshot.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with STATE_LOCK:
        LATEST_SNAPSHOT = summary
    return summary


def stop_real_loop() -> dict[str, Any]:
    with STATE_LOCK:
        if JOB_STATE["status"] == "running":
            JOB_STATE["stop_requested"] = True
            JOB_STATE["message"] = "已请求安全停止：等待当前阶段收尾后中止下一轮。"
            sf = JOB_STATE.get("stop_file")
            if sf:
                try:
                    Path(sf).parent.mkdir(parents=True, exist_ok=True)
                    Path(sf).write_text("stop", encoding="utf-8")
                except OSError:
                    pass
    return job_status()


def _has_inprocess_runtime() -> bool:
    return all(importlib.util.find_spec(mod) is not None for mod in ("mujoco", "scipy", "cv2", "PIL"))


def start_real_loop(root: Path, selected_robot: dict[str, Any] | None, body: dict[str, Any]) -> dict[str, Any]:
    task_prompt = str(body.get("task_prompt") or "").strip()
    if not task_prompt or len(task_prompt) > 1500:
        raise ValueError("请填写 1–1500 字的自然语言任务指令")
    arm = str(body.get("arm") or "auto").strip().lower()
    if arm not in ("auto", "left", "right"):
        raise ValueError("手臂策略仅支持 auto / left / right")
    engine = str(body.get("engine") or "l2").strip().lower()
    if engine not in ("l2", "l1"):
        raise ValueError("进化引擎仅支持 l2 / l1")
    try:
        max_rounds = int(body.get("max_rounds", 3))
    except (TypeError, ValueError) as exc:
        raise ValueError("最大轮次须为 1–8 的整数") from exc
    if not 1 <= max_rounds <= 8:
        raise ValueError("最大轮次须在 1 到 8 之间")
    dry_run = body.get("dry_run") is not False
    if not dry_run and body.get("confirmed") is not True:
        raise ValueError("真机实际运动必须先通过现场安全确认勾选")

    ssh_cmd = robot_ssh.ssh_args(selected_robot)
    ssh_env = robot_ssh.ssh_env(selected_robot)
    m_status = model_status()
    if not m_status.get("ready"):
        raise ValueError(f"多模态模型未就绪：{m_status.get('message', '请先配置模型密钥')}")

    robot_xml = root / ".venv/kuavo-assets/xml/biped_s45.xml"
    hand_xml = root / ".venv/kuavo-hand-s49/xml/biped_s49.xml"
    if not robot_xml.is_file() or not hand_xml.is_file():
        raise ValueError("本机缺少 Kuavo 运动学 XML 模型（.venv/kuavo-assets 或 .venv/kuavo-hand-s49）")

    inproc = _has_inprocess_runtime()
    uv_bin = shutil.which("uv")
    if not inproc and not uv_bin:
        raise ValueError("当前 Python 环境缺少 mujoco/scipy/cv2，且未找到 uv，请安装依赖或通过 uv 启动")

    run_id = datetime.now().strftime("web_%Y%m%d_%H%M%S") + ("_dry" if dry_run else "_live")
    run_dir = _real_loop_root(root) / run_id
    stop_file = run_dir / ".stop_requested"

    with STATE_LOCK:
        if JOB_STATE["status"] == "running":
            raise ValueError("已有真机 ASPIRE 任务在运行，请等待完成或先点击停止")
        JOB_STATE.update(
            status="running",
            kind="aspire_loop",
            run_id=run_id,
            dry_run=dry_run,
            task_prompt=task_prompt,
            arm=arm,
            round=0,
            max_rounds=1 if dry_run else max_rounds,
            stage="starting",
            message="正在启动多模态 DeepSeek-V4.1-Flash 真机 ASPIRE 闭环…",
            events=[{"time": datetime.now().strftime("%H:%M:%S"), "stage": "starting", "message": f"创建运行 {run_id}"}],
            error="",
            stop_requested=False,
            stop_file=str(stop_file),
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            finished_at=None,
        )

    def _record_event(ev: dict[str, Any]) -> None:
        with STATE_LOCK:
            JOB_STATE["stage"] = ev.get("stage", JOB_STATE["stage"])
            if "round" in ev:
                JOB_STATE["round"] = int(ev["round"])
            JOB_STATE["message"] = str(ev.get("message", ""))
            JOB_STATE["events"].append(
                {
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "stage": ev.get("stage", "info"),
                    "message": str(ev.get("message", "")),
                }
            )
            JOB_STATE["events"] = JOB_STATE["events"][-40:]

    def _worker() -> None:
        try:
            if inproc:
                from pipeline.aspire.kuavo_real_aspire import KuavoKinematicsSolver
                from pipeline.aspire.real_robot_runner import SSHRealRobotBackend

                backend = SSHRealRobotBackend(ssh_cmd, ssh_env=ssh_env)
                kin = KuavoKinematicsSolver(robot_xml, hand_xml)
                if engine == "l2":
                    from pipeline.aspire.real_code_policy import run_code_as_policies_loop

                    summary = run_code_as_policies_loop(
                        backend,
                        kin,
                        task_prompt=task_prompt,
                        run_dir=run_dir,
                        camera_cal_path=root / DEFAULT_CAMERA_CAL_PATH,
                        hand_cal_path=root / DEFAULT_HAND_CAL_PATH,
                        memory_path=root / DEFAULT_MEMORY_PATH,
                        max_rounds=max_rounds,
                        arm_preference=arm,
                        dry_run=dry_run,
                        stop_check=lambda: bool(JOB_STATE["stop_requested"]),
                        on_event=_record_event,
                    )
                else:
                    from pipeline.aspire.real_agent_loop import run_general_multimodal_aspire_loop

                    summary = run_general_multimodal_aspire_loop(
                        backend,
                        kin,
                        task_prompt=task_prompt,
                        run_dir=run_dir,
                        camera_cal_path=root / DEFAULT_CAMERA_CAL_PATH,
                        hand_cal_path=root / DEFAULT_HAND_CAL_PATH,
                        max_rounds=max_rounds,
                        arm_preference=arm,
                        dry_run=dry_run,
                        stop_check=lambda: bool(JOB_STATE["stop_requested"]),
                        on_event=_record_event,
                    )
            else:
                assert uv_bin is not None
                cmd = [
                    uv_bin,
                    "run",
                    "--python",
                    "3.12",
                    "--no-project",
                    "--with",
                    "mujoco",
                    "--with",
                    "numpy<2",
                    "--with",
                    "scipy",
                    "--with",
                    "pillow",
                    "--with",
                    "imageio",
                    "--with",
                    "opencv-python-headless",
                    "--with",
                    "secretstorage",
                    "python3",
                    "-m",
                    "pipeline.aspire.real_robot_runner",
                    "--ssh-args-json",
                    json.dumps(ssh_cmd),
                    "--task",
                    task_prompt,
                    "--arm",
                    arm,
                    "--engine",
                    engine,
                    "--max-rounds",
                    str(max_rounds),
                    "--run-dir",
                    str(run_dir),
                    "--stop-file",
                    str(stop_file),
                    "--robot-xml",
                    str(robot_xml),
                    "--hand-xml",
                    str(hand_xml),
                ]
                if dry_run:
                    cmd.append("--dry-run")
                env = robot_ssh.ssh_env(
                    selected_robot,
                    extra={"PYTHONPATH": f"{root}:{root / '.venv/aspire-upstream/src'}"},
                )
                proc = subprocess.Popen(
                    cmd,
                    cwd=root,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                tail_lines: list[str] = []
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    if line.startswith("__ASPIRE_EVENT__"):
                        try:
                            _record_event(json.loads(line[len("__ASPIRE_EVENT__") :]))
                            continue
                        except ValueError:
                            pass
                    tail_lines.append(line)
                    tail_lines = tail_lines[-20:]
                rc = proc.wait()
                if rc != 0:
                    raise RuntimeError("\n".join(tail_lines) or f"子进程退出码 {rc}")
                summary = _read_json_safe(run_dir / "run_summary.json") or {"status": "finished", "rounds_executed": 0}

            with STATE_LOCK:
                JOB_STATE["status"] = "finished"
                JOB_STATE["stage"] = summary.get("status", "finished")
                JOB_STATE["message"] = f"运行结束（{summary.get('status')}），共执行 {summary.get('rounds_executed', 0)} 轮。"
                JOB_STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        except Exception as exc:
            with STATE_LOCK:
                JOB_STATE["status"] = "failed"
                JOB_STATE["stage"] = "error"
                JOB_STATE["error"] = str(exc)
                JOB_STATE["message"] = f"运行失败：{exc}"
                JOB_STATE["events"].append(
                    {"time": datetime.now().strftime("%H:%M:%S"), "stage": "error", "message": str(exc)}
                )
                JOB_STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    Thread(target=_worker, daemon=True).start()
    return job_status()


def run_arm_posture(root: Path, selected_robot: dict[str, Any] | None, body: dict[str, Any]) -> dict[str, Any]:
    """通过 SSH 在下位机运行专用零侧展安全举臂 / 任意位置回举起态 / 放回垂臂脚本（需人工确认）。"""
    action = str(body.get("action") or "raise").strip().lower()
    arm = str(body.get("arm") or "both").strip().lower()
    pose = str(body.get("pose") or "pre-grasp").strip().lower()
    if action not in ("raise", "return-ready", "return-and-lower", "lower"):
        raise ValueError("action 仅支持 raise / return-ready / return-and-lower / lower")
    if arm not in ("both", "left", "right"):
        raise ValueError("arm 仅支持 both / left / right")
    if pose not in ("pre-grasp", "high"):
        raise ValueError("pose 仅支持 pre-grasp / high")
    if body.get("confirmed") is not True:
        raise ValueError("真机举臂或放回必须先通过现场安全确认")

    action_labels = {
        "raise": "零侧展举臂至准备态",
        "return-ready": "从任意位置安全回举起准备态",
        "return-and-lower": "从任意位置回举起准备态再安全下垂",
        "lower": "安全放回自然垂臂",
    }
    label = action_labels[action]

    ssh_cmd = robot_ssh.ssh_args(selected_robot)
    ssh_env = robot_ssh.ssh_env(selected_robot)
    script_path = root / "pipeline/operate/raise_arms_to_grasp.py"
    if not script_path.is_file():
        raise ValueError("缺少脚本 pipeline/operate/raise_arms_to_grasp.py")

    with STATE_LOCK:
        if JOB_STATE["status"] == "running":
            raise ValueError("已有真机任务在运行，请稍候")
        JOB_STATE.update(
            status="running",
            kind="arm_posture",
            run_id=None,
            dry_run=False,
            task_prompt=f"{label}（arm={arm}, pose={pose}）",
            arm=arm,
            round=1,
            max_rounds=1,
            stage="executing",
            message=f"正在执行真机「{label}」…",
            events=[{"time": datetime.now().strftime("%H:%M:%S"), "stage": "executing", "message": f"action={action}, arm={arm}, pose={pose}"}],
            error="",
            stop_requested=False,
            stop_file=None,
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            finished_at=None,
        )

    def _worker() -> None:
        try:
            script_b64 = base64.b64encode(script_path.read_bytes()).decode("ascii")
            cli_flags = ["--action", action, "--arm", arm]
            if action in ("raise", "return-ready"):
                cli_flags.extend(["--pose", pose, "--leave-raised"])
            elif action == "return-and-lower":
                cli_flags.extend(["--pose", pose, "--hold-seconds", "0.8"])
            remote_sh = (
                "source /opt/ros/noetic/setup.bash && "
                "{ source ~/kuavo-ros-opensource/devel/setup.bash 2>/dev/null || true; } && "
                f"python3 -c {shlex.quote(f'import base64, pathlib; pathlib.Path(\"/tmp/raise_arms_to_grasp.py\").write_bytes(base64.b64decode({script_b64!r}))')} && "
                f"python3 /tmp/raise_arms_to_grasp.py {' '.join(shlex.quote(x) for x in cli_flags)}"
            )
            proc = subprocess.run(
                [*ssh_cmd, f"bash -lc {shlex.quote(remote_sh)}"],
                capture_output=True,
                text=True,
                timeout=180,
                env=ssh_env,
            )
            out_tail = (proc.stdout + "\n" + proc.stderr).strip()[-1200:]
            with STATE_LOCK:
                if proc.returncode == 0:
                    JOB_STATE["status"] = "finished"
                    JOB_STATE["stage"] = "done"
                    JOB_STATE["message"] = f"「{label}」已完成。"
                else:
                    JOB_STATE["status"] = "failed"
                    JOB_STATE["stage"] = "error"
                    JOB_STATE["error"] = out_tail or f"退出码 {proc.returncode}"
                    JOB_STATE["message"] = f"「{label}」失败：{JOB_STATE['error']}"
                JOB_STATE["events"].append({"time": datetime.now().strftime("%H:%M:%S"), "stage": JOB_STATE["stage"], "message": out_tail or "完成"})
                JOB_STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        except Exception as exc:
            with STATE_LOCK:
                JOB_STATE["status"] = "failed"
                JOB_STATE["stage"] = "error"
                JOB_STATE["error"] = str(exc)
                JOB_STATE["message"] = f"「{label}」异常：{exc}"
                JOB_STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    Thread(target=_worker, daemon=True).start()
    return job_status()


def update_hand_calibration(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """重置或带硬限幅微调手部标定参数（与 HandCalibrationParams 限幅一致，零重型依赖）。"""
    hand_path = root / DEFAULT_HAND_CAL_PATH
    if body.get("reset") is True:
        cal = {
            "left_pinch_local": list(DEFAULT_PINCH_LOCAL["left"]),
            "right_pinch_local": list(DEFAULT_PINCH_LOCAL["right"]),
            "surface_ray_offset_m": 0.026,
            "grasp_z_above_table_m": 0.020,
            "history": [],
        }
        _save_hand_cal_dict(hand_path, cal)
        return calibration_summary(root)

    cal = _load_hand_cal_dict(hand_path)
    arm = str(body.get("arm") or "right").strip().lower()
    if arm not in ("left", "right"):
        raise ValueError("arm 仅支持 left / right")
    entry: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "arm": arm,
        "reason": str(body.get("reason") or "Web 工作台人工微调").strip()[:200],
    }
    delta = body.get("pinch_delta_local_m")
    if isinstance(delta, list) and len(delta) == 3:
        key = "left_pinch_local" if arm == "left" else "right_pinch_local"
        base = DEFAULT_PINCH_LOCAL[arm]
        cur = cal[key]
        nxt = [
            round(max(base[i] - PINCH_MAX_DELTA_M, min(base[i] + PINCH_MAX_DELTA_M, cur[i] + float(delta[i]))), 5)
            for i in range(3)
        ]
        cal[key] = nxt
        entry["pinch_local"] = nxt
    ray_off = body.get("surface_ray_offset_m")
    if ray_off is not None and ray_off != "":
        cal["surface_ray_offset_m"] = round(max(RAY_BOUNDS_M[0], min(RAY_BOUNDS_M[1], float(ray_off))), 5)
        entry["surface_ray_offset_m"] = cal["surface_ray_offset_m"]
    grasp_z = body.get("grasp_z_above_table_m")
    if grasp_z is not None and grasp_z != "":
        cal["grasp_z_above_table_m"] = round(max(GRASP_Z_BOUNDS_M[0], min(GRASP_Z_BOUNDS_M[1], float(grasp_z))), 5)
        entry["grasp_z_above_table_m"] = cal["grasp_z_above_table_m"]
    cal["history"] = [*cal.get("history", []), entry][-30:]
    _save_hand_cal_dict(hand_path, cal)
    return calibration_summary(root)
