"""在本机 KuavoBoxEnv 中搜索闭环参数，按训练表现选优后一次性评测留出集。"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from copy import deepcopy
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
from statistics import median

from pipeline.aspire.feedback_params_v3 import PARAM_BOUNDS, validate_params
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML, read_json, write_json


SCOPE = {"task": "box", "scene": "randomized", "arm": "both"}
LIMITS = {
    "seed": (0, 2**32 - 1),
    "generations": (1, 50),
    "population": (1, 32),
    "train_cases": (1, 100),
    "holdout_cases": (1, 100),
}
_PROTOCOL = "kuavo-box-evolution-v3.0"
_TRIAL = {"feedback": True, "max_attempts": 2, "disturbance": "none"}


def _digest(data) -> str:
    encoded = json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _validate(config: dict) -> None:
    for key, (low, high) in LIMITS.items():
        value = config[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{key} 需要 {low} 到 {high} 的整数")
    source = config["initial_source"]
    if source is not None:
        if (not isinstance(source, dict) or set(source) != {"skill_id", "version"}
                or not isinstance(source["skill_id"], str) or not source["skill_id"].strip()
                or type(source["version"]) is not int or source["version"] < 1
                or not config["initial_params"]):
            raise ValueError("从技能复用时需要提供参数及 initial_source 的 skill_id 和 version")

    config["initial_params"] = validate_params(config["initial_params"])


def _cases(config: dict) -> dict:
    """奇偶分开两个种子域。固定一侧的数量不会改变另一侧的场景和变异序列。"""
    from pipeline.aspire.kuavo_box_env import sample_randomized_case

    cases = {"train": [], "holdout": []}
    seen = set()
    for parity, split in enumerate(cases):
        rng = random.Random(f"{_PROTOCOL}/{config['seed']}/{split}")
        while len(cases[split]) < config[f"{split}_cases"]:
            seed = rng.getrandbits(31) * 2 + parity
            side = ("left", "right")[(config["seed"] + len(cases[split])) % 2]
            case = sample_randomized_case(seed, side=side)
            geometry = _digest({k: v for k, v in case.items() if k != "id"})
            if geometry not in seen:
                cases[split].append({"seed": seed, "case": case})
                seen.add(geometry)
    return cases


def _manifest(config: dict) -> dict:
    import mujoco
    import numpy
    import scipy

    files = [ROBOT_XML, HAND_XML, Path(__file__)]
    files.extend(Path(__file__).with_name(name) for name in (
        "feedback_v3.py", "feedback_rgbd_v3.py", "feedback_params_v3.py",
        "kuavo_box_env.py", "qiangnao_mapping.py",
    ))
    return {
        **SCOPE, "protocol": _PROTOCOL, "config": config, "controller": _TRIAL,
        "cases": _cases(config),
        "source_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        "runtime": {
            "python": platform.python_version(), "mujoco": mujoco.__version__,
            "numpy": numpy.__version__, "scipy": scipy.__version__,
        },
    }


def _stats(rows: list[dict]) -> dict:
    count = sum(r["success"] for r in rows)
    return {
        "total": len(rows), "successes": count, "success_rate": count / len(rows),
        "mean_score": round(math.fsum(r["fitness_score"] for r in rows) / len(rows), 8),
        "attempts": sum(r["attempts"] for r in rows),
        "recovered": sum(r["recovered"] for r in rows),
        "failures": dict(Counter(r["failure_reason"] for r in rows if not r["success"])),
    }


def _rank(candidate: dict) -> tuple:
    train = candidate["train"]
    return train["successes"], train["mean_score"], -train["attempts"]


def _comparison(result: dict, split: str) -> dict:
    baseline, best = result["baseline"], result["best"]
    rows = [r for r in result["episodes"] if r["split"] == split]
    before = {r["case_id"]: r["success"] for r in rows if r["role"] == "baseline"}
    # 最优参数可能就是初始参数。训练复用基线成绩，留出则仍有两个独立回合。
    if split == "train":
        after = {r["case_id"]: r["success"] for r in rows if r["candidate_id"] == best["id"]}
    else:
        after = {r["case_id"]: r["success"] for r in rows if r["role"] == "best"}
    if before.keys() != after.keys() or len(before) != baseline[split]["total"]:
        raise ValueError("场景不完整，无法配对比较")
    return {
        "pairs": len(before), "improved": sum(not before[k] and after[k] for k in before),
        "regressed": sum(before[k] and not after[k] for k in before),
        "success_rate_delta": best[split]["success_rate"] - baseline[split]["success_rate"],
        "mean_score_delta": round(best[split]["mean_score"] - baseline[split]["mean_score"], 8),
    }


def _guidance(params: dict, rows: list[dict]) -> dict:
    """只用已结束的训练回合诊断。绝不向单回合控制器回传仿真真值。"""
    evidence = Counter()
    proposals = defaultdict(list)
    for row in rows:
        if row["split"] != "train":
            raise ValueError("留出集不能生成变异方向")
        ev = row["evaluation"]
        failure = row["failure_reason"]
        if failure:
            evidence[failure] += 1
        if failure in ("drop", "empty_grasp"):
            for key in ("grasp_dx", "grasp_dy"):
                proposals[key].append(-0.6 * params[key])
            proposals["grasp_dz"].append(-0.003 - 0.4 * params["grasp_dz"])
            proposals["approach_up"].append(0.004)
        if failure in ("low_lift", "box_moved") or ev["box_wall_hit_steps"]:
            proposals["lift_clearance"].append(0.012)
        if ev["table_collision_steps"]:
            evidence["table_contact"] += 1
            proposals["grasp_dz"].append(0.004)
        if failure == "motion":
            proposals["lift_clearance"].append(-0.008)
            proposals["approach_back"].append(-0.006)
        if failure == "self_collision":
            proposals["approach_side"].append(0.008)
        if failure == "unreleased":
            proposals["release_clearance"].append(0.007)
        # 仅已搬送到盒口附近的末态适合估算落点残差。右臂外侧与盒局部 Y 反向。
        x, y, _ = ev["block_in_box_xyz_m"]
        if (row["success"] or failure == "miss_box") and ev["box_upright"] and math.hypot(x, y) < 0.14:
            sign = 1 if row["arm"] == "left" else -1
            evidence["landing"] += 1
            proposals["release_dx"].append(-0.45 * x)
            proposals["release_dy"].append(-0.45 * sign * y)
    offsets = {k: round(min(0.012, max(-0.012, median(v))), 6) for k, v in proposals.items()}
    return {"evidence": dict(evidence), "offsets": {k: v for k, v in offsets.items() if v}}


def _child(parent: dict, guidance: dict, seed: int, generation: int, slot: int, seen: set) -> dict:
    rng = random.Random(f"{_PROTOCOL}/{seed}/mutate/{generation}/{slot}")
    origin = parent["params"]
    scales = 0.12 / math.sqrt(generation)
    directed = guidance["offsets"] if slot % 2 else {}
    for retry in range(100):
        delta = directed.copy()
        # 保留一个纯反馈方向。其他槽位在其附近或亲代周围探索，重复时重采样。
        perturb = not directed or slot > 1 or retry > 0
        if perturb:
            for key in rng.sample(sorted(origin), rng.randint(1, 3)):
                low, high = PARAM_BOUNDS[key]
                delta[key] = delta.get(key, 0) + rng.gauss(0, (high - low) * scales)
        params = origin.copy()
        for key, change in delta.items():
            low, high = PARAM_BOUNDS[key]
            params[key] = min(high, max(low, round(origin[key] + change, 6)))
        token = _digest(params)
        if token not in seen:
            seen.add(token)
            return {
                "id": f"g{generation:03d}_p{slot:03d}", "parent_id": parent["id"], "params": params,
                "strategy": ("feedback+mutation" if perturb else "feedback") if directed else "mutation",
                "delta": {k: round(v - origin[k], 7) for k, v in params.items() if v != origin[k]},
            }
    raise RuntimeError("无法生成独立候选")


def _simulate(meta: dict) -> dict:
    from pipeline.aspire.feedback_v3 import run_episode
    from pipeline.aspire.kuavo_box_env import KuavoBoxEnv

    env = KuavoBoxEnv(ROBOT_XML, HAND_XML, deepcopy(meta["case"]))
    try:
        return run_episode(env, meta["params"].copy(), seed=meta["seed"], **_TRIAL)
    finally:
        env.close()


class _Cancelled(Exception):
    pass


def read_trial(path: Path) -> dict:
    """网页回放和断点续跑使用同一份原始回合校验。"""
    if path.is_symlink():
        raise ValueError("回合记录不能是符号链接")
    row = read_json(path)
    checksum = row.pop("sha256", None)
    if row.get("id") != path.stem or checksum != _digest(row):
        raise ValueError(f"回合已损坏 {path.stem}")
    return row


class _Search:
    def __init__(self, output, manifest, progress, cancelled):
        self.output = output
        self.manifest = manifest
        self.fingerprint = _digest(manifest)
        self.progress = progress
        self.cancelled = cancelled
        self.config = c = manifest["config"]
        self.result = {
            **SCOPE, "protocol": _PROTOCOL, "manifest_sha256": self.fingerprint, "config": c,
            "phase": "baseline", "generation": 0, "done": 0,
            "total": (1 + c["generations"] * c["population"]) * c["train_cases"] + 2 * c["holdout_cases"],
            "episodes": [], "generations": [], "baseline": None, "best": None, "comparison": {},
        }

    def snapshot(self, status="running", meta=None):
        report = self.result
        report["status"] = status
        # 长作业逐回合保存完整记录，避免每回合重写数万条摘要。
        if status != "running" or report["done"] % max(1, report["total"] // 100) == 0:
            write_json(self.output / "summary.json", report)
        if self.progress:
            update = {k: report[k] for k in ("status", "phase", "generation", "done", "total")}
            update.update({k: (meta or {}).get(k) for k in ("candidate_id", "split", "case_id")})
            update["latest"] = report["episodes"][-1].copy() if report["episodes"] else None
            update["best_score"] = report["best"]["train"]["mean_score"] if report["best"] else None
            self.progress(update)
        return report

    def trial(self, meta: dict) -> dict:
        path = self.output / "episodes" / f"{meta['id']}.json"
        if path.is_symlink():
            raise ValueError(f"回合记录不能是符号链接 {meta['id']}")
        if path.exists():
            if self.cancelled and self.cancelled():
                raise _Cancelled
            row = read_trial(path)
            if _digest({k: row.get(k) for k in meta}) != _digest(meta):
                raise ValueError(f"回合已损坏或参数不符 {meta['id']}")
        else:
            self.snapshot(meta=meta)
            if self.cancelled and self.cancelled():
                raise _Cancelled
            record = _simulate(meta)
            row = {**record, **meta}
            write_json(path, {**row, "sha256": _digest(row)})
        brief = {k: row[k] for k in (
            "id", "candidate_id", "generation", "role", "split", "case_id", "seed", "disturbance",
            "success", "fitness_score", "arm", "attempts", "recovered", "failure_reason",
        )}
        brief["path"] = path.relative_to(self.output).as_posix()
        brief["expected_arm"] = row["case"]["expected_arm"]
        self.result["episodes"].append(brief)
        self.result["done"] += 1
        return {**brief, "evaluation": row["evaluation"]}

    def evaluate(self, candidate: dict, split: str, role: str) -> list[dict]:
        prefix = candidate["id"] if split == "train" else role
        rows = []
        for index, case in enumerate(self.manifest["cases"][split], 1):
            rows.append(self.trial({
                "id": f"{split}_{prefix}_{index:03d}", "manifest_sha256": self.fingerprint,
                "candidate_id": candidate["id"], "params": candidate["params"],
                "generation": self.result["generation"], "role": role, "split": split,
                "case_id": case["case"]["id"], "disturbance": _TRIAL["disturbance"], **case,
            }))
        return rows

    def select(self) -> dict:
        c = self.config
        base = {"id": "baseline", "params": c["initial_params"]}
        best_rows = self.evaluate(base, "train", "baseline")
        base["train"] = _stats(best_rows)
        seen = {_digest(base["params"])}
        best = base
        self.result["baseline"] = {**base, "holdout": None}
        self.result["best"] = {**best, "holdout": None}
        self.result["phase"] = "train"
        for generation in range(1, c["generations"] + 1):
            self.result["generation"] = generation
            parent = best
            guidance = _guidance(parent["params"], best_rows)
            candidates = []
            for slot in range(1, c["population"] + 1):
                child = _child(parent, guidance, c["seed"], generation, slot, seen)
                rows = self.evaluate(child, "train", "candidate")
                child["train"] = _stats(rows)
                candidates.append(child)
                if _rank(child) > _rank(best):
                    best, best_rows = child, rows
            self.result["best"] = {**best, "holdout": None}
            self.result["generations"].append({
                "generation": generation, "parent_id": parent["id"], "guidance": guidance,
                "candidates": candidates, "best_id": best["id"], "best_score": best["train"]["mean_score"],
                "success_rate": best["train"]["success_rate"],
            })
        return best

    def freeze(self, best):
        version = _digest({
            "protocol": _PROTOCOL, "params": best["params"], "controller": _TRIAL,
            "source_sha256": self.manifest["source_sha256"],
        })
        candidate = {
            **SCOPE, **best, "version": version,
            "provenance": {
                "protocol": _PROTOCOL, "manifest_sha256": self.fingerprint, "selected_on": "train",
                "source_sha256": self.manifest["source_sha256"], "seed": self.config["seed"],
                "initial_source": self.config["initial_source"], "controller": _TRIAL,
                "train_case_ids": [item["case"]["id"] for item in self.manifest["cases"]["train"]],
                "lineage": [g["best_id"] for g in self.result["generations"]],
            },
        }
        path = self.output / "candidate.json"
        if path.exists():
            if read_json(path) != candidate:
                raise ValueError("已冻结候选与训练结果不符")
        else:
            write_json(path, candidate)
        self.result["best"]["version"] = version

    def run(self):
        try:
            self.freeze(self.select())
            self.result["comparison"]["train"] = _comparison(self.result, "train")
            self.result["phase"] = "holdout"
            for role in ("baseline", "best"):
                candidate = self.result[role]
                candidate["holdout"] = _stats(self.evaluate(candidate, "holdout", role))
            self.result["comparison"]["holdout"] = _comparison(self.result, "holdout")
        except _Cancelled:
            return self.snapshot("cancelled")
        self.result["phase"] = "completed"
        return self.snapshot("completed")


def run_search(
    output: Path,
    *,
    seed: int,
    generations: int,
    population: int,
    train_cases: int,
    holdout_cases: int,
    initial_params: dict | None = None,
    initial_source: dict | None = None,
    progress: Callable[[dict], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    resume: bool = False,
) -> dict:
    """每代从当前亲代变异 population 个新策略。停止信号在回合之间生效。"""
    config = dict(seed=seed, generations=generations, population=population, train_cases=train_cases,
                  holdout_cases=holdout_cases, initial_params=initial_params, initial_source=deepcopy(initial_source))
    _validate(config)
    manifest = _manifest(config)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if output.is_symlink() or any((output / key).is_symlink() for key in (
        "episodes", "manifest.json", "summary.json", "candidate.json",
    )):
        raise ValueError("实验产物路径不能是符号链接")
    lock = os.open(output, os.O_RDONLY)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("该目录中已有运行中的搜索") from exc
        path = output / "manifest.json"
        episodes = output / "episodes"
        if resume and path.exists():
            if _digest(read_json(path)) != _digest(manifest):
                raise ValueError("代码、运行环境、场景或参数已改变，请新建实验")
        else:
            if (path.exists() or (output / "candidate.json").exists() or (output / "summary.json").exists()
                    or (episodes.exists() and any(episodes.iterdir()))):
                raise ValueError("输出已存在，请使用相同配置断点续跑或更换目录")
            write_json(path, manifest)
        episodes.mkdir(exist_ok=True)
        return _Search(output, manifest, progress, cancelled).run()
    finally:
        os.close(lock)
