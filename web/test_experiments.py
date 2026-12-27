"""用临时索引和人工填写的试验记录验证计数边界，不接触真实录制或设备。"""

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import pytest

from pipeline.eval.practice import coverage
from web import episodes, experiments


def entry(i, split="H-train", angle=0, position="P1", outcome="success", **kwargs):
    annotations = dict(
        session_id="s1", arm="right", full_reach=True, split=split, angle=angle, position=position
    )
    annotations.update(kwargs)
    return dict(
        id=f"{i:064x}",
        task="put the foam block in the box",
        start_ns=i,
        bag_sha256=f"{i:064x}",
        outcome=outcome,
        annotations=annotations,
        quality="passed",
    )


def test_plan_blocks_and_balanced_rounds():
    data = coverage([])
    train, held, auto = data["groups"]
    assert [(g["goal"], len(g["plan"])) for g in data["groups"]] == [(54, 54), (10, 10), (18, 18)]
    assert sum(p["angle"] == 15 and p["position"] == "P5" for p in held["plan"]) == 2
    for n in (1, 2, 3):
        at = {(x["position"], x["angle"]) for x in train["plan"] if x["round"] == n}
        assert len(at) == 18
    assert coverage([], seed=1) == data
    assert coverage([], seed=2)["groups"][0]["plan"] != train["plan"]


def test_attempts_and_failures_not_replaced():
    data = coverage(
        [
            entry(1),
            entry(2, outcome="failure"),
            entry(3, full_reach=False),
            entry(4, arm="left"),
            entry(5, split="H-eval", position="E1"),
            entry(6, split="A-set", outcome="failure"),
            dict(entry(7, split="A-set", position="P2"), sampling={"ready": False}),
            dict(entry(8), sampling={"ready": False}),
            entry(9, split="trial"),
            entry(10, position="E4"),
        ]
    )
    train, held, auto = data["groups"]
    assert train["done"] == 1 and train["cells"][0]["need"] == 2
    assert train["cells"][0]["total"] == 5
    assert held["done"] == 1 and auto["done"] == 2
    assert auto["ids"] == [entry(6)["id"]]
    assert len(data["unassigned"]) == 1 and data["shared_sessions"] == ["s1"]


def test_conflicting_review_or_cross_split_is_not_independent():
    a = entry(1)
    b = dict(entry(2), bag_sha256=a["bag_sha256"])
    assert coverage([a, b])["groups"][0]["done"] == 1
    b["outcome"] = "failure"
    for order in ([a, b], [b, a]):
        cell = coverage(order)["groups"][0]["cells"][0]
        assert cell["total"] == 1 and not cell["passed"] and not cell["success"] and not cell["failed"]
    b.update(annotations=entry(2, "H-eval", position="E1")["annotations"], outcome="success")
    data = coverage([a, b, dict(entry(3), task="fold shirt")])
    assert all(g["done"] == 0 for g in data["groups"])


@pytest.fixture
def cfg(tmp_path):
    root = tmp_path / "datasets" / "raw-episodes"
    root.mkdir(parents=True)
    for i in (1, 2, 3):
        e = entry(i)
        with sqlite3.connect(root / (e["id"] + ".sqlite3")) as db:
            db.executescript(episodes.SCHEMA)
            db.execute("INSERT INTO episode VALUES(?,?)", (json.dumps(e), e["outcome"]))
        db.close()
    return dict(runs_path=tmp_path / "runs", datasets_path=root.parent, episodes_path=root)


def trial(model="a", **kwargs):
    data = dict(
        mode="live",
        task="foam",
        model=model,
        position="P1",
        session_id="s1",
        pair="ab",
        result="success",
        angle=30,
        arm="right",
        first_failure="",
        confirmed=True,
        evidence="reviewed",
    )
    data.update(kwargs)
    return data


def test_trial_boundaries_and_evidence(cfg):
    for mode in ("partial", "replay", "before_start"):
        experiments.save_trial(cfg, trial(mode=mode))
    ok = experiments.save_trial(cfg, trial(episode_id=entry(1)["id"]))
    assert ok["bag_sha256"] == entry(1)["id"]
    with pytest.raises(ValueError, match="同一原包"):
        experiments.save_trial(cfg, trial(episode_id=entry(1)["id"]))
    with pytest.raises(ValueError, match="纠正示范"):
        experiments.save_trial(cfg, trial(episode_id=entry(2)["id"], correction_id=entry(2)["id"]))
    experiments.save_trial(cfg, trial("b", intervention=True, correction_id=entry(3)["id"]))
    experiments.save_trial(cfg, trial("b", pair="", confirmed=False))
    experiments.save_trial(cfg, trial("b", pair="", evidence=""))
    (cfg["runs_path"] / "eval_log.csv").write_text("时间,模型,结果\n1,old,成功\n", encoding="utf8")
    result = experiments.get(cfg, "trials", {})
    counts = result["counts"]
    assert (counts["total"], counts["success"], counts["failed"], counts["pending"]) == (4, 1, 1, 2)
    assert counts["intervention"] == counts["evidence"] == 1
    assert counts["wilson"][0] < 0.25 < counts["wilson"][1]
    assert result["pairs"][0]["wins"] == 1 and result["advice"][0]["corrected"] == 1
    assert len(result["legacy"]) == 1 and len(result["rows"]) == 7
    assert len(experiments.get(cfg, "coverage", {})["groups"]) == 3


