"""Dify 风格具身工作流引擎离线单元测试：覆盖 Schema、变量插值、分支、回环重试、熔断、人工闸门与单节点试跑。"""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time

import pytest

from pipeline.workflow.engine import WorkflowEngine, test_single_node
from pipeline.workflow.nodes import NODE_EXECUTORS
from pipeline.workflow.schema import evaluate_condition, resolve_template, validate_workflow
from pipeline.workflow.store import WorkflowStore
from pipeline.workflow.templates import BUILTIN_TEMPLATES, list_builtin_templates


def _dummy_services(tmp_path: Path, **extra):
    return {
        "camera_cal_path": tmp_path / "cam_cal.json",
        "hand_cal_path": tmp_path / "hand_cal.json",
        "memory_path": tmp_path / "memory.json",
        "mesh_store_dir": tmp_path / "meshes",
        "backend": None,
        "get_kin": lambda: None,
        **extra,
    }


def test_builtin_templates_all_valid():
    templates = list_builtin_templates()
    assert len(templates) == 4
    for tpl in templates:
        res = validate_workflow(tpl, known_node_types=set(NODE_EXECUTORS))
        assert res["valid"], f"模板 {tpl['id']} 校验失败：{res['errors']}"


def test_template_variable_resolution_and_condition_eval():
    sys_vars = {"task_prompt": "抓方块", "table_z": 0.1347, "dry_run": True}
    outputs = {"mesh_1": {"fit_rmse_mm": 3.41, "grasp_xyz": [0.5, 0.2, 0.156], "used_sam": True}}

    # 纯变量保留原始类型
    assert resolve_template("{{mesh_1.fit_rmse_mm}}", sys_vars=sys_vars, node_outputs=outputs) == 3.41
    assert resolve_template("{{mesh_1.grasp_xyz}}", sys_vars=sys_vars, node_outputs=outputs) == [0.5, 0.2, 0.156]
    # 混合字符串插值
    txt = resolve_template("任务={{sys.task_prompt}}, rmse={{mesh_1.fit_rmse_mm}}mm", sys_vars=sys_vars, node_outputs=outputs)
    assert txt == "任务=抓方块, rmse=3.41mm"

    assert evaluate_condition(3.41, "lt", "6.0") is True
    assert evaluate_condition(7.2, "lt", "6.0") is False
    assert evaluate_condition(True, "eq", "true") is True
    assert evaluate_condition("finish", "eq", "finish") is True


def test_compile_retry_loop_and_memory_roundtrip(tmp_path: Path):
    """验证回环重写：第 1 次 VLM 返回非 pass，loop_control 路由回 VLM 第 2 次通过并写记忆。"""
    calls = {"n": 0}

    def fake_vlm(*, node_type, cfg, payload, images):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"model": "mock-vlm", "text": "", "decision": {"action": "retry", "summary": "首次尝试", "policy_code": ""}}
        return {"model": "mock-vlm", "text": "", "decision": {"action": "finish", "summary": "第二次完成", "policy_code": ""}}

    wf = {
        "schema_version": "workflow_v1",
        "id": "wf_test_loop",
        "name": "测试回环",
        "defaults": {"task_prompt": "测试", "dry_run": True, "max_total_steps": 25},
        "nodes": [
            {"id": "start_1", "type": "start", "title": "起点", "pos": {"x": 0, "y": 0}, "config": {"task_prompt": "测试", "dry_run": True}},
            {"id": "plan_1", "type": "vlm_plan", "title": "规划", "pos": {"x": 200, "y": 0}, "config": {"task_prompt": "{{sys.task_prompt}}"}},
            {"id": "loop_1", "type": "loop_control", "title": "循环", "pos": {"x": 400, "y": 0}, "config": {"max_iterations": 4, "stop_expr": "{{plan_1.action}}", "stop_operator": "eq", "stop_value": "finish"}},
            {"id": "mem_1", "type": "memory_reflect", "title": "写记忆", "pos": {"x": 600, "y": 0}, "config": {"mode": "write", "lesson": "验证工作流写入经验成功"}},
        ],
        "edges": [
            {"id": "e1", "source": "start_1", "sourceHandle": "out", "target": "plan_1", "targetHandle": "in"},
            {"id": "e2", "source": "plan_1", "sourceHandle": "out", "target": "loop_1", "targetHandle": "in"},
            {"id": "e3", "source": "loop_1", "sourceHandle": "continue", "target": "plan_1", "targetHandle": "in"},
            {"id": "e4", "source": "loop_1", "sourceHandle": "done", "target": "mem_1", "targetHandle": "in"},
        ],
    }

    engine = WorkflowEngine(root=tmp_path, services=_dummy_services(tmp_path, vlm_fn=fake_vlm))
    trace = engine.run(wf, run_id="run_loop_1", run_dir=tmp_path / "runs" / "run_loop_1")
    assert trace["status"] == "completed"
    assert calls["n"] == 2
    assert trace["node_outputs"]["loop_1"]["iteration"] == 2
    assert trace["node_outputs"]["mem_1"]["count"] == 1
    assert (tmp_path / "runs" / "run_loop_1" / "trace.json").is_file()


