"""只读扫描本地评测资料。接口只接受扫描得到的报告 ID 和片段 ID，不对外暴露本机路径。"""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from zipfile import BadZipFile

from pipeline.eval.metrics import (
    GROUPS, LAYOUTS, finite_error, frame_mask, group_error, hold_still, phase_errors,
    summary_windows, weighted_errors, window_counts,
)

# 经 12-09 工作记录核对的固定训练运行。不能通过 label 中的 holdout 字样推断划分。
V0 = "foam-box-hold2-8000-b16"
FULL = "foam-box-lr-8000-b16"
ORIGINAL = {f"kuavo-20261207-put-the-foam-block-in-the-box-{side}-v3-groot-v21": clip
            for side, clip in (("left", "B2"), ("right", "C5"))}
READ_ERRORS = (ValueError, OSError, KeyError, TypeError, IndexError, ImportError, BadZipFile, EOFError,
               AttributeError, OverflowError)


def _id(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:24]


def _inside(root, path):
    path = path.resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("报告引用了目录以外的文件")
    return path


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _files(root):
    # 只扫描已知报告位置，避开庞大的训练输出与无关目录。
    patterns = ("evals/*/summary.json", "*/evals/*/summary.json", "*/eval/summary.json", "*/summary.json",
                "kuavo-vla-*/bench-*/pred-samples-left.npz", "kuavo-vla-*/bench-*/pred-samples-right.npz")
    for pattern in patterns:
        for file in sorted(root.glob(pattern)):
            if file.is_file() and file.resolve().is_relative_to(root):
                yield _id(file.relative_to(root)), file


def _row_id(row):
    return f"{int(row['dataset_index'])}:{int(row['episode'])}"


def _source(datasets, row):
    name = row["dataset"]
    if Path(name).name != name or name in ("", ".", ".."):
        raise ValueError("数据集名称无效")
    ds = _inside(datasets, datasets / name)
    path = _inside(ds, ds / "meta" / "kuavo_source.json")
    source = _read(path) if path.is_file() else {}
    ep = next((e for e in source.get("episodes", []) if e["episode_index"] == row["episode"]), {})
    if row.get("clip") and ep.get("clip_id") and row["clip"] != ep["clip_id"]:
        raise ValueError("片段与评测报告不匹配")
    return ds, ep


def _npz_path(folder, row):
    name = row.get("trace_file") or (
        f"d{int(row['dataset_index'])}-ep{int(row['episode']):02d}-{row.get('clip') or 'clip'}.npz")
    if Path(name).name != name or not name.endswith(".npz"):
        raise ValueError("轨迹文件名无效")
    return _inside(folder, folder / name)


