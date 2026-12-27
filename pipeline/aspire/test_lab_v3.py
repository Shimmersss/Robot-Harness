"""覆盖配对统计、后台进程、恢复、跨回合完整性及本地技能版本。"""
import time

import pytest

from pipeline.aspire.lab_v3 import ACTIVE, Lab, expected, parse_config
from pipeline.aspire.paired_v3 import pair_stats, read_json, write_json


def test_pairing_ignores_half_finished_examples():
    def row(pair, role, success):
        return dict(pair=pair, role=role, success=success, disturbance="none",
                    recovered=False, fitness_score=int(success), failure_reason="" if success else "miss_box")
    rows = [row(1, "baseline", True), row(2, "feedback", True), row(3, "baseline", False)]
    assert pair_stats(rows)["pairs"] == 0
    result = pair_stats(rows + [row(1, "feedback", False), row(2, "baseline", False)])
    assert result["pairs"] == 2
    assert result["improved"] == result["regressed"] == 1
    assert result["feedback"]["success_rate"] == result["baseline"]["success_rate"] == .5
    assert result["per_disturbance"]["none"] == dict(baseline=1, feedback=1, pairs=2)
    assert expected(parse_config({"disturbance": "all", "repeats": 3})) == 48
    assert expected(parse_config({"mode": "evolve"})) == 14


def test_interrupted_status_is_detected_without_using_pid(tmp_path):
    lab = Lab(tmp_path)
    folder = lab.jobs / ("sim_" + "2" * 32)
    folder.mkdir(parents=True)
    write_json(folder / "job.json", {"status": "running", "done": 4, "total": 9})
    status = Lab(tmp_path).status(folder.name)
    assert status["status"] == "interrupted" and status["done"] == 4
    assert lab.cancel(folder.name)["status"] == "interrupted"
    assert not (folder / "cancel").exists()


def wait_job(lab, job_id):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        job = lab.status(job_id)
        if job["status"] not in ACTIVE:
            return job
        time.sleep(.1)
    lab.cancel(job_id)
    pytest.fail("等待离线作业超时")


def test_background_cancel_resume_save_and_replay(tmp_path):
    lab = Lab(tmp_path)
    job = lab.start({"mode": "compare", "arm": "left", "seed": 42, "disturbance": "offset"})
    key = job["id"]
    # 第二个实例模拟浏览器或服务重启。正在运行的任务不能同时在新进程续跑。
    other = Lab(tmp_path)
    with pytest.raises(ValueError, match="已在运行"):
        other.resume(key)
    other.cancel(key)
    assert wait_job(lab, key)["status"] == "cancelled"
    assert not lab.memory().search()
    with pytest.raises(ValueError, match="未完成"):
        lab.save(key)
    lab.resume(key)
    job = wait_job(other, key)
    assert job["status"] == "completed", job.get("error")
    assert job["done"] == job["total"] == 2
    assert other.detail(key)["summary"]["pairs"] == 1
    with pytest.raises(ValueError, match="已经完成"):
        lab.resume(key)
    assert job["skill"]["version"] == 1
    feedback = "pair_001_feedback"
    replay = lab.replay(key, feedback)
    assert replay["ok"] and replay["frame_count"] == len(other.episode(key, feedback)["trace"])
    assert lab.frame(key, feedback, 0).read_bytes().startswith(b"\x89PNG")
    # 模拟自动入库后丢失了回执。重试不应增加技能版本。
    folder = lab.folder(key)
    job.pop("skill")
    job["memory_error"] = "保存回执失败"
    write_json(folder / "job.json", job)
    assert lab.save(key)["duplicate"]
    assert other.status(key)["skill"]["version"] == 1
    assert "memory_error" not in other.status(key)

    episodes = folder / "episodes"
    directory = episodes / feedback
    backup = directory.rename(episodes / "backup")
    initial = episodes / "pair_001_baseline"
    initial.rename(directory)
    with pytest.raises(ValueError, match="不匹配"):
        lab.replay(key, feedback)
    directory.rename(initial)
    backup.rename(directory)
    # 即使修改后的外层文件是合法 JSON，续跑仍须发现内容变化。
    file = directory.with_suffix(".json")
    record = read_json(file)
    write_json(file, {**record, "attempts": 99})
    state = other.status(key)
    write_json(folder / "job.json", {**state, "status": "interrupted"})
    lab.resume(key)
    end = wait_job(lab, key)
    assert end["status"] == "failed" and "损坏" in end["error"]
    assert len(lab.memory().history(state["skill"]["skill_id"])) == 1
