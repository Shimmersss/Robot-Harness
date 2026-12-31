"""从已审阅的上一轮材料产生核验清单，发给仿真进程前固定口径。"""

import argparse
from pathlib import Path
import numpy as np

if __package__:
    from . import protocol as p
else:
    import protocol as p


def register(previous, root):
    base = root / "inputs"
    d = np.load(base / "scenes.npz")
    q = d["scenes"]
    reference = d["reference"]
    p.require(q.shape == (48, 2, 110) and reference.shape == (50, 110), "场景数改变")
    rows = p.read(base / "scenes.json")
    for k, row in enumerate(rows):
        a, b = q[k]
        spec = p.plan(k + 1)
        # 各平台向量化乘加可能在末位舍入不同。最终实际施加的数值由状态文件逐字节固定。
        np.testing.assert_allclose(spec["delta_m"], row["delta_m"], rtol=0, atol=1e-15)
        spec["delta_m"] = row["delta_m"]
        p.require(
            row == dict(**spec, native=p.fingerprint(a), far=p.fingerprint(b)),
            "场景编号或采样范围不符",
        )
        np.testing.assert_array_equal(b, p.shifted(a, row["delta_m"]))
    p.require(len(set(map(p.fingerprint, q.reshape(-1, 110)))) == 96, "存在重复状态")
    training = np.array(
        [i["start"] for i in p.read(previous / "results/data/manifest.json")]
    )[:, :, :2].reshape(-1, 4)
    test = [p.objects(reference)]
    for wheel, ids, scales in [
        (97621, 8, [0.017, 0.009, 0.032, 0.017]),
        (703159, 14, [0.017, 0.009, 0.032, 0.017]),
        ((704231, 1), 14, [0.015, 0.008, 0.03, 0.016]),
        ((704231, 2), 14, [0.015, 0.008, 0.03, 0.016]),
    ]:
        for i in range(36, 36 + ids):
            base_seed = [wheel] if isinstance(wheel, int) else list(wheel)
            offset = np.random.default_rng(base_seed + [i]).uniform(-1, 1, 4) * scales
            test.append(p.objects(reference[i : i + 1]) + offset)
    held = np.vstack(test)
    new = p.objects(q).reshape(-1, 4)

    def nearest(old):
        return np.min(np.linalg.norm(new[:, None] - old, axis=2), axis=1) * 1000

    train_dist, other_dist = nearest(training), nearest(held)
    p.require(min(train_dist.min(), other_dist.min()) > 0.01, "与历史位置重合")
    low, high = training.min(0), training.max(0)
    outside = (new < low) | (new > high)
    p.require(
        not outside[0::2].any() and outside[1::2].any(1).all(),
        "远移未超出示范的坐标范围",
    )
    required = {}
    for name in ["data", "full", *p.ARMS]:
        hashes = p.read(previous / "saved" / (name + ".json"))["hashes"]
        for file in (
            ["stats.json"]
            if name == "data"
            else ["settings.json", "weights.json", "policy.safetensors"]
        ):
            path = f"results/{name}/{file}"
            sha = hashes[path]
            if file != "policy.safetensors":
                p.require(p.digest(previous / path) == sha, "归档元数据改变")
            else:
                p.require(
                    p.read(previous / f"results/{name}/weights.json")["sha256"] == sha,
                    "权重摘要不符",
                )
            required[path] = sha
    old_obs = sorted(
        {
            r["initial_hash"]
            for r in p.read(previous / "results/test_full/episodes.json")
        }
    )
    controls = {}
    for arm in p.ARMS:
        path = previous / f"results/test_{arm}/original/042.npz"
        saved = p.read(previous / f"saved/test_{arm}.json")["hashes"]
        p.require(
            p.digest(path) == saved[str(path.relative_to(previous))], "重放对照损坏"
        )
        with np.load(path) as z:
            controls[arm] = {
                k: p.fingerprint(z[k])
                for k in (
                    "actions",
                    "positions",
                    "mjstate",
                    "settle",
                    "means",
                    "frames",
                )
            }
    plan = dict(
        archive=p.ARCHIVE,
        review=p.REVIEW,
        required=required,
        task=p.TASK,
        arms=p.ARMS,
        seeds=p.SEEDS,
        scene_count=len(p.SCENES),
        conditions=p.CONDITIONS,
        control=p.CONTROL,
        master_state=p.digest(base / "scenes.npz"),
        master_plan=p.digest(base / "scenes.json"),
        matched_controls=controls,
        previous_obs=old_obs,
        training_bounds=[low.tolist(), high.tolist()],
        training_n=len(training),
        other_n=len(held),
        nearest_training_mm=train_dist.reshape(-1, 2).tolist(),
        nearest_prior_mm=other_dist.reshape(-1, 2).tolist(),
        measure="按上一轮定义，首次命中后保持 20 步，末 10 步均满足成功条件且碰篮子、未碰夹爪。主指标为两条件和五种子等权的场景平均稳定放手率。另列全部未碰桌面的敏感性结果。",
        inference="以场景为单位配对，保留同一场景的双条件与五种子。分三种移动类型整组重抽 50000 次，给出百分位 95% 区间。三项主比较按场景交换正负号，双侧精确检验，Holm 校正。另报逐种子及每种移动类型。",
        training="冻结已训练权重。无接管、探索和参数更新。每个场景两种摆位共用五条噪声序列。使用七轴标称起姿加独立 0.02 弧度标准差的高斯偏移。",
    )
    p.write(base / "protocol.json", plan)
    print(
        "方案",
        p.digest(base / "protocol.json"),
        "配对数量",
        len(new) * len(p.SEEDS),
        "距历史最小值 mm",
        round(float(train_dist.min()), 3),
        round(float(other_dist.min()), 3),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("prior", type=Path)
    ap.add_argument("root", type=Path)
    opts = ap.parse_args()
    register(opts.prior, opts.root)
