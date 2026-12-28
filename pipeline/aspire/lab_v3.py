"""ASPIRE 3.0 本地实验服务与命令行。工作进程只加载仿真、回放及本地技能库。"""

from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid

from pipeline.aspire.feedback_params_v3 import DEFAULT_PARAMS, DISTURBANCES, PARAM_BOUNDS, validate_params
from pipeline.aspire.paired_v3 import HAND_XML, PROJECT, ROBOT_XML, paired_record, read_json, run_pairs, write_json

DEFAULT_ROOT = PROJECT / "runs/aspire/v3"
UPSTREAM = PROJECT / ".venv/aspire-upstream/src"
ACTIVE = {"starting", "running"}
SEARCH_DEFAULTS = {"generations": (2, 50), "population": (2, 32), "train_cases": (2, 100), "holdout_cases": (2, 100)}
PAIR_DEFAULTS = {"repeats": (1, 10), "max_attempts": (2, 4)}


def dependencies():
    missing = []
    for name in ("numpy", "scipy", "imageio", "mujoco", "PIL"):
        try:
            found = importlib.util.find_spec(name)
        except ImportError:
            found = None
        if found is None:
            missing.append(name)
    for path in (ROBOT_XML, HAND_XML, UPSTREAM / "cap_harness/__init__.py"):
        if not path.is_file():
            missing.append(str(path.relative_to(PROJECT)))
    return missing


def integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} 须为 {low} 至 {high} 的整数")
    return value


def parse_config(body):
    mode = body.get("mode", "compare")
    if mode not in ("compare", "evolve"):
        raise ValueError("请选择对照或进化实验")
    config = {"mode": mode, "seed": integer(body.get("seed", 42), "seed", 0, 2**32 - 1)}
    defaults = SEARCH_DEFAULTS if mode == "evolve" else PAIR_DEFAULTS
    for name, (default, high) in defaults.items():
        config[name] = integer(body.get(name, default), name, 1, high)
    if mode == "compare":
        config["arm"] = body.get("arm", "both")
        config["disturbance"] = body.get("disturbance", "offset")
        if config["arm"] not in ("both", "left", "right") or config["disturbance"] not in (*DISTURBANCES, "all"):
            raise ValueError("无效的摆位或扰动")
        if config["seed"] + config["repeats"] > 2**32:
            raise ValueError("种子加重复次数超出范围")
    if set(body) - set(config) - {"skill_id", "version", "params"}:
        raise ValueError("提交了未知的实验参数")
    return config


def expected(config):
    if config["mode"] == "evolve":
        trials = config["generations"] * config["population"] + 1
        return trials * config["train_cases"] + 2 * config["holdout_cases"]
    arms = 2 if config["arm"] == "both" else 1
    faults = len(DISTURBANCES) if config["disturbance"] == "all" else 1
    return 2 * arms * faults * config["repeats"]


def _lock(folder):
    stream = (folder / ".worker.lock").open("a")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        stream.close()
        return None
    return stream


