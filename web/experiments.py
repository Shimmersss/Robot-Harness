"""本地评测查询、补采计划、实验划分和人工复核记录，无远端或设备依赖。"""

import csv
from datetime import datetime, timezone
import fcntl
import json
import re
import secrets

from pipeline.eval.practice import coverage, review, STAGES
from pipeline.eval.runtime_logs import scan
from web import episodes
from web.job_runner import atomic_json

FIELDS = (
    "session_id",
    "model",
    "pair",
    "position",
    "arm",
    "reviewer",
    "observation",
    "hypothesis",
    "evidence",
    "episode_id",
    "correction_id",
    "scene",
    "calibration_id",
    "log_id",
)
MODES = ("live", "partial", "before_start", "replay")
TASKS = ("foam", "fold")


def _read_ledger(root):
    rows = []
    for path in root.glob("*/trial.json"):
        if path.resolve().is_relative_to(root.resolve()):
            rows.append(json.loads(path.read_text(encoding="utf8")))
    return sorted(rows, key=lambda r: r["updated"], reverse=True)


def _legacy(runs):
    path = runs / "eval_log.csv"
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return [
            {k: r.get(k) for k in ("时间", "模型", "检查点", "任务描述", "结果", "失败原因")}
            for r in csv.DictReader(stream)
        ]


def _normalize(cfg, body, old):
    row = {}
    for key in FIELDS:
        value = body.get(key, "")
        if not isinstance(value, str) or len(value) > 500 or "\0" in value:
            raise ValueError("复核字段须为 500 字以内文本")
        row[key] = value.strip()
    for key, choices in (
        ("task", TASKS),
        ("mode", MODES),
        ("result", ("success", "failure", "pending")),
        ("arm", ("left", "right", "both", "")),
        ("first_failure", ("", *STAGES)),
        ("angle", (None, 0, 15, 30)),
    ):
        value = body.get(key, row.get(key))
        if value not in choices or (key == "angle" and isinstance(value, bool)):
            raise ValueError(f"试验字段 {key} 无效")
        row[key] = value
    if not row["model"]:
        raise ValueError("请填写模型和检查点")
    for key in ("intervention", "confirmed"):
        value = body.get(key, False)
        if type(value) is not bool:
            raise ValueError("试验复核选项无效")
        row[key] = value
    if row["log_id"]:
        linked = next((r for r in scan(cfg["runs_path"]) if r["id"] == row["log_id"]), None)
        if not linked and old and old.get("log_id") == row["log_id"]:
            linked = old.get("log_summary")
        if not linked:
            raise ValueError("归档日志已变化，请刷新核对")
        row["log_summary"] = linked
        if row["mode"] == "live" and linked["mode"] in ("arm_only", "replay"):
            raise ValueError("仅手臂或回放日志不能作为完整真机尝试")
    for key, dest in (("episode_id", "bag_sha256"), ("correction_id", "correction_sha256")):
        if not row[key]:
            continue
        try:
            e = episodes.get_episode(cfg["episodes_path"], row[key])
        except (episodes.EpisodeNotFound, episodes.InvalidBag) as exc:
            if old and old.get(key) == row[key] and old.get(dest):
                row[dest] = old[dest]
                continue
            raise ValueError("关联录制不存在，请刷新") from exc
        row[dest] = e["bag_sha256"]
        if not row[dest] and row["mode"] == "live":
            raise ValueError("旧索引缺少原包摘要，请核实原包或仅填写证据编号")
    if row.get("correction_sha256") and row["correction_sha256"] == row.get("bag_sha256"):
        raise ValueError("纠正示范应来自独立原包")
    if row["first_failure"] == "human_intervention":
        row["intervention"] = True
    if row["intervention"] or row["first_failure"] or row["result"] == "failure":
        row["verdict"] = "failure"
        row["first_failure"] = row["first_failure"] or (
            "human_intervention" if row["intervention"] else "uncertain"
        )
    elif row["confirmed"] and (row["evidence"] or row["episode_id"]):
        row["verdict"] = row["result"]
    else:
        row["verdict"] = "pending"
    return row


