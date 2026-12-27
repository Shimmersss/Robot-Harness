"""GR00T 实验清单。网页预览及命令行共用，仅读取元数据与训练表，不导入模型。"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline.gr00t.training import validate_dataset
from pipeline.record.check_bag import COMMANDS, STATES


def _digest(path):
    checksum = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def dataset_path(root, name):
    """只允许数据集根目录的直接子目录，元数据须保存在该数据集内。"""
    if (not isinstance(name, str) or not name or name.startswith(".") or Path(name).name != name
            or any(c in ":\\" or ord(c) < 32 for c in name)):
        raise ValueError("数据集名称无效")
    ds = Path(root) / name
    meta = ds / "meta"
    if ds.is_symlink() or meta.is_symlink():
        raise ValueError("数据集及元数据不能使用符号链接")
    if not meta.is_dir():
        raise ValueError("源数据集不存在或缺少元数据目录")
    if any(p.is_symlink() for p in meta.iterdir()):
        raise ValueError("数据集及元数据不能使用符号链接")
    return ds


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _describe(ds):
    validate_dataset(ds)
    meta = ds / "meta"
    info = _read_json(meta / "info.json")
    source = _read_json(meta / "kuavo_source.json") if (meta / "kuavo_source.json").is_file() else {}
    return {"name": ds.name, "episodes": info["total_episodes"], "frames": info["total_frames"],
            "dim": info["features"]["action"]["shape"][0], "fps": info["fps"],
            "split": source.get("split"), "task": source.get("task")}, info, source


def list_candidates(datasets_root):
    root = Path(datasets_root).resolve()
    result = []
    if not root.is_dir():
        return result
    for folder in sorted(root.iterdir()):
        if folder.is_dir():
            try:
                result.append(_describe(dataset_path(root, folder.name))[0])
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
                continue
    return result


def select_episodes(wanted, available):
    """集合项为 数据集序号:演示序号。缺项单列，不因其余项命中就视为完整。"""
    if wanted is None:
        return list(available), []
    if not wanted or any(not isinstance(x, str) or not re.fullmatch(r"(0|[1-9]\d*):(0|[1-9]\d*)", x) for x in wanted):
        raise ValueError("请按 数据集序号:示范序号 填写评测片段")
    if len(wanted) != len(set(wanted)):
        raise ValueError("评测片段重复")
    keys = set(wanted)
    return [k for k in available if k in keys], sorted(keys - set(available))


def _rows(ds, number):
    item, info, prov = _describe(ds)
    meta = ds / "meta"
    episode_meta = [json.loads(line) for line in (meta / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
                    if line.strip()]
    if (len(episode_meta) != item["episodes"] or sum(e["length"] for e in episode_meta) != item["frames"]
            or [e["episode_index"] for e in episode_meta] != list(range(len(episode_meta)))):
        raise ValueError(f"{ds.name} 的示范编号或帧数异常")
    identities = {e["episode_index"]: e for e in prov.get("episodes", [])}
    texts = [item["task"]]
    texts.extend(json.loads(line).get("task") for line in (meta / "tasks.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip())
    for e in episode_meta:
        tasks = e.get("tasks") or []
        texts.extend([tasks] if isinstance(tasks, str) else tasks)
        texts.append(identities.get(e["episode_index"], {}).get("task"))
    item["task_texts"] = sorted({text for text in texts if isinstance(text, str) and text.strip()})
    if not item["task"] and len(item["task_texts"]) == 1:
        item["task"] = item["task_texts"][0]
    item["metadata"] = {p.name: _digest(p) for p in sorted(meta.iterdir())
                        if p.name in ("info.json", "episodes.jsonl", "modality.json", "kuavo_source.json",
                                      "stats.json", "tasks.jsonl", "episodes_stats.jsonl")}
    parent = prov.get("holdout") or {}
    item["stats_scope"] = parent.get("stats_scope", "dataset")
    rows = []
    for idx, e in enumerate(episode_meta):
        row = identities.get(idx, prov if len(episode_meta) == 1 else {})
        original = row.get("original_bag_sha256") or row.get("source_group") or row.get("bag_sha256")
        rel = info["data_path"].format(episode_chunk=idx // info["chunks_size"], episode_index=idx)
        table = (ds / rel).resolve()
        if not table.is_relative_to(ds.resolve()):
            raise ValueError("示范表路径越界")
        span = row.get("original_bag_time_range_s")
        if span and (not isinstance(span, list) or len(span) != 2 or not all(math.isfinite(x) for x in span)
                     or span[0] > span[1]):
            raise ValueError(f"{ds.name} 的片段 {idx} 时间区间无效")
        rows.append({
            "dataset": ds.name, "dataset_index": number, "episode": idx, "frames": e["length"],
            "clip": row.get("clip_id") or f"{ds.name}#{idx}", "source": original,
            "time_range_s": span, "bag_sha256": row.get("bag_sha256"), "table_sha256": _digest(table),
            "source_dataset": parent.get("original_dataset") or parent.get("source_dataset", ds.name),
            "source_episode": row.get("original_episode_index", row.get("source_episode_index", idx)),
            "source_overlap": [],
            "episode_id": row.get("episode_id"), "outcome": row.get("outcome", row.get("review")),
            "review_scope": row.get("review_scope"), "recording_outcome": row.get("recording_outcome"),
            "recording_failure_reason": row.get("recording_failure_reason"),
            "failure_reason": (row.get("annotations") or {}).get("failure_reason") or row.get("failure_reason"),
            "markers": row.get("markers") or {}, "full_reach": row.get("full_reach"),
            "session_id": row.get("session_id"), "split": row.get("split") or item["split"],
            "calibration_id": row.get("calibration_id"), "operating_hand": row.get("operating_hand"),
            "action_sources": row.get("action_sources") or prov.get("action_sources"),
        })
    return item, rows


def _split_check(train, evaluation, allow_shared_source):
    warnings, errors = set(), set()
    for section in (train, evaluation):
        spans = set()
        for row in section:
            label = f"{row['dataset']} / {row['clip']}"
            if row["outcome"] in ("failure", "failed"):
                warnings.add(f"{label} 已标为失败，保留原结论")
            elif row["outcome"] in ("unreviewed", "pending"):
                warnings.add(f"{label} 尚未复核")
            elif not row["outcome"]:
                warnings.add("部分示范没有人工复核结论，不能据此认定为成功")
            if row["review_scope"] == "clip" and row["recording_outcome"] == "failure" and row["outcome"] == "success":
                warnings.add(f"{label} 仅选中片段复核成功，整条录制标为失败")
            sources = row["action_sources"]
            for key, part, command, state in zip(("arm", "hand"), ("手臂", "灵巧手"), COMMANDS, STATES):
                value = sources.get(key) if isinstance(sources, dict) else None
                if value in (command, "verified_l2_target"):
                    continue
                if value in (state, "feedback") or (isinstance(value, str) and value.startswith("next_frame:")):
                    warnings.add(f"{label} 的{part}动作使用反馈替代指令")
                else:
                    warnings.add(f"部分示范的{part}动作来源未知，无法核实是否为真实指令")
            if row["source"] and row["time_range_s"]:
                key = row["source"], tuple(row["time_range_s"])
                if key in spans:
                    warnings.add(f"{row['clip']} 与同一划分中的其他片段来源和区间相同")
                spans.add(key)
    if any(r["split"] == "H-eval" for r in train):
        errors.add("H-eval 不能进入训练集")
    if any(r["split"] == "H-train" for r in evaluation):
        errors.add("H-train 不应作为独立评测集")
    if any(r["split"] == "A-set" for r in train + evaluation) and any(
            r["split"] in ("H-eval", "H-train") for r in train + evaluation):
        errors.add("A-set 应单独分析，不能混入人工示范的划分")
    if not all(r["source"] for r in train + evaluation):
        warnings.add("部分历史示范缺少原包摘要，无法完全核对同源片段")
    sessions = {r["session_id"] for r in train if r["session_id"]}
    for test in evaluation:
        if test["session_id"] in sessions:
            warnings.add(f"{test['clip']} 与训练数据同场次")
        for row in train:
            if (test["table_sha256"] == row["table_sha256"]
                    or (test["source_dataset"], test["source_episode"]) == (row["source_dataset"], row["source_episode"])
                    or (test["source"] and test["source"] == row["source"] and test["clip"] == row["clip"])):
                errors.add(f"{test['clip']} 与训练片段 {row['clip']} 重复")
            if not test["source"] or test["source"] != row["source"]:
                continue
            test["source_overlap"].append(row["clip"])
            row["source_overlap"].append(test["clip"])
            a, b = row["time_range_s"], test["time_range_s"]
            if not (a and b and (a[1] < b[0] or b[1] < a[0])):
                errors.add(f"{test['clip']} 与训练片段 {row['clip']} 同源且区间重叠或未知")
            elif allow_shared_source:
                warnings.add(f"{test['clip']} 与训练片段 {row['clip']} 同源，只能用于历史对照")
            else:
                errors.add(f"{test['clip']} 与训练片段 {row['clip']} 同源")
    return sorted(warnings), sorted(errors)


def build_manifest(datasets_root, train, evaluation, episodes=None, horizon=16, denoising_steps=4,
                   allow_shared_source=False, strict=True):
    root = Path(datasets_root).resolve()
    if type(horizon) is not int or not 1 <= horizon <= 16 or type(denoising_steps) is not int or denoising_steps < 1:
        raise ValueError("执行窗口应为 1 至 16，去噪步数应为正整数")
    if type(allow_shared_source) is not bool:
        raise ValueError("同源选项格式无效")
    descriptions = {}
    rows = {}
    for role, names in (("train", train), ("evaluation", evaluation)):
        if not isinstance(names, (list, tuple)) or not names or not all(isinstance(n, str) for n in names):
            raise ValueError("训练集和评测集都需要至少一个数据集名")
        if len(names) != len(set(names)):
            raise ValueError("同一划分含重复数据集")
        rows[role] = []
        for index, name in enumerate(names):
            try:
                descriptions[name], entries = _rows(dataset_path(root, name), index)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
                raise ValueError(f"数据集 {name} 的元数据或示范表不可用") from exc
            rows[role].extend(entries)
    if len({(d["dim"], d["fps"]) for d in descriptions.values()}) != 1:
        raise ValueError("训练集和评测集的状态布局或帧率不一致")
    available = {f"{e['dataset_index']}:{e['episode']}": e for e in rows["evaluation"]}
    matched, missing = select_episodes(episodes, list(available))
    rows["evaluation"] = [available[key] for key in matched]
    warnings, errors = _split_check(**rows, allow_shared_source=allow_shared_source)
    if len({text for d in descriptions.values() for text in d["task_texts"]}) > 1:
        errors.append("任务文本不一致，请核对训练集、评测集的任务表和示范来源")
    for d in descriptions.values():
        if not d["task_texts"]:
            warnings.append(f"{d['name']} 缺少任务文本，无法核对指令是否一致")
    if missing:
        errors.append("缺少评测片段 " + "、".join(missing))
    if strict and errors:
        raise ValueError("；".join(errors))
    result = {
        "version": 1, "model": "GR00T", "train_datasets": list(train), "eval_datasets": list(evaluation),
        "datasets": descriptions, **rows, "allow_shared_source": allow_shared_source, "horizon": horizon,
        "denoising_steps": denoising_steps, "requested": episodes if episodes is not None else list(available),
        "matched": matched, "missing": missing, "warnings": warnings, "errors": errors,
    }
    result["id"] = sha256(json.dumps(result, allow_nan=False, sort_keys=True).encode()).hexdigest()
    return result


def load_manifest(path, root):
    raw = _read_json(Path(path))
    manifest = build_manifest(root, raw["train_datasets"], raw["eval_datasets"], raw["requested"],
                              raw["horizon"], raw["denoising_steps"], raw["allow_shared_source"])
    if manifest != raw:
        raise ValueError("清单与当前数据不一致，请核对来源、分片和统计量后重新生成")
    return manifest


def main():
    parser = argparse.ArgumentParser(description="生成实验清单，或核对训练机副本并输出训练路径")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--train", nargs="+")
    parser.add_argument("--eval", nargs="+")
    parser.add_argument("--episodes", nargs="+")
    parser.add_argument("--horizon", type=int, default=16)
    parser.add_argument("--denoising-steps", type=int, default=4)
    parser.add_argument("--allow-shared-source", action="store_true")
    parser.add_argument("--check", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        if args.check:
            manifest = load_manifest(args.check, args.root)
            print(":".join(str((args.root / name).resolve()) for name in manifest["train_datasets"]))
        else:
            manifest = build_manifest(args.root, args.train, args.eval, args.episodes, args.horizon,
                                      args.denoising_steps, args.allow_shared_source)
            print(f"命中 {len(manifest['matched'])} 条评测片段，清单 {manifest['id']}")
            for warning in manifest["warnings"]:
                print(warning)
        if args.out:
            with args.out.open("x", encoding="utf-8") as output:
                json.dump(manifest, output, ensure_ascii=False, indent=2, allow_nan=False)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
