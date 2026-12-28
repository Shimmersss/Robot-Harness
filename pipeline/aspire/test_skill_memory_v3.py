"""仅使用临时目录与标准库 SQLite，验证跨回合、跨进程的技能复用。"""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from .feedback_params_v3 import DEFAULT_PARAMS
from .skill_memory_v3 import SkillMemory


def trial(seed=13, arm="left", **kwargs):
    return {
        "feedback": True, "arm": arm, "seed": seed, "params": DEFAULT_PARAMS.copy(),
        "success": True, "fitness_score": 1.05, "attempts": 1,
        "case": {"id": f"{arm}-{seed}", "expected_arm": arm},
        **kwargs,
    }


def search_result(score=1, seed=42, **options):
    holdout = {"total": 1, "successes": score, "failures": {"miss": 1} if not score else {}}
    row = {**trial(seed, "right"), "candidate_id": "baseline", "case_id": f"train-{seed}"}
    check = {**row, "seed": seed + 1, "split": "holdout", "success": bool(score),
             "failure_reason": "miss" if not score else "", "case_id": f"holdout-{seed}"}
    return {
        "status": "completed", "config": {"seed": seed}, "protocol": "v3", "manifest_sha256": "test",
        "best": {"id": "baseline", "version": "frozen", "params": DEFAULT_PARAMS.copy(),
                 "train": {"total": 1, "successes": 1}, "holdout": holdout},
        "episodes": [
            {**row, "role": "baseline", "split": "train"},
            {**row, "role": "candidate", "split": "train", "candidate_id": "other", "success": False},
            {**check, "role": "baseline"}, {**check, "role": "best"},
        ],
        **options,
    }


def test_empty_queries_do_not_create_database(tmp_path):
    db = SkillMemory(tmp_path / "unwritten")
    assert db.search() == []
    for call in (db.history, db.get, db.seed):
        with pytest.raises(ValueError):
            call("missing")
    assert not db.path.parent.exists()


def test_append_deduplicate_pin_rollback_and_restart(tmp_path):
    db = SkillMemory(tmp_path)
    a = db.record_feedback(trial(), run_id="source")
    key = a["skill_id"]
    b = db.record_feedback(trial(params={**DEFAULT_PARAMS, "grasp_dx": .012}), run_id="refined")
    assert b["skill_id"] == key and b["version"] == 2
    db.pin(key, 1)
    c = db.record_feedback(trial(seed=32), run_id="new")
    assert not c["active"] and not c["pinned"]
    duplicate = db.record_feedback(trial(), run_id="repeated")
    assert duplicate["duplicate"] and duplicate["pinned"] and duplicate["run_ids"] == ["source", "repeated"]
    assert duplicate["train"]["total"] == 1
    db = SkillMemory(tmp_path)
    assert db.get(key)["version"] == 1
    assert db.pin(key, None)["version"] == 3
    assert db.rollback(key, 2)["pinned"]
    with pytest.raises(ValueError):
        db.pin(key, 4)
    assert [v["version"] for v in db.history(key)] == [3, 2, 1]
    assert db.search()[0]["version"] == 2 and len(db.search(include_history=True)) == 3
    assert db.seed(key, 1) == DEFAULT_PARAMS
    copy = db.seed(key)
    copy.clear()
    assert db.seed(key)["grasp_dx"] == .012
    diff = db.compare(key, 1, 2)
    assert diff["changes"] == {"grasp_dx": {"before": 0., "after": .012, "delta": .012}}
    assert diff["train_same_cases"] and diff["holdout_same_cases"] is None
    assert diff["train_delta"] == 0 and diff["holdout_delta"] is None
    assert db.compare(key, 1, 3)["train_same_cases"] is False


def test_feedback_preserves_diagnosis_and_retry_but_not_raw_arrays(tmp_path):
    db = SkillMemory(tmp_path)
    a = trial(recovered=True, attempts=2, disturbance="empty_grasp",
              events=[{"type": "empty_grasp", "message": "空抓", "frame_index": 0},
                      {"type": "retry", "attempt": 2, "message": "重新定位"}],
              trace=[{"stage": "close", "attempt": 1, "image": "private.jpg"}] * 2 +
                    [{"stage": "retry", "attempt": 2}])
    b = trial(arm="right", success=False, failure_reason="outside")
    record = db.record_feedback([a, b], initial_source={"skill_id": "previous", "version": 1})
    assert record["arm"] == "both"
    assert record["initial_source"] == {"skill_id": "previous", "version": 1}
    assert record["train"]["rate"] == .5 and record["holdout"]["rate"] is None
    assert record["recoveries"] == 1 and record["failures"] == {"outside": 1}
    assert record["recovery_events"] == {"empty_grasp": 1, "retry": 1}
    assert record["episodes"][0]["events"][0]["frame_index"] == 0
    assert record["episodes"][1]["expected_arm"] == "right"
    assert len(record["episodes"][0]["stages"]) == 2
    assert db.search(query="重新定位") == [record]
    assert "private.jpg" not in json.dumps(record)
    unseen = db.record_feedback(trial(arm=None, success=False, failure_reason="perception"))
    assert unseen["arm"] == "unknown" and unseen["failures"] == {"perception": 1}
    wrong = db.record_feedback(trial(arm="left", expected_arm="right", success=False, failure_reason="wrong_arm"))
    assert wrong["arm"] == "right" and wrong["episodes"][0]["arm"] == "left"
    assert not db.search(query="holdout")


