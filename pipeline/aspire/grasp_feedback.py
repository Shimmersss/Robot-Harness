"""按物理臂和开合周期解释手指反馈。供执行报告与工作台历史回放共用。"""

from __future__ import annotations

from typing import Any


def _valid_hand(values):
    return (
        isinstance(values, (list, tuple))
        and len(values) == 6
        and all(type(v) in (int, float) and 0 <= v <= 100 for v in values)
    )


def _is_hand_flexion_closing(cmd: Any, threshold: float = 60.0) -> bool:
    """判断 6 维强脑手指令是否处于真实弯曲闭合（排除 index=1 拇指对掌 CMC 通道，防止 [0,100,0,0,0,0] 被误判为闭合）。"""
    return _valid_hand(cmd) and max(cmd[0], *cmd[2:]) >= threshold


def diagnose_hand_grasp_feedback(exec_res: dict[str, Any]) -> dict[str, Any]:
    """按物理臂和实际开合周期聚合，首个试提与后续搬运反馈分别保留。"""
    attempts: list[dict[str, Any]] = []
    active: dict[str, dict[str, Any]] = {}
    for ev in exec_res.get("hand_events") or []:
        arm = ev.get("arm") or exec_res.get("arm") or "unknown"
        at = str(ev.get("at", ""))
        fb = ev.get("fb")
        if not _valid_hand(fb):
            fb = None
        # 旧报告使用 after_<tag>，新报告不依赖模型选择的步骤名。
        movement = (
            ev.get("kind") == "move"
            if "kind" in ev
            else at.startswith("after_") or at == "lift_post_grasp"
        )
        if (
            not movement
            and not _is_hand_flexion_closing(ev.get("cmd"), 60.0)
            and not (at == "grasp" and "kind" not in ev)
        ):
            active.pop(arm, None)
            continue
        if arm not in active:
            if movement:
                continue
            row = {
                "arm": arm,
                "attempt": 1 + sum(a["arm"] == arm for a in attempts),
                "at_grasp_fb": fb,
                "at_lift_fb": None,
                "events": [],
            }
            active[arm] = row
            attempts.append(row)
        row = active[arm]
        if ev.get("attempt") not in (None, row["attempt"]):
            row["attempt_mismatch"] = True
            continue
        row["events"].append(
            {"tag": at, "fb": fb, "kind": "move" if movement else "close"}
        )
        if movement and "lift_tag" not in row:
            row.update(lift_tag=at, at_lift_fb=fb)

    for row in attempts:
        checks = [
            c
            for c in exec_res.get("visual_checks", [])
            if c["arm"] == row["arm"] and c["attempt"] == row["attempt"]
        ]
        samples = [item["fb"] for item in row["events"]]
        samples.extend(
            s.get("fb")
            for c in checks
            for s in c.get("samples", [])
            if c["phase"] in ("close", "lift")
        )
        if checks:
            row["visual_verified"] = all(c["passed"] for c in checks) and any(
                c["phase"] == "lift" for c in checks
            )
        valid = [f for f in samples if _valid_hand(f)]
        # 泡棉使用原阶段反馈下限。没有分阶段证据的历史任务仅排除四指全开。
        weak = any(max(f[2:]) < 35 if checks else max(f[2:]) == 0 for f in valid)
        if any(sum(v >= 94 for v in f[2:]) >= 3 for f in valid):
            state = "SLIPPED_OR_EMPTY"
        elif (
            weak
            or len(valid) != len(samples)
            or row.get("attempt_mismatch")
            or not row["at_lift_fb"]
            or row.get("visual_verified") is False
        ):
            state = "UNKNOWN"
        else:
            state = "HOLDING_OBJECT"
        row["grasp_status"] = state
    # 前序空抓或缺证据不能被另一只手的成功掩盖。反馈阻滞本身不能证明持物。
    failed = next(
        (a for a in attempts if a["grasp_status"] == "SLIPPED_OR_EMPTY"), None
    )
    focus = failed or next(
        (a for a in attempts if a["grasp_status"] == "UNKNOWN"), None
    )
    if not focus and attempts:
        focus = attempts[0]
    summary = (
        {
            key: focus.get(key)
            for key in ("arm", "attempt", "at_grasp_fb", "at_lift_fb", "grasp_status")
        }
        if focus
        else {"grasp_status": "UNKNOWN"}
    )
    summary["attempts"] = attempts
    summary["detail"] = (
        "；".join(
            f"{a['arm']} 第{a['attempt']}次 {a['grasp_status']}" for a in attempts
        )
        or "缺少闭合反馈"
    )
    summary["detail"] += "。仅为手指阻滞推测，须按同臂同次试提图像核验。"
    return summary
