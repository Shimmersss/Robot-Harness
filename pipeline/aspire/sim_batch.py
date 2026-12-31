"""按清单批量录制仿真示范 bag，可中断续跑。不连接机器人，不训练。

    PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.sim_batch runs/<目录> \
        --count normal=250 off=70 midway=30 miss=20 weak=30

每个种子先只算物理，合格后再重跑一遍渲染录包，两遍的状态和动作必须逐位相同。写完用真机的导入程序读回核对，
通过后才改成正式文件名。结果逐条追加到 manifest.jsonl，重新运行会跳过已经有结论的种子。
"""

import argparse
import json
import platform
import shutil
import subprocess
import time
from collections import Counter, deque
from multiprocessing import Pool
from pathlib import Path

import mujoco
import numpy as np

from pipeline.aspire import sim_bag
from pipeline.aspire.export_sim_lerobot import TASK_TEXT
from pipeline.aspire.kuavo_box_env import scene_spec
from pipeline.aspire.paired_v3 import ROBOT_XML
from pipeline.aspire.sim_demos import (MAX_GAP, RIGHT_REST, SceneCameras, add_variant, read_state, run_episode,
                                       sample_episode)
from pipeline.aspire.torso_clearance import TorsoClearance

SEEDS = {"normal": 10_000_000, "off": 11_000_000, "midway": 11_300_000, "miss": 11_600_000, "weak": 12_000_000}
PILOT = 14_000_000  # 试跑的种子另起一段，不进训练
PILOT_STEP = 100_000
TAIL_S = 1.5
TORSO_M = 0.035
MISS_SHIFT_M = 0.005
FLOOR = {"weak": 0.5}  # 最近 100 次合格率低于此值就暂停该组，其余组 0.6
FREE_BYTES = 200 * 10**9
MESHES = Path(ROBOT_XML).parent.parent / "meshes"


def weak_reason(ep: dict) -> str | None:
    """弱项：方块在远左侧、转角大、或站位接近 2026-12-31 真机。"""
    case, scene = ep["case"], scene_spec(ep["case"])
    origin = np.array(scene.world_xy(0, 0))
    axes = np.stack([np.array(scene.world_xy(*unit)) - origin for unit in ((1, 0), (0, 1))], 1)
    y = np.linalg.solve(axes, np.array(case["block_xy"]) - origin)[1]
    table = case["overrides"]["table"]
    if y > 0.43:
        return "远左侧"
    if abs(case["block_yaw_deg"]) > 28:
        return "大转角"
    if abs(table["near_edge_x_m"] - 0.411) < 0.015 and abs(table["yaw_deg"] + 1.9) < 3:
        return "12-31 站位"
    return None


def build(group: str, seed: int) -> dict | None:
    """该组该种子的回合参数。弱项组里不符合条件的种子返回 None。"""
    ep = {**sample_episode(seed), "tail_s": TAIL_S}
    if group == "weak":
        reason = weak_reason(ep)
        return None if reason is None else {**ep, "weak": reason}
    return ep if group == "normal" else add_variant(ep, group)


class Tap:
    """逐物理步记录指令，按各自频率采样信号和画面，同时检查离机身距离和指令超前。"""

    def __init__(self, env, ep, marks, bag: Path | None):
        self.env, self.marks = env, marks
        self.kind = (ep.get("variant") or {}).get("kind")
        self.error, self.dt = np.array(ep["joint_error"]), env.model.opt.timestep
        self.every = round(1 / sim_bag.SIGNAL_HZ / self.dt)
        self.torso, self.torso_m, self.gap = TorsoClearance(env.model, MESHES), 1.0, 0.0
        self.block = env.data.body("foam_block").xpos.copy()
        self.times, self.states, self.actions, self.trace, self.problems = [], [], [], [], []
        self.images, self.missed = 0, False
        self.writer = None
        if bag is not None:
            self.cameras = SceneCameras(env, ep["case"]["look"], ep["seed"])
            self.writer = sim_bag.BagWriter(bag)

    def step(self, step, command, level):
        t = step * self.dt
        ns = sim_bag.EPOCH_NS + round(t * 1e9)
        self.trace.append(np.r_[command, level])
        if self.kind == "miss" and not self.missed and t >= self.marks["recover"]:
            self.missed = True
            moved = float(np.linalg.norm(self.env.data.body("foam_block").xpos - self.block))
            touching = any(self.env.block_geom in (c.geom1, c.geom2) and {c.geom1, c.geom2} & self.env.all_hand_geoms
                           for c in self.env.data.contact if c.dist <= 0.001)
            if touching or moved > MISS_SHIFT_M:
                self.problems.append("没有抓空")
        if step % self.every == 0:
            arm = self.env.data.qpos[self.env.arm_qpos["left"]]
            self.gap = max(self.gap, float(np.abs(command - arm).max()))
            if self.writer is None and step % (2 * self.every) == 0:  # 录包那遍与前一遍逐位相同，不重复算
                self.torso_m = min(self.torso_m, self.torso.nearest(self.env.data)[0])
            state = read_state(self.env, self.error)
            action = np.r_[command + self.error, np.rint(level) / 100, RIGHT_REST, np.zeros(6)]
            self.times.append(ns)
            self.states.append(state)
            self.actions.append(action)
            if self.writer is not None:
                self.writer.signals(ns, state, action)
        if self.writer is not None and t >= self.images / sim_bag.IMAGE_HZ - 1e-9:
            for camera, rgb in self.cameras.read().items():
                self.writer.image(camera, ns, rgb)
            self.images += 1

    def verdict(self):
        return self.problems + (["离机身太近"] if self.torso_m < TORSO_M else []) + \
            (["指令超前过多（逐步）"] if self.gap > MAX_GAP and "指令超前过多" not in self.problems else [])