@pytest.mark.parametrize(
    "mismatch", [{"calibration_id": "v2"}, {"scene": "other"}, {"session_id": ""}, {"position": ""}]
)
def test_incomparable_trials(cfg, mismatch):
    experiments.save_trial(cfg, trial())
    experiments.save_trial(cfg, trial("b", **mismatch))
    data = experiments.get(cfg, "trials", {})
    assert not data["pairs"] and data["skipped"]


def test_parallel_review_keeps_history(cfg):
    row = experiments.save_trial(cfg, trial(mode="replay"))

    def update(i):
        try:
            return experiments.save_trial(cfg, dict(row, observation=str(i)))
        except ValueError as exc:
            assert "记录已更改" in str(exc)

    with ThreadPoolExecutor(max_workers=4) as pool:
        accepted = [r for r in pool.map(update, range(8)) if r]
    assert len(accepted) == 1 and accepted[0]["revision"] == 2
    old = next(cfg["runs_path"].rglob("revision-1.json"))
    assert json.loads(old.read_text()) == row
    assert experiments.get(cfg, "trials", {})["rows"] == [dict(accepted[0], correction_verified=False)]


def test_invalid_inputs(cfg):
    for invalid in (
        {"trial_id": "../old"},
        {"model": ""},
        {"episode_id": "unknown"},
        {"angle": True},
        {"mode": "unsure"},
        {"confirmed": 1},
        {"first_failure": "unregistered"},
    ):
        with pytest.raises(ValueError):
            experiments.save_trial(cfg, trial(**invalid))
    with pytest.raises(ValueError):
        experiments.make_manifest(cfg, {"train": "../x", "evaluation": []})
    with pytest.raises(ValueError):
        experiments.get(cfg, "trajectory", {"report": "../outside", "episode": "x"})


def test_link_logs_and_keep_partial_separate(cfg):
    local = cfg["runs_path"] / "foam-box" / "batch" / "evidence"
    local.mkdir(parents=True)
    (local / "upper-01.jsonl").write_text(
        '{"t":0,"rtt_ms":11,"chunk":[[0]]}\n{"t":1,"rtt_ms":31,"chunk":[[2]]}\n'
    )
    (local / "lower-01.jsonl").write_text(
        '{"t":2,"execute":true,"arm_only":true,"decision":"hold"}\n'
        '{"t":1,"execute":true,"arm_only":true,"decision":"forward"}\ntruncated'
    )
    (local / "lower-02.jsonl").write_text('{"t":1,"execute":false,"decision":"fault"}\n')
    data = experiments.get(cfg, "trials", {})
    partial, replay = data["logs"]
    assert data["counts"]["total"] == 0 and partial["mode"] == "arm_only"
    assert partial["upper"]["median_ms"] == 21 and partial["lower"]["invalid"] == 1
    assert partial["lower"]["seconds"] is None and partial["lower"]["regressions"] == 1
    assert replay["upper"] is None and replay["mode"] == "replay"
    with pytest.raises(ValueError):
        experiments.save_trial(cfg, trial(log_id=partial["id"]))
    row = experiments.save_trial(cfg, trial(mode="partial", log_id=partial["id"]))
    (local / "lower-01.jsonl").unlink()
    newer = experiments.save_trial(cfg, dict(row, observation="核对历史"))
    assert newer["log_summary"] == partial
    assert experiments.get(cfg, "trials", {})["rows"][0]["warnings"]


def test_missing_evidence_and_unreviewed_correction(cfg):
    eid = entry(1)["id"]
    correction = entry(2)["id"]
    row = experiments.save_trial(cfg, trial(result="failure", episode_id=eid, correction_id=correction))
    with sqlite3.connect(cfg["episodes_path"] / (correction + ".sqlite3")) as db:
        db.execute("UPDATE episode SET outcome='unreviewed'")
    db.close()
    data = experiments.get(cfg, "trials", {})
    assert data["advice"][0]["corrected"] == 0
    assert len(data["rows"][0]["warnings"]) == 2
    (cfg["episodes_path"] / (eid + ".sqlite3")).unlink()
    saved = experiments.save_trial(cfg, dict(row, hypothesis="更新假设"))
    assert saved["bag_sha256"] == row["bag_sha256"]