def test_compatible_arms_and_sorting(tmp_path):
    db = SkillMemory(tmp_path)
    db.record_feedback(trial(arm="right"), run_id="other")
    db.record_feedback(trial(), task="other")
    db.record_feedback(trial(), scene="one")
    db.record_feedback([trial(i) for i in range(10)], scene="repeated")
    db.record_feedback([trial(), trial(arm="right")], scene="mixed")
    assert [r["scene"] for r in db.search(task="Box", arm="left")] == ["repeated", "one", "mixed"]
    assert len(db.search(task="box", arm="both")) == 1
    assert not db.search(scene="one", arm="right")
    assert db.search(query="other", limit=1)


def test_evolution_excludes_baseline_holdout_and_non_winners(tmp_path):
    db = SkillMemory(tmp_path)
    result = search_result(0)
    result["config"]["initial_source"] = {"skill_id": "seed", "version": 2}
    a = db.record_evolution(result, run_id="first")
    assert a["trust"] == "holdout" and a["initial_source"]["version"] == 2
    assert a["candidate_id"] == "baseline" and a["candidate_version"] == "frozen"
    assert len(a["episodes"]) == 2 and a["failures"] == {"miss": 1}
    assert a["train"]["rate"] == 1 and a["holdout"]["rate"] == 0
    db.record_evolution(search_result(1))
    diff = db.compare(a["skill_id"], 1, 2)
    assert diff["holdout_delta"] == 1 and diff["holdout_same_cases"]
    assert db.seed(a["skill_id"]) == DEFAULT_PARAMS
    assert db.search(query="miss") == []
    assert db.search(query="miss", include_history=True)[0]["version"] == 1


def test_incomplete_and_conflicting_evidence_is_rejected(tmp_path):
    db = SkillMemory(tmp_path)
    for bad in (None, {}, search_result(status="cancelled"), search_result(score=2)):
        with pytest.raises(ValueError):
            db.record_evolution(bad)
    collided = search_result()
    collided["episodes"][-1]["seed"] = collided["episodes"][0]["seed"]
    with pytest.raises(ValueError, match="种子"):
        db.record_evolution(collided)
    incomplete = search_result()
    incomplete["episodes"].pop()
    with pytest.raises(ValueError, match="不一致"):
        db.record_evolution(incomplete)
    for bad in ([], trial(success="false"), trial(feedback=False),
                trial(success=False, recovered=True), trial(params={"code": "pass"}),
                [trial(), trial(params={**DEFAULT_PARAMS, "release_dx": .01})]):
        with pytest.raises(ValueError):
            db.record_feedback(bad)
    for value in (True, None, float("nan"), float("inf"), -.021, "0", 10**400):
        with pytest.raises(ValueError):
            db.record_feedback(trial(params={**DEFAULT_PARAMS, "grasp_dx": value}))
    assert not db.path.exists()