def test_human_gate_pause_and_resume_approve_and_reject(tmp_path: Path):
    """验证人工确认闸门异步暂停 + 网页审批唤醒，且走对应 approve/reject 分支。"""
    wf = {
        "schema_version": "workflow_v1",
        "id": "wf_gate_test",
        "name": "人工闸门测试",
        "defaults": {"task_prompt": "闸门测试", "dry_run": True},
        "nodes": [
            {"id": "start_1", "type": "start", "title": "起点", "pos": {"x": 0, "y": 0}, "config": {"dry_run": True}},
            {"id": "gate_1", "type": "human_gate", "title": "人工确认", "pos": {"x": 200, "y": 0}, "config": {"prompt_title": "确认放行？"}},
            {"id": "mem_ok", "type": "memory_reflect", "title": "放行分支", "pos": {"x": 400, "y": 0}, "config": {"mode": "write", "lesson": "放行分支被执行"}},
            {"id": "mem_rej", "type": "memory_reflect", "title": "驳回分支", "pos": {"x": 400, "y": 140}, "config": {"mode": "write", "lesson": "驳回分支被执行：{{gate_1.human_guidance}}"}},
        ],
        "edges": [
            {"id": "e1", "source": "start_1", "sourceHandle": "out", "target": "gate_1", "targetHandle": "in"},
            {"id": "e2", "source": "gate_1", "sourceHandle": "approve", "target": "mem_ok", "targetHandle": "in"},
            {"id": "e3", "source": "gate_1", "sourceHandle": "reject", "target": "mem_rej", "targetHandle": "in"},
        ],
    }

    engine = WorkflowEngine(root=tmp_path, services=_dummy_services(tmp_path))
    ctx_holder = []
    out_trace = {}

    def _run():
        out_trace["v"] = engine.run(wf, run_id="run_gate", run_dir=tmp_path / "run_gate", ctx_out=ctx_holder)

    th = threading.Thread(target=_run)
    th.start()

    # 等待进入 waiting_human 状态
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if ctx_holder and ctx_holder[0].status == "waiting_human":
            break
        time.sleep(0.03)
    assert ctx_holder and ctx_holder[0].status == "waiting_human"
    assert ctx_holder[0].pending_gate["node_id"] == "gate_1"

    # 模拟操作员驳回并附带引导语
    assert ctx_holder[0].resolve_human_gate("reject", "往左偏移 1 cm") is True
    th.join(timeout=5.0)
    assert not th.is_alive()

    tr = out_trace["v"]
    assert tr["status"] == "completed"
    assert tr["node_states"]["mem_rej"]["status"] == "ok"
    assert tr["node_states"]["mem_ok"]["status"] == "pending"
    assert tr["node_outputs"]["gate_1"]["human_guidance"] == "往左偏移 1 cm"


def test_circuit_breaker_on_unguarded_cycle(tmp_path: Path):
    """验证无守卫死循环触发全局步数熔断器而非卡死。"""
    wf = {
        "schema_version": "workflow_v1",
        "id": "wf_cycle",
        "name": "熔断测试",
        "defaults": {"max_total_steps": 6},
        "nodes": [
            {"id": "start_1", "type": "start", "title": "起点", "pos": {"x": 0, "y": 0}, "config": {}},
            {"id": "if_1", "type": "if_else", "title": "恒真", "pos": {"x": 200, "y": 0}, "config": {"left_expr": "1", "operator": "eq", "right_value": "1"}},
            {"id": "if_2", "type": "if_else", "title": "恒真2", "pos": {"x": 400, "y": 0}, "config": {"left_expr": "1", "operator": "eq", "right_value": "1"}},
        ],
        "edges": [
            {"id": "e1", "source": "start_1", "sourceHandle": "out", "target": "if_1", "targetHandle": "in"},
            {"id": "e2", "source": "if_1", "sourceHandle": "true", "target": "if_2", "targetHandle": "in"},
            {"id": "e3", "source": "if_2", "sourceHandle": "true", "target": "if_1", "targetHandle": "in"},
        ],
    }
    engine = WorkflowEngine(root=tmp_path, services=_dummy_services(tmp_path))
    tr = engine.run(wf, run_id="run_cycle", run_dir=tmp_path / "run_cycle")
    assert tr["status"] == "failed"
    assert "熔断上限" in tr["error"]


def test_single_node_test_and_store_crud(tmp_path: Path):
    """验证单节点试跑复用上下文与 WorkflowStore 读写删。"""
    store = WorkflowStore(tmp_path)
    wf = {
        "id": "my_custom_wf",
        "name": "自定义测试流",
        "nodes": [
            {"id": "start_1", "type": "start", "title": "起点", "pos": {"x": 0, "y": 0}, "config": {}},
            {"id": "check_1", "type": "if_else", "title": "检查 RMSE", "pos": {"x": 220, "y": 0}, "config": {"left_expr": "{{mesh_1.fit_rmse_mm}}", "operator": "lt", "right_value": "5.0"}},
        ],
        "edges": [{"id": "e1", "source": "start_1", "sourceHandle": "out", "target": "check_1", "targetHandle": "in"}],
    }
    saved = store.save_workflow(wf, known_node_types=set(NODE_EXECUTORS))
    assert saved["id"] == "my_custom_wf"
    assert len(store.list_workflows()) == 1

    res = test_single_node(
        saved,
        node_id="check_1",
        root=tmp_path,
        services=_dummy_services(tmp_path),
        run_dir=tmp_path / "test_node_run",
        seed_outputs={"mesh_1": {"fit_rmse_mm": 3.2}},
    )
    assert res["ok"] is True
    assert res["branch"] == "true"
    assert res["outputs"]["matched"] is True

    assert store.delete_workflow("my_custom_wf") is True
    assert len(store.list_workflows()) == 0
