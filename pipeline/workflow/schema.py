"""Workflow IR (`workflow_v1`) 校验、变量模板解析与安全条件求值。"""

from __future__ import annotations

import re
from typing import Any

SCHEMA_VERSION = "workflow_v1"
SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
VAR_TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


class WorkflowValidationError(ValueError):
    """工作流结构或参数校验失败。"""


def lookup_context_path(path_expr: str, *, sys_vars: dict[str, Any], node_outputs: dict[str, dict[str, Any]]) -> Any:
    """按点路径从 sys 或某节点输出中安全取值，如 `sys.task_prompt` 或 `cap_1.head_drift.ok`。"""
    parts = [p for p in str(path_expr or "").strip().split(".") if p]
    if not parts:
        return None
    root_key = parts[0]
    if root_key == "sys":
        cur: Any = sys_vars
        rest = parts[1:]
    else:
        cur = node_outputs.get(root_key)
        rest = parts[1:]
    for part in rest:
        if isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        elif isinstance(cur, (list, tuple)):
            try:
                idx = int(part)
                cur = cur[idx]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return cur


def resolve_template(value: Any, *, sys_vars: dict[str, Any], node_outputs: dict[str, dict[str, Any]]) -> Any:
    """递归解析节点配置中的 `{{node_id.field}}` / `{{sys.key}}` 变量引用。

    - 若整个字符串恰好是一个变量引用（如 `"{{cap_1.table_z}}"`），保留其原始类型（float/bool/list/dict）。
    - 若字符串中包含混合文本（如 `"桌高 {{cap_1.table_z}} m"`），做字符串插值。
    """
    if isinstance(value, str):
        stripped = value.strip()
        m_full = VAR_TOKEN_RE.fullmatch(stripped)
        if m_full:
            resolved = lookup_context_path(m_full.group(1), sys_vars=sys_vars, node_outputs=node_outputs)
            return resolved if resolved is not None else ""

        def _replace(match: re.Match[str]) -> str:
            v = lookup_context_path(match.group(1), sys_vars=sys_vars, node_outputs=node_outputs)
            if v is None:
                return ""
            if isinstance(v, (dict, list)):
                import json

                return json.dumps(v, ensure_ascii=False)
            return str(v)

        return VAR_TOKEN_RE.sub(_replace, value)
    if isinstance(value, list):
        return [resolve_template(item, sys_vars=sys_vars, node_outputs=node_outputs) for item in value]
    if isinstance(value, dict):
        return {k: resolve_template(v, sys_vars=sys_vars, node_outputs=node_outputs) for k, v in value.items()}
    return value


def _to_float_or_none(val: Any) -> float | None:
    if isinstance(val, bool):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _to_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("", "0", "false", "no", "off", "none", "null"):
            return False
        return True
    return bool(val)


def evaluate_condition(
    left_val: Any,
    operator: str,
    right_val: Any = None,
) -> bool:
    """无 eval 的安全条件求值器，用于 `if_else` 与 `loop_control` 节点。"""
    op = str(operator or "truthy").strip().lower()
    if op == "truthy":
        return _to_bool(left_val)
    if op == "falsy":
        return not _to_bool(left_val)
    if op == "exists":
        return left_val is not None and left_val != ""

    lf = _to_float_or_none(left_val)
    rf = _to_float_or_none(right_val)

    if op in ("eq", "=="):
        if isinstance(left_val, bool) or str(right_val).strip().lower() in ("true", "false"):
            return _to_bool(left_val) == _to_bool(right_val)
        if lf is not None and rf is not None:
            return abs(lf - rf) < 1e-9
        return str(left_val).strip() == str(right_val).strip()
    if op in ("neq", "!="):
        return not evaluate_condition(left_val, "eq", right_val)
    if op in ("lt", "<"):
        return lf is not None and rf is not None and lf < rf
    if op in ("lte", "<="):
        return lf is not None and rf is not None and lf <= rf
    if op in ("gt", ">"):
        return lf is not None and rf is not None and lf > rf
    if op in ("gte", ">="):
        return lf is not None and rf is not None and lf >= rf
    if op == "contains":
        if isinstance(left_val, (list, tuple, set)):
            return right_val in left_val or str(right_val) in [str(x) for x in left_val]
        return str(right_val or "") in str(left_val or "")
    if op == "not_contains":
        return not evaluate_condition(left_val, "contains", right_val)
    raise WorkflowValidationError(f"不支持的条件运算符：{operator!r}")


