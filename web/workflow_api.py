"""工作流编排器的本地 Web API 服务与后台任务管理器。"""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Any

from pipeline.aspire import agent_api
from pipeline.aspire.mesh_objects import MeshAssetStore
from pipeline.workflow.engine import WorkflowEngine, WorkflowRuntimeContext, test_single_node
from pipeline.workflow.nodes import NODE_EXECUTORS, get_node_catalog
from pipeline.workflow.schema import WorkflowValidationError, validate_workflow
from pipeline.workflow.store import WorkflowStore, new_id
from pipeline.workflow.templates import list_builtin_templates
from web import aspire_real, robot_ssh

_LOCK = threading.Lock()
_ACTIVE: dict[str, dict[str, Any]] = {}
_KIN_LOCAL = threading.local()


def _get_lazy_kin(root: Path) -> Any:
    # MuJoCo 的 data 会在求解中原地更新，不能让并发预演共用同一实例。
    if getattr(_KIN_LOCAL, "root", None) != root:
        from pipeline.aspire.kuavo_real_aspire import KuavoKinematicsSolver

        robot_xml = root / ".venv/kuavo-assets/xml/biped_s45.xml"
        hand_xml = root / ".venv/kuavo-hand-s49/xml/biped_s49.xml"
        _KIN_LOCAL.kin = KuavoKinematicsSolver(robot_xml, hand_xml)
        _KIN_LOCAL.root = root
    return _KIN_LOCAL.kin


def _build_services(root: Path, selected_robot: dict[str, Any] | None) -> dict[str, Any]:
    backend = None
    if selected_robot:
        try:
            ssh_cmd = robot_ssh.ssh_args(selected_robot)
            ssh_env = robot_ssh.ssh_env(selected_robot)
            from pipeline.aspire.real_robot_runner import SSHRealRobotBackend

            backend = SSHRealRobotBackend(ssh_cmd, ssh_env=ssh_env)
        except Exception:
            backend = None

    return {
        "camera_cal_path": root / aspire_real.DEFAULT_CAMERA_CAL_PATH,
        "hand_cal_path": root / aspire_real.DEFAULT_HAND_CAL_PATH,
        "memory_path": root / aspire_real.DEFAULT_MEMORY_PATH,
        "mesh_store_dir": root / aspire_real.DEFAULT_MESH_STORE_DIR,
        "backend": backend,
        "get_kin": lambda: _get_lazy_kin(root),
    }


def _discover_replay_rounds(root: Path, limit: int = 15) -> list[str]:
    base = root / "runs" / "aspire" / "real_loop"
    if not base.is_dir():
        return []
    found: list[tuple[float, str]] = []
    for run_dir in base.iterdir():
        if not run_dir.is_dir():
            continue
        for rdir in run_dir.glob("round_*"):
            if (rdir / "head_rgb.jpg").is_file() and (rdir / "head_depth.npy").is_file():
                try:
                    mtime = (rdir / "head_rgb.jpg").stat().st_mtime
                except OSError:
                    continue
                found.append((mtime, rdir.relative_to(root).as_posix()))
    found.sort(key=lambda item: item[0], reverse=True)
    return [p for _, p in found[:limit]]


def catalog(root: Path) -> dict[str, Any]:
    store = WorkflowStore(root)
    mesh_store = MeshAssetStore(root / aspire_real.DEFAULT_MESH_STORE_DIR)
    try:
        profiles = agent_api.list_model_profiles().get("profiles") or []
    except Exception:
        profiles = []

    with _LOCK:
        active_list = [
            {
                "run_id": rid,
                "workflow_id": info.get("workflow_id", ""),
                "status": info.get("trace", {}).get("status", "running"),
                "pending_gate": info.get("trace", {}).get("pending_gate"),
            }
            for rid, info in _ACTIVE.items()
            if info.get("trace", {}).get("status") in ("running", "waiting_human")
        ]

    runs = store.list_runs(limit=25)
    active_ids = {item["run_id"] for item in active_list}
    for run in runs:
        if run["status"] in ("running", "waiting_human") and run["run_id"] not in active_ids:
            run["status"] = "interrupted"

    return {
        "node_catalog": get_node_catalog(),
        "templates": list_builtin_templates(),
        "workflows": store.list_workflows(),
        "runs": runs,
        "profiles": profiles,
        "meshes": mesh_store.list_meshes(),
        "replay_rounds": _discover_replay_rounds(root, limit=15),
        "active_runs": active_list,
    }


