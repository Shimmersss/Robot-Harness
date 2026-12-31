"""从逐步记录复算成功、放手、优势、配对差异和训练范围。不读模型输出日志里的结论。"""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import numpy as np

if __package__:
    from . import calibration
else:
    import calibration

SCOPES = ("head", "lora", "full")
METHODS = ("ppo", "recap")
BRANCHES = tuple(f"{m}_{s}" for m in METHODS for s in SCOPES)
PRIMARY = ("head", "full", *BRANCHES)
NAMES = (*PRIMARY, *calibration.ARMS)
CONDITIONS = {
    "original": range(36, 50),
    "shift": range(36, 44),
    "lag": range(36, 44),
    "fresh": range(36, 50),
}


def read(p):
    return json.loads(p.read_text())


def lines(p):
    return [json.loads(line) for line in p.read_text().splitlines() if line]


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def require(test, msg):
    if not test:
        raise ValueError(msg)


def check_archives(folder):
    """逐文件对照云端阶段清单。大权重只比对云端回读摘要和训练时的摘要。"""
    counts = dict(archives=0, files=0, weights=0, bytes=0)
    stages = (
        "data",
        "cameras",
        "precheck",
        "examples",
        "probe",
        "experience",
        "value",
        "calibration",
        *NAMES,
        *("test_" + k for k in NAMES),
    )
    for stage in stages:
        proof = read(folder / "saved" / (stage + ".json"))
        if stage not in ("data", "cameras", "precheck"):
            require(
                proof["stage"] == stage
                and (folder / "saved" / (stage + ".ok")).exists(),
                "缺少已校验的阶段记录 " + stage,
            )
        counts["archives"] += 1
        for name, expected in proof["hashes"].items():
            p = Path(name)
            require(
                p.parts[:2] == ("results", stage) and ".." not in p.parts,
                "归档内路径异常",
            )
            path = folder / p
            if path.suffix == ".safetensors":
                meta = read(path.with_name("weights.json"))
                require(
                    expected == meta["sha256"] and stage in NAMES, "权重与云盘摘要不符"
                )
                counts["weights"] += 1
            else:
                require(sha(path) == expected, "文件与云端摘要不一致 " + name)
                counts["files"] += 1
                counts["bytes"] += path.stat().st_size
    require(counts["weights"] == len(NAMES), "归档策略数量错误")
    return counts


def pair(a, b):
    if not a or len(a) != len(b):
        raise ValueError("配对不完整")
    n = len(a)
    plus = sum(not x and y for x, y in zip(a, b, strict=True))
    minus = sum(x and not y for x, y in zip(a, b, strict=True))
    discord = plus + minus
    p = min(
        1.0,
        2
        * sum(math.comb(discord, k) for k in range(min(plus, minus) + 1))
        / 2**discord,
    )
    # 对 n 个配对差值做 n 次有放回抽样。卷积枚举所有均值，不引入蒙特卡洛误差。
    prob = np.array([minus, n - discord, plus], dtype=float) / n
    dist = np.ones(1)
    for _ in a:
        dist = np.convolve(dist, prob)
    low, high = np.searchsorted(dist.cumsum(), [0.025, 0.975]) - n
    return dict(
        n=n,
        a=sum(a),
        b=sum(b),
        gains=plus,
        losses=minus,
        pp=(plus - minus) * 100 / n,
        interval=[float(low) * 100 / n, float(high) * 100 / n],
        p=p,
    )


def check_supervised_pair(root):
    """核对两种监督微调起点、抽样序列和每次开环验证窗口。"""
    configs = [read(root / arm / "settings.json") for arm in ("head", "full")]
    h, f = configs
    differences = {k for k in h.keys() | f.keys() if h.get(k) != f.get(k)}
    require(
        differences == {"mode", "trainable", "peak_lr"}
        and h["mode"] == "head"
        and f["mode"] == "full"
        and all(h["peak_lr"][k] == f["peak_lr"][k] for k in ("expert", "projection")),
        "监督对照出现未计划的配置差异",
    )
    with np.load(root / "data/sampling.npz") as draw:
        require(
            hashlib.sha256(draw["plan"].tobytes()).hexdigest() == h["plan"],
            "监督训练与抽样清单不符",
        )
    with np.load(root / "full/eval-0.npz") as ref:
        for arm in ("head", "full"):
            for step in (0, 400, 800, 1200):
                with np.load(root / arm / f"eval-{step}.npz") as sample:
                    for k in ("episode", "start", "truth"):
                        require(np.array_equal(ref[k], sample[k]), "监督验证窗口不符")
                    if step == 0:
                        require(
                            np.array_equal(ref["pred"], sample["pred"]),
                            "监督起点预测不同",
                        )
        return dict(same_initial_predictions=True, windows=len(ref["start"]), checks=8)


