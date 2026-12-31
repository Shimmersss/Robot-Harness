"""核对干预轨迹与标签，合并按训练摆位分组的 LIBERO 采集结果。"""

import argparse
import hashlib
import json
from pathlib import Path
from shutil import copyfile

import numpy as np

from pipeline.libero_smol.collect import FRAMES, HZ, TASK
from pipeline.libero_smol.rollout import write_json


def audit(folder, trial, row):
    """重算每步动作来源和接管边界，训练包内第 0 帧必须对应被拒绝动作的观测。"""
    src = folder / f"source_{trial['source_index']:03d}"
    trace = json.loads((src / "trace.json").read_text())
    student, teacher = trace["student"], trace["teacher"]
    requests = trace["requests"]
    start = trial["teacher_start"]
    if (trial != trace["trial"] or not student or len(student) != trial["student_steps"]
            or len(teacher) != trial["teacher_steps"] or len(student)+len(teacher) != trial["steps"]
            or len(requests) != trial["requests"] or not (src / "rollout.mp4").stat().st_size):
        raise ValueError("轨迹长度、录像或元数据异常")
    expected_queries = list(range(0, len(student) + int(start is not None), 32))
    if [q["step"] for q in requests] != expected_queries:
        raise ValueError("模型查询时机与学生前缀不符")
    predicted = np.clip(np.concatenate([q["prediction"] for q in requests]), -1., 1.)
    if not np.array_equal(predicted[:len(student)], [s["action"] for s in student]):
        raise ValueError("接管前执行的动作与模型预测不符")
    if start is None:
        if teacher or row is not None or trial["success"] != student[-1]["success"]:
            raise ValueError("自主回合不得混入教师训练包")
        return
    last = trace["checks"][-1]
    if (start != len(student) or start != last["step"] or last["reason"] != trial["reason"]
            or not np.array_equal(last["proposed"], predicted[start])
            or any(s["success"] for s in student)):
        raise ValueError("接管时刻和被拒绝动作不对应")
    if (len(teacher) >= 10 and all(r["success"] for r in teacher[-10:])) != trial["success"]:
        raise ValueError("接管成功标记与最后十步不符")
    if not trial["success"]:
        if row is not None:
            raise ValueError("失败干预不应进入训练")
        return
    if row is None or any(row[k] != v for k, v in trial.items()):
        raise ValueError("成功干预缺失或元数据不符")
    n = min(FRAMES, len(teacher))
    path = folder / f"ep_{row['index']:03d}.npz"
    if (path.name != row["filename"] or hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]
            or n != row["valid_actions"] or row["split"] != "train"):
        raise ValueError("接管包文件或长度不符")
    with np.load(path, allow_pickle=False) as z:
        if (not np.array_equal(z["action_valid"], np.arange(FRAMES) < n)
                or not np.array_equal(z["state"][0], last["state"])
                or not np.allclose(z["state"][1:n, :3], [s["tcp_after"] for s in teacher[:n-1]],
                                   rtol=0, atol=1e-7)
                or not np.array_equal(z["action"][:n], [s["command"] for s in teacher[:n]])
                or not all(t["applied"] == t["command"] for t in teacher)):
            raise ValueError("接管前观测、状态、动作或填充掩码异常")


def merge(parts, output):
    trials, episodes = {}, []
    for folder in parts:
        meta = json.loads((folder / "summary.json").read_text())
        if [meta[k] for k in ("task", "frames", "hz", "seed", "samples")] != [TASK, FRAMES, HZ, 42, 4]:
            raise ValueError("场景或采样设置不符")
        rows = {r["source_index"]: r for r in meta["episodes"]}
        if len(rows) != len(meta["episodes"]):
            raise ValueError("训练包来源重复")
        for trial in meta["trials"]:
            i = trial["source_index"]
            if type(i) is not int or not 0 <= i < 32 or i in trials:
                raise ValueError("训练初态重复或越界")
            row = rows.pop(i, None)
            audit(folder, trial, row)
            trials[i] = (folder, trial, row)
        if rows:
            raise ValueError("存在来源不明的训练包")
    if sorted(trials) != list(range(32)):
        raise ValueError("需覆盖全部 32 个训练摆位")
    output.mkdir(parents=True)
    for i, (folder, trial, row) in sorted(trials.items()):
        source = f"source_{i:03d}"
        (output / source).mkdir()
        for f in ("trace.json", "rollout.mp4"):
            copyfile(folder / source / f, output / source / f)
        if row:
            index = len(episodes)
            name = f"ep_{index:03d}.npz"
            copyfile(folder / row["filename"], output / name)
            episodes.append({**row, "filename": name, "index": index})
    write_json(output / "summary.json", dict(task=TASK, hz=HZ, frames=FRAMES, seed=42, samples=4,
                                             trials=[trials[i][1] for i in sorted(trials)], episodes=episodes))
    print("审核通过", len(trials), "回合。采用", len(episodes), "条恢复，",
          sum(r["valid_actions"] for r in episodes), "个有效动作")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("parts", type=Path, nargs="+")
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    merge(args.parts, args.out)


if __name__ == "__main__":
    main()