def test_concurrent_processes_and_readers(tmp_path):
    code = """
from pipeline.aspire.skill_memory_v3 import SkillMemory
from pipeline.aspire.feedback_params_v3 import DEFAULT_PARAMS
import sys
for seed in range(4):
    SkillMemory(sys.argv[1]).record_feedback(dict(feedback=True, seed=seed, params=DEFAULT_PARAMS,
        arm="right", success=True, fitness_score=.9), run_id=sys.argv[2])
"""
    workers = [subprocess.Popen([sys.executable, "-B", "-c", code, str(tmp_path), str(i)],
                                cwd=Path(__file__).resolve().parents[2]) for i in range(4)]
    with ThreadPoolExecutor(5) as pool:
        reads = list(pool.map(lambda _: SkillMemory(tmp_path).search(), range(25)))
    assert all(p.wait(timeout=30) == 0 for p in workers)
    assert all(len(rows) <= 1 for rows in reads)
    db = SkillMemory(tmp_path)
    versions = db.history(db.search()[0]["skill_id"])
    assert [r["version"] for r in versions] == [4, 3, 2, 1]
    assert all(len(r["run_ids"]) == 4 for r in versions)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_legacy_sources_are_read_only_and_not_reusable(tmp_path):
    root = tmp_path / "archive"
    db = SkillMemory(tmp_path / "memory")
    marker = tmp_path / "unexpected"
    code = f"open({str(marker)!r},'w').close()"
    write(root / "skills.json", [{"title": "夹取", "run": "run-a", "mode": "box_loop",
                                 "note": "试提后核对", "task_success": False, "code": code}])
    write(root / "reflection_memory.json", [
        {"id": "m", "lesson": "空抓时复核", "source": "model_reflection", "code_snippet": code},
        {"id": "h", "lesson": "人工复核", "source": "human", "task_tag": "fold_clothes"},
    ])
    sim = root / "box_loop/kuavo/mujoco/01-foam-box-loop/0000/run-a"
    write(sim / "run.json", {"status": "finalized"})
    write(sim / "outcome.json", {"program_ok": True, "task_success": False})
    write(sim / "source/program-result.json", {
        "selected_program": code, "selected_development": {"passed": 3, "total": 4},
        "selected_held_out": {"passed": 0, "total": 1},
    })
    write(root / "real_loop/dry/run_summary.json", {
        "status": "dry_run_completed", "task_prompt": "private-text", "history": [],
    })
    write(root / "real_loop/past/run_summary.json", {
        "status": "done", "history": [{"action": "execute_grasp", "execution": {"ok": True},
                                       "grasp_feedback_diagnosis": {"grasp_status": "HOLDING_OBJECT"}}],
    })
    original = {p: p.read_bytes() for p in root.rglob("*.json")}
    assert db.import_legacy(root) == {"imported": 6, "duplicates": 0, "skipped": 0, "warnings": []}
    assert db.import_legacy(root)["duplicates"] == 6
    assert original == {p: p.read_bytes() for p in root.rglob("*.json")}
    assert db.search(task="fold_clothes")[0]["trust"] == "reviewed"
    assert db.search(query="空抓")[0]["trust"] == "unverified"
    sim_row = next(row for row in db.search(task="box") if row["kind"] == "legacy_run")
    assert sim_row["task_success"] is False and sim_row["train"]["rate"] == .75
    assert sim_row["holdout"]["rate"] == 0
    assert db.search(scene="dry_run")[0]["dry_run"]
    assert db.search(scene="real_loop")[0]["task_success"] is None
    assert not marker.exists() and not db.search(reusable_only=True)
    for row in db.search():
        assert code not in str(row) and "private-text" not in str(row)
        with pytest.raises(ValueError, match="旧版"):
            db.seed(row["skill_id"])


def test_corrupt_legacy_rows_and_links_do_not_hide_valid_entries(tmp_path):
    db = SkillMemory(tmp_path / "memory")
    root = tmp_path / "legacy"
    write(root / "reflection_memory.json", [None, {"lesson": "缺少 ID"}, {"id": "one", "lesson": "可导入"}])
    private = tmp_path / "other.json"
    write(private, [])
    (root / "skills.json").symlink_to(private)
    (root / "real_loop").symlink_to(tmp_path, target_is_directory=True)
    report = db.import_legacy(root)
    assert report["skipped"] == 4 and report["imported"] == 1
    assert str(tmp_path) not in str(report) and db.search()[0]["note"] == "可导入"


def test_historical_rounds_and_reflection_revisions(tmp_path):
    db = SkillMemory(tmp_path / "memory")
    root = tmp_path / "legacy"
    write(root / "real_loop/first/round_01/deepseek_decision.json", {"action": "done"})
    reflection = {"id": "old", "lesson": "初步经验", "status": "candidate", "revision": 1}
    write(root / "reflection_memory.json", [reflection])
    assert db.import_legacy(root)["imported"] == 2
    old = db.search(query="done")[0]
    assert old["task_success"] is None and old["dry_run"] is None
    write(root / "reflection_memory.json", [
        {**reflection, "lesson": "已复核经验", "status": "verified", "revision": 2},
    ])
    assert db.import_legacy(root)["imported"] == 1
    versions = db.history(db.search(query="已复核")[0]["skill_id"])
    assert [v["trust"] for v in versions] == ["reviewed", "unverified"]


def test_wrong_schema_or_modification_is_reported(tmp_path):
    db = SkillMemory(tmp_path)
    row = db.record_feedback(trial())
    with sqlite3.connect(db.path) as conn:
        conn.execute("UPDATE versions SET payload='{}'")
    with pytest.raises(ValueError, match="校验"):
        db.seed(row["skill_id"])
    with sqlite3.connect(db.path) as conn:
        conn.execute("PRAGMA user_version=999")
    with pytest.raises(ValueError, match="版本"):
        db.record_feedback(trial())
