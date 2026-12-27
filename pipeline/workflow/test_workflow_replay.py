"""用合成 RGB-D 和项目真实模型资产验证离线编译、复盘及工作流状态。"""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import pytest

from pipeline.aspire import agent_api
from pipeline.workflow.engine import WorkflowEngine
from pipeline.workflow.store import WorkflowStore, new_id
from pipeline.workflow.templates import get_builtin_template
from web import workflow_api

POLICY = '''def run_policy(robot, scene):
    robot.move_to("left", [0.44, 0.18, scene["table_z"] + 0.16], palm_mode="up", tag="first")
    robot.log("已完成首个航点")
'''


def _workflow():
    wf = get_builtin_template("tpl_l2_autonomous_loop")
    wf["nodes"][1]["config"].update(source_mode="replay_dir", replay_dir="room")
    wf["nodes"][-1]["config"]["max_iterations"] = 1
    return wf


def _run(root, replies):
    from pipeline.aspire.test_real_agent_loop import _make_fake_table_rgbd

    services = workflow_api._build_services(root, None)
    services["get_kin"] = lambda: workflow_api._get_lazy_kin(Path.cwd())
    services["camera_cal_path"].parent.mkdir(parents=True)
    (root / "room").mkdir()
    _make_fake_table_rgbd(root / "room", cam_cal_path=services["camera_cal_path"])
    calls = []
    def read_reply(**kwargs):
        calls.append(kwargs["payload"])
        return {"text": replies[len(calls)-1], "model": "测试回复"}
    services["vlm_fn"] = read_reply
    store = WorkflowStore(root)
    run_id = new_id("loop")
    trace = WorkflowEngine(root=root, services=services).run(
        _workflow(), run_id=run_id, run_dir=store.runs_dir / run_id,
    )
    return trace, calls


def _step(trace, kind, index=0):
    return [s for s in trace["steps"] if s["node_type"] == kind][index]["step"]


