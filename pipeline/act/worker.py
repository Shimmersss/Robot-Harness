"""加载 ACT 检查点，按行回答仿真端的观测。JEPA 版的检查点也是普通 ACT，用法相同。

    python -m pipeline.eval.smolvla_sim connect \
        --sim-command "python -m pipeline.aspire.sim_exam serve runs/<目录>/exam --out runs/<成绩>" \
        --policy-command "python -m pipeline.act.worker <检查点> <训练集> --device cuda"
"""

import argparse
import base64
import io
import json
import sys
from hashlib import sha256
from pathlib import Path

import numpy as np
import torch
from PIL import Image

from pipeline.act.train import CHUNK, load


def answer(line, task, policy, pre, post):
    request = json.loads(line)
    state = np.asarray(request["state"], dtype=np.float32)
    if request["task"] != task or state.shape != (26,) or not np.isfinite(state).all():
        raise ValueError("任务或 26 维状态异常")
    batch = {"observation.state": torch.from_numpy(state[None])}
    for key in policy.config.image_features:
        raw = base64.b64decode(request["images"][key.rsplit(".", 1)[1]], validate=True)
        rgb = np.array(Image.open(io.BytesIO(raw)).convert("RGB"))
        batch[key] = torch.from_numpy(rgb).permute(2, 0, 1)[None].float() / 255
    with torch.inference_mode():
        actions = post(policy.predict_action_chunk(pre(batch))).float().cpu()[0]
    if actions.shape != (CHUNK, 26) or not torch.isfinite(actions).all():
        raise ValueError("模型输出维度或数值异常")
    return {"seed": request["seed"], "frame": request["frame"], "actions": actions[:request["count"]].tolist()}


def main():
    parser = argparse.ArgumentParser(description="ACT 推理进程")
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--device", default="cpu", choices=["cpu", "cuda", "mps"])
    args = parser.parse_args()
    stream, sys.stdout = sys.stdout, sys.stderr
    source = json.loads((args.dataset / "meta/kuavo_source.json").read_text(encoding="utf-8"))
    policy, pre, post = load(args.checkpoint, args.device)
    hello = {"task": source["task"], "train_seeds": [e["randomization"]["seed"] for e in source["episodes"]],
             "dataset": source["dataset"], "checkpoint": str(args.checkpoint), "chunk_size": CHUNK,
             "identity": sha256((args.checkpoint / "model.safetensors").read_bytes()).hexdigest()}
    print(json.dumps(hello), file=stream, flush=True)
    for line in sys.stdin:
        print(json.dumps(answer(line, source["task"], policy, pre, post)), file=stream, flush=True)


if __name__ == "__main__":
    main()