def check_training(root, name, base):
    path = root / name
    cfg = read(path / "settings.json")
    grad = read(path / "grad-1.json")
    changes = read(path / "change.json")["groups"]
    allowed = cfg.get("trainable", cfg.get("updated"))
    scope = cfg.get("scope", cfg.get("mode"))
    require(sum(r["total"] for r in changes.values()) == cfg["total"], "模型规模不匹配")
    require(
        sum(r.get("enabled", 0) for r in changes.values()) == allowed, "解冻数量不一致"
    )
    require(
        sum(r.get("enabled", 0) for r in grad["groups"].values()) == allowed,
        "梯度参数范围错误",
    )
    for k, r in changes.items():
        enabled = bool(r.get("enabled"))
        require(
            enabled == (r.get("changed_scalars", 0) > 0) == (r["change_l2"] > 0),
            f"{name} 权重不匹配 {k}",
        )
        require(enabled == (grad["groups"][k]["grad_l2"] > 0), f"{name} 梯度错误 {k}")
        if scope == "head":
            require(enabled == (k in ("projection", "expert")), "动作头配置不匹配")
        if scope == "full":
            require(r["total"] == r["enabled"], "全量策略冻结了参数")
    if scope == "head":
        require(allowed == 99880992, "动作头大小不符")
    if scope == "full":
        require(allowed == 450046176, "全量大小不符")
    if scope == "lora":
        require(
            cfg["rank"] == 8
            and cfg["alpha"] == 16
            and allowed == cfg["total"] - 450046176,
            "低秩配置不符",
        )
    weight = read(path / "weights.json")
    if (path / "policy.safetensors").exists():
        require(sha(path / "policy.safetensors") == weight["sha256"], "权重摘要不一致")
    if name in BRANCHES or name in calibration.ARMS:
        secondary = name in calibration.ARMS
        require(
            cfg["base"] == base
            and name == cfg.get("variant", cfg["method"]) + "_" + scope,
            "强化学习起点或配置不符",
        )
        if cfg["method"] == "recap":
            source = "calibration" if secondary else "value"
            for key, f in [("labels", "labeled.npz"), ("plan", "schedule.npz")]:
                require(cfg[key] == sha(root / source / f), "RECAP 共用样本不一致")
            require(cfg["dropout"] == (0.30 if secondary else 0.10), "省略率不符")
            if secondary:
                prior = read(root / ("recap_" + scope) / "settings.json")
                excluded = {"variant", "quantile", "labels", "plan", "dropout"}
                same = all(
                    cfg.get(k) == prior.get(k)
                    for k in (set(cfg) | set(prior)) - excluded
                )
                require(same and cfg["quantile"] == 0.60, "两套训练配置出现非计划差异")
            require(lines(path / "progress.jsonl")[-1]["step"] == 128, "强化学习未完成")
    else:
        require(
            cfg["steps"] == 1200 and cfg["batch"] == 12 and cfg["weights"] == "float32",
            "监督计划不符",
        )
        evals = [r for r in lines(path / "metrics.jsonl") if "validation" in r]
        require([r["step"] for r in evals] == [0, 400, 800, 1200], "验证次数不完整")
        std = np.asarray(read(root / "data/stats.json")["action"]["std"])
        for r in evals:
            with np.load(path / f"eval-{r['step']}.npz") as z:
                require(
                    z["pred"].shape == z["truth"].shape == (64, 32, 7), "开环窗口错误"
                )
                x = np.abs(z["pred"] - z["truth"])
                v = r["validation"]
                np.testing.assert_allclose(
                    [
                        (x / std).mean(),
                        x[:, :, :3].mean(),
                        ((z["pred"][:, :, 6] > 0) == (z["truth"][:, :, 6] > 0)).mean(),
                    ],
                    [v["standardized_mae"], v["xyz_mae"], v["grip_sign"]],
                    atol=1e-7,
                )
    return dict(
        allowed=allowed,
        active=sum(r.get("gradient_tensors_numel", 0) for r in grad["groups"].values()),
        actual=sum(r.get("changed_scalars", 0) for r in changes.values()),
        weight=weight["sha256"],
    )


