"""训练台按清单导出。先逐段核对取样和来源，再逐段编码，全部成功后发布。"""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock

from pipeline.convert.export_dataset import ExportError, write_json, write_lerobot
from pipeline.convert.provenance import clip_metadata, dataset_metadata
from pipeline.convert.sampling import sample
from pipeline.eval.archive import source_origins
from web import episodes

_BATCH_LOCK = Lock()


def _sources(body):
    if "sources" in body and "source" in body:
        raise ExportError("单选和批量来源不能同时指定")
    sources = body.get("sources", [{"id": body.get("source")}])
    if not isinstance(sources, list) or not sources:
        raise ExportError("请至少选择一段录制")
    for item in sources:
        if not isinstance(item, dict) or item.keys() - {"id", "start", "end", "outcome", "failure_reason"}:
            raise ExportError("每段来源填写 id，按需填写起止帧与复核结果")
    return sources


def _review(spec):
    if "outcome" not in spec and "failure_reason" not in spec:
        return None
    if spec.get("outcome") not in episodes.OUTCOMES:
        raise ExportError("片段复核结果无效")
    if "failure_reason" in spec and spec["outcome"] != "failure":
        raise ExportError("仅失败片段可填写失败原因")
    reason = spec.get("failure_reason", "")
    if not isinstance(reason, str) or len(reason) > 160 or any(ord(c) < 32 for c in reason):
        raise ExportError("片段失败原因需为 160 字以内的单行文本")
    return {"outcome": spec["outcome"], "failure_reason": reason.strip()}


def _plan(root, sources, runs_path=None):
    items, clips, errors = [], [], []
    seen = {}
    origins = source_origins(runs_path)
    for i, spec in enumerate(sources):
        item = {"index": i, "id": spec.get("id")}
        items.append(item)
        try:
            path = episodes.episode_path(root, spec.get("id"))
            with closing(episodes.connect(path)) as db:
                info = episodes.metadata(db)
                if info["id"] != path.stem:
                    raise ExportError("录制编号与索引不符")
                if info["quality"] != "passed":
                    raise ExportError("原始录制未通过连续性检查")
                plan = sample(db, spec.get("start"), spec.get("end"))
                item["sampling"] = plan.report
                digest = info["bag_sha256"]
                if digest in origins and origins[digest] is None:
                    raise ExportError("清洗清单对这段录制的原包或区间记录有冲突")
                clip = clip_metadata(info, plan, _review(spec), origins.get(digest))
            item.update(outcome=clip["outcome"], task=info["task"], bag_sha256=clip["bag_sha256"],
                        original_bag_sha256=clip["original_bag_sha256"], action_sources=clip["action_sources"])
            other = seen.setdefault(clip["original_bag_sha256"] or info["id"], [])
            if other:
                item["same_bag"] = [idx for idx, _ in other]
            for _, previous in other:
                field = "bag_time_range_s" if previous["bag_sha256"] == digest else "original_bag_time_range_s"
                first, last = clip[field]
                begin, stop = previous[field]
                if first <= stop and last >= begin:
                    raise ExportError("同一原包中存在重复或重叠片段，请调整起止帧")
            other.append((i, clip))
            if clips:
                dataset_metadata([*clips, clip])
            clips.append(clip)
        except (ValueError, OSError, sqlite3.Error) as exc:
            item["error"] = str(exc)
            errors.append(f"第 {i + 1} 段：{exc}")
    warnings = []
    if any(not clip["bag_sha256"] for clip in clips):
        warnings.append("旧索引缺少原包摘要，无法完整识别同源片段。")
    if any(clip["mapping_defaults"] for clip in clips):
        warnings.append("历史索引部分通道沿用当时的默认映射，请核对画面与物理左右。")
    if any(clip["cleaning_origin"] for clip in clips):
        warnings.append("已按清洗清单关联原包与时间范围。映射沿用导入设置，请核对手指、腕图与头图方向。")
    if any(clip["marker_collision"] for clip in clips):
        warnings.append("手工阶段标记重采样后重合，保留原标注，相关片段不采用这些标记分段。")
    if any(clip["split"] for clip in clips) and any(not clip["split"] for clip in clips):
        warnings.append("部分示范未标注用途，请核实是否属于同一批次。")
    if len({clip["calibration_id"] for clip in clips if clip["calibration_id"]}) > 1:
        warnings.append("清单包含不同标定版本。")
    if any(clip["outcome"] != "success" for clip in clips):
        warnings.append("清单含待复核或失败片段，导出将保留清单中的结果。")
    return {
        "items": items, "errors": errors, "warnings": warnings, "ready": not errors,
        "frames": sum(c["frames"] for c in clips), "bags": len(seen),
    }, clips


