"""G 组离线归因。仅在模型输入数组上替换区域，不写图像或发布命令。"""

import argparse
import json
import random
from pathlib import Path

import numpy as np
from . import mapping as M


def regions(dx=0, dy=0):
    """旋正的 640×480 头图。0 左手臂其余部分，1 方块及遮挡，2 右手臂，3 上方背景，4 中间。"""
    y, x = np.indices((480, 640))
    labels = np.full(x.shape, 4)
    labels[x < 219 + dx] = 0
    labels[x >= 456 + dx] = 2
    labels[y < 102 + dy] = 3
    labels[(x >= 137 + dx) & (x < 201 + dx) & (y >= 211 + dy) & (y < 279 + dy)] = 1
    return labels


def mix(a, b, labels, bits):
    return np.where(((1 << labels) & bits)[..., None] != 0, b, a)


def cases(stage, heads, extra):
    b, c, e = heads
    if stage == "main":
        for bits in [0, 31] + list(range(1, 31)):
            yield f"m{bits}", mix(b, c, regions(), bits)
    elif stage == "right":
        y, x = np.indices((480, 640))
        # 先用完整 B 或 C 作为底图，再将右侧三个高度段按位选择 B 或 C。
        labels = np.where(y < 224, 0, np.where(y < 320, 1, 2))
        roi = regions() == 2
        for source, base in [("B", b), ("C", c)]:
            for bits in range(1, 7):
                yield (
                    f"{source}{bits}",
                    np.where(roi[..., None], mix(b, c, labels, bits), base),
                )
        # 在两个方向上单独更改上段范围，排查矩形拼接边缘的影响。
        for name, x0, y0, y1 in [("wide", 443, 96, 243), ("tight", 484, 119, 218)]:
            mask = ((x >= x0) & (y >= y0) & (y < y1))[..., None]
            yield name + "_B", np.where(mask, c, b)
            yield name + "_C", np.where(mask, b, c)
    elif stage == "detail":
        # 右上角的局部输入对照。B 的指尖偏内下，C 和 E 的指尖偏外上。
        y, x = np.indices((480, 640))
        high = (x >= 550) & (y >= 120) & (y < 224)
        low = (x >= 487) & (x < 550) & (y >= 174) & (y < 224)
        blank = (x >= 456) & (x < 550) & (y >= 102) & (y < 174)
        for name, mask in [
            ("high", high),
            ("low", low),
            ("blank", blank),
            ("tips", high | low),
            ("top", high & (y < 181)),
            ("base", high & (y >= 181)),
        ]:
            yield name + "_B", np.where(mask[..., None], c, b)
            yield name + "_C", np.where(mask[..., None], b, c)
        yield "Ehigh_B", np.where(high[..., None], e, b)
        yield "Blow_E", np.where(low[..., None], b, e)
        yield "Bhigh_E", np.where(high[..., None], b, e)
        # 与硬边界对照，过渡区域约 12 px 宽。
        w = np.clip((np.minimum.reduce([x - 550, y - 120, 224 - y]) + 6) / 12, 0, 1)[
            ..., None
        ]
        for name, src, dst in [("soft_B", b, c), ("soft_C", c, b)]:
            yield name, np.rint(src * (1 - w) + dst * w).astype(np.uint8)
    elif stage == "other":
        y, x = np.indices((480, 640))
        box = (x >= 218) & (x < 421) & (y >= 145) & (y < 327)
        yield "E", e
        yield "C_box_E", np.where(box[..., None], e, c)
        yield "E_box_C", np.where(box[..., None], c, e)
        for p in sorted(extra.glob("train_*.npy")):
            yield p.stem, np.load(p, allow_pickle=False)
    else:
        raise ValueError(stage)


def main():
    import torch
    from .run_f_offline import load_policy

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("checkpoint", type=Path)
    p.add_argument("inputs", type=Path)
    p.add_argument("extra", type=Path)
    p.add_argument("stage")
    args = p.parse_args()
    server = load_policy(args.checkpoint, full_gpu_mib=7600, offload_mib=5200)
    with Path(args.stage + ".jsonl").open("x") as log:
        for group in ("E", "D"):
            folder = args.inputs / group
            data = json.loads((folder / "inputs.json").read_text())
            state = np.asarray(data["variants"][0]["state26"], np.float32)
            jpeg = {
                k: (folder / v).read_bytes()
                for k, v in data["frames"][0]["video_jpeg_files"].items()
            }
            obs = server.observation(dict(video_jpeg=jpeg, state26=state))

            def head(path):
                return M.model_image(
                    "head_cam_h", M.decode_jpeg(path.read_bytes()), server.profile
                )

            heads = [
                head(args.inputs / "heads" / "E" / name)
                for name in ("B-head_cam_h.jpg", "C-head.jpg")
            ]
            heads.append(head(args.inputs / "E" / "0_head_camera.jpg"))
            for name, tensor in cases(args.stage, heads, args.extra):
                if tensor.shape != (480, 640, 3) or tensor.dtype != np.uint8:
                    raise ValueError((name, tensor.shape, tensor.dtype))
                for seed in range(41, 46):
                    random.seed(seed)
                    np.random.seed(seed)
                    torch.manual_seed(seed)
                    video = dict(obs["video"], head_cam_h=tensor[None, None].copy())
                    response = server.get_action(dict(obs, video=video))
                    chunk = M.action_chunk(response)
                    if chunk.shape != (16, 26) or not np.isfinite(chunk).all():
                        raise ValueError(name)
                    print(
                        json.dumps(
                            dict(
                                group=group,
                                case=name,
                                seed=seed,
                                state=state.tolist(),
                                chunk=chunk.tolist(),
                            ),
                            allow_nan=False,
                        ),
                        file=log,
                        flush=True,
                    )
                print(
                    group, name, torch.cuda.max_memory_allocated() / 2**20, flush=True
                )


if __name__ == "__main__":
    main()
