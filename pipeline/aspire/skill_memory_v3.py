"""离线技能记忆。保存仿真参数与证据，不加载旧程序或机器人控制模块。"""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3

from .feedback_params_v3 import DEFAULT_PARAMS, validate_params


_APP_ID = 0x4B565333  # KVS3
_SCHEMA = 1
_ARMS = {"left", "right", "both", "unknown"}


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _digest(data):
    return sha256(_json(data).encode()).hexdigest()


def _label(value, limit=128):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError("技能标签须为非空、长度合适的可打印文本")
    return value.strip()


def _count(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63:
        raise ValueError("计数或版本号无效")
    return value


def _number(value):
    if type(value) not in (float, int) or not -1e308 <= value <= 1e308:
        raise ValueError("仿真参数和分数须为有限数字")
    return float(value)


def _parameters(data):
    if not isinstance(data, dict) or data.keys() != DEFAULT_PARAMS.keys():
        raise ValueError("需要闭环仿真的完整十项参数")
    return validate_params({key: _number(value) for key, value in data.items()})


def _stats(raw):
    """保留整数分子和分母，不依赖舍入的百分比。"""
    if raw is None:
        return {"success": 0, "total": 0, "rate": None, "failures": {}, "recovered": 0}
    if not isinstance(raw, dict):
        raise ValueError("需要分组评测统计")
    n = _count(raw.get("total"))
    k = _count(raw.get("successes"))
    recovered = _count(raw.get("recovered", 0))
    failures = raw.get("failures", {})
    if k > n or recovered > k or not isinstance(failures, dict):
        raise ValueError("评测计数矛盾")
    reasons = {_label(key): _count(v) for key, v in failures.items()}
    unknown = n - k - sum(reasons.values())
    if unknown < 0:
        raise ValueError("失败原因次数超过失败总数")
    if unknown:
        reasons["unknown"] = reasons.get("unknown", 0) + unknown
    stats = {"success": k, "total": n, "rate": k / n if n else None,
             "failures": reasons, "recovered": recovered}
    if raw.get("mean_score") is not None:
        stats["mean_score"] = _number(raw["mean_score"])
    return stats


def _episode(row, split):
    if not isinstance(row, dict) or type(row.get("success")) is not bool:
        raise ValueError("回合缺少明确的任务结果")
    recovered = row.get("recovered", False)
    if type(recovered) is not bool or (recovered and not row["success"]):
        raise ValueError("恢复成功与任务结果矛盾")
    arm = row.get("arm") or "unknown"  # 感知失败时可能尚未选臂
    if arm not in ("left", "right", "unknown") or (arm == "unknown" and row["success"]):
        raise ValueError("回合手臂无效")
    episode = {
        "split": split, "arm": arm, "success": row["success"], "recovered": recovered,
        "disturbance": _label(row.get("disturbance", "none")),
        "failure_reason": "" if row["success"] else _label(row.get("failure_reason") or "unknown"),
        "attempts": _count(row.get("attempts", 1)), "fitness_score": _number(row.get("fitness_score")),
    }
    for key in ("id", "case_id"):
        if row.get(key):
            episode[key] = _label(row[key])
    case = row.get("case") if isinstance(row.get("case"), dict) else {}
    if "case_id" not in episode and case.get("id"):
        episode["case_id"] = _label(case["id"])
    expected = row.get("expected_arm") or case.get("expected_arm")
    if expected in ("left", "right"):
        episode["expected_arm"] = expected
    if row.get("seed") is not None:
        episode["seed"] = _count(row["seed"])
    if row.get("max_attempts") is not None:
        episode["max_attempts"] = _count(row["max_attempts"], 1)
    return episode


def _feedback_episode(row):
    episode = _episode(row, "feedback")
    if row.get("feedback") is not True:
        raise ValueError("只接收闭环回合，不能混入开环对照")
    events, trace = row.get("events", []), row.get("trace", [])
    if not isinstance(events, list) or not isinstance(trace, list):
        raise ValueError("回合事件及轨迹须为列表")
    # 轨迹可包含逐帧传感值。只保留阶段变化和事件，不复制图像或大数组。
    stages = []
    for step in trace:
        if not isinstance(step, dict):
            raise ValueError("轨迹阶段格式错误")
        stage = (_count(step.get("attempt", 0)), _label(step.get("stage")))
        if not stages or stages[-1] != stage:
            stages.append(stage)
    episode["stages"] = [{"attempt": attempt, "stage": stage} for attempt, stage in stages]
    episode["events"] = []
    for item in events:
        if not isinstance(item, dict):
            raise ValueError("回合事件格式错误")
        event = {"type": _label(item.get("type")), "attempt": _count(item.get("attempt", 0))}
        if isinstance(item.get("message"), str):
            event["message"] = item["message"][:240]
        if item.get("stage"):
            event["stage"] = _label(item["stage"])
        if item.get("frame_index") is not None and item["frame_index"] != -1:
            event["frame_index"] = _count(item["frame_index"])
        episode["events"].append(event)
    return episode


def _record(kind, task, scene, arm, params, train, holdout, episodes, initial_source):
    if arm not in ("left", "right", "both", "unknown") or any(
        arm != "both" and ep.get("expected_arm", ep["arm"]) not in ("unknown", arm) for ep in episodes
    ):
        raise ValueError("技能适用手臂与回合不一致")
    if initial_source is not None:
        if not isinstance(initial_source, dict):
            raise ValueError("上代技能来源无效")
        initial_source = {"skill_id": _label(initial_source.get("skill_id")),
                          "version": _count(initial_source.get("version"), 1)}
    return {
        "kind": kind, "task": _label(task), "scene": _label(scene), "arm": arm,
        "source": kind + "_v3", "trust": "holdout" if holdout["total"] else "simulation",
        "initial_source": initial_source, "params": _parameters(params),
        "train": train, "holdout": holdout, "episodes": episodes,
        "reusable": True, "recovery_events": dict(Counter(
            event["type"] for ep in episodes for event in ep.get("events", [])
        )),
    }


def _rank(row, arm):
    # 相关性、手工固定优先。按训练成功率的 Wilson 下界排序，避免一次成功压过多次复现。
    # 留出集仅用于展示和对比，不据其成功率选择下一轮种子。
    stats = row["train"]
    n, rate = stats["total"], stats["rate"]
    z = 1.96
    confidence = (
        (rate + z*z/(2*n) - z*math.sqrt((rate*(1-rate) + z*z/(4*n))/n)) / (1 + z*z/n)
        if n else 0
    )
    return (row["arm"] == arm, row["pinned"], row["reusable"],
            row["trust"] != "unverified", confidence, row["created_at"])


def _matches(row, query):
    # 匹配经验本身。直接匹配整个 JSON 会让 holdout 一词召回每条空留出统计。
    fields = ("skill_id", "source", "kind", "task", "scene", "arm", "trust", "title", "note",
              "status", "trigger", "root_cause", "candidate_id", "legacy_id")
    values = [row.get(name, "") for name in fields]
    values.extend([*row["run_ids"], *row["failures"], *row["recovery_events"]])
    for ep in row["episodes"]:
        values.extend([ep.get("case_id", ""), ep["disturbance"]])
        values.extend(event.get("message", "") for event in ep.get("events", []))
        values.extend(stage["stage"] for stage in ep.get("stages", []))
    for step in row.get("rounds", []):
        values.extend([step["action"], step["grasp_status"]])
    return any(query in value.casefold() for value in values)


def _case_keys(row, name):
    """仅在能识别具体场景时判断两个版本是否使用了同组样本。"""
    cases = [ep for ep in row["episodes"] if ep["split"] == name
             or (ep["split"] == "feedback" and name == "train")]
    if not cases or any("seed" not in ep and "case_id" not in ep for ep in cases):
        return None
    return sorted(_json([ep.get("seed"), ep.get("case_id"), ep.get("expected_arm"),
                         ep["disturbance"], ep.get("max_attempts")]) for ep in cases)


class SkillMemory:
    """同一任务、场景、臂别及来源下追加不可变版本，单独维护当前指针。"""

    def __init__(self, root: Path | str):
        self.path = Path(root).absolute() / "skills.sqlite3"

    @contextmanager
    def _db(self, *, write=False):
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise ValueError("技能库不能是符号链接")
        if not write and not self.path.exists():
            yield None
            return
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        uri = self.path.as_uri() + ("?mode=rwc" if write else "?mode=ro")
        try:
            db = sqlite3.connect(uri, uri=True, timeout=20, isolation_level=None)
            try:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                app = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if not app and not version and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                    if not write:  # 首次写入尚未提交，空快照没有可见的技能。
                        yield None
                        return
                    self._create(db)
                elif (app, version) != (_APP_ID, _SCHEMA):
                    raise ValueError("技能库类型或格式版本不兼容")
                yield db
                db.commit()
            finally:
                db.close()  # 未提交的写事务自动回滚
        except sqlite3.Error as exc:
            raise ValueError("技能库无法访问，请检查文件完整性和占用情况") from exc

    @staticmethod
    def _create(db):
        db.execute(f"PRAGMA application_id={_APP_ID}")
        db.execute(f"PRAGMA user_version={_SCHEMA}")
        db.execute("""CREATE TABLE versions(
            skill_id TEXT, version INTEGER, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
            payload TEXT NOT NULL, PRIMARY KEY(skill_id, version), UNIQUE(skill_id, fingerprint))""")
        db.execute("""CREATE TABLE heads(
            skill_id TEXT PRIMARY KEY, current INTEGER NOT NULL, pinned INTEGER NOT NULL,
            FOREIGN KEY(skill_id, current) REFERENCES versions(skill_id, version))""")
        db.execute("""CREATE TABLE sources(
            skill_id TEXT, version INTEGER, run_id TEXT NOT NULL, UNIQUE(skill_id, version, run_id),
            FOREIGN KEY(skill_id, version) REFERENCES versions(skill_id, version))""")

    @staticmethod
    def _rows(db, skill_id=None, version=None, *, active_only=False):
        if db is None:
            return
        clauses, args = [], []
        if skill_id is not None:
            clauses.append("v.skill_id=?")
            args.append(_label(skill_id))
        if version is not None:
            clauses.append("v.version=?")
            args.append(_count(version, 1))
        if active_only:
            clauses.append("v.version=h.current")
        sql = "SELECT v.*,h.current,h.pinned FROM versions v JOIN heads h USING(skill_id)"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        for item in db.execute(sql + " ORDER BY v.version DESC", args):
            key, number = item["skill_id"], item["version"]
            sources = [s[0] for s in db.execute(
                "SELECT run_id FROM sources WHERE skill_id=? AND version=? ORDER BY rowid", (key, number)
            )]
            data = json.loads(item["payload"])
            if _digest(data) != item["fingerprint"]:
                raise ValueError("技能版本内容校验失败")
            active = item["current"] == number
            yield {
                **data, "skill_id": key, "version": number, "created_at": item["created_at"],
                "run_id": sources[0] if sources else None, "run_ids": sources,
                "active": active, "pinned": active and bool(item["pinned"]),
                "fingerprint": item["fingerprint"], "duplicate": False,
            }

    def _store(self, data, run_id, *, family=""):
        if run_id is not None:
            run_id = _label(run_id)
        key = [data[k].casefold() for k in ("kind", "task", "scene", "arm")]
        skill_id = "skill-" + _digest([*key, family])[:24]
        train, holdout = data["train"], data["holdout"]
        data["failures"] = dict(Counter(train["failures"]) + Counter(holdout["failures"]))
        data["recoveries"] = train["recovered"] + holdout["recovered"]
        digest = _digest(data)
        with self._db(write=True) as db:
            match = db.execute(
                "SELECT version FROM versions WHERE skill_id=? AND fingerprint=?", (skill_id, digest)
            ).fetchone()
            if match:
                version = match[0]
            else:
                version = 1 + db.execute(
                    "SELECT COALESCE(MAX(version),0) FROM versions WHERE skill_id=?", (skill_id,)
                ).fetchone()[0]
                db.execute("INSERT INTO versions VALUES(?,?,?,?,?)", (
                    skill_id, version, digest, datetime.now(timezone.utc).isoformat(), _json(data),
                ))
                db.execute("""INSERT INTO heads VALUES(?,?,0) ON CONFLICT(skill_id)
                            DO UPDATE SET current=excluded.current WHERE heads.pinned=0""", (skill_id, version))
            if run_id is not None:
                db.execute("INSERT OR IGNORE INTO sources VALUES(?,?,?)", (skill_id, version, run_id))
            row = next(self._rows(db, skill_id, version))
            return {**row, "duplicate": bool(match)}

    def record_feedback(self, result, *, task=None, scene=None, arm=None, run_id=None, initial_source=None):
        """接收 run_episode 返回值或同参数的闭环批次。对照和留出集不混入批次。"""
        rows = result if isinstance(result, list) else [result]
        if not rows:
            raise ValueError("需要至少一个闭环回合")
        episodes = [_feedback_episode(row) for row in rows]
        params = _parameters(rows[0].get("params"))
        if any(_parameters(row.get("params")) != params for row in rows[1:]):
            raise ValueError("同一批闭环记忆不能混用参数")
        arms = {ep.get("expected_arm", ep["arm"]) for ep in episodes} - {"unknown"}
        if arm is None:
            arm = "both" if len(arms) == 2 else next(iter(arms), "unknown")
        train = _stats({
            "total": len(episodes), "successes": sum(ep["success"] for ep in episodes),
            "recovered": sum(ep["recovered"] for ep in episodes),
            "mean_score": sum(ep["fitness_score"] for ep in episodes) / len(episodes),
            "failures": dict(Counter(ep["failure_reason"] for ep in episodes if not ep["success"])),
        })
        data = _record("feedback", task or "box", scene or "randomized", arm, params, train,
                       _stats(None), episodes, initial_source)
        return self._store(data, run_id)

    def record_evolution(self, result, *, task=None, scene=None, arm=None, run_id=None, initial_source=None):
        """只收完整搜索的最佳候选，不把其余候选的失败或恢复记在最佳候选名下。"""
        if not isinstance(result, dict) or result.get("status") != "completed":
            raise ValueError("只能记录已完成的演化搜索")
        if result.get("done") != result.get("total"):
            raise ValueError("演化搜索还有未完成回合")
        best, config, rows = result.get("best"), result.get("config", {}), result.get("episodes", [])
        if not isinstance(best, dict) or not isinstance(config, dict) or not isinstance(rows, list):
            raise ValueError("演化结果格式无效")
        train, holdout = _stats(best.get("train")), _stats(best.get("holdout"))
        if not train["total"]:
            raise ValueError("缺少训练场景评测证据")
        candidate = _label(best.get("id"))
        episodes = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("演化回合格式错误")
            if row.get("split") == "holdout" and row.get("role") == "baseline":
                continue  # 基线可能同时胜出。只统计冻结后以 best 角色复测的回合。
            if row.get("candidate_id") == candidate and row.get("split") in ("train", "holdout"):
                episodes.append(_episode(row, row["split"]))
        if rows:
            for name, stats in (("train", train), ("holdout", holdout)):
                split = [ep for ep in episodes if ep["split"] == name]
                if (len(split) != stats["total"] or sum(ep["success"] for ep in split) != stats["success"]
                        or sum(ep["recovered"] for ep in split) != stats["recovered"]):
                    raise ValueError("最佳候选的回合和统计不一致")
            train_seeds = {ep["seed"] for ep in episodes if ep["split"] == "train" and "seed" in ep}
            if any(ep.get("seed") in train_seeds for ep in episodes if ep["split"] == "holdout"):
                raise ValueError("训练与留出评测出现相同场景种子")
        if initial_source is None:
            initial_source = result.get("initial_source") or config.get("initial_source")
        data = _record("evolution", task or result.get("task", "box"),
                       scene or result.get("scene", "randomized"), arm or result.get("arm", "both"),
                       best.get("params"), train, holdout, episodes, initial_source)
        data["candidate_id"] = candidate
        for key in ("manifest_sha256", "protocol"):
            if key in result:
                data[key] = _label(result[key])
        if "version" in best:
            data["candidate_version"] = _label(best["version"])
        if "seed" in config:
            data["seed"] = _count(config["seed"])
        return self._store(data, run_id)

    def search(self, task="", scene="", arm="", query="", limit=50, reusable_only=False, include_history=False):
        """任务和场景精确匹配，单臂查询兼容双臂技能；关键词可查失误、恢复、旧笔记。"""
        if not all(isinstance(s, str) for s in (task, scene, arm, query)):
            raise ValueError("检索条件须为文本")
        if arm and arm not in _ARMS:
            raise ValueError("手臂筛选无效")
        _count(limit, 1)
        task, scene, query = (s.strip().casefold() for s in (task, scene, query))
        matches = []
        with self._db() as db:
            for row in self._rows(db, active_only=not include_history):
                if reusable_only and not row["reusable"]:
                    continue
                if (task and row["task"].casefold() != task) or (scene and row["scene"].casefold() != scene):
                    continue
                if arm and row["arm"] != arm and not (arm in ("left", "right") and row["arm"] == "both"):
                    continue
                if query and not _matches(row, query):
                    continue
                matches.append(row)
        return sorted(matches, key=lambda row: _rank(row, arm), reverse=True)[:limit]

    @classmethod
    def _get(cls, db, skill_id, version=None):
        row = next(cls._rows(db, _label(skill_id), version, active_only=version is None), None)
        if row is None:
            raise ValueError("技能或版本不存在")
        return row

    def get(self, skill_id, version=None):
        with self._db() as db:
            return self._get(db, skill_id, version)

    def history(self, skill_id):
        with self._db() as db:
            rows = list(self._rows(db, _label(skill_id)))
            if not rows:
                raise ValueError("技能不存在")
            return rows

    def compare(self, skill_id, a, b):
        with self._db() as db:
            before, after = (self._get(db, skill_id, _count(i, 1)) for i in (a, b))
        changes = {}
        for name, value in before["params"].items():
            new = after["params"][name]
            if new != value:
                changes[name] = {"before": value, "after": new, "delta": new - value}
        result = {"before": before, "after": after, "changes": changes}
        for split in ("train", "holdout"):
            x, y = before[split]["rate"], after[split]["rate"]
            result[split + "_delta"] = None if x is None or y is None else y - x
            x_cases, y_cases = _case_keys(before, split), _case_keys(after, split)
            result[split + "_same_cases"] = None if x_cases is None or y_cases is None else x_cases == y_cases
        return result

    def pin(self, skill_id, version):
        """固定指定版本。传 None 解除，恢复跟随最新版。"""
        skill_id = _label(skill_id)
        with self._db(write=True) as db:
            self._get(db, skill_id, version)
            target = version if version is not None else db.execute(
                "SELECT MAX(version) FROM versions WHERE skill_id=?", (skill_id,)
            ).fetchone()[0]
            db.execute("UPDATE heads SET current=?,pinned=? WHERE skill_id=?",
                       (target, version is not None, skill_id))
            return self._get(db, skill_id)

    def rollback(self, skill_id, version):
        """回退并固定，不删除后续证据。"""
        return self.pin(skill_id, _count(version, 1))

    def seed(self, skill_id, version=None):
        row = self.get(skill_id, version)
        if not row["reusable"] or row["kind"] not in ("feedback", "evolution"):
            raise ValueError("旧版经验仅供查阅，没有可复用的仿真参数")
        return _parameters(row["params"])

    def import_legacy(self, aspire_root):
        from .skill_legacy_v3 import read_legacy

        report = {"imported": 0, "duplicates": 0, "skipped": 0, "warnings": []}
        for entry in read_legacy(Path(aspire_root), report):
            family = entry.pop("family")
            run_id = entry.pop("run_id", None)
            entry.update(params={}, initial_source=None, reusable=False, episodes=[], recovery_events={})
            for name in ("train", "holdout"):
                entry[name] = _stats(entry.get(name))
            row = self._store(entry, run_id, family=family)
            report["duplicates" if row["duplicate"] else "imported"] += 1
        return report
