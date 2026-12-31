"""复验 LIBERO 已成功的回合，另加一秒保持动作检查稳定性。原始评测只读。"""

import argparse
import json
from pathlib import Path

import numpy as np

if __package__:
    from .collect import HZ, SETTLE, SIZE, TASK, pack_state, reset
else:
    from collect import HZ, SETTLE, SIZE, TASK, pack_state, reset


def width(obs):
    """Panda 两个夹指关节读数的间距，米。"""
    return float(np.ptp(obs["robot0_gripper_qpos"]))


def replay(env, initial, steps):
    obs = reset(env, initial)
    state_error = object_error = basket_error = 0.
    hits = []
    for t, step in enumerate(steps):
        # 复现 rollout 实际发给模拟器的截断动作，绝不使用未截断的预测。
        action = np.asarray(step["action"], dtype=float)
        if (step["step"] != t or action.shape != (7,) or not np.isfinite(action).all()
                or np.max(np.abs(action)) > 1):
            raise ValueError(f"第 {t} 步动作或序号异常")
        obs, _, _, _ = env.step(action)
        hits.append(bool(env.check_success()))
        state_error = max(state_error, float(np.max(np.abs(pack_state(obs) - step["state_after"]))))
        object_error = max(object_error, float(np.linalg.norm(obs["cream_cheese_1_pos"] - step["object"])))
        basket_error = max(basket_error, float(np.linalg.norm(obs["basket_1_pos"] - step["basket"])))

    grip = float(steps[-1]["action"][-1])
    result = {
        "steps": len(steps),
        "replay_success": hits[-1],
        "first_success_step": hits.index(True) if any(hits) else None,
        "success_flags_match": hits == [s["success"] for s in steps],
        "max_abs_state_error": state_error,
        "max_object_error_m": object_error,
        "max_basket_error_m": basket_error,
        "last_gripper_command": grip,
        "last_gripper_direction": "open" if grip < 0 else "close" if grip > 0 else "neutral",
        "last_gripper_width_m": width(obs),
        "extra": None,
    }
    if hits[-1]:
        # 原评测在首次成功时已结束，下列动作均为额外诊断，不调用模型。
        hold = [0.] * 6 + [grip]
        start = obs["robot0_eef_pos"].copy()
        stable, widths, drift = [], [], []
        for _ in range(20):
            obs, _, _, _ = env.step(hold)
            stable.append(bool(env.check_success()))
            widths.append(width(obs))
            drift.append(float(np.linalg.norm(obs["robot0_eef_pos"] - start)))
        result["extra"] = {
            "action": hold, "steps": len(stable), "success": stable,
            "stable_last_10": all(stable[-10:]), "gripper_width_m": widths,
            "max_eef_drift_m": max(drift),
        }
    return result


def successes(directories):
    for folder in directories:
        report = json.loads((folder / "summary.json").read_text())
        if (report["task"], report["control_hz"], report["settle_steps"]) != (TASK, HZ, SETTLE):
            raise ValueError(f"{folder.name} 任务或仿真参数不一致")
        for row in report["episodes"]:
            if not row["success"]:
                continue
            index = row["index"]
            trace = folder / f"ep_{index:03d}" / "trace.json"
            steps = json.loads(trace.read_text())["steps"]
            if (not steps or len(steps) != row["steps"] or not steps[-1]["success"]
                    or any(s["success"] for s in steps[:-1])):
                raise ValueError(f"{folder.name} 第 {index} 条轨迹与首次成功记录不符")
            yield folder.name, index, steps


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directories", nargs="+", type=Path, help="一个或多个 eval-* 目录")
    cli.add_argument("--out", type=Path, required=True, help="独立的新 JSON 文件")
    args = cli.parse_args()
    if args.out.exists() or len({p.name for p in args.directories}) != len(args.directories):
        cli.error("请使用新文件，且评测目录名不能重复")
    rows = list(successes(args.directories))
    result = {
        "task": TASK, "control_hz": HZ, "sources": [p.name for p in args.directories],
        "protocol": "只重放原成功回合。复现成功后另加20步零位姿增量和原末步夹爪命令，"
                    "最后10步连续通过才记为稳定。步序号从0起。附加动作不计入原始评测。",
        "original_successes": len(rows), "episodes": [],
    }
    if rows:
        from libero.libero import benchmark
        from libero.libero.envs import OffScreenRenderEnv

        suite = benchmark.get_benchmark("libero_object")()
        task = suite.get_task_names().index(TASK.replace(" ", "_"))
        states = suite.get_task_init_states(task)
        env = OffScreenRenderEnv(bddl_file_name=suite.get_task_bddl_file_path(task),
                                 camera_widths=SIZE, camera_heights=SIZE, hard_reset=False, control_freq=HZ)
        try:
            for source, index, steps in rows:
                if not 0 <= index < len(states):
                    raise ValueError(f"初始状态序号无效 {index}")
                entry = {"source": source, "index": index, **replay(env, states[index], steps)}
                result["episodes"].append(entry)
                print(json.dumps(entry, allow_nan=False), flush=True)
        finally:
            env.close()
    result["reproduced"] = sum(e["replay_success"] for e in result["episodes"])
    result["stable_last_10"] = sum(e["extra"]["stable_last_10"] for e in result["episodes"] if e["extra"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x") as f:
        json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.write("\n")
    print("原成功", len(rows), "重现", result["reproduced"], "额外保持后稳定", result["stable_last_10"])


if __name__ == "__main__":
    main()