def _key(clip):
    return sha256(json.dumps(clip, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _workspace(root, resume_id, *, create=False):
    if not isinstance(resume_id, str) or not re.fullmatch("[0-9a-f]{32}", resume_id):
        raise ExportError("续传编号无效")
    work = root / (".kuavo-v3-" + resume_id)
    marker = work / "owner.json"
    expected = {"format": "kuavo-v3-work-1", "resume_id": resume_id}
    if work.is_symlink():
        raise ExportError("续传目录不能是符号链接")
    if create and not work.exists():
        work.mkdir(mode=0o700)
        write_json(marker, expected)
    if work.exists() and (not marker.is_file() or marker.is_symlink()
                          or json.loads(marker.read_text(encoding="utf-8")) != expected):
        raise ExportError("此目录不是当前任务的续传目录")
    return work


def _fingerprint(root):
    """记录已完成片段的完整内容。重试前校对，避免损坏的检查点变成正式数据。"""
    digest = sha256()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ExportError("片段中出现符号链接")
        if path.is_file():
            digest.update(str(path.relative_to(root)).encode())
            with path.open("rb") as stream:
                digest.update(bytes.fromhex(episodes.bag_digest(stream)))
    return digest.hexdigest()


def _encode(root, spec, clip, dst, name):
    result = write_lerobot(
        episodes.episode_path(root, spec["id"]), dst, name, clip["task"], {},
        start=spec.get("start"), end=spec.get("end"), review=_review(spec),
        origin=clip["cleaning_origin"],
    )
    if result != clip:
        raise ExportError("录制复核或选帧在导出期间发生变化，请重试")


def _merge(shards, clips, dst, name):
    from lerobot.datasets.aggregate import aggregate_datasets

    # 每段保留独立视频。避免长清单反复拼接已经编码的 MP4，也避免重封装偏移。
    aggregate_datasets(
        [f"local/part-{i}" for i in range(len(shards))], f"local/{name}", roots=shards,
        aggr_root=dst, video_files_size_in_mb=0,
    )
    info = json.loads((dst / "meta/info.json").read_text(encoding="utf-8"))
    if info["total_episodes"] != len(clips) or info["total_frames"] != sum(c["frames"] for c in clips):
        raise ExportError("合并后条数或帧数与清单不一致")
    write_json(dst / "meta/kuavo_source.json", dataset_metadata(clips))


def _assemble(root, sources, clips, work, dst, name):
    shards = []
    resumed = 0
    for i, (spec, clip) in enumerate(zip(sources, clips, strict=True)):
        folder = work / _key(clip)
        shard = folder / "data"
        try:
            if folder.exists():
                if (folder.is_symlink() or shard.is_symlink() or not shard.is_dir()
                        or (folder / "digest").read_text() != _fingerprint(shard)):
                    raise ExportError("已缓存的片段内容有变化，请清除本次缓存后重试")
                resumed += 1
            else:
                with TemporaryDirectory(dir=work) as tmp:
                    part = Path(tmp) / "part"
                    part.mkdir()
                    _encode(root, spec, clip, part / "data", name)
                    (part / "digest").write_text(_fingerprint(part / "data"))
                    part.rename(folder)
            shards.append(shard)
        except Exception as exc:
            raise ExportError(f"第 {i + 1} 段失败（已完成 {i} 段）：{exc}") from exc
    if len(shards) == 1:
        shutil.copytree(shards[0], dst)
    else:
        _merge(shards, clips, dst, name)
    return resumed


def export_recordings(cfg, body, publish_lock):
    """返回预检/清理结果，或已发布数据集的补充字段。兼容历史 source 请求。"""
    root, indexes = cfg["datasets_path"], cfg["episodes_path"]
    name = body["name"]
    target = root / name
    resume_id = body.get("resume_id")
    if body.get("discard") is True:
        with _BATCH_LOCK:
            work = _workspace(root, resume_id)
            if work.exists():
                shutil.rmtree(work)
        return {"discarded": True}
    sources = _sources(body)
    summary, clips = _plan(indexes, sources, cfg.get("runs_path"))
    if body.get("preview") is True:
        return summary
    if summary["errors"]:
        raise ExportError("；".join(summary["errors"]))
    root.mkdir(parents=True, exist_ok=True)
    with _BATCH_LOCK, TemporaryDirectory(dir=root, prefix=".export-") as temp:
        pending = Path(temp) / name
        work = None
        if target.exists() or target.is_symlink():
            raise ExportError("目标数据集已存在，请换一个名称")
        if len(clips) == 1 and resume_id is None:
            _encode(indexes, sources[0], clips[0], pending, name)
            resumed = 0
        else:
            if resume_id is not None:
                work = _workspace(root, resume_id, create=True)
            else:
                work = Path(temp) / ".shards"
                work.mkdir()
            resumed = _assemble(indexes, sources, clips, work, pending, name)
        with publish_lock:
            if target.exists() or target.is_symlink():
                raise ExportError("目标数据集已存在，请换一个名称")
            pending.rename(target)
        if resume_id is not None:
            try:
                shutil.rmtree(work)
            except OSError:
                summary["warnings"].append("数据集已发布，临时片段清理失败，可用同一编号清除缓存。")
    return {"resumed": resumed, "warnings": summary["warnings"]}