def check_episode(prefix, st, training=False):
    info = read(prefix.with_suffix(".json"))
    n = info["steps"]
    require(
        1 <= n <= 240 and info["split"] == ("train" if training else "test"),
        "步数或分组错误",
    )
    require(
        info["index"] in (range(32) if training else CONDITIONS[info["test"]]),
        "初态污染",
    )
    require(info["k"] == (1 if training else 4), "流采样数不符")
    if not training:
        require(info["seed"] == 42, "推理种子不符")
    layout = info["test"]
    if layout == "original":
        offset = np.zeros((2, 2))
    else:
        require(not training and layout in ("fresh", "shift", "lag"), "摆位设置不符")
        rng = np.random.default_rng(
            [703159 if layout == "fresh" else 97621, info["index"]]
        )
        offset = rng.uniform(-1, 1, (2, 2)) * [[0.017, 0.009], [0.032, 0.017]]
    require(np.array_equal(info["offset"], offset), "摆位扰动量与固定种子不符")
    with np.load(prefix.with_suffix(".npz"), allow_pickle=False) as t:
        starts = np.arange(0, n, 32)
        require(
            np.array_equal(t["starts"], starts) and info["decisions"] == len(starts),
            "重规划时刻不符",
        )
        if not training:
            require(np.array_equal(t["means"], t["samples"]), "评测出现探索噪声")
        cmd = (t["samples"] * st["std"] + st["mean"]).reshape(-1, 7)[:n].clip(-1, 1)
        observed = t["actions"]
        require(
            observed.shape == (n, 7)
            and np.isfinite(observed).all()
            and np.max(np.abs(observed)) <= 1,
            "动作越界",
        )
        np.testing.assert_allclose(cmd, observed, atol=5e-7, rtol=1e-6)
        actual = observed.astype(np.float64)
        if info["test"] == "lag":
            actual[103:118, 1] *= 0.55
        require(np.array_equal(t["applied"], actual), "施加的动作不符")
        pos = t["positions"]
        require(pos.shape == (n, 16) and np.isfinite(pos).all(), "状态缺失")
        flags = pos[:, -1].astype(bool)
        require(
            not flags[:-1].any() and bool(flags[-1]) == info["success"], "首次命中不符"
        )
        settle = t["settle"]
        require(settle.shape == (20 * int(flags[-1]), 3), "保持步数不符")
        stable = bool(flags[-1] and settle[-10:, 0].all())
        released = bool(stable and settle[-10:, 1].all() and not settle[-10:, 2].any())
        require(
            info["stable"] == stable and info["released"] == released, "放手指标不符"
        )
        rewards = -np.diff(np.r_[starts, n]) / 480.0
        rewards[-1] += (1 - 240 * int(not info["success"])) / 480.0
        np.testing.assert_allclose(rewards, t["rewards"], atol=1e-12)
        require(abs(rewards.sum() - info["reward"]) < 1e-9, "回报错误")
        require(
            np.array_equal(pos[starts[1:] - 1, :8].astype(np.float32), t["states"][1:]),
            "执行前观测未对齐",
        )
        if training:
            require(t["views"].shape == (len(starts), 2, 256, 256, 3), "训练图像缺失")
        else:
            require(t["frames"].shape == (len(starts), 2, 128, 128, 3), "评测画面缺失")
            replay = t["mjstate"]
            require(
                replay.shape == (n + 1 + len(settle), 1 + sum(t["nq_nv"])),
                "视频状态缺帧",
            )
            require(
                hashlib.sha256(replay.tobytes()).hexdigest() == info["movie_sha256"],
                "逐帧状态摘要不一致",
            )
            np.testing.assert_allclose(np.diff(replay[:, 0]), 0.05, atol=1e-9, rtol=0)
        return info, rewards, actual


