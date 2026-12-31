"""从实际缓存重算标签、抽样与在线更新信号，独立于评测成功率。"""

import numpy as np

if __package__:
    from . import audit
else:
    import audit


def compare_thresholds(d):
    # 以下只读训练池。提高分位点后也会重新标记示范，接管标签始终为正。
    auto = d["kind"] == 1
    expert = d["kind"] == 0
    takeover = d["kind"] == 2
    failed = auto & ~d["success"]
    last = failed & d["terminal"]
    advantage = (
        d["cost"] + np.where(d["terminal"], 0, d["value"][d["nxt"]]) - d["value"]
    )
    np.testing.assert_allclose(advantage, d["advantage"], atol=1e-10)
    rows = []
    for q in (0.30, 0.60):
        threshold = float(np.quantile(advantage[auto], q))
        positive = (advantage > threshold) | takeover
        if q == 0.30:
            audit.require(np.array_equal(positive, d["positive"]), "原阈值和标签未对齐")
        row = {
            "quantile": q,
            "cut": threshold,
            "negative": int(np.sum(positive & auto & (advantage < 0))),
        }
        for name, mask in [
            ("expert", expert),
            ("rollout", auto),
            ("failure", failed),
            ("takeover", takeover),
            ("terminal", last),
            ("success", auto & d["success"]),
        ]:
            row[name] = (int(positive[mask].sum()), int(mask.sum()))
        rows.append(row)
    return rows


def source_counts(kinds, plan, markers):
    """按实际抽样次数拆开三种来源，保留被多次抽中的窗口。"""
    source = kinds[plan]
    audit.require(
        source.shape == markers.shape
        and np.isin(source, [0, 1, 2]).all()
        and np.isin(markers, [1, -1, 0]).all(),
        "训练来源或条件标记有误",
    )
    counts = [
        [int(np.sum((source == kind) & (markers == m))) for m in (1, -1, 0)]
        for kind in range(3)
    ]
    audit.require(sum(map(sum, counts)) == markers.size, "来源统计遗漏")
    return counts


def details(root):
    folder = root / "results/value"
    if not (root / "saved/value.ok").is_file():
        return None
    with np.load(folder / "labeled.npz", allow_pickle=False) as d:
        changes = compare_thresholds(d)
        with np.load(folder / "schedule.npz", allow_pickle=False) as z:
            plan = z["plan"]
            mark = z["markers"]
            active = d["positive"][plan]
            audit.require(
                np.all((mark == 0) | (mark == np.where(active, 1, -1))),
                "条件标签不匹配",
            )
            chosen = dict(
                total=plan.size,
                unique=len(np.unique(plan[:, 2:6])),
                positive=int((mark == 1).sum()),
                negative=int((mark == -1).sum()),
                missing=int((mark == 0).sum()),
            )
            j = np.flatnonzero(d["kind"] == 1)[2]
            audit.require(
                d["source"][j] == 12
                and d["start"][j] == 64
                and not d["success"][j]
                and mark[plan == j].tolist() == [1.0],
                "报告例题与训练采样不匹配",
            )
            demo = dict(
                cost=float(d["cost"][j]),
                now=float(d["value"][j]),
                future=float(d["value"][d["nxt"][j]]),
                score=float(d["advantage"][j]),
            )
    return dict(changes=changes, chosen=chosen, demo=demo)


def ppo_example(root):
    if not (root / "saved/ppo_head.ok").is_file():
        return None
    folder = root / "results/ppo_head"
    with np.load(folder / "cycle-00.npz") as d:
        terminal = np.flatnonzero(d["ends"])[0]
        row = audit.read(folder / "episodes/000.json")
        audit.require(row["decisions"] == terminal + 1, "首回合的结束步数错误")
        # 上一个动作块的优势会向前递推。只展开第一个回合的末两块。
        k = terminal - 1
        reward, base = d["rewards"], d["baseline"]
        last = float(reward[terminal] - base[terminal])
        error = float(reward[k] + base[terminal] - base[k])
        np.testing.assert_allclose(error + 0.95 * last, d["advantage"][k], atol=1e-7)
        return dict(
            first=row["index"],
            steps=row["steps"],
            count=int(terminal) + 1,
            success=row["success"],
            last=last,
            delta=error,
            adv=float(d["advantage"][k]),
            z=float(d["standard"][k]),
            final_z=float(d["standard"][terminal]),
            final_payout=float(reward[terminal]),
            v=float(base[terminal]),
            mean=float(d["advantage"].mean()),
            sd=float(d["advantage"].std()),
        )


def terminal_signs(root, name):
    """按训练回合终局和标准化优势单独计数，不借用闭环测试。"""
    if not (root / "saved" / (name + ".ok")).is_file():
        return None
    folder = root / "results" / name
    n = 0
    positive = 0
    clipped = 0
    total = 0
    for j in range(8):
        with np.load(folder / f"cycle-{j:02d}.npz") as d:
            ends = d["ends"]
            failed = d["rewards"][ends] <= -0.5
            recorded = np.array(
                [
                    not audit.read(folder / "episodes" / f"{k:03d}.json")["success"]
                    for k in range(8 * j, 8 * j + 8)
                ]
            )
            audit.require(np.array_equal(failed, recorded), "失败终局计数有误")
            positive += int(np.sum(d["standard"][ends][failed] > 0))
            n += int(failed.sum())
            grads = d["optimizer_steps"][:, 3]
            clipped += int((grads > 0.5).sum())
            total += len(grads)
    return dict(failed=n, positive=positive, grad_clipped=clipped, steps=total)