def get_workflow(root: Path, wf_id: str) -> dict[str, Any]:
    return WorkflowStore(root).get_workflow(wf_id)


def save_workflow(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    wf = body.get("workflow") if isinstance(body.get("workflow"), dict) else body
    saved = WorkflowStore(root).save_workflow(wf, known_node_types=set(NODE_EXECUTORS))
    return {"workflow": saved, "workflows": WorkflowStore(root).list_workflows()}


def delete_workflow(root: Path, wf_id: str) -> dict[str, Any]:
    store = WorkflowStore(root)
    deleted = store.delete_workflow(wf_id)
    return {"deleted": deleted, "workflows": store.list_workflows()}


def validate_workflow_def(body: dict[str, Any]) -> dict[str, Any]:
    wf = body.get("workflow") if isinstance(body.get("workflow"), dict) else body
    return validate_workflow(wf, known_node_types=set(NODE_EXECUTORS))


def start_workflow_run(root: Path, selected_robot: dict[str, Any] | None, body: dict[str, Any]) -> dict[str, Any]:
    store = WorkflowStore(root)
    wf = body.get("workflow")
    if not isinstance(wf, dict):
        wf_id = str(body.get("workflow_id") or "").strip()
        if not wf_id:
            raise WorkflowValidationError("请提供 workflow 对象或 workflow_id")
        wf = store.get_workflow(wf_id)

    check = validate_workflow(wf, known_node_types=set(NODE_EXECUTORS))
    if not check["valid"]:
        raise WorkflowValidationError("工作流校验失败：" + "；".join(check["errors"]))

    dry_run = bool(body.get("dry_run", True))
    task_prompt = str(body.get("task_prompt") or (wf.get("defaults") or {}).get("task_prompt") or "").strip()
    arm_pref = str(body.get("arm_preference") or (wf.get("defaults") or {}).get("arm_preference") or "auto").strip()
    run_id = new_id("wfr")
    run_dir = store.runs_dir / run_id
    stop_flag = {"stop": False}

    # 如果非预演且包含真机动作，确保没有其他正在运行的真机工作流
    with _LOCK:
        running_live = [
            rid for rid, info in _ACTIVE.items()
            if info.get("trace", {}).get("status") in ("running", "waiting_human") and not info.get("dry_run", True)
        ]
        if not dry_run and running_live:
            raise WorkflowValidationError(f"已有真机工作流 {running_live[0]} 正在运行，请先等待完成或停止")
        _ACTIVE[run_id] = {
            "workflow_id": str(wf.get("id") or ""),
            "dry_run": dry_run,
            "stop_flag": stop_flag,
            "ctx_holder": [],
            "trace": {"run_id": run_id, "status": "running", "node_states": {}, "steps": []},
        }

    services = _build_services(root, selected_robot)
    engine = WorkflowEngine(root=root, services=services)

    def _on_update(trace_snap: dict[str, Any]) -> None:
        with _LOCK:
            if run_id in _ACTIVE:
                _ACTIVE[run_id]["trace"] = trace_snap

    def _worker() -> None:
        try:
            trace = engine.run(
                wf,
                run_id=run_id,
                run_dir=run_dir,
                initial_sys_vars={
                    "task_prompt": task_prompt,
                    "arm_preference": arm_pref,
                    "dry_run": dry_run,
                },
                stop_check=lambda: bool(stop_flag["stop"]),
                on_update=_on_update,
                ctx_out=_ACTIVE[run_id]["ctx_holder"],
            )
            _on_update(trace)
            # 完成后从已原子写入的记录读取，释放图像路径、节点输出和临时运行上下文。
            with _LOCK:
                _ACTIVE.pop(run_id, None)
        except Exception as exc:
            with _LOCK:
                if run_id in _ACTIVE:
                    _ACTIVE[run_id]["trace"] = {
                        "run_id": run_id,
                        "status": "failed",
                        "error": str(exc),
                        "node_states": {},
                        "steps": [],
                    }

    th = threading.Thread(target=_worker, name=f"wf-{run_id}", daemon=True)
    th.start()
    return {"run_id": run_id, "status": "running", "dry_run": dry_run}


def get_run_status(root: Path, run_id: str) -> dict[str, Any]:
    rid = str(run_id or "").strip()
    with _LOCK:
        live_info = _ACTIVE.get(rid)
        if live_info and live_info.get("trace"):
            return {"trace": {**live_info["trace"], "stopping": bool(live_info.get("stop_flag", {}).get("stop"))}}
    trace = WorkflowStore(root).load_run_trace(rid)
    if trace.get("status") in ("running", "waiting_human"):
        trace.update(status="interrupted", pending_gate=None, error="运行上下文已丢失，未确认执行结果")
    return {"trace": trace}


def resume_human_gate(body: dict[str, Any]) -> dict[str, Any]:
    rid = str(body.get("run_id") or "").strip()
    decision = str(body.get("decision") or "reject").strip().lower()
    guidance = str(body.get("guidance") or "").strip()
    with _LOCK:
        info = _ACTIVE.get(rid)
        ctx_list = info.get("ctx_holder") if info else None
        ctx: WorkflowRuntimeContext | None = ctx_list[0] if ctx_list else None
    if ctx is None:
        raise ValueError(f"运行 {rid} 不存在或未处于活跃状态")
    ok = ctx.resolve_human_gate(decision, guidance)
    if not ok:
        raise ValueError("当前工作流没有等待审批的人工闸门")
    return {"ok": True, "run_id": rid, "decision": decision}


def stop_workflow_run(body: dict[str, Any]) -> dict[str, Any]:
    rid = str(body.get("run_id") or "").strip()
    with _LOCK:
        info = _ACTIVE.get(rid)
        if info is None:
            raise ValueError("请指定正在运行的工作流编号，未停止任何任务")
        if info.get("trace", {}).get("status") not in ("running", "waiting_human"):
            raise ValueError("该工作流已结束，未停止任何任务")
        info["stop_flag"]["stop"] = True
        ctx_list = info.get("ctx_holder") or []
        if ctx_list:
            ctx_list[0].resolve_human_gate("reject", "用户中止工作流")
    return {"ok": True, "run_id": rid, "status": "stopping", "requested": [rid], "stopped": []}


def test_node_run(root: Path, selected_robot: dict[str, Any] | None, body: dict[str, Any]) -> dict[str, Any]:
    store = WorkflowStore(root)
    wf = body.get("workflow")
    if not isinstance(wf, dict):
        wf_id = str(body.get("workflow_id") or "").strip()
        if not wf_id:
            raise WorkflowValidationError("请提供 workflow 对象或 workflow_id")
        wf = store.get_workflow(wf_id)

    node_id = str(body.get("node_id") or "").strip()
    if not node_id:
        raise WorkflowValidationError("请指定要试跑的 node_id")

    seed_outputs: dict[str, dict[str, Any]] = {}
    initial_sys: dict[str, Any] = {"dry_run": True}
    seed_run_id = str(body.get("seed_run_id") or "").strip()
    if seed_run_id:
        tr = store.load_run_trace(seed_run_id)
        seed_outputs = dict(tr.get("node_outputs") or {})
        initial_sys.update(tr.get("sys_vars") or {})
        initial_sys["dry_run"] = True
    if isinstance(body.get("seed_outputs"), dict):
        seed_outputs.update(body["seed_outputs"])

    run_id = new_id("wftest")
    run_dir = store.runs_dir / run_id
    services = _build_services(root, selected_robot)
    return test_single_node(
        wf,
        node_id=node_id,
        root=root,
        services=services,
        run_dir=run_dir,
        seed_outputs=seed_outputs,
        initial_sys_vars=initial_sys,
        parent={"run_id": seed_run_id} if seed_run_id else None,
        loop_counts={k: v["iteration"] for k, v in seed_outputs.items()
                     if isinstance(v, dict) and isinstance(v.get("iteration"), int)},
    )


def replay_node(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    from pipeline.workflow.replay import replay

    return replay(WorkflowStore(root), body, lambda: _get_lazy_kin(root))


def read_run_image(root: Path, run_id: str, raw_path: str) -> tuple[bytes, str]:
    return WorkflowStore(root).read_run_image(run_id, raw_path)