def check_rollouts(root, name, st):
    folder = root / name
    schedule = np.random.default_rng(2712)
    plan = [(int(i), 3000 + j) for j in range(2) for i in schedule.permutation(32)]
    items = []
    stops = []
    noise = []
    initial = hashlib.sha256()
    for j, (idx, seed) in enumerate(plan):
        prefix = (folder if name == "experience" else folder / "episodes") / f"{j:03d}"
        result, rewards, _ = check_episode(
            prefix,
            st,
            True,
        )
        require((result["index"], result["seed"]) == (idx, seed), "在线初态计划不符")
        with np.load(prefix.with_suffix(".npz")) as t:
            delta = t["samples"] - t["means"]
            if name == "experience":
                require(not delta.any(), "自主经验出现额外探索")
            else:
                noise.append(delta.astype(float))
                if j < 8:
                    for signal in (
                        "starts",
                        "views",
                        "states",
                        "means",
                        "samples",
                        "applied",
                        "positions",
                    ):
                        initial.update(t[signal].tobytes())
        items.append(result)
        stops.append(rewards)
    summary = dict(
        count=len(items),
        successes=sum(r["success"] for r in items),
        steps=sum(r["steps"] for r in items),
        samples=sum(map(len, stops)),
        returns=float(np.mean([r["reward"] for r in items])),
    )
    if name == "experience":
        require(items == read(folder / "episodes.json"), "自主数据清单不匹配")
        return summary
    delta = np.concatenate(noise)
    # 对每个 32 步动作块的同一轴去均值，估计独立噪声。块均值还含 1/32 独立方差。
    independent_var = float(delta.var(axis=1, ddof=1).mean())
    shared_var = float(delta.mean(axis=1).var(ddof=1) - independent_var / 32)
    require(independent_var > 0 and shared_var > 0, "探索样本中未找到两类扰动")
    summary.update(
        independent_sd=math.sqrt(independent_var),
        common_sd=math.sqrt(shared_var),
        first_eight=initial.hexdigest(),
    )
    logs = lines(folder / "progress.jsonl")
    require(len(logs) == 8, "PPO 外循环不完整")
    updates = 0
    for cycle, log in enumerate(logs):
        with np.load(folder / f"cycle-{cycle:02d}.npz") as t:
            seq = stops[8 * cycle : 8 * (cycle + 1)]
            r = np.concatenate(seq)
            np.testing.assert_allclose(t["rewards"], r, atol=1e-9)
            termina = np.cumsum(list(map(len, seq))) - 1
            require(np.array_equal(np.flatnonzero(t["ends"]), termina), "回合终点错位")
            a = []
            b = t["baseline"]
            v = 0.0
            tail = 0.0
            for k in reversed(range(len(r))):
                if k in termina:
                    v = tail = 0.0
                tail = r[k] + v - b[k] + 0.95 * tail
                v = b[k]
                a.append(tail)
            a = np.array(a[::-1])
            np.testing.assert_allclose(t["advantage"], a, atol=1e-9)
            np.testing.assert_allclose(t["targets"], a + b, atol=1e-9)
            np.testing.assert_allclose(
                t["standard"], (a - a.mean()) / max(1e-6, a.std()), atol=1e-9
            )
            data = t["optimizer_steps"]
            require(
                len(data) == 2 * math.ceil(len(r) / 8) and np.isfinite(data).all(),
                "PPO 更新次数异常",
            )
            updates += len(data)
            require(
                log["steps"] == updates
                and log["successes"]
                == sum(x["success"] for x in items[8 * cycle : 8 * (cycle + 1)]),
                "PPO 日志不符",
            )
            np.testing.assert_allclose(
                data.mean(0),
                [log[k] for k in ("policy_loss", "kl", "clip_fraction", "grad")],
            )
    summary["updates"] = updates
    return summary


