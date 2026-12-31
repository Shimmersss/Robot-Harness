"""仿真结果和录像按计划逐条验收，不直接解包到工作区。"""

from __future__ import annotations

import hashlib
import json
import tarfile

import numpy as np

if __package__:
    from . import protocol as p
else:
    import protocol as p


def expected(group, root="results", exts=(".npz", ".json")):
    return {
        f"{root}/{p.key(*entry)}{suffix}"
        for entry in p.group_keys(group)
        for suffix in exts
    }


def check_proof(root, group, proof):
    p.require(
        proof["phase"] == group
        and proof["protocol"] == p.digest(root / "inputs/protocol.json"),
        f"{group} 方案摘要或名称有误",
    )
    p.require(set(proof["hashes"]) == expected(group), f"{group} 文件清单不全")


def accept(root, pack, group, proof):
    """先验证完整包与每个文件的摘要，再逐项写出。"""
    check_proof(root, group, proof)
    p.require(
        pack.stat().st_size == proof["bytes"] and p.digest(pack) == proof["sha256"],
        f"{group} 封存包的大小或摘要不符",
    )
    with tarfile.open(pack, "r:") as tf:
        entries = tf.getmembers()
        p.require(
            len(entries) == len(proof["hashes"])
            and {m.name for m in entries} == set(proof["hashes"]),
            f"{group} 文件不全或重复",
        )
        for m in entries:
            p.require(m.isfile() and m.size <= 8 << 20, f"{m.name} 类型或大小异常")
            blob = tf.extractfile(m).read()
            p.require(
                hashlib.sha256(blob).hexdigest() == proof["hashes"][m.name],
                f"{m.name} 摘要不符",
            )
            if m.name.endswith(".json"):
                json.loads(blob)
        for m in entries:
            out = root / m.name
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.exists():
                p.require(
                    p.digest(out) == proof["hashes"][m.name],
                    f"拒绝覆盖已有的不同记录 {m.name}",
                )
                continue
            tmp = out.with_suffix(".incoming")
            tmp.write_bytes(tf.extractfile(m).read())
            tmp.replace(out)


def check_movie(root, key, decode=True):
    import av

    f = root / "movie" / (key + ".mp4")
    row = p.read(root / "results" / (key + ".json"))
    proof = p.read(f.with_suffix(".json"))
    for item in (
        "index",
        "scene",
        "seed",
        "steps",
        "success",
        "released",
        "movie_sha256",
    ):
        p.require(proof[item] == row[item], f"{key} 结果与录像不同 {item}")
    nt = 20 * int(row["success"])
    n = row["steps"] + nt + 1
    p.require(
        (n, nt, 20) == (proof["frames"], proof["hold"], proof["fps"]),
        key + " 录像长度不对",
    )
    p.require(
        proof["video_sha256"] == p.digest(f) and proof["size"] == f.stat().st_size,
        key + " 录像摘要有误",
    )
    distances = np.array(proof["input_distance"])
    p.require(
        distances.shape == (row["decisions"], 2) and np.isfinite(distances).all(),
        key + " 决策缩略图比对缺失",
    )
    with av.open(str(f)) as clip:
        v = clip.streams.video[0]
        v.thread_count = 1
        v.codec_context.options = {"err_detect": "explode"}
        p.require(
            (
                v.width,
                v.height,
                v.frames,
                v.average_rate,
                v.codec_context.name,
                v.codec_context.pix_fmt,
                len(clip.streams),
            )
            == (1024, 512, n, 20, "h264", "yuv420p", 1),
            key + " 编码规格异常",
        )
        if decode:
            count = 0
            for frame in clip.decode(v):
                p.require(
                    not frame.is_corrupt and frame.pts * frame.time_base * 20 == count,
                    key + " 录像损坏或时间戳不连续",
                )
                count += 1
            p.require(count == n, key + " 实际可解码帧数不符")
    return proof


def verify_footage(root, group):
    entries = [p.key(*entry) for entry in p.group_keys(group)]
    contacts = p.read(root / "saved" / f"contacts-{group}.json")
    p.require(set(contacts) == set(entries), group + " 接触记录集合不符")
    summary = {
        "clips": 0,
        "frames": 0,
        "size": 0,
        "changes": 0,
        "tail_changes": 0,
        "hashes": {},
    }
    for key in entries:
        proof = check_movie(root, key)
        touch = contacts[key]
        codes = touch["objects"]
        p.require(
            touch["states"] == proof["movie_sha256"]
            and len(codes) == proof["frames"]
            and not (set(codes) - set("0123456789abcdef")),
            key + " 接触记录不符",
        )
        summary["hashes"][key] = proof["video_sha256"]
        summary["clips"] += 1
        summary["frames"] += proof["frames"]
        summary["size"] += proof["size"]
        if proof["success"]:
            with np.load(root / "results" / (key + ".npz")) as z:
                h = z["settle"]
            bits = np.array([int(x, 16) for x in codes[-20:]])
            changed = (bits & 3) != (h[:, 1].astype(int) * 2 + h[:, 2].astype(int))
            summary["changes"] += int(changed.sum())
            summary["tail_changes"] += int(changed[-10:].sum())
    p.write(root / "saved" / f"decoded-{group}.json", summary)
    return {k: v for k, v in summary.items() if k != "hashes"}


def controls(root):
    plan = p.read(root / "inputs/protocol.json")
    p.require(plan["required"] == p.read(root / "weights-ready.json"), "模型登记不符")
    for arm in p.ARMS:
        rec = p.read(root / "proof" / f"{arm}.json")
        p.require(
            rec["model"] == arm
            and rec["checks"] == {k: True for k in plan["matched_controls"][arm]}
            and len(rec["checks"]) == 6,
            f"{arm} 旧例复现不完整",
        )
    return list(p.ARMS)


def group_results(root, group, verify=True):
    proof = p.read(root / "saved" / f"{group}.json")
    check_proof(root, group, proof)
    if verify:
        for name, sha in proof["hashes"].items():
            p.require(p.digest(root / name) == sha, f"{name} 被更改")
    for arm, scene, test, seed in p.group_keys(group):
        key = p.key(arm, scene, test, seed)
        row = p.read(root / "results" / (key + ".json"))
        p.require(
            (
                row["model"],
                row["scene"],
                row["index"],
                row["test"],
                row["seed"],
                row["group"],
            )
            == (arm, scene, scene, test, seed, group),
            key + " 元数据配对错误",
        )
        yield key, row, root / "results" / (key + ".npz")
