"""F 组配对推理。只读本地模型、图像与状态，不启动网络服务。"""

import argparse
import json
import random
from pathlib import Path

import numpy as np
import torch
from .policy_server import Server, M


def load_policy(checkpoint, *, full_gpu_mib=10500, offload_mib=8400):
    args = argparse.Namespace(
        model_path=str(checkpoint.resolve()),
        device="cpu",
        denoising_steps=4,
        modality_config_path="pipeline/gr00t/leju_config.py",
        profile="pipeline/deploy/groot/profiles/foam-box-20261207.json",
    )
    server = Server(args)
    model = server.policy.model
    free = torch.cuda.mem_get_info()[0] / 2**20
    print("GPU free MiB", free)
    if free >= full_gpu_mib:
        model.to("cuda")
    elif free >= offload_mib:
        from accelerate import cpu_offload

        model.backbone.to("cuda")
        head = model.action_head
        for name, module in head.named_children():
            if name == "model":
                cpu_offload(module, execution_device=torch.device("cuda:0"))
            else:
                module.to("cuda")
        for p in head.parameters(recurse=False):
            p.data = p.data.cuda()
        for name, buf in head.named_buffers(recurse=False):
            setattr(head, name, buf.cuda())
        print("DiT CPU offload")
    else:
        raise RuntimeError("GPU 可用显存不足")
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("inputs", type=Path)
    parser.add_argument(
        "--cross", action="store_true", help="只运行 B/E 图像和状态交叉对照"
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    server = load_policy(args.checkpoint)
    path = args.output or Path("cross.jsonl" if args.cross else "predictions.jsonl")
    with path.open("x") as output:
        for group in ("X",) if args.cross else ("D", "E"):
            folder = args.inputs / group
            data = json.loads((folder / "inputs.json").read_text())
            for frame, entry in enumerate(data["frames"]):
                jpeg = {
                    k: (folder / v).read_bytes()
                    for k, v in entry["video_jpeg_files"].items()
                }
                for seed in (41, 42, 43, 44, 45):
                    for index, case in enumerate(data["variants"]):
                        random.seed(seed)
                        np.random.seed(seed)
                        torch.manual_seed(seed)
                        response = server.get_action(
                            dict(
                                video_jpeg=jpeg,
                                task=data["task"],
                                state26=np.array(case["state26"], np.float32),
                            )
                        )
                        chunk = M.action_chunk(response)
                        if chunk.shape != (16, 26) or not np.isfinite(chunk).all():
                            raise ValueError(chunk.shape)
                        row = dict(
                            group=group,
                            frame=frame,
                            seed=seed,
                            index=index,
                            replace=case["replace"],
                            state26=case["state26"],
                            chunk=chunk.tolist(),
                            ms=response["_server"]["infer_ms"],
                        )
                        print(json.dumps(row, allow_nan=False), file=output, flush=True)
                    print(
                        group,
                        frame,
                        seed,
                        "peak MiB",
                        torch.cuda.max_memory_allocated() / 2**20,
                    )


if __name__ == "__main__":
    main()
