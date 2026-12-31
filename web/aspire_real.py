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
from pipeline.aspire.camera_timing import CAMERA_TIMING_SOURCE
from pipeline.aspire.capture_checks import SENSOR_SOURCE
from pipeline.aspire.table_height import TABLE_HEIGHT_SOURCE
from pipeline.aspire.worktable import WORKTABLE_SOURCE, read_worktable
from pipeline.aspire.grasp_feedback import diagnose_hand_grasp_feedback
from pipeline.aspire import sam_perception_service
from pipeline.aspire.memory_store import ReflectionMemoryStore
from web import robot_ssh

DEFAULT_CAMERA_CAL_PATH = Path("runs/aspire/calibration/head_camera_to_base_calibrated.json")
DEFAULT_CANDIDATE_CAL_PATH = Path("runs/aspire/calibration/candidate_camera_to_base.json")
DEFAULT_HAND_CAL_PATH = Path("runs/aspire/calibration/hand_tcp_calibrated.json")
DEFAULT_LIVE_TABLE_PATH = Path("runs/aspire/calibration/live_table_z.json")
DEFAULT_MEMORY_PATH = Path("runs/aspire/reflection_memory.json")
DEFAULT_MESH_STORE_DIR = Path("runs/aspire/meshes")
SHOULDER_Z_IN_BASE_M = 0.4245
CAPTURE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+/round_[0-9]{2}$")
CAL_FILE_RE = re.compile(r"^[A-Za-z0-9_.-]+[.](?:jpg|jpeg|png)$")
DEFAULT_PINCH_LOCAL = {
    "left": [0.035, -0.020, -0.168],
    "right": [0.035, 0.020, -0.168],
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
    "guidance_file": None,
    "pending_guidance": [],
    "started_at": None,
    "finished_at": None,
}
LATEST_SNAPSHOT: dict[str, Any] | None = None
_ACTIVE_SUBPROC: subprocess.Popen[str] | None = None
_MOTION_STAGES = frozenset({"executing", "calibrating"})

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
        "badge": "分阶段复核",
        "summary": "识别桌面橙色方块和敞口纸盒。自动采集限一次单臂抓放，需独立验证成功再入库。",
        "prompt": "识别桌面上的橙色泡棉方块与敞口纸盒，使用同侧手臂安全抓取方块并平稳投入纸盒内；若发生弹落则根据新画面切换合适手臂重试，确认方块稳妥留在盒内后输出 done。",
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
_REMOTE_SNAPSHOT_SCRIPT = CAMERA_TIMING_SOURCE + SENSOR_SOURCE + TABLE_HEIGHT_SOURCE + WORKTABLE_SOURCE + r"""
import base64, io, json, os, sys
import numpy as np
import rospy
from sensor_msgs.msg import CameraInfo, CompressedImage, Image, JointState
from std_msgs.msg import Float64MultiArray
from kuavo_msgs.msg import sensorsData

cal_cfg = {}
try:
    raw_in = sys.stdin.read().strip()
    if raw_in:
        cal_cfg = json.loads(raw_in)
except Exception:
    cal_cfg = {}

rospy.init_node("aspire_web_readonly_snap", anonymous=True)

station = cal_cfg.get("worktable")
finish_tf = collect_table_tf(rospy) if station else None
packets, timing = timed_snapshot(rospy, sensorsData, Float64MultiArray, JointState, CompressedImage, Image, CameraInfo)
rgb, dep = packets.get("head"), packets.get("depth")
# timed_snapshot 已按物理左右手映射，且只返回与头部彩色帧配对的深度。
wrist_l, wrist_r = packets.get("left"), packets.get("right")

out = sensor_summary(packets, timing)
table_tf = finish_tf(timing.get("joint_stamp")) if finish_tf else {}
out.update(has_wrist_left=wrist_l is not None, has_wrist_right=wrist_r is not None)
if out["has_rgb"]:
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
out["live_table_z"] = {"live_measured": False, "reason": "no_rgbd_pair"}
if out["has_rgb"] and out["has_depth"]:
    from types import SimpleNamespace
    try:
        arr_m = np.frombuffer(dep.data, dtype="<u2").reshape(dep.height, dep.width).astype(np.float64) / 1000
        info = packets.get("depth_info")
        depth_info = None if info is None else dict(
            K=list(info.K), D=list(info.D), width=int(info.width), height=int(info.height),
            model=info.distortion_model,
        )
        if station:
            calibrated = (cal_cfg.get("worktable_height_m") == station["height_m"]
                          and cal_cfg.get("approved_for_execution") is not False)
            out["live_table_z"] = observed_worktable(
                arr_m, station, timing, table_tf, depth_info,
                camera=cal_cfg["camera_to_base"] if calibrated else None,
                scale=float(cal_cfg["depth_scale"]) if calibrated else 1.0,
                calibrated_z=cal_cfg["table_z_base_m"] if calibrated else None,
            )
        else:
            intr = SimpleNamespace(**{k: float(cal_cfg[k]) for k in ("fx", "fy", "cx", "cy")})
            intr.width = int(cal_cfg.get("width", dep.width))
            intr.height = int(cal_cfg.get("height", dep.height))
            _, out["live_table_z"] = estimate_live_table_z(
                arr_m, intr=intr, t_c2b=cal_cfg["camera_to_base"], depth_scale=float(cal_cfg.get("depth_scale", 1.0)),
                calibrated_table_z_m=float(cal_cfg["table_z_base_m"]), depth_info=depth_info,
            )
    except (TypeError, ValueError, KeyError, OverflowError):
        out["live_table_z"] = {"live_measured": False, "reason": "invalid_calibration"}
if wrist_l is not None:
    out["wrist_left_b64"] = base64.b64encode(bytes(wrist_l.data)).decode("ascii")
if wrist_r is not None:
    out["wrist_right_b64"] = base64.b64encode(bytes(wrist_r.data)).decode("ascii")
print("__ASPIRE_SNAP__" + json.dumps(out, ensure_ascii=False), flush=True)
sys.stderr.flush()
try:
    rospy.signal_shutdown("done")
except Exception:
    pass
os._exit(0)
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
        "grasp_z_above_table_m": round(float(data.get("grasp_z_above_table_m", 0.015)), 5),
        "history": list(data.get("history", [])),
    }


def _save_hand_cal_dict(hand_path: Path, data: dict[str, Any]) -> None:
    hand_path.parent.mkdir(parents=True, exist_ok=True)
    hand_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def calibration_summary(root: Path) -> dict[str, Any]:
    cam_path = root / DEFAULT_CAMERA_CAL_PATH
    hand_path = root / DEFAULT_HAND_CAL_PATH
    live_tbl_path = root / DEFAULT_LIVE_TABLE_PATH
    cam_data = _read_json_safe(cam_path)
    live_tbl = _read_json_safe(live_tbl_path)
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
    if live_tbl and live_tbl.get("table_z_base_m") is not None:
        live_z = float(live_tbl["table_z_base_m"])
        cam_info["live_table_z_m"] = round(live_z, 5)
        cam_info["live_table_std_mm"] = round(float(live_tbl.get("table_std_mm", 0.0)), 2)
        if cam_info.get("table_z_base_m") is not None:
            cam_info["live_table_delta_mm"] = round((live_z - float(cam_info["table_z_base_m"])) * 1000.0, 2)
        else:
            cam_info["live_table_delta_mm"] = round(float(live_tbl.get("delta_mm", 0.0)), 2)
        if live_tbl.get("measured_at"):
            cam_info["live_table_measured_at"] = str(live_tbl["measured_at"])
        if live_tbl.get("source"):
            cam_info["live_table_source"] = str(live_tbl["source"])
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
        with STATE_LOCK:
            is_live_job = bool(JOB_STATE.get("status") == "running" and JOB_STATE.get("run_id") == run_id)
        raw_status = str(summary.get("status", "finished"))
        rounds = []
        has_stale_in_progress = False
        for entry in summary["history"]:
            e = dict(entry)
            if e.get("in_progress") and not is_live_job:
                has_stale_in_progress = True
                stale_stage = str(e.get("live_stage") or "running")
                for k in (
                    "in_progress",
                    "live_stage",
                    "live_status_text",
                    "live_reasoning_chars",
                    "live_content_chars",
                    "live_segment",
                    "live_max_segments",
                    "live_reasoning_tail",
                ):
                    e.pop(k, None)
                e["interrupted_stage"] = stale_stage
                if not e.get("error"):
                    stage_cn = {
                        "executing": "真机执行",
                        "thinking": "大模型思考",
                        "continuing": "大模型续想",
                        "compile_retry": "沙盒改代码重试",
                        "capturing": "场景采图",
                        "calibrating": "双臂标定",
                    }.get(stale_stage, stale_stage)
                    e["error"] = (
                        f"该轮在「{stage_cn}」阶段因本机工作台服务重启或进程中断未能回传结果"
                        "。请现场核对机器人状态和控制模式，勿假定已回垂。"
                    )
            ex = e.get("execution") or {}
            if ex.get("hand_events") and "views" not in ex and not (e.get("grasp_feedback_diagnosis") or {}).get("attempts"):
                e["grasp_feedback_diagnosis"] = diagnose_hand_grasp_feedback(ex)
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
            e["phase_images"] = []
            for item in ex.get("phase_images", []):
                pair = {k: item.get(k) for k in ("arm", "attempt", "phase", "step")}
                for view in ("head", "wrist"):
                    path = Path(item.get(view+"_path") or "")
                    path = (root / path).resolve()
                    if path.is_file() and run_dir in path.parents:
                        pair[view] = str(path.relative_to(run_dir))
                e["phase_images"].append(pair)
            rounds.append(e)
        effective_status = raw_status
        if (raw_status == "running" or has_stale_in_progress) and not is_live_job:
            effective_status = "interrupted"
        return {
            "run_id": run_id,
            "timestamp": summary.get("timestamp_utc") or datetime.fromtimestamp(run_dir.stat().st_mtime).isoformat(),
            "task_prompt": summary.get("task_prompt") or "桌面抓取与放盒",
            "status": effective_status,
            "dry_run": bool(summary.get("dry_run", False)),
            "collect_foam": bool(summary.get("collect_foam", False)),
            "rounds_executed": len(rounds),
            "rounds": rounds,
            "calibration": calibration_summary(root),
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


def read_live_stream(root: Path, run_id: str, rnd: Any, r_off: Any = 0, c_off: Any = 0) -> dict[str, Any]:
    """按字节偏移增量读取某轮大模型思考 / 正文全文（只读）。"""
    from pipeline.aspire.live_stream import read_stream

    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id) or run_id.startswith("_"):
        raise FileNotFoundError("运行记录编号无效")
    base = _real_loop_root(root).resolve()
    run_dir = (base / run_id).resolve()
    if not run_dir.is_dir() or base not in run_dir.parents:
        raise FileNotFoundError("真机运行记录不存在")
    try:
        rnd_i = int(rnd)
        r_i = int(r_off or 0)
        c_i = int(c_off or 0)
    except (TypeError, ValueError) as exc:
        raise FileNotFoundError("轮次或偏移参数无效") from exc
    if not 1 <= rnd_i <= 99:
        raise FileNotFoundError("轮次参数无效")
    return read_stream(run_dir, rnd_i, r_i, c_i)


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
        return (
            {k: v for k, v in JOB_STATE.items() if k not in ("stop_file", "guidance_file")}
            | {"events": list(JOB_STATE["events"]), "pending_guidance": list(JOB_STATE.get("pending_guidance") or [])}
        )


def list_reflection_memory(root: Path) -> list[dict[str, Any]]:
    return ReflectionMemoryStore(root / DEFAULT_MEMORY_PATH).load()


def list_reflection_changelog(root: Path, limit: int = 30) -> list[dict[str, Any]]:
    return ReflectionMemoryStore(root / DEFAULT_MEMORY_PATH).load_changelog(limit=limit)


def add_reflection_memory(root: Path, body: dict[str, Any]) -> list[dict[str, Any]]:
    lesson = str(body.get("lesson") or "").strip()
    if not 4 <= len(lesson) <= 320:
        raise ValueError("经验教训须为 4–320 个字符")
    store = ReflectionMemoryStore(root / DEFAULT_MEMORY_PATH)
    store.add_lesson(
        lesson,
        root_cause=str(body.get("root_cause") or "").strip()[:240],
        task_tag=str(body.get("task_tag") or "人工铁律").strip()[:60],
        source="human",
        topic=str(body.get("topic") or "general"),
        trigger=str(body.get("trigger") or ""),
        status="verified",
    )
    return store.load()


def update_reflection_memory(root: Path, body: dict[str, Any]) -> list[dict[str, Any]]:
    lid = str(body.get("id") or "").strip()
    if not lid:
        raise ValueError("缺少记忆条目 ID")
    store = ReflectionMemoryStore(root / DEFAULT_MEMORY_PATH)
    updated = store.update_lesson(
        lid,
        lesson=body.get("lesson") if "lesson" in body else None,
        trigger=body.get("trigger") if "trigger" in body else None,
        topic=body.get("topic") if "topic" in body else None,
        status=body.get("status") if "status" in body else None,
        reason=str(body.get("reason") or "人工审校更新"),
        actor="human",
    )
    if updated is None:
        raise ValueError("指定的记忆条目不存在")
    return store.load()


def delete_reflection_memory(root: Path, lesson_id: str) -> list[dict[str, Any]]:
    lid = str(lesson_id or "").strip()
    store = ReflectionMemoryStore(root / DEFAULT_MEMORY_PATH)
    return store.delete_lesson(lid, actor="human", reason="人工删除")


def list_meshes(root: Path) -> list[dict[str, Any]]:
    idx_path = root / DEFAULT_MESH_STORE_DIR / "meshes_index.json"
    items = _read_json_safe(idx_path)
    if isinstance(items, list) and items:
        return [x for x in items if isinstance(x, dict) and x.get("id")]
    try:
        from pipeline.aspire.mesh_objects import MeshAssetStore
        return MeshAssetStore(root / DEFAULT_MESH_STORE_DIR).list_meshes()
    except Exception:
        return []


def upload_mesh_asset(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError("请求体无效")
    filename = str(body.get("filename") or "").strip()
    content_b64 = str(body.get("content_b64") or "").strip()
    if not filename or not content_b64:
        raise ValueError("请选择 .obj / .stl / .ply 格式的 3D Mesh 文件")
    try:
        raw_bytes = base64.b64decode(content_b64)
    except Exception:
        raise ValueError("Mesh 文件 base64 解码失败") from None
    unit_raw = str(body.get("unit_scale") or "auto").strip().lower()
    unit_scale: float | str = "auto" if unit_raw == "auto" else float(unit_raw)
    gz_raw = body.get("grasp_z_above_bottom_m")
    gz_val = float(gz_raw) if gz_raw not in (None, "") else None
    from pipeline.aspire.mesh_objects import MeshAssetStore

    store = MeshAssetStore(root / DEFAULT_MESH_STORE_DIR)
    rec = store.import_mesh(
        name=str(body.get("name") or Path(filename).stem),
        display_name=str(body.get("display_name") or body.get("name") or Path(filename).stem),
        raw_bytes=raw_bytes,
        filename=filename,
        unit_scale=unit_scale,
        grasp_z_above_bottom_m=gz_val,
        description=str(body.get("description") or ""),
    )
    return {"mesh": rec, "meshes": store.list_meshes()}


def delete_mesh_asset(root: Path, mesh_id: str) -> dict[str, Any]:
    from pipeline.aspire.mesh_objects import MeshAssetStore

    store = MeshAssetStore(root / DEFAULT_MESH_STORE_DIR)
    return {"meshes": store.delete_mesh(str(mesh_id or "").strip())}


def sam_overview() -> dict[str, Any]:
    cfg = sam_perception_service.load_sam_config()
    health = sam_perception_service.check_sam_health(cfg["base_url"], timeout_s=1.2) if cfg["enabled"] else {"ok": False, "error": "已禁用"}
    return {"config": cfg, "health": health}


def save_sam_settings(body: dict[str, Any]) -> dict[str, Any]:
    cfg = sam_perception_service.save_sam_config(body)
    health = sam_perception_service.check_sam_health(cfg["base_url"], timeout_s=3.5) if cfg["enabled"] else {"ok": False, "error": "已禁用"}
    return {"config": cfg, "health": health}


def test_sam_settings(body: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = sam_perception_service.load_sam_config()
    url = str((body or {}).get("base_url") or cfg["base_url"]).strip()
    health = sam_perception_service.check_sam_health(url, timeout_s=4.0)
    return {"config": cfg, "health": health}


def overview(root: Path, selected_robot: dict[str, Any] | None) -> dict[str, Any]:
    profile = _resolve_robot_profile(selected_robot)
    snap = dict(LATEST_SNAPSHOT) if LATEST_SNAPSHOT else None
    if snap is None:
        snap_meta = _read_json_safe(_real_loop_root(root) / "_latest_snapshot/snapshot.json")
        if snap_meta:
            snap = snap_meta
    return {
        # 自动录制后端已在 12-20 删除。重新接上之前保持 False，网页不显示该开关。
        "capabilities": {"foam_collection": False, "mesh_icp": True, "local_sam2": True},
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
        "memory_changelog": list_reflection_changelog(root),
        "meshes": list_meshes(root),
        "sam": sam_overview(),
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
    cam_data = _read_json_safe(root / DEFAULT_CAMERA_CAL_PATH)
    station = read_worktable(root / DEFAULT_CAMERA_CAL_PATH)
    if station:
        cam_data = {**(cam_data or {}), "worktable": station}
    stdin_cal = json.dumps(cam_data, ensure_ascii=False) if isinstance(cam_data, dict) else "{}"
    proc = subprocess.run(
        [*ssh_cmd, remote_cmd],
        input=stdin_cal,
        capture_output=True,
        text=True,
        timeout=25,
        env=ssh_env,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"下位机只读体检失败：{(proc.stderr or proc.stdout).strip()[-500:]}")
    marker = "__ASPIRE_SNAP__"
    idx = proc.stdout.rfind(marker)
    if idx < 0:
        raise RuntimeError(f"下位机未返回体检数据：{proc.stdout[-400:]}")
    data = json.loads(proc.stdout[idx + len(marker) :].strip())

    live_tbl = data.get("live_table_z")
    if (data.get("has_rgb") and data.get("has_depth") and isinstance(live_tbl, dict)
            and live_tbl.get("live_measured") and not live_tbl.get("survey_only") and live_tbl.get("table_z_m") is not None):
        live_payload = {
            "table_z_base_m": round(float(live_tbl["table_z_m"]), 5),
            "calibrated_table_z_m": round(float(live_tbl.get("calibrated_table_z_m", live_tbl["table_z_m"])), 5),
            "delta_mm": round(float(live_tbl.get("delta_mm", 0.0)), 2),
            "table_std_mm": round(float(live_tbl.get("std_mm", 0.0)), 2),
            "inliers": int(live_tbl.get("inliers", 0)),
            "source": "readonly_snapshot",
            "measured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "updated_utc": datetime.now(timezone.utc).isoformat(),
        }
        lt_path = root / DEFAULT_LIVE_TABLE_PATH
        lt_path.parent.mkdir(parents=True, exist_ok=True)
        lt_tmp = lt_path.with_suffix(".json.tmp")
        lt_tmp.write_text(json.dumps(live_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        lt_tmp.replace(lt_path)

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
        "sensor_errors": data.get("sensor_errors", []),
        "table_observation": live_tbl,
        "motor_faults": data.get("motor_faults", []),
        "left_arm_q": data.get("left_arm_q"),
        "right_arm_q": data.get("right_arm_q"),
        "head_q": data.get("head_q"),
        "dexhand_pos": data.get("dexhand_pos"),
        "has_sensors": bool(data.get("has_sensors")),
        "has_rgb": bool(data.get("has_rgb")),
        "has_depth": bool(data.get("has_depth")),
        "camera_timing": data.get("camera_timing"),
        "has_wrist_left": has_wl,
        "has_wrist_right": has_wr,
        "image_url": f"/api/aspire/real/image?run=_latest_snapshot&path=head_rgb_upright.jpg&t={stamp}" if has_img else None,
        "wrist_left_url": f"/api/aspire/real/image?run=_latest_snapshot&path=wrist_left.jpg&t={stamp}" if has_wl else None,
        "wrist_right_url": f"/api/aspire/real/image?run=_latest_snapshot&path=wrist_right.jpg&t={stamp}" if has_wr else None,
        "calibration": calibration_summary(root),
    }
    (snap_dir / "snapshot.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with STATE_LOCK:
        LATEST_SNAPSHOT = summary
    return summary


def stop_real_loop(body: dict[str, Any] | None = None) -> dict[str, Any]:
    abort_thinking = isinstance(body, dict) and body.get("abort_thinking") is True
    proc_to_terminate: subprocess.Popen[str] | None = None
    with STATE_LOCK:
        if JOB_STATE["status"] == "running":
            JOB_STATE["stop_requested"] = True
            stage = str(JOB_STATE.get("stage") or "")
            sf = JOB_STATE.get("stop_file")
            if sf:
                try:
                    Path(sf).parent.mkdir(parents=True, exist_ok=True)
                    Path(sf).write_text("stop", encoding="utf-8")
                except OSError:
                    pass
            if abort_thinking and stage in _MOTION_STAGES:
                msg = "机械臂正在运动，已拒绝强制中断；已切换为安全停止，将在本轮动作平稳收尾后中止。"
            elif abort_thinking:
                msg = "正在立即中断模型思考并停止任务（机器人未运动）…"
                if _ACTIVE_SUBPROC is not None and _ACTIVE_SUBPROC.poll() is None:
                    proc_to_terminate = _ACTIVE_SUBPROC
            else:
                msg = "已请求安全停止：等待当前阶段收尾后中止下一轮。"
            JOB_STATE["message"] = msg
            JOB_STATE["events"].append({"time": datetime.now().strftime("%H:%M:%S"), "stage": "stopping", "message": msg})
            JOB_STATE["events"] = JOB_STATE["events"][-40:]
    if proc_to_terminate is not None:
        try:
            proc_to_terminate.terminate()
        except OSError:
            pass
    return job_status()


def _require_aspire_files(root: Path, robot_xml: Path, hand_xml: Path) -> None:
    hint = "，请按 README 的「ASPIRE 可选依赖」安装"
    if not robot_xml.is_file() or not hand_xml.is_file():
        raise ValueError("本机缺少 Kuavo 运动学 XML 模型（.venv/kuavo-assets 或 .venv/kuavo-hand-s49）" + hint)
    if not (root / ".venv/aspire-upstream/src/cap_harness").is_dir():
        raise ValueError("本机缺少 ASPIRE 上游代码（.venv/aspire-upstream）" + hint)


def _has_inprocess_runtime() -> bool:
    return all(importlib.util.find_spec(mod) is not None for mod in ("mujoco", "scipy", "cv2", "PIL"))


def start_real_loop(root: Path, selected_robot: dict[str, Any] | None, body: dict[str, Any]) -> dict[str, Any]:
    if body.get("collect_foam"):
        # 未刷新的旧页面仍可能带上该选项。静默忽略会变成只动不录。
        raise ValueError("自动录制功能目前不可用，未启动任务。请刷新页面，录制需单独启动")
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
    _require_aspire_files(root, robot_xml, hand_xml)

    inproc = _has_inprocess_runtime()
    uv_bin = shutil.which("uv")
    if not inproc and not uv_bin:
        raise ValueError("当前 Python 环境缺少 mujoco/scipy/cv2，且未找到 uv，请安装依赖或通过 uv 启动")

    run_id = datetime.now().strftime("web_%Y%m%d_%H%M%S") + ("_dry" if dry_run else "_live")
    run_dir = _real_loop_root(root) / run_id
    stop_file = run_dir / ".stop_requested"
    guidance_file = run_dir / ".human_guidance.jsonl"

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
            message="正在启动真机 ASPIRE 闭环…",
            events=[{"time": datetime.now().strftime("%H:%M:%S"), "stage": "starting", "message": f"创建运行 {run_id}"}],
            error="",
            stop_requested=False,
            stop_file=str(stop_file),
            guidance_file=str(guidance_file),
            pending_guidance=[],
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            finished_at=None,
        )

    def _record_event(ev: dict[str, Any]) -> None:
        with STATE_LOCK:
            stage = ev.get("stage", JOB_STATE["stage"])
            JOB_STATE["stage"] = stage
            if "round" in ev:
                JOB_STATE["round"] = int(ev["round"])
            if stage == "guidance_consumed":
                done_ids = set(ev.get("consumed_ids") or [])
                if done_ids:
                    JOB_STATE["pending_guidance"] = [
                        g for g in (JOB_STATE.get("pending_guidance") or []) if g.get("id") not in done_ids
                    ]
            msg = str(ev.get("message", ""))
            JOB_STATE["message"] = msg
            entry = {
                "time": datetime.now().strftime("%H:%M:%S"),
                "stage": stage,
                "message": msg,
            }
            if ev.get("replace_last") and JOB_STATE["events"] and JOB_STATE["events"][-1].get("stage") == stage:
                JOB_STATE["events"][-1] = entry
            else:
                JOB_STATE["events"].append(entry)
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
                        guidance_file=guidance_file,
                        mesh_store_dir=root / DEFAULT_MESH_STORE_DIR,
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
                        guidance_file=guidance_file,
                        mesh_store_dir=root / DEFAULT_MESH_STORE_DIR,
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
                ]
                cmd += [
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
                    "--guidance-file",
                    str(guidance_file),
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
                global _ACTIVE_SUBPROC
                proc = subprocess.Popen(
                    cmd,
                    cwd=root,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                with STATE_LOCK:
                    _ACTIVE_SUBPROC = proc
                tail_lines: list[str] = []
                assert proc.stdout is not None
                try:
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
                finally:
                    with STATE_LOCK:
                        if _ACTIVE_SUBPROC is proc:
                            _ACTIVE_SUBPROC = None
                if rc != 0 and not JOB_STATE.get("stop_requested"):
                    raise RuntimeError("\n".join(tail_lines) or f"子进程退出码 {rc}")
                summary = _read_json_safe(run_dir / "run_summary.json") or {
                    "status": "stopped_by_user" if JOB_STATE.get("stop_requested") else "finished",
                    "rounds_executed": JOB_STATE.get("round", 0),
                }

            with STATE_LOCK:
                JOB_STATE["status"] = "finished"
                JOB_STATE["stage"] = summary.get("status", "finished")
                JOB_STATE["message"] = f"运行结束（{summary.get('status')}），共执行 {summary.get('rounds_executed', 0)} 轮。"
                JOB_STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        except Exception as exc:
            # 兜底：若子进程或闭环在写最终状态前异常退出，确保 run_summary.json 不滞留在 running
            try:
                s_path = run_dir / "run_summary.json"
                s_data = _read_json_safe(s_path)
                if isinstance(s_data, dict) and s_data.get("status") == "running":
                    s_data["status"] = "failed"
                    s_data["error"] = str(exc)
                    hist = s_data.get("history")
                    if isinstance(hist, list) and hist and isinstance(hist[-1], dict) and hist[-1].get("in_progress"):
                        for k in (
                            "in_progress",
                            "live_stage",
                            "live_status_text",
                            "live_reasoning_chars",
                            "live_content_chars",
                            "live_segment",
                            "live_max_segments",
                            "live_reasoning_tail",
                        ):
                            hist[-1].pop(k, None)
                        hist[-1]["error"] = str(exc)
                    tmp_path = run_dir / "run_summary.json.tmp"
                    tmp_path.write_text(json.dumps(s_data, ensure_ascii=False, indent=2), encoding="utf-8")
                    tmp_path.replace(s_path)
            except OSError:
                pass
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


def enqueue_live_guidance(body: dict[str, Any]) -> dict[str, Any]:
    """在多轮 ASPIRE 任务执行期间追加人工引导 Prompt，将在模型下一次思考时自动注入。"""
    text = str(body.get("text") or "").strip()
    if not 1 <= len(text) <= 600:
        raise ValueError("实时引导内容须为 1–600 个字符")
    with STATE_LOCK:
        if JOB_STATE["status"] != "running" or JOB_STATE.get("kind") != "aspire_loop":
            raise ValueError("当前没有正在运行的 ASPIRE 任务；未启动前可直接修改上方主任务指令")
        gfile_str = JOB_STATE.get("guidance_file")
        if not gfile_str:
            raise ValueError("当前任务未启用实时引导通道")
        entry = {
            "id": f"guide_{int(time.time() * 1000)}_{len(JOB_STATE.get('pending_guidance') or [])}",
            "time": datetime.now().strftime("%H:%M:%S"),
            "text": text,
        }
        gpath = Path(gfile_str)
        gpath.parent.mkdir(parents=True, exist_ok=True)
        with gpath.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        JOB_STATE.setdefault("pending_guidance", []).append(entry)
        JOB_STATE["events"].append(
            {
                "time": entry["time"],
                "stage": "guidance",
                "message": f"已添加实时引导（将在模型下次思考生效）：{text}",
            }
        )
        JOB_STATE["events"] = JOB_STATE["events"][-40:]
    return job_status()


def update_hand_calibration(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """重置或带硬限幅微调手部标定参数（与 HandCalibrationParams 限幅一致，零重型依赖）。"""
    hand_path = root / DEFAULT_HAND_CAL_PATH
    if body.get("reset") is True:
        cal = {
            "left_pinch_local": list(DEFAULT_PINCH_LOCAL["left"]),
            "right_pinch_local": list(DEFAULT_PINCH_LOCAL["right"]),
            "surface_ray_offset_m": 0.026,
            "grasp_z_above_table_m": 0.015,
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


# --- 相机外参 3+3 解耦标定 / 6 图点选 / 质量验收 / 备份回滚工具 ---


def _resolve_capture_dir(root: Path, capture_id: str) -> Path:
    cid = str(capture_id or "").strip()
    if not CAPTURE_ID_RE.fullmatch(cid):
        raise FileNotFoundError(f"无效的标定采集编号：{cid}")
    base = _real_loop_root(root).resolve()
    cal_dir = (base / cid / "bimanual_cal").resolve()
    if not cal_dir.is_dir() or base not in cal_dir.parents or not (cal_dir / "cal_meta.json").is_file():
        raise FileNotFoundError(f"标定采集目录不存在：{cid}")
    return cal_dir


def _compact_cam_cal(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(data, dict) or not isinstance(data.get("camera_to_base"), list):
        return None
    t_mat = data["camera_to_base"]
    pos = None
    try:
        pos = [round(float(t_mat[0][3]), 4), round(float(t_mat[1][3]), 4), round(float(t_mat[2][3]), 4)]
    except Exception:
        pos = None
    return {
        "method": data.get("method", ""),
        "arm_mode": data.get("arm_mode", ""),
        "depth_scale": data.get("depth_scale"),
        "table_z_base_m": data.get("table_z_base_m"),
        "trusted_table_z_m": data.get("trusted_table_z_m"),
        "table_std_mm": data.get("table_std_mm"),
        "table_normal_tilt_deg": data.get("table_normal_tilt_deg"),
        "pitch_down_deg": data.get("pitch_down_deg"),
        "yaw_deg": data.get("yaw_deg"),
        "roll_deg": data.get("roll_deg"),
        "pos_in_base": pos,
        "head_rad": data.get("head_rad"),
        "updated_utc": data.get("updated_utc"),
        "quality_report": data.get("quality_report"),
    }


def list_bimanual_captures(root: Path) -> list[dict[str, Any]]:
    base = _real_loop_root(root)
    if not base.is_dir():
        return []
    out: list[tuple[float, dict[str, Any]]] = []
    for meta_p in base.glob("*/round_*/bimanual_cal/cal_meta.json"):
        cal_dir = meta_p.parent
        round_dir = cal_dir.parent
        run_dir = round_dir.parent
        cid = f"{run_dir.name}/{round_dir.name}"
        if not CAPTURE_ID_RE.fullmatch(cid):
            continue
        meta = _read_json_safe(meta_p) or {}
        caps = [c for c in (meta.get("captures") or []) if str(c.get("tag") or "").startswith("cal_")]
        kps_saved = _read_json_safe(cal_dir / "clicked_keypoints.json")
        n_kps = len(kps_saved.get("keypoints") or []) if isinstance(kps_saved, dict) else 0
        mtime = meta_p.stat().st_mtime
        out.append((
            mtime,
            {
                "id": cid,
                "run_id": run_dir.name,
                "round": round_dir.name,
                "captured_at": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "n_poses": len(caps),
                "n_clicked_keypoints": n_kps,
                "head_rad": caps[0].get("head_rad") if caps else None,
            },
        ))
    out.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in out[:20]]


def calibration_tool_state(root: Path) -> dict[str, Any]:
    cam_path = root / DEFAULT_CAMERA_CAL_PATH
    cand_path = root / DEFAULT_CANDIDATE_CAL_PATH
    cur_data = _read_json_safe(cam_path)
    cand_data = _read_json_safe(cand_path)
    backup_dir = cam_path.parent / "backups"
    backups: list[dict[str, Any]] = []
    if backup_dir.is_dir():
        for bp in sorted(backup_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            bd = _read_json_safe(bp) or {}
            backups.append({
                "name": bp.name,
                "mtime": datetime.fromtimestamp(bp.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "depth_scale": bd.get("depth_scale"),
                "table_z_base_m": bd.get("table_z_base_m"),
                "pitch_down_deg": bd.get("pitch_down_deg"),
                "yaw_deg": bd.get("yaw_deg"),
                "method": bd.get("method", ""),
            })
    station = read_worktable(cam_path)
    # 无实量工作台配置时兼容历史肩高数据。
    ref_z = 0.135
    for src in (cand_data, cur_data):
        if isinstance(src, dict):
            raw = src.get("trusted_table_z_m")
            if raw is not None and -0.25 <= float(raw) <= 0.35:
                ref_z = float(raw)
                break
    cmp_img = cam_path.parent / "candidate_compare.jpg"
    proof_img = cam_path.parent / "candidate_proof.jpg"
    stamp = int(cmp_img.stat().st_mtime) if cmp_img.is_file() else int(time.time())
    return {
        "captures": list_bimanual_captures(root),
        "backups": backups[:20],
        "current": _compact_cam_cal(cur_data),
        "candidate": _compact_cam_cal(cand_data),
        "candidate_capture_id": cand_data.get("source_capture_id") if isinstance(cand_data, dict) else None,
        "compare_image_url": f"/api/aspire/real/calibration/image?id=_cal_artifacts&file=candidate_compare.jpg&t={stamp}" if cmp_img.is_file() else None,
        "proof_image_url": f"/api/aspire/real/calibration/image?id=_cal_artifacts&file=candidate_proof.jpg&t={stamp}" if proof_img.is_file() else None,
        "worktable_height_m": station["height_m"] if station else None,
        "default_table_z_m": None if station else round(ref_z, 4),
        "default_shoulder_to_table_cm": None if station else round((SHOULDER_Z_IN_BASE_M - ref_z) * 100.0, 1),
        "shoulder_z_in_base_m": SHOULDER_Z_IN_BASE_M,
    }


def load_bimanual_capture(root: Path, capture_id: str) -> dict[str, Any]:
    cal_dir = _resolve_capture_dir(root, capture_id)
    meta = _read_json_safe(cal_dir / "cal_meta.json") or {}
    saved_kps = _read_json_safe(cal_dir / "clicked_keypoints.json")
    kps = list(saved_kps.get("keypoints") or []) if isinstance(saved_kps, dict) else []
    poses: list[dict[str, Any]] = []
    for cap in meta.get("captures") or []:
        tag = str(cap.get("tag") or "")
        if not tag.startswith("cal_"):
            continue
        rgb_name = f"{tag}_head_rgb.jpg"
        if not (cal_dir / rgb_name).is_file():
            continue
        poses.append({
            "tag": tag,
            "arm": "left" if tag.startswith("cal_l") else "right",
            "head_rad": cap.get("head_rad"),
            "image_url": f"/api/aspire/real/calibration/image?id={capture_id}&file={rgb_name}&upright=1",
        })
    return {
        "capture_id": capture_id,
        "width": int((meta.get("depth_shape") or [480, 640])[1]),
        "height": int((meta.get("depth_shape") or [480, 640])[0]),
        "poses": poses,
        "keypoints": kps,
    }


def read_calibration_image(root: Path, capture_id: str, filename: str, *, upright: bool = False) -> tuple[bytes, str]:
    if not CAL_FILE_RE.fullmatch(str(filename or "")):
        raise FileNotFoundError("图像文件名无效")
    if capture_id == "_cal_artifacts":
        base = (root / DEFAULT_CAMERA_CAL_PATH).parent.resolve()
        target = (base / filename).resolve()
    else:
        base = _resolve_capture_dir(root, capture_id).resolve()
        target = (base / filename).resolve()
    if not target.is_file() or base not in target.parents:
        raise FileNotFoundError("标定图像不存在")
    mime = "image/png" if target.suffix.lower() == ".png" else "image/jpeg"
    if not upright:
        return target.read_bytes(), mime
    try:
        import io
        from PIL import Image as PILImage

        buf = io.BytesIO()
        with PILImage.open(target) as im:
            im.convert("RGB").rotate(180).save(buf, format="JPEG", quality=92)
        return buf.getvalue(), "image/jpeg"
    except Exception:
        return target.read_bytes(), mime


def solve_calibration_candidate(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """用 3+3 解耦求解器离线生成候选外参 + 质量验收报告 + 三份外参叠加对比图（绝不覆盖生效外参）。"""
    capture_id = str(body.get("capture_id") or "").strip()
    cal_dir = _resolve_capture_dir(root, capture_id)
    arm_mode = str(body.get("arm_mode") or "both").strip().lower()
    if arm_mode not in ("both", "left", "right"):
        raise ValueError("arm_mode 仅支持 both / left / right")
    fixed_scale = float(body.get("fixed_depth_scale", 1.0))
    if not (0.85 <= fixed_scale <= 1.20):
        raise ValueError("fixed_depth_scale 须在 0.85 ~ 1.20 之间")

    table_z_ref: float | None = None
    if read_worktable(root / DEFAULT_CAMERA_CAL_PATH):
        if body.get("table_z_ref_m") not in (None, "") or body.get("shoulder_to_table_cm") not in (None, ""):
            raise ValueError("当前工作台按离地 760 mm 和采集姿态换算，请刷新页面后重试")
    elif body.get("table_z_ref_m") not in (None, ""):
        table_z_ref = float(body["table_z_ref_m"])
    elif body.get("shoulder_to_table_cm") not in (None, ""):
        table_z_ref = SHOULDER_Z_IN_BASE_M - float(body["shoulder_to_table_cm"]) / 100.0
    if table_z_ref is not None and not (-0.25 <= table_z_ref <= 0.35):
        raise ValueError(f"计算得到的桌面高度 {table_z_ref:.4f} m 超出合理物理范围 [-0.25, 0.35] m")

    raw_kps = body.get("keypoints")
    keypoints = [kp for kp in raw_kps if isinstance(kp, dict)] if isinstance(raw_kps, list) else []
    (cal_dir / "clicked_keypoints.json").write_text(
        json.dumps({"updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "keypoints": keypoints}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    robot_xml = root / ".venv/kuavo-assets/xml/biped_s45.xml"
    hand_xml = root / ".venv/kuavo-hand-s49/xml/biped_s49.xml"
    _require_aspire_files(root, robot_xml, hand_xml)
    if not _has_inprocess_runtime():
        raise RuntimeError("当前 Web 进程缺少 mujoco/scipy/cv2，请使用 uv run 依赖环境启动 web/server.py")

    from pipeline.aspire.handeye_calibration import (
        render_calibration_comparison_grid,
        solve_bimanual_calibration_from_dir,
    )
    from pipeline.aspire.kuavo_real_aspire import KuavoKinematicsSolver

    cam_path = root / DEFAULT_CAMERA_CAL_PATH
    cand_path = root / DEFAULT_CANDIDATE_CAL_PATH
    proof_path = cam_path.parent / "candidate_proof.jpg"
    cmp_path = cam_path.parent / "candidate_compare.jpg"

    kin = KuavoKinematicsSolver(robot_xml, hand_xml)
    cand = solve_bimanual_calibration_from_dir(
        cal_dir,
        kin,
        output_json=cam_path,
        proof_image_path=proof_path,
        table_z_ref_m=table_z_ref,
        fixed_depth_scale=fixed_scale,
        keypoints=keypoints if len(keypoints) >= 3 else None,
        arm_mode=arm_mode,
        write_output=False,
        enforce_quality_gate=False,
    )
    cand["source_capture_id"] = capture_id
    cand["clicked_keypoints"] = keypoints
    cand_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cand_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cand, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(cand_path)

    cur_data = _read_json_safe(cam_path)
    old_data = None
    backup_dir = cam_path.parent / "backups"
    if backup_dir.is_dir():
        bps = sorted(backup_dir.glob("head_camera_to_base_calibrated_*.json"))
        if bps:
            old_data = _read_json_safe(bps[0])
    render_calibration_comparison_grid(
        cal_dir,
        kin,
        candidate_cal=cand,
        current_cal=cur_data,
        old_cal=old_data,
        keypoints=keypoints,
        out_path=cmp_path,
    )
    state = calibration_tool_state(root)
    state["calibration"] = calibration_summary(root)
    return state


def apply_calibration_candidate(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """将已确认的候选外参覆盖写入生效文件（覆盖前自动备份旧外参）。"""
    cam_path = root / DEFAULT_CAMERA_CAL_PATH
    cand_path = root / DEFAULT_CANDIDATE_CAL_PATH
    cand = _read_json_safe(cand_path)
    if not cand or "camera_to_base" not in cand:
        raise ValueError("尚未生成候选外参，请先点击「离线解算候选外参」")
    qrep = cand.get("quality_report") or {}
    if qrep and qrep.get("passed") is False and body.get("force") is not True:
        fails = "；".join(qrep.get("failures") or ["未通过质量门禁"])
        raise ValueError(f"候选外参未通过自动质量验收：{fails}（如确认仅用单臂或已核验叠加图，请勾选强制启用）")

    from pipeline.aspire.handeye_calibration import write_camera_calibration_with_backup

    write_camera_calibration_with_backup(cand, cam_path, source="manual_candidate_apply")
    state = calibration_tool_state(root)
    state["calibration"] = calibration_summary(root)
    return state


def rollback_camera_calibration(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """一键回滚到历史备份外参（回滚前同样备份当前文件）。"""
    backup_name = str(body.get("backup_name") or "").strip()
    if not backup_name:
        raise ValueError("请选择要回滚的外参备份文件")
    from pipeline.aspire.handeye_calibration import rollback_calibration_backup

    rollback_calibration_backup(backup_name, camera_cal_path=root / DEFAULT_CAMERA_CAL_PATH)
    state = calibration_tool_state(root)
    state["calibration"] = calibration_summary(root)
    return state


def start_bimanual_capture_job(root: Path, selected_robot: dict[str, Any] | None, body: dict[str, Any]) -> dict[str, Any]:
    """在人工 3 项安全确认后，采集一套新的 6 姿态双臂标定数据（仅采图落盘，绝不自动覆盖生效外参）。"""
    if body.get("confirmed") is not True:
        raise ValueError("真机 6 姿态标定采图必须先通过现场安全确认勾选")
    ssh_cmd = robot_ssh.ssh_args(selected_robot)
    ssh_env = robot_ssh.ssh_env(selected_robot)
    robot_xml = root / ".venv/kuavo-assets/xml/biped_s45.xml"
    hand_xml = root / ".venv/kuavo-hand-s49/xml/biped_s49.xml"
    _require_aspire_files(root, robot_xml, hand_xml)
    if not _has_inprocess_runtime():
        raise ValueError("当前 Web 进程缺少 mujoco/scipy/cv2，请使用 uv run 环境启动服务")

    run_id = datetime.now().strftime("cal_%Y%m%d_%H%M%S")
    cal_dir = _real_loop_root(root) / run_id / "round_01/bimanual_cal"

    with STATE_LOCK:
        if JOB_STATE["status"] == "running":
            raise ValueError("已有真机任务在运行，请等待完成")
        JOB_STATE.update(
            status="running",
            kind="bimanual_capture",
            run_id=run_id,
            dry_run=False,
            task_prompt="双臂 6 点直腕高空标定采图（仅采图，人工审核后再启用）",
            arm="both",
            round=1,
            max_rounds=1,
            stage="calibrating",
            message="正在下位机执行 6 点直腕高空双臂采图（完成后自动回垂，不覆盖现有外参）…",
            events=[{"time": datetime.now().strftime("%H:%M:%S"), "stage": "calibrating", "message": f"开始采集 {run_id}/round_01"}],
            error="",
            stop_requested=False,
            stop_file=None,
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            finished_at=None,
        )

    def _worker() -> None:
        try:
            from pipeline.aspire.handeye_calibration import build_bimanual_calibration_plan
            from pipeline.aspire.kuavo_real_aspire import KuavoKinematicsSolver
            from pipeline.aspire.real_robot_runner import SSHRealRobotBackend

            kin = KuavoKinematicsSolver(robot_xml, hand_xml)
            plan = build_bimanual_calibration_plan(kin)
            backend = SSHRealRobotBackend(ssh_cmd, ssh_env=ssh_env)
            backend.run_bimanual_calibration(plan, cal_dir)
            with STATE_LOCK:
                JOB_STATE["status"] = "finished"
                JOB_STATE["stage"] = "done"
                JOB_STATE["message"] = f"6 姿态采图完成（{run_id}/round_01），请在外参标定页点选关键点或离线解算候选外参。"
                JOB_STATE["events"].append({"time": datetime.now().strftime("%H:%M:%S"), "stage": "done", "message": JOB_STATE["message"]})
                JOB_STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        except Exception as exc:
            with STATE_LOCK:
                JOB_STATE["status"] = "failed"
                JOB_STATE["stage"] = "error"
                JOB_STATE["error"] = str(exc)
                JOB_STATE["message"] = f"6 姿态采图失败：{exc}"
                JOB_STATE["events"].append({"time": datetime.now().strftime("%H:%M:%S"), "stage": "error", "message": str(exc)})
                JOB_STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    Thread(target=_worker, daemon=True).start()
    return job_status()