class Lab:
    def __init__(self, root=DEFAULT_ROOT):
        self.root = Path(root).resolve()
        self.jobs = self.root / "experiments"

    def memory(self):
        from pipeline.aspire.skill_memory_v3 import SkillMemory

        return SkillMemory(self.root / "memory")

    def folder(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r"sim_[0-9a-f]{32}", job_id):
            raise ValueError("无效的实验编号")
        path = self.jobs / job_id
        if not path.is_dir() or path.resolve() != path or not (path / "job.json").is_file():
            raise ValueError("未找到实验记录")
        for name in ("job.json", "summary.json", ".worker.lock", "cancel", "worker.log", "episodes"):
            if (path / name).is_symlink():
                raise ValueError("实验文件不能是符号链接")
        return path

    def status(self, job_id):
        folder = self.folder(job_id)
        state = read_json(folder / "job.json")
        if state["status"] in ACTIVE:
            # 以实际持锁的进程判断，不因浏览器刷新或网页服务重启而假报完成。
            lock = _lock(folder)
            if lock is not None:
                with lock:
                    state = read_json(folder / "job.json")
                    if state["status"] in ACTIVE:
                        state.update(status="interrupted", error="工作进程已退出，可从已保存的回合继续")
            if state["status"] in ACTIVE:
                state["stopping"] = (folder / "cancel").exists()
        return state

    def catalog(self):
        rows = []
        if self.jobs.is_symlink():
            raise ValueError("实验目录不能是符号链接")
        for path in self.jobs.glob("sim_*/job.json"):
            try:
                rows.append(self.status(path.parent.name))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return {"jobs": sorted(rows, key=lambda s: s["created"], reverse=True), "missing": dependencies(),
                "defaults": DEFAULT_PARAMS, "bounds": PARAM_BOUNDS}

    def detail(self, job_id):
        path = self.folder(job_id) / "summary.json"
        return {"job": self.status(job_id), "summary": read_json(path) if path.exists() else None}

    def _episode(self, job_id, episode_id):
        if not isinstance(episode_id, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", episode_id) or episode_id.startswith("."):
            raise ValueError("无效的回合编号")
        folder = self.folder(job_id)
        summary = self.detail(job_id)["summary"]
        if not summary or not any(e["id"] == episode_id for e in summary["episodes"]):
            raise ValueError("未找到该实验的回合")
        file = folder / "episodes" / (episode_id + ".json")
        if file.resolve() != file or not file.is_file():
            raise ValueError("缺少回合证据")
        return file

    def episode(self, job_id, episode_id):
        file = self._episode(job_id, episode_id)
        mode = self.status(job_id).get("config", {}).get("mode")
        if mode == "compare":
            return paired_record(file)
        if mode == "evolve":
            from pipeline.aspire.evolution_v3 import read_trial

            return read_trial(file)
        return read_json(file)

    def frame(self, job_id, episode_id, index):
        file = self._episode(job_id, episode_id)
        frames = read_json(file)["trace"]
        name = frames[integer(index, "帧号", 0, len(frames) - 1)].get("image")
        if not isinstance(name, str) or not re.fullmatch(r"frame_[0-9]+\.png", name):
            raise ValueError("此回合未保存 RGB 图像")
        path = file.with_suffix("") / name
        if path.resolve() != path or not path.is_file():
            raise ValueError("找不到本帧图像")
        return path

    def replay(self, job_id, episode_id):
        from pipeline.aspire.feedback_v3 import replay_episode

        file = self._episode(job_id, episode_id)
        if self.status(job_id)["config"]["mode"] != "compare" or file.with_suffix("").is_symlink():
            raise ValueError("仅对照实验保留用于重算的 RGB-D")
        paired_record(file)
        return replay_episode(file.with_suffix(""))

    def start(self, body, *, sync=False):
        if self.jobs.is_symlink():
            raise ValueError("实验目录不能是符号链接")
        config = parse_config(body)
        params = source = None
        if body.get("skill_id"):
            memory = self.memory()
            version = body.get("version")
            if version is not None:
                integer(version, "版本", 1, 2**31-1)
            item = memory.get(body["skill_id"], version)
            source = {"skill_id": item["skill_id"], "version": item["version"]}
            params = memory.seed(source["skill_id"], source["version"])
        elif body.get("version") is not None:
            raise ValueError("未指定复用技能")
        overrides = body.get("params")
        validate_params(overrides)
        params = validate_params({**(params or {}), **(overrides or {})})
        job_id = "sim_" + uuid.uuid4().hex
        folder = self.jobs / job_id
        folder.mkdir(parents=True)
        state = {"id": job_id, "config": config, "initial_params": params, "initial_source": source,
                 "created": time.time(), "done": 0, "total": expected(config), "phase": "starting"}
        return self._launch(folder, state, sync=sync)

    def resume(self, job_id, *, sync=False):
        return self._launch(self.folder(job_id), None, sync=sync)

    def cancel(self, job_id):
        folder = self.folder(job_id)
        state = self.status(job_id)
        if state["status"] in ACTIVE:
            (folder / "cancel").touch()
        return self.status(job_id)

    def _launch(self, folder, state, *, sync):
        lock = _lock(folder)
        if lock is None and state is None:
            # 子进程可能刚写完末次快照，正释放渲染器。只在终态等待短暂交接。
            status = read_json(folder / "job.json")["status"]
            if status == "completed":
                raise ValueError("实验已经完成，请新建实验")
            if status not in ACTIVE:
                for _ in range(20):
                    time.sleep(.025)
                    lock = _lock(folder)
                    if lock is not None:
                        break
        if lock is None:
            raise ValueError("该实验已在运行")
        with lock:
            resume = state is None
            if resume:
                state = read_json(folder / "job.json")
                if state["status"] == "completed":
                    raise ValueError("实验已经完成，请新建实验")
                (folder / "cancel").unlink(missing_ok=True)
            state.update(status="starting", error="", updated=time.time(), resume=resume)
            write_json(folder / "job.json", state)
            if sync:
                return self.run_worker(folder.name)
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1", CUDA_VISIBLE_DEVICES="")
            if sys.platform.startswith("linux") and not env.get("DISPLAY"):
                env.setdefault("MUJOCO_GL", "egl")
                env.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
            env["PYTHONPATH"] = os.pathsep.join([str(PROJECT), str(UPSTREAM), env.get("PYTHONPATH", "")])
            # 继承打开的文件描述符，父进程启动子进程时没有短暂的无锁窗口。
            with (folder / "worker.log").open("ab") as log:
                proc = subprocess.Popen([sys.executable, "-m", "pipeline.aspire.lab_v3", "--root", str(self.root),
                                         "_worker", folder.name, str(lock.fileno())],
                                        cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env,
                                        start_new_session=True, pass_fds=(lock.fileno(),))
            threading.Thread(target=proc.wait, daemon=True).start()
            return state

    def save(self, job_id):
        detail = self.detail(job_id)
        state, summary = detail["job"], detail["summary"]
        if state["status"] != "completed" or not summary or summary["status"] != "completed":
            raise ValueError("实验尚未完成")
        skill = self._record(state, summary)
        if "memory_error" in state or not state.get("skill"):
            state["skill"] = {key: skill[key] for key in ("skill_id", "version")}
            state.pop("memory_error", None)
            write_json(self.folder(job_id) / "job.json", state)
        return skill

    def _record(self, state, summary):
        job_id = state["id"]
        memory = self.memory()
        if state["config"]["mode"] == "evolve":
            return memory.record_evolution(summary, run_id=job_id)
        trials = [paired_record(self._episode(job_id, row["id"]))
                  for row in summary["episodes"] if row["role"] == "feedback"]
        return memory.record_feedback(trials, run_id=job_id, initial_source=state["initial_source"])

    def run_worker(self, job_id):
        folder = self.folder(job_id)
        state = read_json(folder / "job.json")

        def report(fields):
            for key in ("phase", "generation", "done", "total", "candidate_id", "split", "case_id", "best_score"):
                if key in fields:
                    state[key] = fields[key]
            state["updated"] = time.time()
            write_json(folder / "job.json", state)

        def cancelled():
            return (folder / "cancel").exists()

        try:
            state["status"] = "running"
            report({})
            missing = dependencies()
            if missing:
                raise ValueError("请按 README 补齐 ASPIRE 依赖与模型：" + "、".join(missing))
            sys.path.insert(0, str(UPSTREAM))
            args = dict(progress=report, cancelled=cancelled, resume=state["resume"])
            config = state["config"]
            if config["mode"] == "compare":
                result = run_pairs(folder, config=config, params=state["initial_params"], **args)
            else:
                from pipeline.aspire.evolution_v3 import run_search

                params = {k: v for k, v in config.items() if k != "mode"}
                result = run_search(folder, **params, **args, initial_params=state["initial_params"],
                                    initial_source=state["initial_source"])
            state["status"] = result["status"]
            if state["status"] == "completed":
                if config["mode"] == "evolve":
                    state["results"] = {k: result[k]["holdout"] for k in ("baseline", "best")}
                else:
                    state["results"] = {k: result[k] for k in ("baseline", "feedback")}
                # 只记仿真证据；保存异常不抹掉已完成的物理验收。
                try:
                    skill = self._record(state, result)
                    state["skill"] = {key: skill[key] for key in ("skill_id", "version")}
                except Exception as exc:
                    traceback.print_exc()
                    state["memory_error"] = str(exc)
            report(result)
        except (Exception, KeyboardInterrupt) as exc:
            traceback.print_exc()
            state.update(status="failed", error=f"{type(exc).__name__} · {exc}")
            report({})
        return state


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="离线实验根目录")
    commands = cli.add_subparsers(dest="action", required=True)
    for command in ("compare", "evolve"):
        parser = commands.add_parser(command, help="成对对照" if command == "compare" else "跨代搜索和独立留出")
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument("--skill-id")
        parser.add_argument("--version", type=int)
        parser.add_argument("--params", type=json.loads, help="参数对象，按键覆盖初始策略，单位为米")
        if command == "compare":
            parser.add_argument("--arm", choices=("left", "right", "both"), default="both")
            parser.add_argument("--disturbance", choices=(*DISTURBANCES, "all"), default="offset")
        for key, (default, _) in (SEARCH_DEFAULTS if command == "evolve" else PAIR_DEFAULTS).items():
            parser.add_argument("--" + key.replace("_", "-"), type=int, default=default)
        parser.add_argument("--background", action="store_true")
    for name in ("resume", "cancel", "show", "save", "replay", "_worker"):
        parser = commands.add_parser(name)
        parser.add_argument("job_id")
        if name == "_worker":
            parser.add_argument("fd", type=int)
        if name == "replay":
            parser.add_argument("episode")
    commands.add_parser("list")
    commands.add_parser("skills")
    commands.add_parser("import-legacy").add_argument("folder", type=Path, help="旧版 runs/aspire 目录")
    args = vars(cli.parse_args(argv))
    lab = Lab(args.pop("root"))
    action = args.pop("action")
    job_id = args.pop("job_id", None)
    if action == "_worker":
        # 锁只能由创建任务的父进程传递，不按记录中的 PID 寻址或发送信号。
        if not os.path.samestat(os.fstat(args["fd"]), (lab.folder(job_id) / ".worker.lock").stat()):
            cli.error("工作进程锁与任务不匹配")
        try:
            return int(lab.run_worker(job_id)["status"] == "failed")
        finally:
            os.close(args["fd"])
    try:
        if action in ("compare", "evolve"):
            async_job = args.pop("background")
            state = lab.start({"mode": action, **args})
        elif action == "resume":
            state = lab.resume(job_id)
            async_job = False
        else:
            result = {
                "list": lab.catalog,
                "skills": lambda: lab.memory().search(),
                "save": lambda: lab.save(job_id),
                "show": lambda: lab.detail(job_id),
                "cancel": lambda: lab.cancel(job_id),
                "replay": lambda: lab.replay(job_id, args["episode"]),
                "import-legacy": lambda: lab.memory().import_legacy(args["folder"]),
            }[action]()
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
            return int(action == "replay" and not result["ok"])
        job_id = state["id"]
        if not async_job:
            print("实验编号", job_id, file=sys.stderr)
            last = -1
            try:
                while state["status"] in ACTIVE:
                    if state["done"] != last:
                        last = state["done"]
                        print(f"{state['phase']}  {last} / {state['total']}", file=sys.stderr)
                    time.sleep(.4)
                    state = lab.status(job_id)
            except KeyboardInterrupt:
                lab.cancel(job_id)
                print("已请求在当前回合结束后停止", file=sys.stderr)
                return 130
        print(json.dumps(state, ensure_ascii=False, indent=2, allow_nan=False))
        return int(state["status"] not in ACTIVE | {"completed"})
    except (ValueError, OSError, ImportError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
