"""从人工结论计算补采缺口和同场次配对结果。纯函数，不调度设备。"""

from collections import Counter, defaultdict
from math import sqrt
from random import Random

STAGES = {
    "approach_miss": ("接近偏差", "对照起点和腕部视角，补录从统一起点到目标的完整伸手。"),
    "empty_grasp": ("抓空", "对照腕部画面、闭手时机和手部反馈，保留闭手前后的连续指令。"),
    "drop_early": ("提前滑落", "复核滑落前的手部指令和反馈，检查抬升与搬运之间的衔接。"),
    "rim_bounce": ("碰盒沿", "对照盒沿和手腕的相对位置，补录越过盒沿到放稳的过程。"),
    "release_outside": ("释放偏差", "核对释放位置和松手时刻，保留目标落稳后的画面。"),
    "withdraw_fail": ("收尾失败", "确认录像没有提前截断，保留手离开目标和最终静止状态。"),
    "alignment": ("布料未对齐", "对照布料初态和两手接触点，复核两侧边缘对齐情况。"),
    "crease": ("折叠未成形", "复核双手放下与压平的顺序，保留摊平后的全景。"),
    "system_fault": ("系统故障", "先比对设备日志和录制时间，单独分析设备故障。"),
    "safety_stop": ("保护停止", "核对停止原因及其前一刻的状态。"),
    "human_intervention": ("人工干预", "核对干预之前的原始证据，纠正示范单独录制。"),
    "timeout": ("超时", "分开核对推理延迟和动作持续时间。"),
    "uncertain": ("待查", "复核原包和多路画面，缺失的证据保留为未知。"),
}
TASK = "put the foam block in the box"
SPLITS = ("H-train", "H-eval", "A-set")


def targets(split):
    if split == "H-eval":
        return [(f"E{i}", a, 1) for i in range(1, 5) for a in (0, 30)] + [("P5", 15, 2)]
    return [(f"P{i}", a, 3 if split == "H-train" else 1) for i in range(1, 10) for a in (0, 30)]


def coverage(episodes, seed=1):
    cells = {
        (s, p, a): dict(
            split=s,
            position=p,
            angle=a,
            goal=g,
            records=[],
            ids=[],
            total=0,
            passed=0,
            success=0,
            full=0,
            failed=0,
        )
        for s in SPLITS
        for p, a, g in targets(s)
    }
    sessions, sources = defaultdict(set), defaultdict(set)
    unassigned, outcomes = [], defaultdict(set)
    candidates = defaultdict(dict)
    attempts = defaultdict(dict)
    for e in episodes:
        a = e.get("annotations") or {}
        split = a.get("split")
        if split in SPLITS and (e.get("task") or "").strip() == TASK:
            if a.get("session_id"):
                sessions[a["session_id"]].add(split)
            if e.get("bag_sha256"):
                source = e["bag_sha256"]
                sources[source].add((split, a.get("position"), a.get("angle")))
                if e["outcome"] != "unreviewed":
                    outcomes[source].add(e["outcome"])
    for e in episodes:
        a = e.get("annotations") or {}
        split, source = a.get("split"), e.get("bag_sha256")
        key = (split, a.get("position"), a.get("angle"))
        cell = cells.get(key)
        row = dict(
            id=e["id"],
            task=e.get("task"),
            session=a.get("session_id"),
            outcome=e["outcome"],
            reason=a.get("failure_reason"),
            issues=[],
        )
        if (e.get("task") or "").strip() != TASK:
            row["issues"].append("任务文本与方块入盒补采计划不同")
            cell = None
        if not cell:
            if split != "trial":
                unassigned.append(row)
            continue
        issues = row["issues"]
        if not source:
            issues.append("原包未知")
        elif len(sources[source]) > 1:
            issues.append("同一原包标有不同摆位或集合")
        if len(outcomes[source]) > 1:
            issues.append("同一原包有相互矛盾的结论")
        usable = e.get("quality") == "passed" and (e.get("sampling") or {}).get("ready") is not False
        if split != "A-set":
            if e["outcome"] != "success":
                issues.append("失败" if e["outcome"] == "failure" else "待复核")
            if a.get("full_reach") is not True:
                issues.append("完整伸手未确认")
            if a.get("arm") != "right":
                issues.append("右手未确认")
            if not usable:
                issues.append("质检未通过或 15 Hz 取样有缺口")
        # 自主尝试即便缺帧也保留一次，不能因此要求补一条成功记录。
        uid = source or e["id"]
        previous = attempts[key].get(uid)
        if previous is None or (previous["outcome"] == "unreviewed" and e["outcome"] != "unreviewed"):
            attempts[key][uid] = e
        if not issues:
            item = candidates[key].get(uid)
            if item and (item[1] or not usable):
                issues.append("重复原包")
            else:
                if item:
                    item[0]["issues"].append("重复原包")
                candidates[key][uid] = (row, usable)
                attempts[key][uid] = e
        if not usable and split == "A-set":
            issues.append("保留尝试，无法整段导出")
        cell["records"].append(row)
    for key, c in cells.items():
        unique = attempts[key]
        valid = candidates[key]
        c["ids"] = [row["id"] for row, usable in valid.values() if usable]
        c.update(
            total=len(unique),
            success=sum(e["outcome"] == "success" and len(outcomes[uid]) <= 1 for uid, e in unique.items()),
            failed=sum(e["outcome"] == "failure" and len(outcomes[uid]) <= 1 for uid, e in unique.items()),
            full=sum((e.get("annotations") or {}).get("full_reach") is True for e in unique.values()),
            passed=len(valid),
            need=max(0, c["goal"] - len(valid)),
        )
    groups = []
    for split in SPLITS:
        group = [c for c in cells.values() if c["split"] == split]
        plan = []
        rng = Random(seed)
        for n in range(1, max(c["goal"] for c in group) + 1):
            todo = [
                dict(round=n, position=c["position"], angle=c["angle"], split=split)
                for c in group
                if c["passed"] < n <= c["goal"]
            ]
            rng.shuffle(todo)
            plan.extend(todo)
        goal = sum(c["goal"] for c in group)
        groups.append(
            dict(
                split=split,
                goal=goal,
                done=goal - len(plan),
                cells=group,
                plan=plan,
                ids=[i for c in group for i in c["ids"]],
            )
        )
    return dict(
        groups=groups,
        seed=seed,
        unassigned=unassigned,
        shared_sessions=sorted(k for k, v in sessions.items() if {"H-train", "H-eval"} <= v),
    )