def test_raw_policy_to_real_compiler_and_offline_replay(tmp_path, monkeypatch):
    from pipeline.workflow import nodes
    from pipeline.aspire import real_code_policy

    kin = workflow_api._get_lazy_kin(Path.cwd())
    monkeypatch.setattr(workflow_api, "_get_lazy_kin", lambda _: kin)
    def forbidden(*args, **kwargs):
        pytest.fail("离线测试中不允许访问外部服务")
    monkeypatch.setattr(nodes, "_call_chat_multimodal", forbidden)
    monkeypatch.setattr(real_code_policy, "segment_3d_with_sam", forbidden)
    reply = '```json\n{"action":"run_code","reflection":"重试"}\n```\n```python\n' + POLICY + '```'
    trace, calls = _run(tmp_path, ["缺少决策", reply])
    assert trace["status"] == "completed", trace["error"]
    assert trace["outcome"] == "preview"
    assert len(calls) == 2 and "模型回复解析失败" in calls[1]["feedback_from_previous_step"]
    assert trace["diagnostics"] and all(d["recovered"] for d in trace["diagnostics"])
    outputs = trace["node_outputs"]["compile_1"]
    assert outputs["compile_ok"] and outputs["step_count"] > 1
    assert "已完成首个航点" in outputs["logs"]
    assert json.loads(Path(outputs["program_path"]).read_text())["program_type"] == "action_program_v1"

    req = {"run_id": trace["run_id"], "step": _step(trace, "code_compile", -1)}
    original = WorkflowStore(tmp_path).runs_dir / trace["run_id"]
    before = {p: p.read_bytes() for p in original.rglob("*") if p.is_file()}
    info = workflow_api.replay_node(tmp_path, req)
    assert info["fields"]["policy_code"] == POLICY.strip()
    assert info["can_replay"]
    assert Path(info["images"][0]["path"]).stat().st_size
    result = workflow_api.replay_node(tmp_path, {**req, "preview": True, "edits": {
        "policy_code": POLICY + '    robot.wait(0.12)\n',
    }})
    assert result["ok"], result["error"]
    assert "step_count" in result["changes"]
    assert "+    robot.wait(0.12)" in result["text_diff"]["policy_code"]
    assert result["after"]["step_count"] == outputs["step_count"] + 1
    child = WorkflowStore(tmp_path).load_run_trace(result["run_id"])
    assert child["parent"]["run_id"] == trace["run_id"] and child["mode"] == "replay"
    assert child["sys_vars"]["dry_run"] and "exec_1" not in child["node_outputs"]
    assert Path(result["preview_images"][0]["path"]).stat().st_size

    repaired = workflow_api.replay_node(tmp_path, {
        **req, "step": _step(trace, "code_compile"), "preview": True, "edits": {"policy_code": POLICY},
    })
    assert repaired["before"]["compile_ok"] is False
    assert repaired["ok"] and repaired["after"]["step_count"] == outputs["step_count"]

    no_sam = workflow_api.replay_node(tmp_path, {**req, "preview": True, "edits": {
        "policy_code": POLICY + '    robot.segment_3d(100, 100)\n',
    }})
    assert not no_sam["ok"] and "未请求 SAM" in no_sam["error"]
    first = {"run_id": trace["run_id"], "step": _step(trace, "vlm_plan")}
    assert workflow_api.replay_node(tmp_path, first)["fields"]["raw_reply"] == "缺少决策"
    corrected = workflow_api.replay_node(tmp_path, {**first, "preview": True, "edits": {
        "raw_reply": json.dumps({"action": "run_code", "policy_code": POLICY}), "task_prompt": "对照任务",
    }})
    assert corrected["ok"] and corrected["outputs"]["prompt"] == "对照任务"
    assert corrected["outputs"]["policy_code"] == POLICY
    capture = workflow_api.replay_node(tmp_path, {
        "run_id": trace["run_id"], "step": _step(trace, "capture_rgbd"), "preview": True,
        "edits": {"estimate_table_z": False},
    })
    assert capture["ok"] and capture["outputs"]["table_z"] == 0.09
    with pytest.raises(ValueError, match="只读"):
        workflow_api.replay_node(tmp_path, {
            "run_id": trace["run_id"], "step": _step(trace, "robot_execute"), "preview": True,
        })
    assert before == {p: p.read_bytes() for p in original.rglob("*") if p.is_file()}
    (original / trace["steps"][req["step"]-1]["artifact_dir"] / "camera_cal.json").unlink()
    info = workflow_api.replay_node(tmp_path, req)
    assert not info["can_replay"] and "相机标定" in info["missing"][0]


def test_malformed_reply_retry_exhaustion(tmp_path):
    trace, calls = _run(tmp_path, ["不能解析"] * 3)
    assert len(calls) == 3
    assert trace["status"] == "failed"
    assert "最大循环次数 3" in trace["error"] and "模型回复解析失败" in trace["error"]
    assert "exec_1" not in trace["node_outputs"]
    assert trace["node_states"]["compile_1"]["status"] == "error"
    assert trace["diagnostics"][0]["attempts"] == [4, 8, 12]


def test_done_is_report_not_execution(tmp_path):
    trace, calls = _run(tmp_path, ['{"action":"done"}'])
    assert len(calls) == 1 and trace["outcome"] == "reported_done"
    assert "exec_1" not in trace["node_outputs"]


@pytest.mark.parametrize("raw,ok", [('{"passed":true,"confidence":0.89}', True),
    ('{"passed":false,"reason":"未通过"}', False), ('{"passed":"true"}', False), ('错误', False)])
def test_judge_text(tmp_path, raw, ok):
    wf = {"name": "裁判", "nodes": [{"id": "judge", "type": "vlm_judge"}]}
    from pipeline.workflow.engine import test_single_node as trial
    result = trial(wf, root=tmp_path, node_id="judge", run_dir=tmp_path / "judge",
                   services={"vlm_fn": lambda **_: {"text": raw}})
    assert result["ok"] == ok
    assert result["outputs"]["passed"] == ok


