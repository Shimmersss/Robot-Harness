"""按清洗包摘要关联只读回放索引。人工结论、采样情况、物理侧证据各自独立。"""

from collections import defaultdict
from contextlib import closing
import json
import math
from pathlib import Path
import re
import sqlite3

from pipeline.convert.bag_episode import SIGNAL_TOLERANCE_NS
from pipeline.convert.provenance import original_digest
from pipeline.convert.sampling import diagnose, sample

_SHA = re.compile(r"[0-9a-f]{64}")
_READ_ERRORS = (ValueError, TypeError, KeyError, AttributeError, IndexError, OSError, sqlite3.Error, OverflowError)


def _digest(value):
    return value if isinstance(value, str) and _SHA.fullmatch(value) else None


def _time(value):
    return type(value) in (int, float) and 0 <= value < 1e10 and math.isfinite(value)


def _manifests(root, warnings):
    if not root:
        return
    root = Path(root).resolve()
    for i, path in enumerate(sorted(root.glob("*/清洗清单.json")), 1):
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            continue
        label = path.parent.name
        if not re.fullmatch(r"demo-clean-\d{4}-\d{2}-\d{2}", label):
            label = f"清洗批次 {i}"
        try:
            if path.stat().st_size > 16 * 1024 * 1024:
                raise ValueError
            records = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
                raise ValueError
        except (OSError, ValueError, RecursionError):
            warnings.append(f"{label} 无法读取清洗清单。")
            continue
        # 更早的混合任务清单只有 sha256_clip，缺少物理侧与片段编号，不能混为同一批。
        if any("clip_sha256" in r for r in records):
            yield label, records


def source_origins(runs_path):
    """仅接受清单已核过载荷、来源和区间唯一的切片。空值保留冲突信息。"""
    origins = {}
    for _, records in _manifests(runs_path, []):
        for item in records:
            clip = _digest(item.get("clip_sha256"))
            source = _digest(item.get("source_sha256"))
            start, end = item.get("start_s"), item.get("end_s")
            if not clip or not source or clip == source or item.get("payload_hash_match") is not True:
                continue
            if not _time(start) or not _time(end) or end <= start:
                continue
            candidate = dict(clip_sha256=clip, source_sha256=source, start_s=start, end_s=end)
            if origins.setdefault(clip, candidate) != candidate:
                origins[clip] = None
    return origins


def _connect(path):
    return closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True))


def _index(root, targets, warnings):
    found = defaultdict(list)
    invalid = 0
    for path in sorted(Path(root).resolve().glob("*.sqlite3")):
        if not _digest(path.stem) or path.is_symlink() or not path.is_file():
            continue
        try:
            with _connect(path) as db:
                raw, outcome = db.execute("SELECT metadata, outcome FROM episode").fetchone()
            info = json.loads(raw)
            if not isinstance(info, dict) or info.get("id") != path.stem:
                raise ValueError
            digest = _digest(original_digest(info))
            if digest in targets:
                found[digest].append((path, info, outcome))
        except _READ_ERRORS:
            invalid += 1
    if invalid:
        warnings.append(f"{invalid} 个回放索引无法识别，未用于关联。")
    return found


def _close_frame(item, info, plan, signals):
    manual = ((info.get("annotations") or {}).get("markers") or {}).get("close")
    if type(manual) is int and 0 <= manual < len(plan.rows):
        return manual, "manual"
    close, start = item.get("close_s"), item.get("start_s")
    if _time(close) and _time(start):
        target = round((close - start) * 1e9)
        if 0 <= target <= plan.rows[-1][1]:
            frame = min(range(len(plan.rows)), key=lambda i: abs(plan.rows[i][1] - target))
            if abs(plan.rows[frame][1] - target) <= SIGNAL_TOLERANCE_NS:
                return frame, "manifest"
    if "close" in signals["candidates"]:
        return signals["candidates"]["close"], "candidate"
    return None, None


def _review(item, number, indexes):
    key = item.get("id")
    clip = key if isinstance(key, str) and re.fullmatch(r"[A-Z]{1,4}[0-9]{1,6}", key) else f"片段 {number}"
    hand = item.get("hand")
    side = hand.removeprefix("physical_") if hand in ("physical_left", "physical_right") else None
    row = dict(clip=clip, episode_id=None, arm=side, outcome="unreviewed", ready=None, reason="")
    digest = _digest(item.get("clip_sha256"))
    matches = indexes.get(digest, [])
    if not matches:
        row["reason"] = "未匹配到回放索引" if digest else "清洗包摘要缺失或无效"
        return row
    reviewed = [m for m in matches if m[2] in ("success", "failure")]
    if len(matches) > 1 and len(reviewed) != 1:
        row["reason"] = "同一清洗包有多个索引，无法唯一定位"
        return row
    path, info, result = (reviewed or matches)[0]
    row.update(episode_id=path.stem, outcome=result if reviewed else "unreviewed")
    try:
        with _connect(path) as db:
            plan = sample(db)
        # 不用已标注的操作侧预选通道，否则会掩盖旧索引与清洗记录的实际差异。
        signals = diagnose(plan, {})
        signal = signals["signal_arm"]
        frame, source = _close_frame(item, info, plan, signals)
        row.update(ready=plan.report["ready"], reason=plan.report["reason"],
                   signal_arm=signal, mapping_warning=bool(signal and side and signal != side),
                   inferred_hand_profile=not bool(info.get("hand_profile")))
        if frame is not None:
            row.update(frame=frame, frame_source=source)
    except _READ_ERRORS:
        row["reason"] = "无法核对回放帧和取样情况"
    return row


def review_archive(runs_path, episodes_path):
    warnings, groups = [], []
    batches = list(_manifests(runs_path, warnings))
    targets = {_digest(item.get("clip_sha256")) for _, records in batches for item in records}
    targets.discard(None)
    indexes = _index(episodes_path, targets, warnings) if targets else {}
    for label, records in batches:
        rows = [_review(item, i, indexes) for i, item in enumerate(records, 1)]
        groups.append({"name": label, "rows": rows})
        conflicts = [r for r in rows if r.get("mapping_warning")]
        if conflicts:
            warnings.append(f"{label} 有 {len(conflicts)} 段索引中五指变化最大的通道与清单物理操作侧相反。"
                            "请核对导入映射，原索引保持不变。")
            if label == "demo-clean-2026-12-07" and any(r["inferred_hand_profile"] for r in conflicts):
                warnings.append("12 月 7 日的旧索引缺少手部映射，按标准顺序读取。此现象符合该批次已核实的接线。"
                                "当时导出使用左右手指互换、腕相机互换、头图旋转 180°，"
                                "物理右手对应反馈前六维和 left_hand_position。重导前请核实这三项。")
    return {"groups": groups, "warnings": warnings}