def record(group: str, seed: int, out: Path | None) -> dict:
    """out 为空时只算物理。"""
    row = {"group": group, "seed": seed, "kept": False}
    ep = build(group, seed)
    if ep is None:
        return {**row, "reason": "不属于弱项", "skipped": True}
    taps = []

    def tap(bag):
        def make(env, episode, marks):
            taps.append(Tap(env, episode, marks, bag))
            return taps[-1]
        return make

    first = run_episode(seed, None, episode=ep, tap=tap(None))
    row.update({k: first.get(k) for k in ("kept", "reason", "marks_s", "ik_error_mm", "gap_rad", "table_steps", "box_wall_steps")})
    if taps:
        row["torso_mm"] = round(taps[0].torso_m * 1000, 1)
    if ep.get("weak"):
        row["weak"] = ep["weak"]
    if not row["kept"] or out is None:
        return row
    name = f"{group}-{seed}"
    temporary, bag = out / "work" / f"{name}.bag", out / "bags" / group / f"{name}.bag"
    temporary.unlink(missing_ok=True)  # 上次中断留下的半成品
    try:
        again = run_episode(seed, None, episode=ep, tap=tap(temporary))
        done = taps[1]
        done.writer.close()
        states, actions = np.array(done.states), np.array(done.actions)
        problems = [] if all(np.array_equal(a, b) for a, b in zip(first["arrays"], again["arrays"])) \
            and np.array_equal(taps[0].trace, done.trace) else ["两遍物理结果不同"]
        problems += sim_bag.verify(temporary, np.array(done.times), states, actions, done.images)
        if problems:
            return {**row, "kept": False, "reason": "写包：" + "、".join(problems), "fatal": True}
        bag.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(bag.with_suffix(".npz"), commands=np.array(done.trace), final_block=first["block_end"])
        row.update(bag=str(bag.relative_to(out)), bytes=temporary.stat().st_size, sha256=sim_bag.digest(temporary),
                   images=done.images, seconds=round(len(done.trace) * done.dt, 2),
                   train_start_s=round(row["marks_s"].get("recover", 0.0), 3), episode=ep)
        temporary.rename(bag)
        return row
    finally:
        temporary.unlink(missing_ok=True)


def _job(args):
    group, seed, out = args
    try:
        return record(group, seed, out)
    except Exception as exc:  # 单回合出错不拖垮整批
        return {"group": group, "seed": seed, "kept": False, "reason": f"程序出错 {type(exc).__name__}: {exc}", "fatal": True}


