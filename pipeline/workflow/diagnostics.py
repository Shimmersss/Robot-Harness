"""从运行记录提取可核查的失败依据，不调用模型，也不修改长期经验。"""

from __future__ import annotations

from typing import Any


def node_error(kind: str, outputs: dict[str, Any]) -> str:
    """节点返回了结构化失败也要记入时间线，允许后续按原有连线重试。"""
    if kind in ("vlm_plan", "vlm_judge") and outputs.get("reply_error"):
        return str(outputs["reply_error"])
    if kind == "vlm_judge" and outputs.get("passed") is False:
        return str(outputs.get("reason") or "模型验收未通过")
    if kind == "vlm_plan" and outputs.get("action") == "run_bimanual_calibration":
        return "模型建议重新标定，工作流未接入自动重标定服务"
    if kind == "code_compile" and outputs.get("compile_ok") is False:
        return str(outputs.get("error") or "编译未通过")
    if kind == "robot_execute" and outputs.get("exec_ok") is False:
        return str(outputs.get("message") or "执行节点报告失败")
    if kind == "recalibrate" and outputs.get("cal_ok") is False:
        return str(outputs.get("message") or "标定节点报告失败")
    return ""


def _advice(step: dict[str, Any]) -> str:
    out = step.get("outputs") or {}
    error = step.get("error") or ""
    if out.get("reply_error"):
        return "检查保存的原回复及 JSON 字段。可在离线回放里改回复并重新解析。"
    if out.get("next_suggestion"):
        return "模型建议（待核实） " + str(out["next_suggestion"])[:300]
    if "缺少" in error or "No such file" in error:
        return "核对缺失的输入和依赖，确认 RGB、深度及相机标定是否来自同一轮。"
    return {
        "capture_rgbd": "检查保存的 RGB、深度、桌高拟合和头部姿态记录，先排除输入缺失。",
        "code_compile": "对照退回原因修改策略，再比较航点、手臂和逆解误差。保留原策略作对照。",
        "vlm_judge": "检查前后帧是否齐全。预演没有实际执行结果，模型判断不能替代现场复核。",
        "vlm_plan": "检查原回复、图像和任务提示。规划建议不代表机器人已执行。",
        "robot_execute": "核对本轮日志与现场反馈。不要由预演或编译结果推断动作已完成。",
        "mesh_icp": "对照原图检查提示点、桌面高度、残差和内点比例。",
    }.get(step.get("node_type"), "检查此步输入与上游节点的实际输出。")


def diagnose(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """每个失败节点汇总一条。已恢复的失败保留记录，不影响最终状态。"""
    issues: dict[str, dict[str, Any]] = {}
    for step in steps:
        nid = step["node_id"]
        err = step.get("error") or node_error(step["node_type"], step.get("outputs") or {})
        if err:
            item = issues.setdefault(nid, {"node_id": nid, "attempts": []})
            item["attempts"].append(step["step"])
            item.update(step=step["step"], cause=err, advice=_advice(step), recovered=False)
        elif step.get("status") == "ok" and nid in issues:
            issues[nid]["recovered"] = True
    return list(issues.values())


def outcome(status: str, steps: list[dict[str, Any]]) -> str:
    if status != "completed":
        return status
    for step in reversed(steps):
        kind = step["node_type"]
        outputs = step.get("outputs") or {}
        if kind == "robot_execute" and outputs.get("exec_ok"):
            return "preview" if outputs.get("dry_run") else "executed"
        if kind == "vlm_plan" and outputs.get("action") in ("done", "finish"):
            return "reported_done"
        if kind == "code_compile" and outputs.get("compile_ok"):
            return "compiled"
    return "processed"
