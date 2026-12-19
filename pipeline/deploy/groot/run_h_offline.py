"""H 组静态预测，不注册 ROS、不监听端口，不输出控制命令。"""

import argparse
import json
from pathlib import Path
import random
import numpy as np
import torch
from .run_f_offline import load_policy
from . import mapping as M


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("checkpoint", "archive", "inputs"):
        p.add_argument(k, type=Path)
    p.add_argument("stage", choices=["screen", "confirm", "stress"])
    args = p.parse_args()
    poses = json.loads((args.inputs / "poses.json").read_text())["poses"]
    server = load_policy(args.checkpoint, full_gpu_mib=7200, offload_mib=5200)
    screen = args.stage == "screen"
    with Path(args.stage + ".jsonl").open("x") as out:
        for group in "DE":
            folder = args.archive / group
            data = json.loads((folder / "inputs.json").read_text())
            state = np.array(data["variants"][0]["state26"], np.float32)
            frame = 0 if screen else 2
            jpeg = {
                k: (folder / v).read_bytes()
                for k, v in data["frames"][frame]["video_jpeg_files"].items()
            }
            orig = server.observation(dict(video_jpeg=jpeg, state26=state))["video"][
                "head_cam_h"
            ][0, 0]
            inputs = np.load(
                args.inputs
                / (group + ".npz" if screen else group + "_" + args.stage + ".npz"),
                allow_pickle=False,
            )
            ids = range(len(poses)) if screen else inputs["ids"]
            for n, i in enumerate(ids):
                q = state.copy()
                # 保留现场观测相对准备位标称角的微小误差，基线完全复用 F 的输入。
                q[13:20] += np.subtract(poses[i]["q"], poses[0]["q"])
                for mode in [k for k in inputs.files if k != "ids"]:
                    tensor = orig.copy()
                    tensor[85:385, 450:] = inputs[mode][n]
                    if i == 0 and args.stage != "stress":
                        np.testing.assert_array_equal(tensor, orig)
                        if mode != "roi":
                            continue
                    for seed in range(41, 46) if screen else range(51, 56):
                        random.seed(seed)
                        torch.manual_seed(seed)
                        np.random.seed(seed)
                        obs = server.observation(dict(video_jpeg=jpeg, state26=q))
                        obs["video"]["head_cam_h"] = tensor[None, None].copy()
                        chunk = M.action_chunk(server.get_action(obs))
                        if chunk.shape != (16, 26) or not np.isfinite(chunk).all():
                            raise ValueError("预测异常")
                        print(
                            json.dumps(
                                dict(
                                    group=group,
                                    pose=int(i),
                                    mode=(
                                        {"minus": "B_model", "plus": "B_photo"}[mode]
                                        if args.stage == "stress" and i == 0
                                        else mode
                                    ),
                                    seed=seed,
                                    state=q.tolist(),
                                    chunk=chunk.tolist(),
                                ),
                                allow_nan=False,
                            ),
                            file=out,
                            flush=True,
                        )
                print(
                    group, int(i), torch.cuda.max_memory_allocated() / 2**20, flush=True
                )


if __name__ == "__main__":
    main()
