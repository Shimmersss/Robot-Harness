"""单任务 SmolVLA 服务。仅读本机环回连接，空闲到期后释放模型并退出。"""

import argparse
from io import BytesIO
import json
import math
from pathlib import Path
import socket
import struct
import time

import numpy as np
from PIL import Image
import torch


TASK = "pick up the cream cheese and place it in the basket"
MAX_PACKET = 1024 * 1024


def log(event, **fields):
    print(json.dumps(dict(event=event, **fields), ensure_ascii=False, allow_nan=False), flush=True)


def read_exact(conn, count):
    data = bytearray()
    while len(data) < count:
        part = conn.recv(count - len(data))
        if not part:
            raise EOFError
        data.extend(part)
    return data


def decode_rgb(encoded):
    if encoded.dtype != np.uint8 or encoded.ndim != 1:
        raise ValueError("图像应为一维 JPEG 字节数组")
    with Image.open(BytesIO(encoded.tobytes()), formats=["JPEG"]) as image:
        if image.size != (256, 256) or image.mode != "RGB":
            raise ValueError("相机图像应为 256×256 RGB")
        return np.array(image)


def observation(data):
    with np.load(BytesIO(data), allow_pickle=False) as packet:
        if packet["task"].item() != TASK:
            raise ValueError("推理指令与训练任务不一致")
        index, step = packet["index"].item(), packet["step"].item()
        if not all(type(n) is int and n >= 0 for n in (index, step)):
            raise ValueError("回合与步序号应为非负整数")
        state = packet["state"]
        if state.dtype != np.float32 or state.shape != (8,) or not np.isfinite(state).all():
            raise ValueError("状态应为 8 维有限 float32 向量")
        return index, step, (decode_rgb(packet["main"]), decode_rgb(packet["wrist"]), state)


def noise_for(args, config, index, step):
    # 序号仅用于派生噪声种子。重连重发相同观测时保持同一份噪声。
    shape = (args.samples, config.chunk_size, config.max_action_dim)
    if args.zero_noise:
        return torch.zeros(shape, device=args.device)
    seed = int(np.random.SeedSequence([args.seed, index, step]).generate_state(1, np.uint64)[0])
    generator = torch.Generator(device=args.device).manual_seed(seed)
    return torch.randn(shape, generator=generator, device=args.device)


@torch.inference_mode()
def respond(data, args, policy, stats, predict):
    started = time.monotonic()
    index, step, obs = observation(data)
    batch = [np.repeat(x[None], args.samples, axis=0) for x in obs]
    t = time.monotonic()
    noise = noise_for(args, policy.config, index, step)
    values = predict(policy, stats, *batch, noise=noise)
    inference_s = time.monotonic() - t
    if values.shape != (args.samples, policy.config.chunk_size, 7) or not np.isfinite(values).all():
        raise ValueError("模型动作维度或数值异常")
    action = values.mean(axis=0, dtype=np.float32)
    timing = {"inference_s": inference_s, "server_s": time.monotonic() - started}
    buf = BytesIO()
    np.savez(buf, action=action, **timing)
    log("predict", index=index, step=step, request_bytes=len(data), **timing)
    return buf.getvalue()


def serve(server, idle_timeout, infer):
    deadline = time.monotonic() + idle_timeout
    while (remaining := deadline - time.monotonic()) > 0:
        server.settimeout(remaining)
        try:
            conn, _ = server.accept()
        except TimeoutError:
            break
        with conn:
            try:
                while (remaining := deadline - time.monotonic()) > 0:
                    conn.settimeout(remaining)
                    length = struct.unpack("!I", read_exact(conn, 4))[0]
                    if not 0 < length <= MAX_PACKET:
                        raise ValueError("客户端负载超过限制或为空")
                    response = infer(read_exact(conn, length))
                    deadline = time.monotonic() + idle_timeout
                    conn.settimeout(idle_timeout)
                    conn.sendall(struct.pack("!I", len(response)) + response)
            except EOFError:
                pass
            except (OSError, KeyError, ValueError) as exc:
                log("connection_error", error=type(exc).__name__, message=str(exc))
    log("idle_timeout")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", required=True, type=int)
    cli.add_argument("--checkpoint", required=True, type=Path)
    cli.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    cli.add_argument("--memory-mib", type=int, default=3600, help="CUDA 分配器上限，单位 MiB")
    cli.add_argument("--samples", type=int, default=1, help="同一观测并行采样的动作块数量，按元素取均值")
    cli.add_argument("--zero-noise", action="store_true")
    cli.add_argument("--seed", type=int, default=42)
    cli.add_argument("--idle-timeout", type=float, default=300, help="无请求自动退出的秒数")
    args = cli.parse_args()
    if (min(args.samples, args.memory_mib) < 1 or args.seed < 0 or not 1 <= args.port <= 65535
            or not math.isfinite(args.idle_timeout) or args.idle_timeout <= 0):
        cli.error("检查端口、显存、采样次数、随机种子及空闲时长")

    if args.device == "cuda":
        total = torch.cuda.get_device_properties(0).total_memory
        torch.cuda.set_per_process_memory_fraction(min(1., args.memory_mib * 2**20 / total), device=0)
    if __package__:
        from .train import load_policy, predict
    else:
        from train import load_policy, predict

    stats = json.loads((args.checkpoint / "stats.json").read_text())
    policy = load_policy(args.checkpoint, args.device)
    policy.eval()
    with socket.create_server(("127.0.0.1", args.port)) as server:
        log("ready", device=args.device, samples=args.samples, seed=args.seed,
            zero_noise=args.zero_noise, idle_timeout=args.idle_timeout)
        serve(server, args.idle_timeout, lambda data: respond(data, args, policy, stats, predict))


if __name__ == "__main__":
    main()