def _data_path(ds, number):
    info = _read(_inside(ds, ds / "meta/info.json"))
    rel = info["data_path"].format(episode_chunk=number // info["chunks_size"], episode_index=number)
    return _inside(ds, ds / rel), info["fps"]


def _read_vectors(path):
    import numpy as np
    import pyarrow.parquet as pq

    table = pq.read_table(path, columns=["observation.state", "action"])
    return tuple(np.asarray(table[k].to_pylist(), dtype=np.float64) for k in ("observation.state", "action"))


def _load_gr00t(folder, row, datasets):
    import numpy as np

    path = _npz_path(folder, row)
    if path.is_file():
        with np.load(path, allow_pickle=False) as trace:
            return trace["state"], trace["record"], trace["pred"], row.get("fps", 15), row.get("markers", {})
    # 历史报告只保存逐条误差。读回原始记录和状态算基线，不能反推预测曲线。
    ds, ep = _source(datasets, row)
    path, fps = _data_path(ds, row["episode"])
    state, rec = _read_vectors(path)
    return state, rec, None, fps, ep.get("markers") or {}


def _check_arrays(row, state, record, pred, horizon):
    import numpy as np

    if (not len(record) or len(record) != row["frames"] or record.ndim != 2
            or record.shape[1] not in LAYOUTS or state.shape != record.shape or horizon <= 0):
        raise ValueError("轨迹长度或动作布局不一致")
    if not np.isfinite(state).all() or not np.isfinite(record).all():
        raise ValueError("记录或状态存在非有限值")
    if pred is not None:
        return window_counts(state, record, pred, horizon)
    return None, {}


@lru_cache(maxsize=256)
def _parquet_baseline(path, frames, horizon, stamp, invalid_indices):
    state, rec = _read_vectors(path)
    _check_arrays({"frames": frames}, state, rec, None, horizon)
    if invalid_indices is None:
        return None
    valid = frame_mask(frames, horizon, invalid_indices)
    return group_error(rec[valid], hold_still(state, horizon)[valid])


def _row_summary(folder, raw, datasets, horizon, scope, warnings):
    row = {"id": _row_id(raw), "dataset": raw["dataset"], "episode": raw["episode"],
           "clip": raw.get("clip") or f"示范 {raw['episode']}", "frames": raw["frames"],
           "mae": {k: finite_error(raw["mae"].get(k)) for k in GROUPS},
           "baseline": None, "source_overlap": raw.get("source_overlap") or [],
           **summary_windows(raw, horizon),
           "holdout": None, "has_trace": False, "has_prediction": False}
    if scope == "v0":
        row["holdout"] = row["episode"] == 4 and ORIGINAL.get(row["dataset"]) == row["clip"]
    elif scope == "full":
        row["holdout"] = False
    elif scope == "manifest":
        row["holdout"] = raw.get("holdout")
    try:
        ds, src = _source(datasets, raw)
        row["source"] = raw.get("source") or src.get("original_bag_sha256") or src.get("source_group") or src.get("bag_sha256")
        row["operating_hand"] = raw.get("operating_hand") or src.get("operating_hand")
        row["start_kind"] = src.get("start_kind")
        if _npz_path(folder, raw).is_file():
            state, record, pred, _, _ = _load_gr00t(folder, raw, datasets)
            valid, counts = _check_arrays(row, state, record, pred, horizon)
            row.update(counts)
            row["mae"] = group_error(record[valid], pred[valid]) or dict.fromkeys(GROUPS)
            row.update(has_prediction=True, baseline=group_error(record[valid], hold_still(state, horizon)[valid]))
        else:
            path, _ = _data_path(ds, row["episode"])
            indices = row["invalid_window_indices"]
            row["baseline"] = _parquet_baseline(path, row["frames"], horizon, path.stat().st_mtime_ns,
                                                 tuple(indices) if indices is not None else None)
        row["has_trace"] = True
    except READ_ERRORS:
        warnings.add("部分轨迹缺失、与数据不符或缺少读取依赖，已保留摘要。")
    if not row["valid_frames"]:
        row["mae"] = dict.fromkeys(GROUPS)
    return row


def _comparison(identifier, rows, settings):
    """对照要求每条片段实际参与统计的窗口一致。历史缺失的部位也不能混排。"""
    partial = any(r["valid_frames"] < r["frames"] for r in rows)
    incomplete = any(r["valid_frames"] and None in r["mae"].values() for r in rows)
    unknown = any(r["invalid_window_indices"] is None for r in rows)
    warnings = []
    if unknown:
        warnings.append("摘要缺少无效窗口的位置，本报告单独展示。")
    elif partial:
        warnings.append("误差已排除无效窗口，仅对比有效窗口位置相同的报告。")
    if incomplete:
        warnings.append("部分片段缺少部位误差，各部位仅汇总有记录的有效帧。")
    coverage = [(r["id"], r["dataset"], r["episode"], r.get("frame"), r["clip"], r["holdout"],
                 r["frames"], r["valid_frames"], r["invalid_window_indices"],
                 [g for g in GROUPS if r["mae"][g] is not None]) for r in rows]
    key = [settings, sorted(coverage, key=lambda r: r[0]), identifier if unknown else None]
    return {"protocol": _id(json.dumps(key, sort_keys=True)), "comparison_warning": "".join(warnings) or None}


def _summary(identifier, path, datasets, warnings):
    data = _read(path)
    if not all(k in data for k in ("episodes", "execution_horizon", "model_path")):
        return None
    model_path = Path(data["model_path"])
    name = model_path.parent.name
    match = re.fullmatch(r"checkpoint-(\d+)", model_path.name)
    step = int(match[1]) if match else None
    horizon = int(data["execution_horizon"])
    scope = "manifest" if data.get("experiment") else "unknown"
    if scope == "unknown" and set(r["dataset"] for r in data["episodes"]) <= ORIGINAL.keys():
        scope = {V0: "v0", FULL: "full"}.get(name, scope)
    rows = [_row_summary(path.parent, r, datasets, horizon, scope, warnings) for r in data["episodes"]]
    if not rows:
        return None
    held = [e for e in rows if e["holdout"]]
    if scope == "v0":
        for row in held:
            row["source_overlap"] = sorted(e["clip"] for e in rows if e.get("source") and e["source"] == row.get("source")
                                             and not e["holdout"])
    missing = list(data.get("missing") or [])
    if scope == "v0":
        missing.extend(sorted(set(ORIGINAL.values()) - {e["clip"] for e in held}))
    settings = [horizon, data.get("denoising_steps"), scope, data.get("experiment"), sorted(missing)]
    label = f"{name} · {step}" if step is not None else data.get("label", name)
    return {"id": identifier, "label": f"{label} · {len(rows)} 条" if scope == "full" else label,
            "model": data.get("model", "GR00T"), "step": step, "horizon": horizon, "scope": scope,
            "denoising_steps": data.get("denoising_steps"), "infer_ms_mean": finite_error(data.get("infer_ms_mean")),
            **_comparison(identifier, rows, settings), "frames": sum(e["frames"] for e in rows),
            "overall_mae": weighted_errors(rows), "episodes": rows, "missing": missing,
            "holdout_mae": weighted_errors(held) if held and not missing else None}


def _load_benchmark(path):
    import numpy as np

    samples = _inside(path.parent.parent, path.parent.parent / path.name.removeprefix("pred-"))
    with np.load(path, allow_pickle=False) as result, np.load(samples, allow_pickle=False) as raw:
        ep, frame, gt, pred = (result[k] for k in ("episode", "frame", "gt", "pred"))
        if not all(np.array_equal(a, raw[k]) for a, k in ((ep, "episode"), (frame, "frame"), (gt, "gt_action"))):
            raise ValueError("预测与样本不匹配")
        state = raw["state"]
        if (not len(ep) or frame.shape != ep.shape or ep.ndim != 1
                or gt.shape != pred.shape or gt.shape != (len(ep), 50, 16) or state.shape != (len(ep), 16)
                or not np.isfinite(state).all() or not np.isfinite(gt).all()):
            raise ValueError("预测或样本布局异常")
        return str(raw["dataset"].item()), ep, frame, state, gt, pred


def _benchmark(identifier, path):
    dataset, episodes, frames, states, gt, pred = _load_benchmark(path)
    rows = []
    for i, (ep, start) in enumerate(zip(episodes, frames)):
        hold = states[i:i + 1].repeat(50, axis=0)
        valid, counts = window_counts(hold, gt[i], pred[i], 50)
        rows.append({"id": str(i), "dataset": dataset, "episode": int(ep), "frame": int(start),
                     "clip": f"示范 {ep} · 帧 {start}", "frames": 50, "holdout": None,
                     "has_trace": True, "has_prediction": True, "source_overlap": [],
                     "mae": group_error(gt[i][valid], pred[i][valid]) or dict.fromkeys(GROUPS),
                     "baseline": group_error(gt[i][valid], hold[valid]), **counts})
    side = "左" if path.stem.endswith("left") else "右"
    return {"id": identifier, "label": f"Kuavo-VLA · {side}手 · {path.parent.name}",
            "model": "Kuavo-VLA", "step": None, "scope": "benchmark", "horizon": 50, "denoising_steps": None,
            **_comparison(identifier, rows, ["benchmark", 50, 10]), "frames": 50 * len(rows),
            "overall_mae": weighted_errors(rows), "episodes": rows, "missing": [], "holdout_mae": None}


def history(runs_path, datasets_path):
    warnings, reports = set(), []
    for identifier, path in _files(Path(runs_path).resolve()):
        try:
            report = (_summary(identifier, path, Path(datasets_path).resolve(), warnings)
                      if path.suffix == ".json" else _benchmark(identifier, path))
            if report:
                reports.append(report)
        except READ_ERRORS:
            warnings.add(f"无法读取评测 {identifier}，请检查文件与依赖。")
    reports.sort(key=lambda r: (r["scope"] == "v0", r["step"] or -1, r["label"]), reverse=True)
    return {"reports": reports, "warnings": sorted(warnings)}


def trajectory(runs_path, datasets_path, report_id, episode_id):
    path = next((p for key, p in _files(Path(runs_path).resolve()) if key == report_id), None)
    if not path:
        raise ValueError("报告不存在")
    try:
        import numpy as np

        unknown = False
        if path.suffix == ".npz":
            _, _, _, states, gt, predictions = _load_benchmark(path)
            index = next((i for i in range(len(states)) if str(i) == episode_id), None)
            if index is None:
                raise ValueError("窗口不存在")
            state, record, pred = None, gt[index], predictions[index]
            hold = states[index:index + 1].repeat(len(record), axis=0)
            valid, _ = window_counts(hold, record, pred, len(record))
            fps, markers = 10, {}
        else:
            data = _read(path)
            row = next((r for r in data["episodes"] if _row_id(r) == episode_id), None)
            if not row:
                raise ValueError("片段不存在")
            state, record, pred, fps, markers = _load_gr00t(path.parent, row, Path(datasets_path).resolve())
            horizon = int(data["execution_horizon"])
            valid, _ = _check_arrays(row, state, record, pred, horizon)
            hold = hold_still(state, horizon)
            if pred is None:
                indices = summary_windows(row, horizon)["invalid_window_indices"]
                unknown = indices is None
                if indices:
                    valid = frame_mask(len(record), horizon, indices)
        phases, source = phase_errors(record, pred, hold, markers, valid)
        if unknown:
            for phase in phases:
                phase.update(valid_frames=None, baseline=None)
        return {"fps": fps, "groups": LAYOUTS[record.shape[1]], "state": state.tolist() if state is not None else None,
                "record": record.tolist(), "pred": np.where(np.isfinite(pred), pred, None).tolist() if pred is not None else None,
                "valid": valid.tolist() if valid is not None else None,
                "hold": hold.tolist(), "phases": phases, "phase_source": source}
    except READ_ERRORS as exc:
        raise ValueError("片段缺失或轨迹与记录不匹配") from exc
