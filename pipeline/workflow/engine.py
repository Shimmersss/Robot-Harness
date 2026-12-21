"""具身工作流执行引擎：DAG + 受控回边 + 人工审批闸门 + 单节点试跑 + 实时落盘 Trace。"""

from __future__ import annotations

from collections import deque
from datetime import datetime
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable

from pipeline.workflow.nodes import NODE_EXECUTORS, NodeResult, execute_node
from pipeline.workflow.schema import WorkflowValidationError, validate_workflow


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


class WorkflowStopped(RuntimeError):
    """用户主动中止工作流。"""


class WorkflowRuntimeContext:
    """单次工作流运行的隔离上下文。"""

    def __init__(
        self,
        *,
        run_id: str,
        run_dir: Path,
        root: Path,
        workflow: dict[str, Any],
        services: dict[str, Any],
        initial_sys_vars: dict[str, Any] | None = None,
        seed_outputs: dict[str, dict[str, Any]] | None = None,
        stop_check: Callable[[], bool] | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
        gate_auto_decision: tuple[str, str] | None = None,
    ) -> None:
        self.run_id = run_id
        self.run_dir = Path(run_dir)
        self.root = Path(root)
        self.workflow = workflow
        self.services = services
        defaults = dict(workflow.get("defaults") or {})
        self.sys_vars: dict[str, Any] = {
            "task_prompt": defaults.get("task_prompt", ""),
            "arm_preference": defaults.get("arm_preference", "auto"),
            "dry_run": defaults.get("dry_run", True),
            **(initial_sys_vars or {}),
        }
        self.node_outputs: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (seed_outputs or {}).items() if isinstance(v, dict)
        }
        self.loop_counts: dict[str, int] = {}
        self.visit_counts: dict[str, int] = {}
        self.current_node_id: str = ""
        self.stop_check = stop_check
        self.on_update = on_update

        # 人工审批闸门同步原语
        self._gate_auto = gate_auto_decision
        self._gate_event = threading.Event()
        self._gate_lock = threading.Lock()
        self._gate_decision: str = "reject"
        self._gate_guidance: str = ""
        self.pending_gate: dict[str, Any] | None = None

        # 运行态 Trace
        self.status: str = "running"
        self.error: str = ""
        self.started_at: str = _now_str()
        self.finished_at: str | None = None
        self.node_states: dict[str, dict[str, Any]] = {
            str(n["id"]): {"status": "pending", "visits": 0, "duration_ms": 0, "branch": "", "error": ""}
            for n in (workflow.get("nodes") or [])
            if isinstance(n, dict) and n.get("id")
        }
        self.active_edges: list[str] = []
        self.steps: list[dict[str, Any]] = []

    def check_stop(self) -> None:
        if self.stop_check and self.stop_check():
            raise WorkflowStopped("收到用户停止指令，已安全终止工作流")

    def to_trace_dict(self) -> dict[str, Any]:
        return _json_safe({
            "run_id": self.run_id,
            "workflow_id": self.workflow.get("id", ""),
            "workflow_name": self.workflow.get("name", ""),
            "status": self.status,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "sys_vars": self.sys_vars,
            "pending_gate": self.pending_gate,
            "node_states": self.node_states,
            "active_edges": self.active_edges,
            "node_outputs": self.node_outputs,
            "steps": self.steps,
        })

    def persist_trace(self) -> dict[str, Any]:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        snap = self.to_trace_dict()
        tmp = self.run_dir / "trace.tmp"
        tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.run_dir / "trace.json")
        if self.on_update:
            try:
                self.on_update(snap)
            except Exception:
                pass
        return snap

    def resolve_human_gate(self, decision: str, guidance: str = "") -> bool:
        """由外部 Web API 唤醒正在等待人工确认的闸门。"""
        dec = "approve" if str(decision or "").strip().lower() in ("approve", "ok", "yes", "pass") else "reject"
        with self._gate_lock:
            if self.pending_gate is None:
                return False
            self._gate_decision = dec
            self._gate_guidance = str(guidance or "").strip()
            self._gate_event.set()
            return True

    def wait_for_human_gate(
        self,
        *,
        node_id: str,
        title: str,
        summary: str,
        preview_images: list[dict[str, str]],
    ) -> tuple[str, str]:
        if self._gate_auto is not None:
            return self._gate_auto
        with self._gate_lock:
            self._gate_event.clear()
            self.pending_gate = {
                "node_id": node_id,
                "title": title,
                "summary": summary,
                "preview_images": preview_images,
                "requested_at": _now_str(),
            }
            self.status = "waiting_human"
            self.node_states[node_id]["status"] = "waiting_human"
        self.persist_trace()

        try:
            while not self._gate_event.wait(timeout=0.25):
                self.check_stop()
        finally:
            with self._gate_lock:
                dec = self._gate_decision
                guide = self._gate_guidance
                self.pending_gate = None
                if self.status == "waiting_human":
                    self.status = "running"
            self.persist_trace()
        return dec, guide


