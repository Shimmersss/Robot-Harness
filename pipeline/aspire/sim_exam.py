"""冻结 120 道闭环考题，并在仿真里给模型打分。不连接机器人。

    python -m pipeline.aspire.sim_exam freeze runs/<目录>/exam --jobs 6        # 只做一次
    python -m pipeline.aspire.sim_exam check  runs/<目录>/exam --jobs 6        # 教师自己答一遍，检查评测本身
    python -m pipeline.aspire.sim_exam serve  runs/<目录>/exam --out runs/<成绩>  # 与推理进程按行交换 JSON
    python -m pipeline.aspire.sim_exam merge  runs/<目录>/exam --out runs/<成绩>  # 合并 <成绩>/part-* 里分份答的题

serve 的收发格式与 `pipeline.eval.smolvla_sim simulate` 相同，用它的 connect 接 SmolVLA 或 `pipeline.act.worker`。
对准偏差和抓空题先重放教师前缀造出偏差，再把控制交给模型。模型只看到三路画面、关节读数和任务文字。
教师做不到的场景照样保留，成绩分“全部”和“教师能完成的”两种报。
"""

import argparse
import base64
import io
import json
import math
import sys
from collections import Counter
from functools import partial
from hashlib import sha256
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from PIL import Image

from pipeline.aspire import sim_batch
from pipeline.aspire.export_sim_lerobot import TASK_TEXT
from pipeline.aspire.kuavo_box_env import KuavoBoxEnv
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.real_dynamics import PARAMS_PATH
from pipeline.aspire.sim_demos import (RELEASE_HAND, RIGHT_REST, SceneCameras, configure_scene, read_state, run_episode,
                                       settle_scene)
from pipeline.convert.bag_episode import FPS

COUNTS = {"normal": 50, "weak": 20, "off": 15, "miss": 30, "midway": 5}
FIRST = {g: 13_000_000 + i * 100_000 for i, g in enumerate(COUNTS)}
FRAMES = 600  # 40 秒。示范从交接点算起最长约 30 秒，留出重试的时间
HORIZON = 15
STEP_S = 0.002  # 仿真步长


def teacher(group, seed):
    """教师跑一遍，返回回合参数、结果和逐物理步指令。"""
    ep = sim_batch.build(group, seed)
    if ep is None:
        return None, None, None
    taps = []

    def tap(env, episode, marks):
        taps.append(sim_batch.Tap(env, episode, marks, None))
        return taps[-1]

    row = run_episode(seed, None, episode=ep, tap=tap)
    return ep, row, np.array(taps[0].trace) if taps else None


def question(folder: Path, task):
    """一道题，或说明这个种子为什么不能用。普通和弱项题不因教师失败而跳过。"""
    group, seed = task
    ep, row, trace = teacher(group, seed)
    if ep is None:
        return {"group": group, "seed": seed, "skipped": "不属于弱项"}
    if group not in ("normal", "weak") and (trace is None or "没有抓空" in row["reason"]):
        return {"group": group, "seed": seed, "skipped": f"造不出这种起点：{row['reason']}"}
    recover = row["marks_s"].get("recover", 0.0)
    start = math.ceil(round(recover * 30, 6)) / 30  # 与训练集一样，从偏差形成后的第一帧画面开始
    item = {"group": group, "seed": seed, "start_s": start, "teacher_ok": bool(row["kept"]), "teacher_reason": row["reason"],
            "episode": ep}
    if trace is not None:
        name = f"{group}-{seed}.npz"
        np.savez_compressed(folder / name, commands=trace[:round(start / STEP_S) + 1])
        item["prefix"] = name
    return item


def freeze(folder: Path, counts=None, jobs=6):
    counts = counts or COUNTS
    folder.mkdir(parents=True, exist_ok=False)
    scenes, skipped = [], []
    with Pool(jobs, maxtasksperchild=20) as pool:
        for group, count in counts.items():
            found, seed = [], FIRST[group]
            while len(found) < count:
                batch = [(group, s) for s in range(seed, seed + max(jobs, count - len(found)))]
                seed += len(batch)
                for item in pool.imap(partial(question, folder), batch):
                    (skipped if item.get("skipped") else found).append(item)
            for extra in found[count:]:
                (folder / extra.get("prefix", "-")).unlink(missing_ok=True)
            scenes += found[:count]
            print(f"{group} {count} 题，教师能完成 {sum(s['teacher_ok'] for s in found[:count])}", flush=True)
    exam = {"task": TASK_TEXT, "fps": FPS, "frames": FRAMES, "horizon": HORIZON, "scenes": scenes, "skipped": skipped,
            "dynamics_sha256": sha256(PARAMS_PATH.read_bytes()).hexdigest()}
    (folder / "exam.json").write_text(json.dumps(exam, ensure_ascii=False, indent=1), encoding="utf-8")
    return exam


