"""只读旧版 ASPIRE 的指定 JSON 字段。不会导入程序、轨迹、模型提示或图像。"""

from __future__ import annotations

import json
from pathlib import Path


_LIMIT = 16 * 1024 * 1024
_MODES = {
    "box_loop": ("box", "mujoco/01-foam-box-loop"),
    "cube_loop": ("cube", "mujoco/00-cube-stack-loop"),
    "grasp": ("bottle", "mujoco/00-bottle-grasp"),
    "isaac": ("bottle", "isaacsim/00-bottle-grasp"),
    "compare": ("bottle", "mujoco/00-bottle-perception"),
    "repair": ("bottle", "mujoco/00-bottle-repair"),
    "evolution": ("bottle", "mujoco/00-bottle-evolution"),
    "sim": ("observation", "mujoco/00-rgbd-observation"),
    "replay": ("replay", "kuavo-bag/00-recorded-demonstration"),
}


def _read(path, optional=False):
    # 调用方只传以已解析根目录为前缀、由已知文件名与目录枚举构成的路径。
    if path.resolve() != path:
        raise ValueError("不跟随符号链接")
    if optional and not path.exists():
        return {}
    if not path.is_file():
        raise ValueError("记录缺失")
    with path.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError("记录过大")
    return json.loads(data.decode("utf-8"))


def _text(value, limit=128):
    if not isinstance(value, str):
        raise ValueError("非文本字段")
    text = value.strip()[:limit]
    if not text:
        raise ValueError("空文本字段")
    text.encode("utf-8")  # 拒绝 JSON 中孤立的 UTF-16 代理项
    return text


def _name(value):
    text = _text(value)
    if not text.isprintable() or len(value) > 128:
        raise ValueError("标签格式错误")
    return text


