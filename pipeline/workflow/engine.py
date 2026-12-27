"""具身工作流执行引擎：DAG + 受控回边 + 人工审批闸门 + 单节点试跑 + 实时落盘 Trace。"""

from __future__ import annotations

from collections import deque
from datetime import datetime
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable

from pipeline.workflow.diagnostics import diagnose, node_error, outcome
from pipeline.workflow.nodes import NODE_EXECUTORS, NodeResult, execute_node
from pipeline.workflow.schema import SAFE_ID_RE, WorkflowValidationError, validate_workflow, resolve_template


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
        self.mode = "workflow"
        self.parent: dict[str, Any] = {}
        self.seed_outputs = dict(self.node_outputs)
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
            raise WorkflowStopped("已停止工作流调度，请单独核对现场状态")

    def to_trace_dict(self) -> dict[str, Any]:
        return _json_safe({
            "run_id": self.run_id,
            "workflow_id": self.workflow.get("id", ""),
            "workflow_name": self.workflow.get("name", ""),
            "status": self.status,
            "outcome": outcome(self.status, self.steps),
            "mode": self.mode,
            "parent": self.parent,
            "seed_outputs": self.seed_outputs,
            "diagnostics": diagnose(self.steps),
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

    def save_workflow(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run_dir / "workflow.json").write_text(
            json.dumps(self.workflow, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def run_node(self, node: dict[str, Any], *, number: int, visit: int, node_dir: Path) -> NodeResult:
        """完整运行、单步试跑和离线复盘写相同的节点证据。"""
        nid = self.current_node_id
        step = {
            "step": number, "node_id": nid, "node_type": node["type"],
            "title": node.get("title") or nid, "visit": visit,
            "status": "error", "error": "", "logs": [], "outputs": {}, "preview_images": [],
            "inputs": node.get("config") if self.services.get("offline_replay") else resolve_template(
                node.get("config") or {}, sys_vars=self.sys_vars, node_outputs=self.node_outputs
            ),
            "sys_before": dict(self.sys_vars), "artifact_dir": node_dir.name,
        }
        started = time.monotonic()
        try:
            result = execute_node(node, self, node_dir)
            self.node_outputs[nid] = result.outputs
            err = node_error(node["type"], result.outputs)
            step.update(status="error" if err else "ok", error=err, branch=result.branch,
                        logs=result.logs, outputs=result.outputs, preview_images=result.preview_images)
            return result
        except WorkflowStopped:
            step.update(status="stopped")
            raise
        except Exception as exc:
            self.node_outputs.pop(nid, None)
            step["error"] = str(exc) or type(exc).__name__
            raise
        finally:
            step["duration_ms"] = round((time.monotonic() - started) * 1000.0, 1)
            self.steps.append(step)
            self.node_states[nid].update(
                status=step["status"], visits=visit, duration_ms=step["duration_ms"],
                error=step["error"], branch=step.get("branch", ""), preview_images=step["preview_images"],
            )

    def finish(self) -> None:
        issues = [i for i in diagnose(self.steps) if not i["recovered"]]
        self.status = "failed" if issues else "completed"
        if issues:
            messages = [f"{item['node_id']} · {item['cause']}" for item in issues]
            last = self.steps[-1]
            if last["node_type"] == "loop_control" and last["outputs"].get("exhausted"):
                messages.insert(0, last["outputs"]["reason"])
            self.error = " / ".join(messages)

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
        ctx.save_workflow()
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

                node_dir = run_dir / f"{executed_steps:02d}_{nid}_v{visit}"
                res = ctx.run_node(node, number=executed_steps, visit=visit, node_dir=node_dir)
                ctx.check_stop()

                # 沿匹配出口路由至下游节点
                matched_edges = [
                    e for e in edges
                    if str(e.get("source")) == nid and str(e.get("sourceHandle") or "out") == res.branch
                ]
                # L2 的 done/finish 是模型结论，不含可编译的动作程序。
                if node["type"] == "vlm_plan" and res.outputs.get("action") in ("done", "finish", "run_bimanual_calibration"):
                    matched_edges = [e for e in matched_edges if node_map[e["target"]]["type"] != "code_compile"]
                ctx.active_edges = [str(e.get("id") or f"{e.get('source')}->{e.get('target')}") for e in matched_edges]
                for edge in matched_edges:
                    target_id = str(edge["target"])
                    if target_id in node_map and target_id not in queue:
                        queue.append(target_id)
                ctx.persist_trace()

            ctx.check_stop()
            ctx.finish()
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
    parent: dict[str, Any] | None = None,
    mode: str = "test",
    loop_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    """复用已有上下文产物，单独试跑画布中的某一个节点（不触发上下游）。"""
    node_map = {str(n["id"]): n for n in (workflow.get("nodes") or []) if isinstance(n, dict) and n.get("id")}
    if not SAFE_ID_RE.fullmatch(node_id) or node_id not in node_map:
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
    ctx.mode = mode
    ctx.parent = parent or {}
    ctx.loop_counts.update(loop_counts or {})
    ctx.sys_vars["dry_run"] = True
    ctx.save_workflow()
    try:
        ctx.run_node(node, number=1, visit=1, node_dir=run_dir / f"test_{node_id}")
        ctx.finish()
    except Exception as exc:
        ctx.status = "failed"
        ctx.error = str(exc) or type(exc).__name__
    ctx.finished_at = _now_str()
    trace = ctx.persist_trace()
    step = trace["steps"][-1]
    return {
        **step, "ok": trace["status"] == "completed", "run_id": run_dir.name,
        "error": trace["error"], "trace": trace,
    }


test_single_node.__test__ = False  # 避免被 pytest 误收集为测试用例