def after_first_update(root, scopes=SCOPES):
    """从第九回合的第一步开始比较，避开后续动作造成的观测分叉。"""
    inputs, outputs = [], {}
    for scope in scopes:
        with np.load(root / ("ppo_" + scope) / "episodes" / "008.npz") as d:
            inputs.append((d["views"][0], d["states"][0]))
            outputs[scope] = d["means"][0].astype(np.float64)
    require(
        all(
            np.array_equal(x, y)
            for obs in inputs[1:]
            for x, y in zip(inputs[0], obs, strict=True)
        ),
        "第九回合首个决策的状态或相机输入不同",
    )
    return {k: float(np.mean(np.abs(v - outputs["head"]))) for k, v in outputs.items()}


def check_value(root):
    path = root / "value"
    row = read(path / "value.json")
    with np.load(path / "labeled.npz") as d, np.load(path / "schedule.npz") as plan:
        k = d["kind"]
        require(
            np.all((d["source"] >= 0) & (d["source"] < 32))
            and np.array_equal(d["fold"], d["source"] % 4),
            "价值函数数据分组异常",
        )
        v = d["value"]
        future = np.where(d["terminal"], 0, v[d["nxt"]])
        a = d["cost"] + future - v
        np.testing.assert_allclose(d["advantage"], a, atol=1e-10)
        np.testing.assert_allclose(
            d["mc"],
            d["cost"] + np.where(d["terminal"], 0, d["mc"][d["nxt"]]),
            atol=1e-10,
        )
        threshold = np.quantile(a[k == 1], 0.3)
        require(abs(threshold - row["threshold"]) < 1e-10, "优势阈值不一致")
        labels = (a > threshold) | (k == 2)
        require(np.array_equal(labels, d["positive"]), "优势标签错误")
        ids, marker = plan["plan"], plan["markers"]
        require(
            ids.shape == (128, 8) and np.all(k[ids] == [0, 0, 1, 1, 1, 1, 2, 2]),
            "RECAP 抽样不符",
        )
        require(
            np.all((marker == 0) | (marker == np.where(labels[ids], 1, -1))),
            "条件编码不符",
        )
        require(not d["pad"][:, 0].any(), "监督起点为填充")
        np.testing.assert_array_equal(np.bincount(k), row["count"])
        np.testing.assert_array_equal(np.bincount(k[labels]), row["positive"])
        auto = k == 1
        actual = d["mc"][auto]
        mean = d["mc"][auto].mean()
        np.testing.assert_allclose(
            [np.abs(actual - v[auto]).mean(), np.abs(actual - mean).mean()],
            [row["auto_mae"], row["auto_constant_mae"]],
            atol=1e-9,
        )
        failed = auto & ~d["success"]
        return dict(
            classes=[int((k == j).sum()) for j in range(3)],
            positives=[int(labels[k == j].sum()) for j in range(3)],
            marker_drop=int((marker == 0).sum()),
            marker_negative=int((marker == -1).sum()),
            marker_positive=int((marker == 1).sum()),
            failure_fragments=int(failed.sum()),
            failure_positive=int(labels[failed].sum()),
            threshold=threshold,
        )


