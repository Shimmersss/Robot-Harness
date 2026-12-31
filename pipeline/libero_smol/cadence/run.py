"""在 Mac mini 的 LIBERO 中逐回合比较固定重观察计划。"""
import argparse
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import time

import numpy as np

from pipeline.libero_smol.collect import HZ, SIZE, SETTLE, TASK, pack_images, pack_state, reset
from pipeline.libero_smol.rollout import OBJECT, Policy, video, write_json
from pipeline.libero_smol.verify import replay
from .protocol import CHECKPOINTS, CHUNK, INDICES, LAYOUTS, LIMIT, MODES, SAMPLES, SEED
from .protocol import MORE_SAMPLES, REPEAT_SEEDS, input_hash, offsets, repeat_plan, sample_plan, schedule, shifted


def setup():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    env = OffScreenRenderEnv(bddl_file_name=suite.get_task_bddl_file_path(task), camera_widths=SIZE,
                             camera_heights=SIZE, hard_reset=False, control_freq=HZ)
    return env, suite.get_task_init_states(task)


def clean(env):
    # robosuite 1.4 的夹爪积分量跨回合保留。每次都恢复到构造初值。
    gripper = env.env.robots[0].gripper
    gripper.current_action = np.zeros(gripper.dof)


class Queries:
    """只在同一模型、同一场景和同一噪声种子下复用完全相同的查询。"""

    def __init__(self, port, index):
        self.port = port
        self.index = index
        self.cache = {}

    def predict(self, images, state, step):
        key = (step, input_hash(images, state))
        hit = key in self.cache
        timing = {}
        if not hit:
            # 每个请求独占连接，其他仿真进程也能在本进程执行动作期间发送预测请求。
            with closing(Policy(self.port)) as client:
                value, timing = client.predict(images, state, self.index, step)
            if value.shape != (CHUNK, 7) or value.dtype != np.float32 or not np.isfinite(value).all():
                raise ValueError("模型返回动作格式不对")
            self.cache[key] = value
        block = self.cache[key]
        return block, dict(step=step, state=state.tolist(), input_hash=key[1], memoized=hit,
                           prediction=block.tolist(), **timing)


def encode(stream, images):
    stream.stdin.write(np.concatenate(images, axis=1).tobytes())


def episode(env, initial, query, layout, mode, model, folder, seed=SEED, samples=SAMPLES):
    start = time.monotonic()
    clean(env)
    obs = reset(env, initial)
    z0 = float(obs[OBJECT][2])
    initial_xyz = [obs[k].tolist() for k in (OBJECT, "basket_1_pos")]
    images = pack_images(obs)
    requests, steps = [], []
    times = schedule(mode)
    with video(folder / "rollout.mp4") as encoder:
        encode(encoder, images)
        for t, end in zip(times, times[1:] + [LIMIT], strict=True):
            if t != len(steps):
                raise ValueError("执行步数和观察时刻不符")
            state = pack_state(obs)
            block, entry = query.predict(images, state, t)
            requests.append(entry)
            for pred in block[:end-t]:
                action = np.clip(pred, -1., 1.)
                obs, reward, done, _ = env.step(action.astype(float))
                images = pack_images(obs)
                encode(encoder, images)
                success = bool(env.check_success())
                steps.append(dict(step=len(steps), action=action.tolist(), state_after=pack_state(obs).tolist(),
                                  object=obs[OBJECT].tolist(), basket=obs["basket_1_pos"].tolist(),
                                  reward=float(reward), done=bool(done), success=success))
                if success or done:
                    break
            if success or done:
                break
    if encoder.returncode:
        raise RuntimeError("视频编码错误")
    elapsed = time.monotonic() - start
    trace = dict(steps=steps, requests=requests)
    with gzip.open(folder / "trace.json.gz", "wt", compresslevel=3) as f:
        json.dump(trace, f, allow_nan=False, separators=(",", ":"))
    if success:
        clean(env)
        result = replay(env, initial, steps)
        write_json(folder / "verify.json", result)
    hashes = {name: sha256((folder / name).read_bytes()).hexdigest()
              for name in ("trace.json.gz", "rollout.mp4", "verify.json") if (folder / name).exists()}
    row = dict(index=query.index, model=model, checkpoint=CHECKPOINTS[model], seed=seed, samples=samples,
               mode=mode, layout=layout, schedule=times, task=TASK, hz=HZ, settle=SETTLE, limit=LIMIT,
               initial_hash=requests[0]["input_hash"], start=initial_xyz, offset=offsets(layout, query.index).tolist(),
               success=success, steps=len(steps), requests=len(requests),
               queries=sum(not r["memoized"] for r in requests), elapsed_s=elapsed,
               max_lift_m=max(s["object"][2] for s in steps)-z0, hashes=hashes)
    write_json(folder / "result.json", row)
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--port", type=int, required=True)
    cli.add_argument("--model", choices=CHECKPOINTS, required=True)
    cli.add_argument("--layouts", nargs="+", choices=LAYOUTS, default=["original"])
    cli.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    cli.add_argument("--indices", nargs="+", type=int, choices=INDICES, default=INDICES)
    cli.add_argument("--worker", type=int, default=0)
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--seed", type=int, default=SEED, choices=[SEED, *REPEAT_SEEDS],
                     help="记录推理服务的种子，完成后与服务端逐条核对")
    cli.add_argument("--samples", type=int, default=SAMPLES, choices=(SAMPLES, MORE_SAMPLES))
    args = cli.parse_args()
    if (not 0 <= args.worker < args.jobs or not 0 < args.port <= 65535
            or any(len(set(z)) != len(z) for z in (args.indices, args.layouts, args.modes))):
        cli.error("检查工作进程编号、端口和评测条件")
    if args.seed in REPEAT_SEEDS or args.samples == MORE_SAMPLES:
        path = args.out.parent.parent / "plan.json"
        plan = sample_plan(args.model) if args.samples == MORE_SAMPLES else repeat_plan()
        if (args.out.parent.name != str(args.seed) or not path.exists() or json.loads(path.read_text()) != plan
                or args.modes != plan["modes"] or args.layouts != plan["layouts"]
                or args.model != plan.get("model", args.model)):
            cli.error("补测计划、种子目录、模型或观察周期不符")
    env, states = setup()
    try:
        for layout in args.layouts:
            for i in args.indices[args.worker::args.jobs]:
                query = Queries(args.port, i)
                state = shifted(env, states[i], offsets(layout, i))
                for mode in args.modes:
                    dest = args.out / args.model / layout / mode / f"ep_{i:03d}"
                    if dest.exists():
                        row = json.loads((dest / "result.json").read_text())
                        if not all(row[k] == v for k, v in dict(index=i, mode=mode, model=args.model,
                                                               layout=layout, checkpoint=CHECKPOINTS[args.model],
                                                               seed=args.seed, samples=args.samples,
                                                               schedule=schedule(mode)).items()):
                            raise ValueError("原记录不匹配，请另用新目录")
                        continue
                    # 未完成的目录不可计分。重试只创建新的临时目录，已有证据原样保留。
                    temp = dest.with_name(dest.name + f".work-{time.time_ns()}")
                    temp.mkdir(parents=True)
                    row = episode(env, state, query, layout, mode, args.model, temp, args.seed, args.samples)
                    temp.rename(dest)
                    print(layout, args.model, mode, i, int(row["success"]), row["steps"], row["requests"],
                          row["queries"], round(row["elapsed_s"], 2), flush=True)
    finally:
        env.close()


if __name__ == "__main__":
    main()
