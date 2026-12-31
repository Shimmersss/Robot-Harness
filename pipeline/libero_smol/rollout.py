"""LIBERO 单任务仿真。每次把执行前的双视角、手臂状态和指令交给 SmolVLA。"""

import argparse
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import socket
import struct
import subprocess
import time

import numpy as np
from PIL import Image

if __package__:
    from .collect import HZ, SETTLE, SIZE, TASK, pack_images, pack_state, reset
else:
    from collect import HZ, SETTLE, SIZE, TASK, pack_images, pack_state, reset

OBJECT = "cream_cheese_1_pos"


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def read_exact(conn, size):
    buf = bytearray()
    while len(buf) < size:
        block = conn.recv(size - len(buf))
        if not block:
            raise ConnectionError("推理端在回复完成前关闭了连接")
        buf.extend(block)
    return buf


def jpeg(rgb):
    buf = BytesIO()
    Image.fromarray(rgb).save(buf, format="JPEG", quality=92, subsampling=2)
    return np.frombuffer(buf.getvalue(), dtype=np.uint8)


class Policy:
    """复用回合内的本机转发连接。收到完整动作块前，仿真不会前进。"""

    def __init__(self, port):
        self.port = port
        self.conn = None
        self.retries = 0

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def predict(self, images, state, index, step):
        buf = BytesIO()
        np.savez(buf, main=jpeg(images[0]), wrist=jpeg(images[1]), state=state, index=index, step=step, task=TASK)
        body = buf.getvalue()
        for attempt in range(3):
            try:
                if self.conn is None:
                    self.conn = socket.create_connection(("127.0.0.1", self.port), timeout=120)
                t = time.monotonic()
                self.conn.sendall(struct.pack("!I", len(body)) + body)
                size = struct.unpack("!I", read_exact(self.conn, 4))[0]
                if not 0 < size <= 1024 * 1024:
                    raise ValueError("推理回复长度异常")
                result = read_exact(self.conn, size)
                roundtrip = time.monotonic() - t
                break
            except OSError:
                self.close()
                if attempt == 2:
                    raise
                self.retries += 1
                time.sleep(1)
        with np.load(BytesIO(result), allow_pickle=False) as response:
            actions = response["action"]
            inference = float(response["inference_s"])
            server = float(response["server_s"])
        if (actions.ndim != 2 or not len(actions) or actions.shape[1] != 7
                or actions.dtype.kind != "f" or not np.isfinite(actions).all()):
            raise ValueError("应收到非空、数值有限的 H×7 浮点动作块")
        return actions, {
            "request_bytes": len(body), "roundtrip_s": roundtrip,
            "inference_s": inference, "server_s": server,
            # 包含隧道开销及少量回复打包时间，不能据此推断单向延迟。
            "network_estimate_s": max(0., roundtrip - server), "retries": attempt,
        }


def video(path):
    return subprocess.Popen([
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-n",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{2 * SIZE}x{SIZE}",
        "-framerate", str(HZ), "-i", "pipe:0", "-an", "-c:v", "libx264",
        "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path),
    ], stdin=subprocess.PIPE)


