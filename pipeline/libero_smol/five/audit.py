"""在本机核对五组真实回合、视频和训练分组。"""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

import numpy as np


def read(path):
    return json.loads(path.read_text())


def verify_inputs(root, group):
    settings = read(root/group/"settings.json")
    assert settings["steps"] == 1200 and settings["batch"] == 12 and settings["seed"] == 42
    stats = read(root/group/"stats.json")
    if group == "A":
        assert stats["ids"]["train"] == list(range(32))
        return
    m = read(root/group/"manifest.json")
    n = {"B": 32, "C": 200, "D": 200, "E": 1000}[group]
    assert len(m) == len({r["video_hash"] for r in m}) == n
    assert sum(r["valid"] for r in m) == stats["valid"]
    for i, row in enumerate(m):
        assert row["index"] == i and row["source"] < 32 and row["template"] < 32
        assert row["success"] and row["stable"] and row["peak"] > .1
        if row["kind"] in ("drop", "miss"):
            assert "retry" in row["events"] and row["attempts"] == 2
        if row["kind"] == "offset":
            assert "correction" in row["events"]
        if row["kind"] == "lag":
            before, after = row["lag_errors"]
            assert before > .08 and after < .035
    if group == "C":
        assert all(r["kind"] == "clean" for r in m)
    if group == "D":
        c = read(root/"C"/"manifest.json")
        assert all(d["start"] == r["start"] and d["params"] == r["params"]
                   for d, r in zip(m, c, strict=True))
        assert sum(d["video_hash"] == r["video_hash"] for d, r in zip(m, c, strict=True)) == 100
    if group == "E":
        assert m[:200] == read(root/"D"/"manifest.json")
    with np.load(root/group/"sampling.npz", allow_pickle=False) as d:
        plan = d["plan"]
        assert plan.shape == (1200, 12, 2)
        assert set(plan[:, :, 0].ravel()) <= set(range(n))
        print(group, "抽样覆盖", len(set(plan[:, :, 0].ravel())), "种类", Counter(r["kind"] for r in m))


def check(path, row, test):
    tr = read(path/"trace.json")
    steps = tr["steps"]
    req = tr["requests"]
    assert row == read(path/"result.json")
    assert len(steps) == row["steps"] <= 240
    assert len(req) == row["requests"] and [r["step"] for r in req] == list(range(0, len(steps), 32))
    assert all(r["predicted"] == 32 for r in req)
    assert all(r["state"] == steps[r["step"]-1]["state_after"] for r in req[1:])
    assert not any(s["success"] for s in steps[:-1]) and steps[-1]["success"] == row["success"]
    a = np.array([s["action"] for s in steps])
    assert np.array_equal(a, np.clip([s["predicted"] for s in steps], -1., 1.))
    if test == "lag":
        a[103:118, 1] *= .55
    assert np.array_equal(a, read(path/"applied.json"))
    end = steps[-1]
    assert np.isclose(np.linalg.norm(np.subtract(end["object"][:2], end["basket"][:2])),
                      row["final_xy_error_m"])
    output = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                      "stream=nb_frames,width,height,r_frame_rate", "-of", "json",
                                      str(path/"rollout.mp4")])
    stream, = json.loads(output)["streams"]
    assert (stream["width"], stream["height"], stream["r_frame_rate"], int(stream["nb_frames"])) == (
        512, 256, "20/1", len(steps)+1)
    # steps[0] 是执行各模型第一个动作后的状态。配对只比动作前的输入与场景设置。
    return req[0]["state"], row["offsets"]


def audit(root, groups, verify=verify_inputs):
    initial = {}
    count = samples = predictions = 0
    for group in groups:
        verify(root, group)
        for test in ("original", "shift", "lag"):
            folder = root/"score"/group/test
            summary = read(folder/"summary.json")
            rows = summary["episodes"]
            assert [r["index"] for r in rows] == list(range(36, 50 if test == "original" else 44))
            assert summary["completed"] == len(rows)
            assert summary["successes"] == sum(row["success"] for row in rows)
            for row in rows:
                i = row["index"]
                key = test == "original", i
                start = row["initial_hash"], check(folder/f"ep_{i:03d}", row, test)
                assert initial.setdefault(key, start) == start
                if test == "lag":
                    normal = read(folder.parent/"shift"/f"ep_{i:03d}"/"applied.json")
                    perturbed = read(folder/f"ep_{i:03d}"/"applied.json")
                    assert normal[:103] == perturbed[:103]
                count += 1
                samples += row["steps"]
                predictions += row["requests"]
            print(group, test, summary["successes"], len(rows), "抬升", sum(r["max_lift_m"] > .1 for r in rows))
    print("核验回合、动作和请求", count, samples, predictions)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--groups", default="ABCDE")
    args = cli.parse_args()
    audit(args.root, args.groups)