def load(folder: Path):
    exam = json.loads((folder / "exam.json").read_text(encoding="utf-8"))
    if exam["dynamics_sha256"] != sha256(PARAMS_PATH.read_bytes()).hexdigest():
        raise SystemExit("左臂仿真参数和出题时不同，成绩没有可比性")
    return exam


def rollout(folder: Path, scene: dict, predict, frames=FRAMES, horizon=HORIZON, cameras=True) -> dict:
    """答一道题。predict(帧号, 画面, 关节) 返回之后的 26 维动作序列，只执行前 horizon 帧。"""
    ep, group = scene["episode"], scene["group"]
    error = np.array(ep["joint_error"])
    env = KuavoBoxEnv(ROBOT_XML, HAND_XML, ep["case"], real_dynamics=True)
    try:
        configure_scene(env, ep)
        data, dt = env.data, env.model.opt.timestep
        start = np.array(ep["start_arm"])
        prefix = np.r_[start + env.real_left.bias, RELEASE_HAND][None]
        if scene.get("prefix"):
            with np.load(folder / scene["prefix"]) as saved:
                prefix = saved["commands"]
        if group == "midway":  # 途中姿势由教师反解得到，去掉指令里的固定偏置就是关节角
            start = prefix[0, :7] - env.real_left.bias
        settle_scene(env, start, prefix[0, :7], prefix[0, 7:])
        look = SceneCameras(env, ep["case"]["look"], scene["seed"]) if cameras else None

        def advance(arm, hand):
            data.ctrl[env.arm_ctrl["left"]] = arm
            data.ctrl[env.finger_ctrl["left"]] = env._finger_targets_from_cmd6("left", hand)
            env._mj_step()
            env._record_step_telemetry()

        for row in prefix[:round(scene["start_s"] / dt)]:
            advance(row[:7], row[7:])
        before = Counter(table=env.table_collision_steps, wall=env.box_wall_hit_steps)
        tick, calls, states, actions = 0, 0, [], []
        top, rest = 0.0, float(data.body("foam_block").xpos[2])
        for frame in range(frames):
            state = read_state(env, error)
            offset = frame % horizon
            if offset == 0:
                count = min(horizon, frames - frame)
                chunk = np.asarray(predict(frame, look.read() if look else None, state.copy()), dtype=np.float32)
                if chunk.ndim != 2 or chunk.shape[1] != 26 or len(chunk) < count or not np.isfinite(chunk).all():
                    raise ValueError("预测必须是足够长的有限值 26 维动作序列")
                calls += 1
            a, b = chunk[offset], chunk[min(offset + 1, len(chunk) - 1)]
            states.append(state)
            actions.append(a)
            while tick * dt < (frame + 1) / FPS - 1e-9:
                w = max(0.0, tick * dt * FPS - frame)
                mixed = (1 - w) * a + w * b
                advance(mixed[:7] - error, np.clip(mixed[7:13], 0, 1) * 100)
                tick += 1
            top = max(top, float(data.body("foam_block").xpos[2]) - rest)
        result = env.evaluate_episode()
        actions = np.stack(actions)
        if not np.isfinite(np.stack(states)).all():
            raise ValueError("仿真关节读数异常")
        return {"group": group, "seed": scene["seed"], "teacher_ok": scene["teacher_ok"], "success": bool(result["success"]),
                "lifted": top > 0.03, "lift_m": round(top, 3), "queries": calls,
                "table_steps": int(result["table_collision_steps"]) - before["table"],
                "box_wall_steps": int(result["box_wall_hit_steps"]) - before["wall"],
                "right_arm_drift_rad": round(float(np.abs(actions[:, 13:20] - RIGHT_REST).max()), 3)}
    finally:
        env.close()


def score(results: list[dict]) -> dict:
    """按类统计。拿起过又没入盒，记作中途掉落或没放进。"""
    out = {}
    for group in [*COUNTS, "all"]:
        rows = [r for r in results if group in ("all", r["group"])]
        able = [r for r in rows if r["teacher_ok"]]
        if rows:
            out[group] = {"success": sum(r["success"] for r in rows), "total": len(rows),
                          "success_teacher_ok": sum(r["success"] for r in able), "teacher_ok": len(able),
                          "lifted_not_placed": sum(r["lifted"] and not r["success"] for r in rows),
                          "never_lifted": sum(not r["lifted"] and not r["success"] for r in rows)}
    return out


