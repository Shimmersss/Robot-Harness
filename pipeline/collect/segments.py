"""每段录制的切段和标签。保存在录制索引旁边，不改原始 bag 和已导入的录制。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re

from pipeline.collect.runtime import read_json, write_json

OUTCOMES = ("success", "failure", "unsure")
HANDS = ("left", "right", "both", "")
MIN_SECONDS = 1.0


class SegmentError(ValueError):
    pass


def folder(root):
    return Path(root) / "segments"


def _file(root, episode_id):
    if not isinstance(episode_id, str) or not re.fullmatch(r"[a-f0-9]{64}", episode_id):
        raise SegmentError("演示编号无效")
    return folder(root) / f"{episode_id}.json"


def load(root, episode_id):
    return read_json(_file(root, episode_id))


def clean(items, duration_s):
    """检查网页或模型给的分段，返回按时间排序的干净列表。"""
    if not isinstance(items, list) or len(items) > 500:
        raise SegmentError("分段列表无效")
    result = []
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise SegmentError(f"第 {number} 段格式无效")
        try:
            start, end = float(item["start_s"]), float(item["end_s"])
        except (KeyError, TypeError, ValueError):
            raise SegmentError(f"第 {number} 段缺少起止时间") from None
        if not 0 <= start < end <= duration_s + 0.5:
            raise SegmentError(f"第 {number} 段的起止时间不在录制范围内")
        if end - start < MIN_SECONDS:
            raise SegmentError(f"第 {number} 段短于 {MIN_SECONDS:.0f} 秒")
        task = item.get("task")
        if not isinstance(task, str) or not task.strip() or len(task) > 500 or any(ord(c) < 32 for c in task):
            raise SegmentError(f"第 {number} 段缺少任务描述（1 到 500 字符，不能换行）")
        outcome, hand = item.get("outcome"), item.get("hand") or ""
        if outcome not in OUTCOMES or hand not in HANDS:
            raise SegmentError(f"第 {number} 段的结果或主手无效")
        entry = {
            "start_s": round(start, 2), "end_s": round(min(end, duration_s), 2), "task": task.strip(),
            "hand": hand, "outcome": outcome, "note": str(item.get("note") or "")[:300],
            "source": "manual" if item.get("source") == "manual" else "model",
        }
        issues = [str(text)[:80] for text in item.get("issues") or [] if text][:6]
        if issues:
            entry["issues"] = issues
        result.append(entry)
    return sorted(result, key=lambda entry: (entry["start_s"], entry["end_s"]))


def save(root, episode_id, duration_s, items, *, status, **extra):
    """status 为 draft（模型给出，待核对）或 confirmed（人已确认）。覆盖前把旧版本留在 history。"""
    if status not in ("draft", "confirmed"):
        raise SegmentError("分段状态无效")
    path = _file(root, episode_id)
    record = {"episode_id": episode_id, "status": status, "segments": clean(items, duration_s)}
    previous = read_json(path)
    now = datetime.now()
    if previous:
        write_json(folder(root) / "history" / f"{episode_id}-{now:%Y%m%d-%H%M%S-%f}.json", previous)
        if status == "confirmed":
            record.update({key: previous[key] for key in ("labeled_by", "labeled_at", "summary") if key in previous})
    record.update(extra, updated=now.isoformat(timespec="seconds"))
    write_json(path, record)
    return record


def catalog(root):
    """每段录制的切段概况，供列表显示。"""
    found = {}
    if folder(root).is_dir():
        for path in folder(root).glob("*.json"):
            record = read_json(path)
            if record:
                counts = {name: sum(s["outcome"] == name for s in record["segments"]) for name in OUTCOMES}
                found[path.stem] = {"status": record["status"], "total": len(record["segments"]), **counts,
                                    "labeled_by": (record.get("labeled_by") or {}).get("model", "")}
    return found
