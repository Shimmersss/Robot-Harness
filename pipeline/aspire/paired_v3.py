"""ASPIRE 3.0 成对仿真。两个控制器在相同初态、相同扰动下各自运行并独立验收。"""

from collections import Counter
from copy import deepcopy
import hashlib
import json
import platform
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from pipeline.aspire.feedback_params_v3 import DISTURBANCES

PROJECT = Path(__file__).resolve().parents[2]
ROBOT_XML = PROJECT / ".venv/kuavo-assets/xml/biped_s45.xml"
HAND_XML = PROJECT / ".venv/kuavo-hand-s49/xml/biped_s49.xml"


def write_json(path: Path, data):
    """同一文件系统上原子发布，浏览器轮询不会读到半个对象。"""
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(encoded)
    Path(tmp.name).replace(path)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def paired_record(file: Path):
    """外层索引和内层相机记录必须指向同一回合。"""
    inner = file.with_suffix("") / "episode.json"
    if inner.is_symlink() or inner.parent.is_symlink() or file.is_symlink():
        raise ValueError("回合记录不能是符号链接")
    trial = read_json(file)
    if trial.pop("sha256", None) != _digest(trial) or file.stem != trial["id"]:
        raise ValueError(f"回合已损坏 {file.stem}")
    saved = read_json(inner)
    if not saved.get("trace") or any(trial.get(k) != value for k, value in saved.items()):
        raise ValueError(f"相机记录与回合不匹配 {file.stem}")
    return trial


def pair_stats(rows):
    """只比较两端都完成的场景。中止或恢复时的半组数据不能算作失败。"""
    sides = {"baseline": {}, "feedback": {}}
    for row in rows:
        sides[row["role"]][row["pair"]] = row
    keys = sorted(sides["baseline"].keys() & sides["feedback"].keys())
    result = {"pairs": len(keys), "improved": 0, "regressed": 0, "per_disturbance": {}}
    for role, episodes in sides.items():
        chosen = [episodes[k] for k in keys]
        count = sum(row["success"] for row in chosen)
        result[role] = {
            "successes": count, "total": len(keys), "success_rate": count / len(keys) if keys else None,
            "mean_score": sum(row["fitness_score"] for row in chosen) / len(keys) if keys else None,
            "recovered": sum(row["recovered"] for row in chosen),
            "failures": dict(Counter(row["failure_reason"] for row in chosen if not row["success"])),
        }
    for k in keys:
        a, b = sides["baseline"][k], sides["feedback"][k]
        result["improved"] += int(not a["success"] and b["success"])
        result["regressed"] += int(a["success"] and not b["success"])
        group = result["per_disturbance"].setdefault(b["disturbance"], {"pairs": 0, "baseline": 0, "feedback": 0})
        group["pairs"] += 1
        group["baseline"] += a["success"]
        group["feedback"] += b["success"]
    return result


def run_pairs(output: Path, *, config: dict, params: dict | None, progress, cancelled, resume=False):
    import mujoco
    import numpy
    import scipy
    from pipeline.aspire.feedback_v3 import replay_episode, run_episode
    from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, sample_randomized_case

    if output.is_symlink() or any((output / k).is_symlink() for k in ("episodes", "manifest.json", "summary.json")):
        raise ValueError("实验产物路径不能是符号链接")
    episodes = output / "episodes"
    episodes.mkdir(exist_ok=True, parents=True)
    arms = ("left", "right") if config["arm"] == "both" else (config["arm"],)
    faults = DISTURBANCES if config["disturbance"] == "all" else (config["disturbance"],)
    cases = []
    for n in range(config["repeats"]):
        seed = config["seed"] + n
        for arm in arms:
            case = sample_randomized_case(seed, side=arm)
            for fault in faults:
                cases.append({"case": case, "seed": seed, "disturbance": fault})
    files = [ROBOT_XML, HAND_XML, Path(__file__)]
    files.extend(Path(__file__).with_name(name) for name in (
        "feedback_v3.py", "feedback_rgbd_v3.py", "feedback_params_v3.py", "kuavo_box_env.py", "qiangnao_mapping.py",
    ))
    manifest = {"config": config, "params": params, "cases": cases, "protocol": "kuavo-box-paired-v3.0",
                "runtime": {"python": platform.python_version(), "mujoco": mujoco.__version__,
                            "numpy": numpy.__version__, "scipy": scipy.__version__},
                "source_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
    fingerprint = _digest(manifest)
    path = output / "manifest.json"
    if resume and path.exists():
        if read_json(path) != json.loads(json.dumps(manifest)):
            raise ValueError("对照场景或策略参数已改变，请另建一次实验")
    else:
        if path.exists() or any(episodes.iterdir()) or (output / "summary.json").exists():
            raise ValueError("已有实验产物，请续跑对应实验或更换目录")
        write_json(path, manifest)
    rows = []

    def snapshot(status, phase):
        result = {"status": status, "phase": phase, "done": len(rows), "total": len(cases) * 2,
                  "manifest_sha256": fingerprint, "config": config, "episodes": rows, **pair_stats(rows)}
        write_json(output / "summary.json", result)
        progress({key: result[key] for key in ("status", "phase", "done", "total")})
        return result

    for pair, case in enumerate(cases, 1):
        for role in ("baseline", "feedback"):
            key = f"pair_{pair:03d}_{role}"
            folder = episodes / key
            record = episodes / (key + ".json")
            meta = {**case, "id": key, "role": role, "pair": pair, "manifest_sha256": fingerprint}
            if record.is_symlink() or folder.is_symlink():
                raise ValueError(f"回合记录不能是符号链接 {key}")
            if resume and record.is_file():
                if cancelled():
                    return snapshot("cancelled", "cancelled")
                trial = paired_record(record)
                if _digest({k: trial.get(k) for k in meta}) != _digest(meta):
                    raise ValueError(f"回合已损坏或参数不符 {key}")
                if not replay_episode(folder)["ok"]:
                    raise ValueError(f"视觉回放与原始记录不一致 {key}")
            else:
                if cancelled():
                    return snapshot("cancelled", "cancelled")
                snapshot("running", role)
                if folder.exists():
                    # 进程被杀死可能留下半个回合。只复用原子发布的完整结果。
                    folder.rename(episodes / (".partial-" + key + "-" + uuid4().hex))
                folder.mkdir()
                env = KuavoBoxEnv(ROBOT_XML, HAND_XML, deepcopy(case["case"]))
                try:
                    trial = run_episode(
                        env, deepcopy(params), seed=case["seed"], feedback=role == "feedback",
                        max_attempts=config["max_attempts"], disturbance=case["disturbance"], record_dir=folder,
                    )
                finally:
                    env.close()
                trial = {**trial, **meta}
                write_json(record, {**trial, "sha256": _digest(trial)})
            row = {k: trial[k] for k in ("id", "role", "pair", "seed", "arm", "disturbance", "success",
                                         "recovered", "fitness_score", "attempts", "failure_reason")}
            row["case_id"] = case["case"]["id"]
            rows.append(row)
    return snapshot("completed", "completed")
