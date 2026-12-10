"""从 GR00T v2.1 数据集里去掉指定示范，生成只含其余示范的训练子集。

    python make_holdout.py <源数据集> <目标目录> --holdout 4 [5 ...]

剩下的示范按原顺序重新编号为 0..N-1，同步改 parquet 里的 episode_index、index，以及视频文件名、
episodes.jsonl、episodes_stats.jsonl、info.json。kuavo_source.json 只保留剩下的示范，并在 holdout 字段记下去掉了哪些。
不复制 stats.json 和 relative_stats.json，GR00T 训练时会按子集的数据重算，留出示范不参与归一化统计。
只依赖 pandas 和 pyarrow。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

import pandas as pd


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("destination")
    ap.add_argument("--holdout", type=int, nargs="+", required=True)
    args = ap.parse_args()

    src, dst = Path(args.source), Path(args.destination)
    if dst.exists():
        raise SystemExit(f"目标已存在：{dst}")
    info = json.loads((src / "meta/info.json").read_text())
    episodes = [json.loads(l) for l in (src / "meta/episodes.jsonl").read_text().splitlines() if l.strip()]
    ep_stats = {json.loads(l)["episode_index"]: json.loads(l)
                for l in (src / "meta/episodes_stats.jsonl").read_text().splitlines() if l.strip()}
    holdout = set(args.holdout)
    if not holdout <= {e["episode_index"] for e in episodes}:
        raise SystemExit("留出编号不在数据集里")
    keep = [e for e in episodes if e["episode_index"] not in holdout]
    video_keys = [k for k, v in info["features"].items() if v.get("dtype") == "video"]
    chunk = info["chunks_size"]

    tmp = dst.with_name(dst.name + ".part")
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / "meta").mkdir(parents=True)
    mapping, new_eps, new_stats, index = {}, [], [], 0
    for new, e in enumerate(keep):
        old = e["episode_index"]
        mapping[old] = new
        df = pd.read_parquet(src / info["data_path"].format(episode_chunk=old // chunk, episode_index=old))
        df["episode_index"] = new
        df["index"] = range(index, index + len(df))
        index += len(df)
        out = tmp / info["data_path"].format(episode_chunk=new // chunk, episode_index=new)
        out.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(out, index=False)
        for key in video_keys:
            vs = src / info["video_path"].format(episode_chunk=old // chunk, video_key=key, episode_index=old)
            vd = tmp / info["video_path"].format(episode_chunk=new // chunk, video_key=key, episode_index=new)
            vd.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(vs, vd)
        new_eps.append({**e, "episode_index": new})
        new_stats.append({**ep_stats[old], "episode_index": new})

    n = len(keep)
    info.update(total_episodes=n, total_frames=index, total_videos=n * len(video_keys),
                total_chunks=(n - 1) // chunk + 1, splits={"train": f"0:{n}"})
    (tmp / "meta/info.json").write_text(json.dumps(info, ensure_ascii=False, indent=4) + "\n")
    (tmp / "meta/episodes.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in new_eps))
    (tmp / "meta/episodes_stats.jsonl").write_text("".join(json.dumps(e) + "\n" for e in new_stats))
    for name in ("tasks.jsonl", "modality.json"):
        shutil.copy2(src / "meta" / name, tmp / "meta" / name)
    prov_path = src / "meta/kuavo_source.json"
    if prov_path.is_file():
        prov = json.loads(prov_path.read_text())
        held = [e for e in prov.get("episodes", []) if e.get("episode_index") in holdout]
        prov["episodes"] = [{**e, "episode_index": mapping[e["episode_index"]]}
                            for e in prov.get("episodes", []) if e.get("episode_index") in mapping]
        prov["holdout"] = {"source_dataset": src.name,
                           "source_episode_index": sorted(holdout),
                           "clips": [e.get("clip_id") for e in held]}
        (tmp / "meta/kuavo_source.json").write_text(json.dumps(prov, ensure_ascii=False, indent=2) + "\n")
    tmp.rename(dst)
    print(f"{dst}: {n} 条 {index} 帧，留出 {sorted(holdout)}")


if __name__ == "__main__":
    main()