def rollout(env, initial, index, args, folder):
    obs = reset(env, initial)
    # 真值只用于本机事后诊断。step=0 是完成稳定动作后的第一次预测。
    z0 = float(obs[OBJECT][2])
    images = pack_images(obs)
    requests, steps = [], []
    success = False
    started = time.monotonic()
    with closing(Policy(args.port)) as policy, video(folder / "rollout.mp4") as encoder:
        encoder.stdin.write(np.concatenate(images, axis=1).tobytes())
        try:
            while len(steps) < args.max_steps:
                state = pack_state(obs)
                if state.shape != (8,) or not np.isfinite(state).all():
                    raise ValueError("状态向量应包含 8 个有限值")
                block, timing = policy.predict(images, state, index, len(steps))
                requests.append({
                    "step": len(steps), "state": state.tolist(), "predicted": len(block), **timing,
                })
                for predicted in block[:min(args.horizon, args.max_steps - len(steps))]:
                    action = np.clip(predicted, -1., 1.)
                    obs, reward, done, _ = env.step(action.astype(float))
                    images = pack_images(obs)
                    encoder.stdin.write(np.concatenate(images, axis=1).tobytes())
                    success = bool(env.check_success())
                    steps.append({
                        "step": len(steps), "predicted": predicted.tolist(), "action": action.tolist(),
                        "state_after": pack_state(obs).tolist(), "object": obs[OBJECT].tolist(),
                        "basket": obs["basket_1_pos"].tolist(), "reward": float(reward),
                        "done": bool(done), "success": success,
                    })
                    if success or done:
                        break
                if success or done:
                    break
        finally:
            write_json(folder / "trace.json", {"requests": requests, "steps": steps})
    if encoder.returncode:
        raise RuntimeError("ffmpeg 未能完整编码评测视频")
    return {
        "index": index, "success": success, "steps": len(steps), "requests": len(requests),
        "retries": policy.retries, "elapsed_s": time.monotonic() - started,
        "inference_roundtrip_s": sum(req["roundtrip_s"] for req in requests),
        "inference_s": sum(req["inference_s"] for req in requests),
        "network_estimate_s": sum(req["network_estimate_s"] for req in requests),
        "request_bytes": sum(req["request_bytes"] for req in requests),
        "max_lift_m": max(s["object"][2] for s in steps) - z0,
        "final_xy_error_m": float(np.linalg.norm(obs[OBJECT][:2] - obs["basket_1_pos"][:2])),
        "clipped_steps": sum(s["action"] != s["predicted"] for s in steps),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, required=True, help="已转发至推理服务的本机端口")
    cli.add_argument("--indices", type=int, nargs="+", required=True, help="官方初始状态序号，按顺序执行")
    cli.add_argument("--out", type=Path, required=True, help="新的评测输出目录")
    cli.add_argument("--horizon", type=int, default=8, help="每次最多执行的预测步数")
    cli.add_argument("--max-steps", type=int, default=240, help="每回合动作上限，不含 10 步稳定动作")
    args = cli.parse_args()
    if args.horizon < 1 or args.max_steps < 1 or not 1 <= args.port <= 65535:
        cli.error("步数应为正数，端口必须有效")
    if len(args.indices) != len(set(args.indices)):
        cli.error("同一评测不能重复指定初始状态")

    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv
    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    states = suite.get_task_init_states(task)
    if not all(0 <= i < len(states) for i in args.indices):
        cli.error("初始状态序号超出该任务范围")
    args.out.mkdir(parents=True)
    records = []
    summary = {
        "task": TASK, "indices": args.indices, "control_hz": HZ, "settle_steps": SETTLE,
        "horizon": args.horizon, "max_steps": args.max_steps, "episodes": records,
    }
    env = OffScreenRenderEnv(bddl_file_name=suite.get_task_bddl_file_path(task),
                             camera_heights=SIZE, camera_widths=SIZE, hard_reset=False, control_freq=HZ)
    try:
        for i in args.indices:
            folder = args.out / f"ep_{i:03d}"
            folder.mkdir()
            try:
                result = rollout(env, states[i], i, args, folder)
                records.append(result)
            except Exception as exc:
                # 中断的回合保留轨迹，不作为抓取失败，也不进入分母。
                summary["aborted"] = {"index": i, "error": type(exc).__name__}
                raise
            finally:
                wins = sum(row["success"] for row in records)
                summary.update(successes=wins, completed=len(records),
                               success_rate=wins / len(records) if records else None)
                write_json(args.out / "summary.json", summary)
            write_json(folder / "result.json", result)
            print(json.dumps(result, ensure_ascii=False), flush=True)
    finally:
        env.close()


if __name__ == "__main__":
    main()