def _count(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("历史计数格式错误")
    return value


def _review(row):
    mode, title, run = _name(row["mode"]), _name(row["title"]), _name(row["run"])
    success = row.get("task_success")
    return {
        "kind": "review", "source": "skills.json", "trust": "unverified", "status": "candidate",
        "task": _MODES.get(mode, (mode,))[0], "scene": mode, "arm": "unknown",
        "family": [title, run], "run_id": run, "title": title, "note": _text(row["note"], 2000),
        "task_success": success if type(success) is bool else None,
    }


def _reflection(row):
    source = _name(row.get("source") or "model_reflection")
    verified = source == "human" or row.get("status") == "verified"
    return {
        "kind": "reflection", "source": source, "trust": "reviewed" if verified else "unverified",
        "task": _name(row.get("task_tag") or "general"), "scene": _name(row.get("topic") or "general"),
        "arm": "unknown", "family": _name(row["id"]), "legacy_id": _name(row["id"]),
        "status": "verified" if verified else "candidate", "revision": _count(row.get("revision", 1)),
        "evidence_count": _count(row.get("evidence_count", 0)), "note": _text(row["lesson"], 320),
        **{k: _text(row[k], 240) for k in ("trigger", "root_cause") if row.get(k)},
    }


def _simulation(folder, mode):
    identity, outcome = _read(folder / "run.json"), _read(folder / "outcome.json")
    if identity.get("status") != "finalized" or type(outcome["program_ok"]) is not bool:
        raise ValueError("历史运行未完整结束")
    success = outcome.get("task_success")
    data = {
        "kind": "legacy_run", "source": mode, "task": _MODES[mode][0], "scene": mode,
        "trust": "unverified" if mode == "replay" else "simulation",
        "arm": "left" if mode == "grasp" else "unknown",
        "run_id": _name(folder.name), "family": folder.name,
        "task_success": success if type(success) is bool else None,
        "program_ok": outcome["program_ok"],
    }
    if identity.get("started_at"):
        data["recorded_at"] = _name(identity["started_at"])
    result = _read(folder / "source/program-result.json", optional=True)
    if not isinstance(result, dict):
        return data
    for name, key in (("train", "selected_development"), ("holdout", "selected_held_out")):
        if mode in ("box_loop", "cube_loop") and key in result:
            group = result[key]
            passed, total = _count(group["passed"]), _count(group["total"])
            if passed > total:
                raise ValueError("历史通过数超过总数")
            data[name] = {"successes": passed, "total": total}
        elif mode == "grasp":
            split = "development" if name == "train" else "held_out"
            cases = [case["success"] for case in result.get("cases", []) if case["split"] == split]
            if cases and all(type(s) is bool for s in cases):
                data[name] = {"successes": sum(cases), "total": len(cases)}
    if result.get("metric") == "search_iou":
        for key in ("development", "held_out"):
            value = result.get(key)
            if type(value) in (int, float) and 0 <= value <= 1:
                data[key + "_iou"] = value
    return data


def _real_summary(folder):
    path = folder / "run_summary.json"
    if path.exists() or path.is_symlink():
        return _read(path)
    # 早期格式只有逐轮目录。只取已有决策的动作标签，不推断执行过、预演过或成功。
    history = []
    for step in sorted(folder.glob("round_*")):
        for name in ("deepseek_decision.json", "decision.json"):
            decision = _read(step / name, optional=True)
            if decision.get("action"):
                history.append({"action": decision["action"]})
                break
    if not history:
        raise ValueError("缺少可辨认的现场运行摘要")
    return {"status": "legacy_rounds", "history": history}


def _real(folder):
    summary = _real_summary(folder)
    history = summary["history"]
    status = _name(summary["status"])
    if not isinstance(history, list) or status in ("running", "starting"):
        raise ValueError("旧版现场记录不完整")
    dry = summary.get("dry_run")
    dry = True if status.startswith("dry_run") else (dry if type(dry) is bool else None)
    arm = summary.get("arm_preference")
    rounds = []
    for row in history:
        diagnosis = row.get("grasp_feedback_diagnosis") or {}
        rounds.append({
            "action": _name(row.get("action") or "unknown"),
            "grasp_status": _name(diagnosis.get("grasp_status") or "UNKNOWN"),
            "rejected": bool(row.get("plan_rejected")), "error": bool(row.get("error")),
        })
    # done、未抛错、手指受阻、预演通过均不能证明现场成功。
    return {
        "kind": "legacy_run", "source": "real_loop", "trust": "unverified",
        "task": _name(summary.get("task_tag") or "general"), "scene": "dry_run" if dry else "real_loop",
        "arm": arm if arm in ("left", "right", "both") else "unknown",
        "family": folder.name, "run_id": _name(folder.name), "task_success": None,
        "status": status, "dry_run": dry, "rounds": rounds,
    }


def read_legacy(root: Path, report: dict):
    """失败按记录隔离，只回报来源类型和序号，不把原文、异常或绝对路径写入报告。"""
    if root.is_symlink() or not root.is_dir():
        raise ValueError("请提供旧版 runs/aspire 目录")
    root = root.resolve()
    invalid = (OSError, ValueError, RuntimeError, KeyError, AttributeError, TypeError, OverflowError)

    def skip(label):
        report["skipped"] += 1
        report["warnings"].append(f"{label} 缺失、不完整或格式不受支持，已跳过")

    for name, parse in (("skills.json", _review), ("reflection_memory.json", _reflection)):
        path = root / name
        if not path.is_symlink() and not path.exists():
            continue
        try:
            rows = _read(path)
            if not isinstance(rows, list):
                raise ValueError("预期旧版列表")
        except invalid:
            skip(name)
            continue
        for i, row in reversed(list(enumerate(rows, 1))):  # 原文件新记录在前
            try:
                yield parse(row)
            except invalid:
                skip(f"{name} 第 {i} 条")

    paths = {mode: root / mode / "kuavo" / path / "0000" for mode, (_, path) in _MODES.items()}
    paths["real_loop"] = root / "real_loop"
    for mode, path in paths.items():
        try:
            if path.resolve() != path:
                raise ValueError("不跟随旧目录链接")
            if not path.is_dir():
                continue
            folders = sorted(path.glob("*" if mode == "real_loop" else "run-*"))
        except invalid:
            skip(mode)
            continue
        for i, folder in enumerate(folders, 1):
            if folder.name.startswith(("_", ".")):
                continue
            try:
                if folder.is_symlink():
                    raise ValueError("不跟随运行目录链接")
                if not folder.is_dir():
                    continue
                yield _real(folder) if mode == "real_loop" else _simulation(folder, mode)
            except invalid:
                skip(f"{mode} 第 {i} 项")