def load(out: Path) -> list[dict]:
    """读已有清单。正式文件不在或大小不对的那条作废重做，写了一半的末行忽略。"""
    path, rows = out / "manifest.jsonl", {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            rows[row["group"], row["seed"]] = row
    return [r for r in rows.values() if not r.get("fatal") and
            (not r.get("bag") or ((out / r["bag"]).is_file() and (out / r["bag"]).stat().st_size == r["bytes"]))]


def run(out: Path, counts: dict[str, int], *, jobs=6, pilot=False, attempts: int | None = None, hours: float | None = None,
        free=FREE_BYTES) -> dict:
    """凑够每组 counts 条。attempts 给定时只算物理，每组固定跑这么多个种子。"""
    out.mkdir(parents=True, exist_ok=True)
    (out / "work").mkdir(exist_ok=True)
    rows = load(out)
    first = {g: PILOT + i * PILOT_STEP if pilot else SEEDS[g] for i, g in enumerate(SEEDS)}
    kept = Counter(r["group"] for r in rows if r["kept"])
    tried = Counter(r["group"] for r in rows if not r.get("skipped"))
    seen, following, paused = {(r["group"], r["seed"]) for r in rows}, dict(first), {}
    recent = {g: deque((r["kept"] for r in rows if r["group"] == g and not r.get("skipped")), 100) for g in counts}
    waiting, errors, stop, began = [], 0, "", time.time()

    def choose():
        """挑进度最落后的组，各组比例始终接近计划。"""
        pending = Counter(g for g, _ in waiting)
        have = tried if attempts else kept
        goal = {g: attempts or n for g, n in counts.items()}
        open_ = [g for g in counts if g not in paused and have[g] + pending[g] < goal[g]]
        return min(open_, key=lambda g: (have[g] + pending[g]) / goal[g], default=None)

    with Pool(jobs, maxtasksperchild=20) as pool, open(out / "manifest.jsonl", "a", encoding="utf-8") as log:
        while True:
            while not stop and len(waiting) < jobs + 2 and (group := choose()):
                while (group, following[group]) in seen:
                    following[group] += 1
                seed = following[group]
                following[group] += 1
                waiting.append((group, pool.apply_async(_job, ((group, seed, None if attempts else out),))))
            if not waiting:
                break
            ready = [w for w in waiting if w[1].ready()]
            if not ready:
                time.sleep(0.05)
                continue
            for item in ready:
                waiting.remove(item)
                row = item[1].get()
                log.write(json.dumps(row, ensure_ascii=False) + "\n")
                log.flush()
                if row.get("skipped"):
                    continue
                g = row["group"]
                tried[g] += 1
                kept[g] += row["kept"]
                recent[g].append(row["kept"])
                errors = errors + 1 if row.get("fatal") else 0
                print(f"[{time.time() - began:.0f}s {dict(kept)}] {g}-{row['seed']} {'合格' if row['kept'] else row['reason']}", flush=True)
                if not attempts and len(recent[g]) == 100 and np.mean(recent[g]) < FLOOR.get(g, 0.6):
                    paused[g] = f"最近 100 次只合格 {sum(recent[g])} 次"
            if errors >= 10:
                stop = "连续 10 次程序出错"
            elif not attempts and shutil.disk_usage(out).free < free:
                stop = "磁盘剩余空间不足"
            elif hours and time.time() - began > hours * 3600:
                stop = "到时间"
    summary = {"task": TASK_TEXT, "simulated": True, "kept": dict(kept), "tried": dict(tried), "paused": paused, "stop": stop,
               "complete": not attempts and all(kept[g] >= n for g, n in counts.items()), "minutes": round((time.time() - began) / 60, 1),
               "reasons": {g: dict(Counter(r["reason"] for r in _latest(out) if r["group"] == g and not r["kept"] and not r.get("skipped")))
                           for g in counts},
               "commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=sim_bag.ROOT, capture_output=True, text=True).stdout.strip(),
               "mujoco": mujoco.__version__, "numpy": np.__version__, "machine": platform.machine()}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def _latest(out):
    rows = {}
    for line in (out / "manifest.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        rows[row["group"], row["seed"]] = row
    return list(rows.values())


def main():
    parser = argparse.ArgumentParser(description="批量录制仿真示范 bag")
    parser.add_argument("out", type=Path)
    parser.add_argument("--count", nargs="+", required=True, metavar="组=条数", help=f"可用的组：{'、'.join(SEEDS)}")
    parser.add_argument("--attempts", type=int, help="只算物理，每组跑这么多个种子，不录包")
    parser.add_argument("--pilot", action="store_true", help="用试跑专用的种子，结果不进训练")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--hours", type=float, help="到时间后不再开始新的回合")
    parser.add_argument("--min-free-gb", type=float, default=FREE_BYTES / 10**9, help="磁盘剩余少于此值就停")
    args = parser.parse_args()
    counts = {}
    for item in args.count:
        group, _, number = item.partition("=")
        if group not in SEEDS or not number.isdigit():
            parser.error(f"看不懂 {item}")
        counts[group] = int(number)
    if not args.attempts and not sim_bag.TEMPLATE.is_file():
        parser.error(f"缺少 {sim_bag.TEMPLATE}，先运行 python -m pipeline.aspire.sim_bag <真机录包>")
    run(args.out, counts, jobs=args.jobs, pilot=args.pilot, attempts=args.attempts, hours=args.hours,
        free=args.min_free_gb * 10**9)


if __name__ == "__main__":
    main()