def answer(folder: Path, scene: dict):
    """教师从交接点起按 15 Hz 的动作答题。验证交接、插值和评分，也给出模型成绩的上限参考。"""
    ep, _, trace = teacher(scene["group"], scene["seed"])
    if trace is None:
        return {"group": scene["group"], "seed": scene["seed"], "teacher_ok": False, "success": False, "lifted": False}
    at = np.minimum(np.rint((scene["start_s"] + np.arange(FRAMES + HORIZON) / FPS) / STEP_S).astype(int), len(trace) - 1)
    rows = trace[at]
    plan = np.c_[rows[:, :7] + np.array(ep["joint_error"]), np.rint(rows[:, 7:]) / 100,
                 np.repeat(RIGHT_REST[None], len(at), 0), np.zeros((len(at), 6))]
    return rollout(folder, scene, lambda frame, images, state: plan[frame:], cameras=False)


def check(folder: Path, jobs=6):
    with Pool(jobs, maxtasksperchild=20) as pool:
        results = list(pool.imap(partial(answer, folder), load(folder)["scenes"]))
    summary = {"score": score(results), "results": results}
    (folder / "teacher.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary["score"], ensure_ascii=False, indent=1))
    return summary


def serve(folder: Path, out: Path, reader, writer, *, groups=None, shard=(0, 1)):
    exam, hello = load(folder), json.loads(reader.readline())
    scenes = [s for s in exam["scenes"] if not groups or s["group"] in groups][shard[0]::shard[1]]
    if hello["task"] != exam["task"] or hello["chunk_size"] < exam["horizon"]:
        raise SystemExit("任务文字不匹配，或模型一次输出的动作不够长")
    if {s["seed"] for s in scenes} & set(hello["train_seeds"]):
        raise SystemExit("训练集里混进了考题")
    out.mkdir(parents=True, exist_ok=False)
    results = []
    for scene in scenes:
        def predict(frame, images, state):
            pictures = {}
            for name, rgb in images.items():
                buffer = io.BytesIO()
                Image.fromarray(rgb).save(buffer, format="JPEG", quality=95)
                pictures[name] = base64.b64encode(buffer.getvalue()).decode("ascii")
            writer.write(json.dumps({"task": exam["task"], "seed": scene["seed"], "frame": frame, "state": state.tolist(),
                                     "images": pictures, "count": exam["horizon"]}) + "\n")
            writer.flush()
            line = reader.readline()
            if not line:
                raise SystemExit("推理进程退出，未完成的题不计入成绩")
            reply = json.loads(line)
            if (reply["seed"], reply["frame"]) != (scene["seed"], frame):
                raise ValueError("预测与观测的题号或帧号不匹配")
            return reply["actions"]

        results.append(rollout(folder, scene, predict, exam["frames"], exam["horizon"]))
        summary = {"model": {k: v for k, v in hello.items() if k != "train_seeds"}, "complete": len(results) == len(scenes),
                   "planned": len(scenes), "score": score(results), "results": results}
        temporary = out / "summary.tmp"
        temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(out / "summary.json")
        print(f"[{len(results)}/{len(scenes)}] {scene['group']}-{scene['seed']} 入盒 {results[-1]['success']}", file=sys.stderr, flush=True)


def merge(folder: Path, out: Path) -> dict:
    """合并分份答的题。缺题、重题或不是同一个模型都不算数。"""
    parts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out.glob("part-*/summary.json"))]
    planned = [(s["group"], s["seed"]) for s in load(folder)["scenes"]]
    rows = {(r["group"], r["seed"]): r for part in parts for r in part["results"]}
    if len({json.dumps(p["model"], sort_keys=True) for p in parts}) != 1:
        raise SystemExit("各份成绩不是同一个模型答的")
    if sum(len(p["results"]) for p in parts) != len(planned) or set(rows) != set(planned):
        raise SystemExit(f"应有 {len(planned)} 题，现在只有 {len(rows)} 题")
    results = [rows[key] for key in planned]
    summary = {"model": parts[0]["model"], "complete": True, "score": score(results), "results": results}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary["score"], ensure_ascii=False, indent=1))
    return summary


def main():
    parser = argparse.ArgumentParser(description="闭环考题")
    parser.add_argument("mode", choices=["freeze", "check", "serve", "merge"])
    parser.add_argument("exam", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--groups", nargs="+", choices=list(COUNTS))
    parser.add_argument("--shard", default="0/1", help="分几份并行答题，如 0/3")
    args = parser.parse_args()
    if args.mode == "freeze":
        freeze(args.exam, jobs=args.jobs)
    elif args.mode == "check":
        check(args.exam, args.jobs)
    elif not args.out:
        parser.error(f"{args.mode} 需要 --out")
    elif args.mode == "merge":
        merge(args.exam, args.out)
    else:
        stream, sys.stdout = sys.stdout, sys.stderr
        serve(args.exam, args.out, sys.stdin, stream, groups=args.groups, shard=tuple(map(int, args.shard.split("/"))))


if __name__ == "__main__":
    main()