def save_trial(cfg, body):
    identifier = body.get("trial_id") or ""
    if identifier and (not isinstance(identifier, str) or not re.fullmatch(r"T-[0-9a-f]{16}", identifier)):
        raise ValueError("试验编号无效")
    root = cfg["runs_path"] / "experiments" / "trials"
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".ledger.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = _read_ledger(root)
        old = next((r for r in existing if r["trial_id"] == identifier), None)
        if identifier and (not old or old["revision"] != body.get("revision")):
            raise ValueError("记录已更改，请刷新后复核")
        row = _normalize(cfg, body, old)
        if row["mode"] == "live":
            for other in existing:
                if other["trial_id"] == identifier or other["mode"] != "live":
                    continue
                if row["log_id"] and row["log_id"] == other.get("log_id"):
                    raise ValueError("相同日志已登记为 " + other["trial_id"])
                if row.get("bag_sha256") and other.get("bag_sha256") == row["bag_sha256"]:
                    raise ValueError("同一原包已登记为 " + other["trial_id"])
        now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        row.update(
            trial_id=identifier or "T-" + secrets.token_hex(8),
            updated=now,
            revision=old["revision"] + 1 if old else 1,
            created=old["created"] if old else now,
        )
        directory = root / row["trial_id"]
        directory.mkdir(exist_ok=bool(old))
        if old:
            atomic_json(directory / f"revision-{old['revision']}.json", old)
        atomic_json(directory / "trial.json", row)
    return row


def make_manifest(cfg, body):
    from pipeline.gr00t.experiment import build_manifest

    for key in ("train", "evaluation", "episodes"):
        value = body.get(key)
        if value is None and key == "episodes":
            continue
        if not isinstance(value, list) or not all(isinstance(i, str) and i for i in value):
            raise ValueError("请填写有效的数据集和片段清单")
    return build_manifest(
        cfg["datasets_path"],
        body["train"],
        body["evaluation"],
        body.get("episodes"),
        body.get("horizon", 16),
        body.get("denoising_steps", 4),
        body.get("allow_shared_source", False),
        strict=False,
    )


def get(cfg, action, query):
    runs, datasets = cfg["runs_path"], cfg["datasets_path"]
    if action == "history":
        from pipeline.eval.reports import history

        return history(runs, datasets)
    if action == "trajectory":
        from pipeline.eval.reports import trajectory

        return trajectory(runs, datasets, query.get("report", ""), query.get("episode", ""))
    if action == "candidates":
        from pipeline.gr00t.experiment import list_candidates

        return {"datasets": list_candidates(datasets)}
    if action == "coverage":
        return coverage(episodes.list_episodes(cfg["episodes_path"]), int(query.get("seed", "1")))
    if action == "archive":
        from pipeline.eval.archive import review_archive

        return review_archive(runs, cfg["episodes_path"])
    if action == "trials":
        rows = _read_ledger(runs / "experiments" / "trials")
        logs = scan(runs)
        items = {e["id"]: e for e in episodes.list_episodes(cfg["episodes_path"])}
        clips = [{k: e.get(k) for k in ("id", "task", "start_ns", "outcome")} for e in items.values()]
        for row in rows:
            warnings = []
            recording = items.get(row.get("episode_id"))
            correction = items.get(row.get("correction_id"))
            if row.get("episode_id") and not recording:
                warnings.append("原关联录制不在当前目录，保留原摘要")
            if recording and recording["outcome"] != "unreviewed" and recording["outcome"] != row["verdict"]:
                warnings.append("录制结论与试验结论不同，请复核")
            if row.get("log_id") and not any(log["id"] == row["log_id"] for log in logs):
                warnings.append("关联日志已变化或缺失，保留原摘要")
            row["correction_verified"] = bool(
                correction
                and correction.get("bag_sha256")
                and correction["outcome"] == "success"
                and correction.get("quality") == "passed"
                and (correction.get("sampling") or {}).get("ready") is not False
                and (correction.get("annotations") or {}).get("split") not in ("A-set", "H-eval")
                and correction["bag_sha256"] == row.get("correction_sha256")
                and correction["bag_sha256"] != row.get("bag_sha256")
            )
            if row.get("correction_id") and not row["correction_verified"]:
                warnings.append("纠正示范缺失、未通过复核、用途不符或取样有缺口")
            if warnings:
                row["warnings"] = warnings
        return dict(rows=rows, stages=STAGES, clips=clips, legacy=_legacy(runs), logs=logs, **review(rows))
    raise ValueError("未知实验查询")