def test_single_context_is_durable_and_unknown_stop_is_local(tmp_path, monkeypatch):
    wf = {"name": "条件", "nodes": [
        {"id": "begin", "type": "start", "config": {"task_prompt": "抓取"}},
        {"id": "check", "type": "if_else", "config": {
            "left_expr": "{{begin.task_prompt}}", "operator": "eq", "right_value": "抓取",
        }},
    ], "edges": []}
    begin = workflow_api.test_node_run(tmp_path, None, {"workflow": wf, "node_id": "begin"})
    req = {"workflow": wf, "node_id": "check", "seed_run_id": begin["run_id"]}
    test = workflow_api.test_node_run(tmp_path, None, req)
    assert test["outputs"]["matched"]
    assert test["run_id"] != begin["run_id"]
    record = WorkflowStore(tmp_path).load_run_trace(test["run_id"])
    assert record["node_outputs"]["begin"]["task_prompt"] == "抓取"
    assert record["node_outputs"]["check"]["matched"]
    with pytest.raises(FileNotFoundError):
        workflow_api.test_node_run(tmp_path, None, {**req, "seed_run_id": "missing"})
    active = {name: {"trace": {"status": "running"}, "stop_flag": {"stop": False}} for name in ("a", "b")}
    monkeypatch.setattr(workflow_api, "_ACTIVE", active)
    for run_id in ("", "missing", test["run_id"]):
        with pytest.raises(ValueError):
            workflow_api.stop_workflow_run({"run_id": run_id})
    assert not any(v["stop_flag"]["stop"] for v in active.values())
    assert workflow_api.stop_workflow_run({"run_id": "a"})["status"] == "stopping"
    assert active["a"]["stop_flag"]["stop"] and not active["b"]["stop_flag"]["stop"]


def test_unique_profile_and_workflow_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_api.time, "time", lambda: 1000)
    monkeypatch.setattr(agent_api, "keyring_configuration", lambda: {})
    path = tmp_path / "test.local.json"
    def create(i):
        agent_api.save_model_profile({"name": str(i), "model": "offline", "base_url": "http://localhost"}, path)
        return WorkflowStore(tmp_path).save_workflow(_workflow())["id"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(create, range(12)))
    profiles = agent_api.list_model_profiles(path)["profiles"]
    assert len({p["id"] for p in profiles}) == len(set(ids)) == 12
    assert len(WorkflowStore(tmp_path).list_workflows()) == 12
    agent_api.save_model_profile({"id": profiles[0]["id"], "name": "编辑", "model": "offline",
                                  "base_url": "http://localhost"}, store_path=path)
    assert len(agent_api.list_model_profiles(path)["profiles"]) == 12
    path.write_text("{")
    with pytest.raises(ValueError):
        create(13)
    assert path.read_text() == "{"


def test_stop_one_of_two_concurrent_previews(tmp_path):
    import time

    wf = {"name": "并发预演", "nodes": [
        {"id": "begin", "type": "start"}, {"id": "pause", "type": "human_gate"},
    ], "edges": [{"source": "begin", "target": "pause"}]}

    def wait_for(rid, status):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            trace = workflow_api.get_run_status(tmp_path, rid)["trace"]
            if trace["status"] == status:
                return trace
            time.sleep(.01)
        pytest.fail(f"{rid} 未到达 {status}")

    a, b = (workflow_api.start_workflow_run(tmp_path, None, {"workflow": wf, "dry_run": True})["run_id"]
            for _ in range(2))
    try:
        wait_for(a, "waiting_human")
        wait_for(b, "waiting_human")
        ack = workflow_api.stop_workflow_run({"run_id": a})
        assert ack["requested"] == [a] and not ack["stopped"]
        assert not wait_for(a, "stopped")["pending_gate"]
        assert workflow_api.get_run_status(tmp_path, b)["trace"]["status"] == "waiting_human"
        workflow_api.resume_human_gate({"run_id": b, "decision": "reject"})
        assert wait_for(b, "completed")["outcome"] == "processed"
    finally:
        for rid in (a, b):
            try:
                workflow_api.stop_workflow_run({"run_id": rid})
            except ValueError:
                pass
