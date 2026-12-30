"""用保存的物理状态补算每一帧的接触对象。无动作执行，保持期指标仍用原记录。"""

import hashlib
import json
from pathlib import Path
import sys

import numpy as np


def bit(name):
    if name and name.startswith("gripper0_"):
        return 1
    if name == "basket_1_main":
        return 2
    if name == "floor":
        return 4
    return 8


def inspect(sim, sample):
    """在控制步终点重新做前向计算，标出与目标物体配对的接触约束。"""
    m, d = sim.model, sim.data
    target = m.body_name2id("cream_cheese_1_main")
    body = np.asarray(m.geom_bodyid).tolist()
    kinds = [bit(m.body_id2name(j)) for j in range(m.nbody)]
    with np.load(sample) as z:
        states, hold = z["mjstate"], z["settle"]
        if list(z["nq_nv"]) != [m.nq, m.nv]:
            raise ValueError("仿真模型维度不符")
    pin = hashlib.sha256(states.tobytes()).hexdigest()
    row = json.loads(sample.with_suffix(".json").read_text())
    if pin != row["movie_sha256"] or len(states) != 1 + row["steps"] + len(hold):
        raise ValueError("仿真记录或长度错误")
    values = []
    for state in states:
        sim.set_state_from_flattened(state)
        sim.forward()
        if not np.array_equal(sim.get_state().flatten(), state):
            raise ValueError("恢复的状态与录像不一致")
        mask = 0
        for j in range(d.ncon):
            c = d.contact[j]
            if c.efc_address < 0:
                continue
            left, right = body[c.geom1], body[c.geom2]
            if left == target:
                mask |= kinds[right]
            elif right == target:
                mask |= kinds[left]
        values.append(format(mask, "x"))
    return {"states": pin, "objects": "".join(values)}


def compare_hold(values, hold):
    if not len(hold):
        return 0, 0
    if hold.shape != (20, 3):
        raise ValueError("要求保持 20 步")
    contacts = np.array([int(x, 16) for x in values[-20:]])
    recorded = hold[:, 1].astype(int) * 2 + hold[:, 2].astype(int)
    changed = (contacts & 3) != recorded
    return int(changed.sum()), int(changed[-10:].sum())


def assemble(root, records):
    """从仿真机输出构建便携文件。调试信息不写入报告。"""
    clips = {}
    for line in records:
        if line.startswith("CONTACT "):
            k, rec = json.loads(line[8:])
            if k in clips:
                raise ValueError("同一回合有重复记录")
            clips[k] = rec
    groups = sorted(
        p.stem
        for p in (root / "saved").glob("*.ok")
        if p.stem == "examples" or p.stem.startswith("test_")
    )
    keys = {
        f.relative_to(root / "results").with_suffix("").as_posix()
        for group in groups
        for f in (root / "results" / group).rglob("*.npz")
    }
    if not keys or set(clips) != keys:
        raise ValueError("回合不全或包含无关记录")
    frames = held = total = tail = 0
    for k, rec in clips.items():
        with np.load(root / "results" / (k + ".npz")) as z:
            q, hold = z["mjstate"], z["settle"]
        v = rec["objects"]
        if rec["states"] != hashlib.sha256(q.tobytes()).hexdigest() or len(v) != len(q):
            raise ValueError("帧与仿真状态不匹配")
        frames += len(q)
        held += len(hold)
        n, end = compare_hold(v, hold)
        total += n
        tail += end
    summary = dict(
        clips=len(keys),
        frames=frames,
        hold_frames=held,
        hold_changes=total,
        last10_changes=tail,
    )
    output = root / "contacts.json"
    tmp = output.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(dict(summary=summary, clips=clips), sort_keys=True, indent=1)
    )
    tmp.replace(output)
    return summary


def attach(root, recordings, proofs, final):
    """将重绘时刻的接触映射附到回放。正式成败判定始终使用原始记录。"""
    path = root / "contacts.json"
    if not path.exists():
        return None
    summary = json.loads(path.read_text())
    clips = summary["clips"]
    if final and set(clips) != set(proofs):
        raise ValueError("逐帧接触记录与影片清单不匹配")
    count = held = total = tail = 0
    for record in recordings:
        name = str(Path(record["src"]).relative_to("movie").with_suffix(""))
        if name not in clips:
            continue
        data = clips[name]
        v = data["objects"]
        if (
            data["states"] != proofs[name]["movie_sha256"]
            or len(v) != record["end"] + 1
            or set(v) - set("0123456789abcdef")
        ):
            raise ValueError("物理状态和接触序列不匹配")
        record["contacts"] = v
        count += len(v)
        held += len(record["hold"])
        n, end = compare_hold(v, np.asarray(record["hold"]))
        total += n
        tail += end
    if final and summary["summary"] != {
        "clips": len(clips),
        "frames": count,
        "hold_frames": held,
        "hold_changes": total,
        "last10_changes": tail,
    }:
        raise ValueError("保持期接触复核不符")
    return summary["summary"]


def main(groups):
    from movie import world

    env = world()
    try:
        for group in groups:
            src = Path("inputs") / group
            for file in sorted(src.rglob("*.npz")):
                key = str(file.relative_to("inputs").with_suffix(""))
                record = inspect(env.sim, file)
                print("CONTACT", json.dumps([key, record]), flush=True)
    finally:
        env.close()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--merge"]:
        print(assemble(Path(sys.argv[2]), sys.stdin))
    else:
        main(sys.argv[1:])
