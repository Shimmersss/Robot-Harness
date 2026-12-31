"""从同一方案的连续归档中恢复回合与录像清单，不对已封存场景重新推理。"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import sys
import tarfile
from concurrent.futures import ThreadPoolExecutor

if __package__:
    from . import ingest, protocol as p
    from ..full_rl import vault
else:
    import ingest
    import protocol as p
    import vault


def restore_media(root, cloud, group):
    """先验收元数据。旧录像另行回读，不占用新回合的仿真时间。"""
    saved = root / "saved"
    meta = saved / f"study-{group}.json"
    vault.stage(cloud / f"study/checks/{group}.json", meta)
    checks = p.read(meta)
    items = [p.key(*tags) for tags in p.group_keys(group)]
    pack = f"saved/media-{group}.tar"
    files = {f"study/saved/{key}-{group}.json" for key in ("decoded", "contacts")}
    p.require(
        set(checks) == {pack} | files | {f"study/movie/{k}.mp4" for k in items},
        group + " 旧视频清单不一致",
    )
    for name in files | {pack}:
        dest = root / name.removeprefix("study/")
        p.require(
            vault.stage(cloud / name, dest) == checks[name],
            group + " 旧录像元数据摘要不符",
        )
    decoded = p.read(saved / f"decoded-{group}.json")
    with tarfile.open(root / pack, "r:") as tf:
        entries = tf.getmembers()
        p.require(
            [m.name for m in entries] == ["movie/" + k + ".json" for k in items]
            and all(m.isfile() and m.size < 1 << 18 for m in entries),
            group + " 录像元数据条目异常",
        )
        for entry, k in zip(entries, items, strict=True):
            blob = tf.extractfile(entry).read()
            record = json.loads(blob)
            row = p.read(root / f"results/{k}.json")
            p.require(
                record["movie_sha256"] == row["movie_sha256"]
                and record["video_sha256"]
                == checks[f"study/movie/{k}.mp4"]
                == decoded["hashes"][k],
                k + " 录像关联核对失败",
            )
            out = root / entry.name
            out.parent.mkdir(exist_ok=True, parents=True)
            out.write_bytes(blob)
    return p.digest(meta)


def recover_group(root, cloud, group):
    receipt = Path("saved") / (group + ".json")
    proof = p.read(cloud / receipt)
    ingest.check_proof(root, group, proof)
    pack = receipt.with_suffix(".tar")
    p.require(
        vault.stage(cloud / pack, root / pack) == proof["sha256"],
        group + " 原始包读取失败",
    )
    vault.stage(cloud / receipt, root / receipt)
    ingest.accept(root, root / pack, group, proof)
    return p.digest(root / receipt)


def archived(root):
    index = root / "restored.json"
    if not index.is_file():
        return []
    info = p.read(index)
    groups = info["groups"]
    p.require(
        info["protocol"] == p.digest(root / "inputs/protocol.json")
        and groups == list(p.pack_order())[: len(groups)],
        "恢复记录与本次方案不符",
    )
    return groups


def final_rows(events):
    """评测中途被杀后，整包会重跑并重新记一条 opening，此前该包的回合作废。"""
    rows = []
    for e in events:
        if e["event"] == "opening":
            rows = [r for r in rows if r["group"] != e["group"]]
        elif e["event"] == "row":
            rows.append(e)
    return rows


def pick_log(cloud, groups):
    """通常用云端总日志。总日志比收据落后时，改用最后一份收据登记的副本。"""
    log = cloud / "progress.jsonl"
    if not groups:
        return log
    saved = log.read_bytes() if log.is_file() else b""
    rows = final_rows(json.loads(v) for v in saved.splitlines())
    if len(rows) >= sum(1 for g in groups for _ in p.group_keys(g)):
        return log
    sha = p.read(cloud / f"saved/{groups[-1]}.json").get("log")
    p.require(sha is not None, "日志和已封存的批次不同，收据也没有登记日志副本")
    copy = cloud / p.log_copy(groups[-1])
    p.require(copy.is_file() and p.digest(copy) == sha, "日志副本缺失或摘要不符")
    # 日志只会追加。总日志不是副本的开头，就说明来自另一次运行。
    p.require(copy.read_bytes().startswith(saved), "日志副本与云端总日志不是同一份记录")
    return copy


def run(root, cloud):
    p.require(
        p.digest(root / "inputs/protocol.json")
        == p.digest(cloud / "inputs/protocol.json"),
        "方案不符",
    )
    baseline = root / "baseline"
    base = {}
    if (baseline / "verified.json").is_file():
        previous = p.read(baseline / "verified.json")
        for name, sha in previous["sha256"].items():
            p.require(p.digest(baseline / name) == sha, "之前核对的文件发生变化")
        with (baseline / "episodes.csv").open(encoding="utf-8-sig", newline="") as f:
            base = {e["key"]: e for e in csv.DictReader(f)}
        p.require(len(base) == previous["saved"], "旧表格不全")
    raw = {}
    videos = {}
    prefix = []
    for name in p.pack_order():
        if (cloud / f"saved/{name}.json").is_file():
            prefix.append(name)
    p.require(
        prefix == list(p.pack_order())[: len(prefix)] and len(prefix) * 40 >= len(base),
        "归档存在缺批，保留原记录",
    )
    log = pick_log(cloud, prefix)
    events = [json.loads(v) for v in log.read_text().splitlines()]
    rows = final_rows(events)
    planned = [p.key(*tags) for g in prefix for tags in p.group_keys(g)]
    p.require(
        [x["key"] for x in rows] == planned and set(base) <= set(planned),
        "日志和已封存的批次不同",
    )
    p.require(
        events[0]["protocol"] == p.digest(root / "inputs/protocol.json"),
        "发现其他实验日志",
    )
    local = root / "progress.jsonl"
    if local.exists():
        # 同一台实例原地重启时，本地日志会比云端多出未封存的部分，保留不动。
        p.require(
            local.read_bytes().startswith(log.read_bytes()),
            "临时目录存在另一份进度，拒绝覆盖",
        )
    else:
        vault.stage(log, local)
    for name in prefix:
        raw[name] = recover_group(root, cloud, name)
        if (cloud / f"study/checks/{name}.json").is_file():
            videos[name] = restore_media(root, cloud, name)
        print("已恢复", name, "录像元数据", name in videos, flush=True)
    for key, row in zip(planned, rows, strict=True):
        original = p.read(root / f"results/{key}.json")
        p.require(
            (row["n"], row["hit"], row["release"])
            == (original["steps"], original["success"], original["released"]),
            key + " 旧日志与回合不符",
        )
        if key in base:
            b = base[key]
            p.require(
                int(b["released"]) == row["release"]
                and b["movie_sha256"] == original["movie_sha256"]
                and b["init_hash"] == original["initial_hash"],
                key + " 历史表格与恢复状态不符",
            )
            p.require(
                original["group"] in videos
                and b["video_sha256"]
                == p.read(root / f"movie/{key}.json")["video_sha256"],
                key + " 旧视频与已验证表格不同",
            )
    info = dict(
        protocol=p.digest(root / "inputs/protocol.json"),
        groups=prefix,
        raw=raw,
        videos=videos,
        rows=len(planned),
        log_sha256=p.digest(log),
    )
    # 全部核对通过后才补齐云端总日志。
    vault.stage(log, cloud / "progress.jsonl")
    target = root / "restored.json"
    p.write(target, info)
    if prefix:
        history = cloud / "resumes" / f"{len(planned):04d}"
        vault.stage(target, history / target.name)
        vault.stage(log, history / "progress.jsonl")
    print("跨实例恢复完成", len(planned), "录像清单", len(videos), flush=True)


def fetch_movies(root, cloud):
    info = p.read(root / "restored.json")

    def one(key):
        file = Path("movie") / (key + ".mp4")
        meta = p.read((root / file).with_suffix(".json"))
        p.require(
            vault.stage(cloud / "study" / file, root / file) == meta["video_sha256"]
            and (root / file).stat().st_size == meta["size"],
            key + " 云盘原片不符",
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        for group in archived(root):
            if group not in info["videos"]:
                continue
            list(pool.map(one, (p.key(*t) for t in p.group_keys(group))))
            (root / "saved" / f"{group}.movies-ready").touch()
            print("录像原片已回读", group, flush=True)


if __name__ == "__main__":
    p.require(os.path.ismount("/content/drive"), "请挂载已授权的私有云盘")
    (fetch_movies if sys.argv[1:] == ["movies"] else run)(Path("."), Path("vault"))