class WorkflowEngine:
    """DAG + 受控回边具身工作流调度引擎。"""

    def __init__(self, *, root: Path, services: dict[str, Any]) -> None:
        self.root = Path(root)
        self.services = services

    def run(
        self,
        workflow: dict[str, Any],
        *,
        run_id: str,
        run_dir: Path,
        initial_sys_vars: dict[str, Any] | None = None,
        stop_check: Callable[[], bool] | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
        gate_auto_decision: tuple[str, str] | None = None,
        ctx_out: list[WorkflowRuntimeContext] | None = None,
    ) -> dict[str, Any]:
        check = validate_workflow(workflow, known_node_types=set(NODE_EXECUTORS))
        if not check["valid"]:
            raise WorkflowValidationError("工作流校验失败：" + "；".join(check["errors"]))

        ctx = WorkflowRuntimeContext(
            run_id=run_id,
            run_dir=run_dir,
            root=self.root,
            workflow=workflow,
            services=self.services,
            initial_sys_vars=initial_sys_vars,
            stop_check=stop_check,
            on_update=on_update,
            gate_auto_decision=gate_auto_decision,
        )
        if ctx_out is not None:
            ctx_out.append(ctx)

        node_map = {str(n["id"]): n for n in workflow["nodes"]}
        edges = list(workflow.get("edges") or [])
        start_node = next(n for n in workflow["nodes"] if n.get("type") == "start")
        max_total_steps = max(5, min(200, int((workflow.get("defaults") or {}).get("max_total_steps") or 50)))

        # 保存工作流快照，便于历史回放复核
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "workflow.json").write_text(json.dumps(workflow, ensure_ascii=False, indent=2), encoding="utf-8")
        ctx.persist_trace()

        queue: deque[str] = deque([str(start_node["id"])])
        executed_steps = 0

        try:
            while queue:
                ctx.check_stop()
                nid = queue.popleft()
                node = node_map[nid]
                if node.get("disabled"):
                    ctx.node_states[nid]["status"] = "skipped"
                    ctx.persist_trace()
                    continue

                executed_steps += 1
                if executed_steps > max_total_steps:
                    raise RuntimeError(f"工作流执行步数超过安全熔断上限（{max_total_steps} 步），已自动中止")

                visit = ctx.visit_counts.get(nid, 0) + 1
                ctx.visit_counts[nid] = visit
                ctx.current_node_id = nid
                ctx.node_states[nid].update(status="running", visits=visit, error="")
                ctx.persist_trace()

                t0 = time.monotonic()
                node_dir = run_dir / f"{executed_steps:02d}_{nid}_v{visit}"
                try:
                    res: NodeResult = execute_node(node, ctx, node_dir)
                except WorkflowStopped:
                    raise
                except Exception as exc:
                    dur_ms = round((time.monotonic() - t0) * 1000.0, 1)
                    ctx.node_states[nid].update(status="error", duration_ms=dur_ms, error=str(exc))
                    ctx.steps.append({
                        "step": executed_steps,
                        "node_id": nid,
                        "node_type": node.get("type"),
                        "title": node.get("title") or nid,
                        "visit": visit,
                        "status": "error",
                        "duration_ms": dur_ms,
                        "error": str(exc),
                        "logs": [],
                        "outputs": {},
                        "preview_images": [],
                    })
                    raise

                dur_ms = round((time.monotonic() - t0) * 1000.0, 1)
                ctx.node_outputs[nid] = res.outputs
                ctx.node_states[nid].update(
                    status="ok",
                    duration_ms=dur_ms,
                    branch=res.branch,
                    error="",
                    preview_images=res.preview_images,
                )
                ctx.steps.append({
                    "step": executed_steps,
                    "node_id": nid,
                    "node_type": node.get("type"),
                    "title": node.get("title") or nid,
                    "visit": visit,
                    "status": "ok",
                    "branch": res.branch,
                    "duration_ms": dur_ms,
                    "logs": res.logs,
                    "outputs": res.outputs,
                    "preview_images": res.preview_images,
                })

                # 沿匹配出口路由至下游节点
                matched_edges = [
                    e for e in edges
                    if str(e.get("source")) == nid and str(e.get("sourceHandle") or "out") == res.branch
                ]
                ctx.active_edges = [str(e.get("id") or f"{e.get('source')}->{e.get('target')}") for e in matched_edges]
                for edge in matched_edges:
                    target_id = str(edge["target"])
                    if target_id in node_map and target_id not in queue:
                        queue.append(target_id)
                ctx.persist_trace()

            ctx.status = "completed"
        except WorkflowStopped as exc:
            ctx.status = "stopped"
            ctx.error = str(exc)
        except Exception as exc:
            ctx.status = "failed"
            ctx.error = str(exc)
        finally:
            ctx.finished_at = _now_str()
            ctx.active_edges = []
            final_trace = ctx.persist_trace()
        return final_trace


