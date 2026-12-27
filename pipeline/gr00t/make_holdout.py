"""按示范生成 GR00T v2.1 训练子集，用保留示范重建归一化统计。

    python make_holdout.py <源数据集> <目标目录> --holdout 4 [5 ...]

源目录只读。保留分段及来源编号，relative_stats.json 由 GR00T 在训练时生成。
依赖 numpy 和 pyarrow。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory


def _aggregate(items):
    """按样本数合并总体方差和各分位数，沿用 LeRobot 的逐条加权约定。"""
    import numpy as np

    result = {}
    for feature in items[0]:
        stats = [s[feature] for s in items]
        weights = np.array([s["count"][0] for s in stats], dtype=np.int64)
        if np.any(weights <= 0):
            raise ValueError(f"{feature} 样本数无效")
        means = np.array([s["mean"] for s in stats], dtype=np.float64)
        mean = np.average(means, axis=0, weights=weights)
        var = np.square([s["std"] for s in stats]) + (means - mean) ** 2
        merged = {
            "count": [int(weights.sum())], "mean": mean.tolist(),
            "std": np.sqrt(np.average(var, axis=0, weights=weights)).tolist(),
            "min": np.min([s["min"] for s in stats], axis=0).tolist(),
            "max": np.max([s["max"] for s in stats], axis=0).tolist(),
        }
        for key in stats[0]:
            if key.startswith("q") and key[1:].isdigit() and all(key in s for s in stats):
                merged[key] = np.average([s[key] for s in stats], axis=0, weights=weights).tolist()
        result[feature] = merged
    return result


def _numeric_stats(values):
    import numpy as np

    values = np.asarray(values, dtype=np.float64).reshape(len(values), -1)
    if not np.isfinite(values).all():
        raise ValueError("示范中含非有限数")
    return {"count": [len(values)], "min": values.min(0).tolist(), "max": values.max(0).tolist(),
            "mean": values.mean(0).tolist(), "std": values.std(0).tolist(),
            **{f"q{q:02}": np.percentile(values, q, axis=0).tolist() for q in (1, 10, 50, 90, 99)}}


def _relative(template, episode, chunk, key=None):
    path = Path(template.format(episode_chunk=episode // chunk, episode_index=episode, video_key=key))
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("数据集中的分片路径越界")
    return path


def _dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n"


def make_holdout(source, destination, holdout, *, validate=None):
    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq

    src, dst = Path(source), Path(destination)
    if dst.exists() or dst.is_symlink():
        raise FileExistsError(f"目标已存在：{dst}")
    meta = src / "meta"
    info = json.loads((meta / "info.json").read_text(encoding="utf-8"))
    if info.get("codebase_version") != "v2.1":
        raise ValueError("留出工具要求 GR00T v2.1 数据集")

    def rows(filename):
        return [json.loads(line) for line in (meta / filename).read_text(encoding="utf-8").splitlines() if line.strip()]

    episodes = rows("episodes.jsonl")
    stats_rows = rows("episodes_stats.jsonl")
    ep_stats = {e["episode_index"]: e["stats"] for e in stats_rows}
    indices = list(range(len(episodes)))
    if (info["total_episodes"] != len(episodes) or [e["episode_index"] for e in episodes] != indices
            or sum(e["length"] for e in episodes) != info["total_frames"]
            or len(stats_rows) != len(episodes) or set(ep_stats) != set(indices)):
        raise ValueError("示范编号、帧数或逐条统计与数据集描述不符")
    holdout = list(holdout)
    if not holdout or any(type(i) is not int or i < 0 or i >= len(episodes) for i in holdout):
        raise ValueError("留出编号为空或不在数据集里")
    held = set(holdout)
    if len(held) != len(holdout):
        raise ValueError("留出编号重复")
    keep = [e for e in episodes if e["episode_index"] not in held]
    if not keep:
        raise ValueError("至少保留一条训练示范")
    video_keys = [k for k, v in info["features"].items() if v.get("dtype") == "video"]
    chunk = info["chunks_size"]
    dst.parent.mkdir(parents=True, exist_ok=True)
    # 每次只清理自己创建的随机目录。os.rename 发布时若另一进程已写入非空目录，会原子失败。
    with TemporaryDirectory(prefix=f".{dst.name}-", dir=dst.parent) as work:
        tmp = Path(work) / "dataset"
        out_meta = tmp / "meta"
        out_meta.mkdir(parents=True)
        mapping, new_eps, new_stats, index = {}, [], [], 0
        for new, e in enumerate(keep):
            old = e["episode_index"]
            mapping[old] = new
            table = pq.read_table(src / _relative(info["data_path"], old, chunk))
            count = len(table)
            if count < 1 or count != e["length"]:
                raise ValueError(f"示范 {old} 的帧数与元数据不符")
            if not all(i == old for i in table["episode_index"].to_pylist()):
                raise ValueError(f"示范 {old} 的分片编号与元数据不符")
            stats = dict(ep_stats[old])
            # 旧版状态列近常量时，float32 方差误差可达 0.0016 rad。用保留的原始列重算。
            for field in ("observation.state", "action"):
                stats[field] = _numeric_stats(table[field].to_pylist())
            for column, values in (("episode_index", np.full(count, new)), ("index", np.arange(index, index + count))):
                field = table.schema.field(column)
                table = table.set_column(table.schema.get_field_index(column), field, pa.array(values, type=field.type))
                stats[column] = _numeric_stats(values)
            index += count
            out = tmp / _relative(info["data_path"], new, chunk)
            out.parent.mkdir(parents=True, exist_ok=True)
            pq.write_table(table, out)
            for key in video_keys:
                vs = src / _relative(info["video_path"], old, chunk, key)
                vd = tmp / _relative(info["video_path"], new, chunk, key)
                vd.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(vs, vd)
            new_eps.append({**e, "episode_index": new})
            new_stats.append({"episode_index": new, "stats": stats})

        n = len(keep)
        info.update(total_episodes=n, total_frames=index, total_videos=n * len(video_keys),
                    total_chunks=(n - 1) // chunk + 1, splits={"train": f"0:{n}"})
        (out_meta / "info.json").write_text(_dump(info), encoding="utf-8")
        (out_meta / "episodes.jsonl").write_text("".join(map(_dump, new_eps)), encoding="utf-8")
        (out_meta / "episodes_stats.jsonl").write_text("".join(map(_dump, new_stats)), encoding="utf-8")
        (out_meta / "stats.json").write_text(_dump(_aggregate([e["stats"] for e in new_stats])), encoding="utf-8")
        for name in ("tasks.jsonl", "modality.json"):
            shutil.copy2(meta / name, out_meta / name)
        path = meta / "kuavo_source.json"
        prov = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        original = {e["episode_index"]: e for e in prov.get("episodes", [])}
        parent = prov.get("holdout") or {}
        prov["episodes"] = []
        for old, new in mapping.items():
            item = dict(original.get(old, {}))
            if parent and "source_episode_index" in item:
                item.setdefault("original_episode_index", item["source_episode_index"])
            prov["episodes"].append({**item, "episode_index": new, "source_episode_index": old})
        prov["holdout"] = {
            "source_dataset": src.name, "source_episode_index": sorted(held),
            "clips": [original.get(old, {}).get("clip_id") for old in sorted(held)],
            "stats_scope": "train", "train_source_indices": list(mapping),
        }
        if parent:
            prov["holdout"]["original_dataset"] = parent.get("original_dataset") or parent["source_dataset"]
        (out_meta / "kuavo_source.json").write_text(_dump(prov), encoding="utf-8")
        if validate is not None:
            validate(tmp)
        if dst.exists() or dst.is_symlink():
            raise FileExistsError(f"目标已存在：{dst}")
        tmp.rename(dst)
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("destination")
    ap.add_argument("--holdout", type=int, nargs="+", required=True)
    args = ap.parse_args()
    try:
        info = make_holdout(args.source, args.destination, args.holdout)
    except (ValueError, OSError, KeyError) as exc:
        ap.error(str(exc))
    print(f"{args.destination}: {info['total_episodes']} 条 {info['total_frames']} 帧，留出 {sorted(args.holdout)}")


if __name__ == "__main__":
    main()