def validate_workflow(workflow: dict[str, Any], *, known_node_types: set[str] | None = None) -> dict[str, Any]:
    """静态校验工作流 JSON，返回 `{valid, errors, warnings, stats}`。"""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(workflow, dict):
        return {"valid": False, "errors": ["工作流定义必须是 JSON 对象"], "warnings": [], "stats": {}}

    wf_id = str(workflow.get("id") or "").strip()
    if wf_id and not SAFE_ID_RE.fullmatch(wf_id):
        errors.append(f"工作流 ID {wf_id!r} 格式无效（仅允许字母/数字/下划线/连字符）")

    name = str(workflow.get("name") or "").strip()
    if not name:
        errors.append("工作流名称不能为空")

    nodes = workflow.get("nodes")
    edges = workflow.get("edges")
    if not isinstance(nodes, list) or not nodes:
        errors.append("工作流至少需要包含 1 个节点")
        return {"valid": False, "errors": errors, "warnings": warnings, "stats": {}}
    if not isinstance(edges, list):
        errors.append("edges 必须是数组")
        edges = []

    node_map: dict[str, dict[str, Any]] = {}
    start_nodes: list[str] = []
    for idx, n in enumerate(nodes):
        if not isinstance(n, dict):
            errors.append(f"第 {idx + 1} 个节点不是对象")
            continue
        nid = str(n.get("id") or "").strip()
        ntype = str(n.get("type") or "").strip()
        if not nid or not SAFE_ID_RE.fullmatch(nid):
            errors.append(f"节点 ID {nid!r} 无效")
            continue
        if nid in node_map:
            errors.append(f"存在重复节点 ID：{nid}")
            continue
        if not ntype:
            errors.append(f"节点 {nid} 缺少 type")
            continue
        if known_node_types is not None and ntype not in known_node_types:
            errors.append(f"节点 {nid} 使用了未知类型：{ntype}")
        node_map[nid] = n
        if ntype == "start":
            start_nodes.append(nid)

    if len(start_nodes) == 0:
        errors.append("工作流缺少「任务起点 (start)」节点")
    elif len(start_nodes) > 1:
        warnings.append(f"存在多个起点节点 {start_nodes}，运行时默认从第一个起点 {start_nodes[0]} 启动")

    adj: dict[str, list[str]] = {nid: [] for nid in node_map}
    in_deg: dict[str, int] = {nid: 0 for nid in node_map}
    seen_edges: set[tuple[str, str, str]] = set()
    for idx, e in enumerate(edges):
        if not isinstance(e, dict):
            errors.append(f"第 {idx + 1} 条连线不是对象")
            continue
        src = str(e.get("source") or "").strip()
        dst = str(e.get("target") or "").strip()
        sh = str(e.get("sourceHandle") or "out").strip() or "out"
        if src not in node_map:
            errors.append(f"连线 #{idx + 1} 引用了不存在的起点节点：{src}")
            continue
        if dst not in node_map:
            errors.append(f"连线 #{idx + 1} 引用了不存在的目标节点：{dst}")
            continue
        if src == dst:
            errors.append(f"节点 {src} 不能直接连向自身")
            continue
        sig = (src, sh, dst)
        if sig in seen_edges:
            warnings.append(f"存在重复连线：{src}({sh}) → {dst}")
        seen_edges.add(sig)
        adj[src].append(dst)
        in_deg[dst] += 1

    # 检测不可达孤立节点
    if start_nodes:
        visited: set[str] = set()
        stack = [start_nodes[0]]
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            stack.extend(adj.get(cur, []))
        orphans = [nid for nid in node_map if nid not in visited and not node_map[nid].get("disabled")]
        if orphans:
            warnings.append(f"存在未连接到主流程的孤立节点：{', '.join(orphans)}")

    # 检测环路提示（允许受控回边，但建议经过 loop_control 或 if_else）
    color: dict[str, int] = {nid: 0 for nid in node_map}
    cycle_nodes: set[str] = set()

    def _dfs(u: str) -> None:
        color[u] = 1
        for v in adj.get(u, []):
            if color[v] == 1:
                cycle_nodes.add(u)
                cycle_nodes.add(v)
            elif color[v] == 0:
                _dfs(v)
        color[u] = 2

    for nid in node_map:
        if color[nid] == 0:
            _dfs(nid)

    if cycle_nodes:
        has_guard = any(node_map[nid].get("type") in ("loop_control", "if_else", "human_gate") for nid in cycle_nodes)
        if not has_guard:
            warnings.append(
                f"检测到循环连线涉及 {sorted(cycle_nodes)}，未经过 loop_control/if_else；运行时将由全局步数上限强制熔断"
            )

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "node_count": len(node_map),
            "edge_count": len(edges),
            "has_cycle": bool(cycle_nodes),
            "has_robot_motion": any(
                node_map[nid].get("type") in ("robot_execute", "recalibrate") for nid in node_map
            ),
        },
    }