def audit(root, final=False, export=None):
    stats = read(root / "data/stats.json")["action"]
    from_file = root / "full/weights.json"
    base = read(from_file)["sha256"] if from_file.exists() else ""
    train, online, evaluations, comparison = {}, {}, {}, []
    source = read(root / "data/manifest.json")
    require(
        len(source) == 1000
        and all(0 <= k["source"] < 32 and 0 <= k["template"] < 32 for k in source),
        "示范来源有误",
    )
    with np.load(root / "data/sampling.npz") as plan:
        require(
            hashlib.sha256(plan["plan"].tobytes()).hexdigest()
            == "123bb22a0d2324349b958f5cbeaab032ed8ea0b9d95924d21d779ec4fa922e73",
            "监督抽样计划不符",
        )
    for name in NAMES:
        if not (root / name / "weights.json").exists():
            continue
        train[name] = check_training(root, name, base)
    for name in ("experience", "ppo_head", "ppo_lora", "ppo_full"):
        if (root / name / "completed.json").exists():
            online[name] = check_rollouts(root, name, stats)
    if (root / "value/completed.json").exists():
        online["value"] = check_value(root)
    if (root / "calibration/labeled.npz").exists():
        online["calibration"] = calibration.verify(root)
    for name in NAMES:
        folder = root / ("test_" + name)
        if not (folder / "episodes.json").exists():
            continue
        rows = []
        actions = {}
        for group, indices in CONDITIONS.items():
            for i in indices:
                item, _, act = check_episode(folder / group / f"{i:03d}", stats)
                require((item["test"], item["index"]) == (group, i), "回合顺序有误")
                if group == "lag":
                    require(
                        np.array_equal(actions[i][:103], act[:103]),
                        "受阻前动作发生变化",
                    )
                    require(
                        next(
                            r for r in rows if r["test"] == "shift" and r["index"] == i
                        )["initial_hash"]
                        == item["initial_hash"],
                        "阻力初态不符",
                    )
                if group == "shift":
                    actions[i] = act
                rows.append(item)
        require(rows == read(folder / "episodes.json"), "统计清单与分回合结果不一致")
        evaluations[name] = rows
    for name, rows in evaluations.items():
        require(
            [r["initial_hash"] for r in rows]
            == [r["initial_hash"] for r in evaluations["full"]],
            f"{name} 跨组初态不一致",
        )
    pairs = (
        [("head", "full")]
        + [("full", k) for k in BRANCHES]
        + [(m + "_head", m + "_" + s) for m in METHODS for s in ("lora", "full")]
        + [("full", k) for k in calibration.ARMS]
        + [("recap_" + s, "cal_" + s) for s in SCOPES]
        + [("cal_head", "cal_" + s) for s in ("lora", "full")]
        + [
            ("ppo_" + s, method + "_" + s)
            for s in SCOPES
            for method in ("recap", "cal")
        ]
    )
    for left, right in pairs:
        if left not in evaluations or right not in evaluations:
            continue
        for group, indices in CONDITIONS.items():
            for key in ("success", "released"):
                a, b = (
                    [r[key] for r in evaluations[n] if r["test"] == group]
                    for n in (left, right)
                )
                comparison.append(
                    dict(
                        left=left,
                        right=right,
                        group=group,
                        key=key,
                        **pair(a, b),
                        rescued=[
                            i
                            for i, x, y in zip(indices, a, b, strict=True)
                            if not x and y
                        ],
                        lost=[
                            i
                            for i, x, y in zip(indices, a, b, strict=True)
                            if x and not y
                        ],
                    )
                )
    if final:
        require(
            len(train) == len(evaluations) == 11 and len(online) == 6, "组别尚未完成"
        )
        require(len(set(v["weight"] for v in train.values())) == 11, "权重摘要有重复")
        require(len(comparison) == 200, "配对结果未覆盖全部条件")
    allrows = [
        dict(model=k, **r) for k, records in evaluations.items() for r in records
    ]
    result = dict(
        training=train,
        rl=online,
        arms=list(evaluations),
        test_episodes=len(allrows),
        test_steps=sum(r["steps"] for r in allrows),
        pairs=comparison,
    )
    if final:
        result["archive"] = check_archives(root.parent)
        result["supervised_pair"] = check_supervised_pair(root)
        result["ppo_same_first_eight"] = (
            len({online["ppo_" + s]["first_eight"] for s in SCOPES}) == 1
        )
        result["ppo_ninth_mae_vs_head"] = after_first_update(root)
    if export:
        export.mkdir(exist_ok=True, parents=True)
        (export / "audit.json").write_text(
            json.dumps(result, allow_nan=False, indent=2) + "\n"
        )
        for fname, records in [("episodes", allrows), ("pairs", comparison)]:
            if records:
                with (export / (fname + ".csv")).open("w", newline="") as stream:
                    f = csv.DictWriter(stream, fieldnames=list(records[0]))
                    f.writeheader()
                    f.writerows(records)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("root", type=Path)
    cli.add_argument("--final", action="store_true")
    cli.add_argument("--export", type=Path)
    args = cli.parse_args()
    report = audit(args.root, args.final, args.export)
    print(
        "已核对",
        len(report["training"]),
        "份权重记录",
        len(report["arms"]),
        "个评测组",
        report["test_episodes"],
        "个评测回合",
        report["test_steps"],
        "个物理步",
    )
