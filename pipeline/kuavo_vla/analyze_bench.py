"""把 bench_infer.py 的开环预测与基线对比。只读本地文件，不连机器人。

用法：python pipeline/kuavo_vla/analyze_bench.py <结果目录> samples-left.npz samples-right.npz
基线“保持不动”是把当前实测状态重复 50 步。预测误差若不低于它，说明这个检查点对本任务没有用处。
臂误差单位 rad，手为 0–1 开合量。每组只统计示范中移动更多的那只手臂，由示范动作自动判断。
"""

import sys
from pathlib import Path

import numpy as np

ARM = {"left": slice(0, 7), "right": slice(8, 15)}
GRIP = {"left": 7, "right": 15}


def main() -> None:
    out = Path(sys.argv[1])
    for path in map(Path, sys.argv[2:]):
        s, r = np.load(path), np.load(out / f"pred-{path.stem}.npz")
        if not (r["episode"] == s["episode"]).all() or not (r["frame"] == s["frame"]).all():
            raise SystemExit("预测与样本的帧不对应")
        pred, gt, state = r["pred"], r["gt"], s["state"][:, None]
        moved = {k: np.abs(gt[..., v] - state[..., v]).mean() for k, v in ARM.items()}
        side = max(moved, key=moved.get)
        a, g = ARM[side], GRIP[side]
        hold = np.broadcast_to(state, gt.shape)
        print(f"== {path.stem}（{side} 臂）：{len(gt)} 帧，{len(set(s['episode'].tolist()))} 条示范")
        for h in (1, 10, 25, 50):
            e = [np.abs(x[:, :h, a] - gt[:, :h, a]).mean() for x in (pred, hold)]
            gerr = [np.abs(x[:, :h, g] - gt[:, :h, g]).mean() for x in (pred, hold)]
            print(f"  前 {h:2d} 步（{h / 10:.1f} s）臂误差 模型 {e[0]:.3f} / 不动 {e[1]:.3f}   手误差 模型 {gerr[0]:.3f} / 不动 {gerr[1]:.3f}")
        dp, dg = (pred - state)[:, -1, a], (gt - state)[:, -1, a]
        moving = np.linalg.norm(dg, axis=1) > 0.15
        cos = (dp * dg).sum(1) / (np.linalg.norm(dp, axis=1) * np.linalg.norm(dg, axis=1) + 1e-9)
        print(f"  5 秒后位移幅度 模型 {np.linalg.norm(dp, axis=1).mean():.3f} / 示范 {np.linalg.norm(dg, axis=1).mean():.3f} rad；"
              f"示范有明显动作的 {moving.sum()} 帧方向余弦：中位 {np.median(cos[moving]):+.2f}，>0.5 的 {(cos[moving] > 0.5).sum()} 帧")
        better = (np.abs(pred - gt)[..., a].mean((1, 2)) < np.abs(hold - gt)[..., a].mean((1, 2))).sum()
        print(f"  整段臂误差优于不动的帧：{better}/{len(gt)}")
        idle = "right" if side == "left" else "left"
        print(f"  另一侧手臂误差 模型 {np.abs(pred - gt)[..., ARM[idle]].mean():.3f} / 不动 {np.abs(hold - gt)[..., ARM[idle]].mean():.3f}")
        q = np.abs(pred[..., a] - gt[..., a]).mean((0, 1))
        print("  各关节误差 J1–J7：" + " ".join(f"{x:.3f}" for x in q))


if __name__ == "__main__":
    main()