def stats(rows):
    n = len(rows)
    wins = sum(r["verdict"] == "success" for r in rows)
    lost = sum(r["verdict"] == "failure" for r in rows)
    bounds = None
    if n:
        z, p = 1.96, wins / n
        center, delta = p + z * z / (2 * n), z * sqrt(p * (1 - p) / n + z * z / (4 * n * n))
        bounds = [max(0, (center - delta) / (1 + z * z / n)), min(1, (center + delta) / (1 + z * z / n))]
    return dict(
        total=n,
        success=wins,
        failed=lost,
        pending=n - wins - lost,
        wilson=bounds,
        intervention=sum(r["intervention"] for r in rows),
        evidence=sum(bool(r.get("episode_id")) for r in rows),
    )


def review(rows):
    """只比较显式登记的完整真机尝试。配对需要同一场次、任务、场景和配对号。"""
    live = [r for r in rows if r["mode"] == "live"]
    models, pairs, failures = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in live:
        key = (r["task"], r["model"])
        models[key].append(r)
        if r["pair"] and r["session_id"] and r["position"]:
            pairs[(r["task"], r["session_id"], r["position"], r["angle"], r["pair"])].append(r)
        if r["verdict"] == "failure":
            failures[(*key, r["session_id"], r["position"], r["angle"], r["arm"], r["first_failure"])].append(
                r
            )
    results = defaultdict(Counter)
    skipped = sum(bool(r["pair"]) and not (r["session_id"] and r["position"]) for r in live)
    for group in pairs.values():
        if (
            len(group) != 2
            or len({r["model"] for r in group}) != 2
            or len({(r["scene"], r["calibration_id"]) for r in group}) != 1
            or any(r["verdict"] == "pending" for r in group)
        ):
            skipped += 1
            continue
        a, b = sorted(group, key=lambda r: r["model"])
        result = "tie" if a["verdict"] == b["verdict"] else "wins" if a["verdict"] == "success" else "losses"
        results[a["task"], a["model"], b["model"]][result] += 1
    advice = []
    for (task, model, session, position, angle, arm, reason), entries in failures.items():
        stage, action = STAGES[reason]
        advice.append(
            dict(
                task=task,
                model=model,
                session=session,
                position=position,
                angle=angle,
                arm=arm,
                stage=stage,
                next=action,
                count=len(entries),
                category=(
                    "排障"
                    if reason in ("system_fault", "safety_stop", "timeout")
                    else "复核"
                    if reason in ("uncertain", "human_intervention")
                    else "纠正示范"
                ),
                ids=[r["trial_id"] for r in entries],
                corrected=sum(bool(r.get("correction_verified")) for r in entries),
            )
        )
    advice.sort(key=lambda row: (row["category"] != "排障", row["corrected"] == row["count"], -row["count"]))
    return dict(
        counts=stats(live),
        models=[dict(task=t, model=m, **stats(v)) for (t, m), v in models.items()],
        pairs=[
            dict(task=t, a=a, b=b, wins=c["wins"], losses=c["losses"], tie=c["tie"])
            for (t, a, b), c in results.items()
        ],
        skipped=skipped,
        advice=advice,
    )