def test_single_node(
    workflow: dict[str, Any],
    *,
    node_id: str,
    root: Path,
    services: dict[str, Any],
    run_dir: Path,
    seed_outputs: dict[str, dict[str, Any]] | None = None,
    initial_sys_vars: dict[str, Any] | None = None,
    gate_auto_decision: tuple[str, str] = ("approve", "单节点试跑自动放行"),
) -> dict[str, Any]:
    """复用已有上下文产物，单独试跑画布中的某一个节点（不触发上下游）。"""
    node_map = {str(n["id"]): n for n in (workflow.get("nodes") or []) if isinstance(n, dict) and n.get("id")}
    if node_id not in node_map:
        raise WorkflowValidationError(f"工作流中不存在节点：{node_id}")
    node = node_map[node_id]

    ctx = WorkflowRuntimeContext(
        run_id=run_dir.name,
        run_dir=run_dir,
        root=root,
        workflow=workflow,
        services=services,
        initial_sys_vars=initial_sys_vars,
        seed_outputs=seed_outputs,
        gate_auto_decision=gate_auto_decision,
    )
    ctx.current_node_id = node_id
    t0 = time.monotonic()
    node_dir = run_dir / f"test_{node_id}"
    try:
        res = execute_node(node, ctx, node_dir)
        dur_ms = round((time.monotonic() - t0) * 1000.0, 1)
        return _json_safe({
            "ok": True,
            "node_id": node_id,
            "node_type": node.get("type"),
            "duration_ms": dur_ms,
            "branch": res.branch,
            "logs": res.logs,
            "outputs": res.outputs,
            "preview_images": res.preview_images,
            "run_id": run_dir.name,
        })
    except Exception as exc:
        dur_ms = round((time.monotonic() - t0) * 1000.0, 1)
        return _json_safe({
            "ok": False,
            "node_id": node_id,
            "node_type": node.get("type"),
            "duration_ms": dur_ms,
            "error": str(exc),
            "run_id": run_dir.name,
        })


test_single_node.__test__ = False  # 避免被 pytest 误收集为测试用例
