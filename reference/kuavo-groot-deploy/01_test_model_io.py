#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=================================================================
 01_test_model_io.py  -  GR00T N1.7 微调模型本地 IO 验证
                         (适配 leju_bimanual_dex_config)
=================================================================
按你的 examples/leju/leju_config.py 注册的 modality:
  video    : head_cam_h, wrist_cam_l, wrist_cam_r     (T=1)
  state    : left_arm(7), left_hand(6),
             right_arm(7), right_hand(6)              (T=1)
  action   : 同 state, T=16
             left_arm/right_arm  -> RELATIVE  delta (NON_EEF)
             left_hand/right_hand -> ABSOLUTE
  language : annotation.human.action.task_description

运行：
  cd /workspace/myvla/Isaac-GR00T
  uv run python 01_test_model_io.py \
      --model-path /workspace/myvla/outputs/grootn1.7_leju \
      --modality-config-path examples/leju/leju_config.py \
      --device cuda:0
=================================================================
"""

import argparse
import importlib.util
import sys
import time
from pathlib import Path

import numpy as np


# ---------------------------------------------------------------
# leju_config.py 用 register_modality_config(...) 全局注册，
# 只要把它 import 进来一次就够了，policy 会自动按 embodiment_tag 拿到。
# ---------------------------------------------------------------
def import_modality_config_file(path: str):
    path = Path(path).resolve()
    spec = importlib.util.spec_from_file_location("leju_user_cfg", str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["leju_user_cfg"] = mod
    spec.loader.exec_module(mod)
    print(f"[OK] modality config registered from {path}")
    return mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-path", required=True)
    ap.add_argument("--modality-config-path", required=True,
                    help="一般就是 examples/leju/leju_config.py")
    ap.add_argument("--device", default="cuda:0")
    ap.add_argument("--task", default="pick up the card and place it on the table")
    ap.add_argument("--n-warmup", type=int, default=3)
    ap.add_argument("--n-bench", type=int, default=10)
    args = ap.parse_args()

    # 1) 先 import config 文件触发注册
    import_modality_config_file(args.modality_config_path)

    # 2) 引入 GR00T
    try:
        from gr00t.data.embodiment_tags import EmbodimentTag
        from gr00t.policy import Gr00tPolicy
    except ImportError as e:
        print("[ERR] 必须在 Isaac-GR00T 项目根目录运行: cd /workspace/myvla/Isaac-GR00T")
        raise e

    # 3) 加载 policy
    print(f"[INFO] loading policy from {args.model_path} ...")
    policy = Gr00tPolicy(
        model_path=args.model_path,
        embodiment_tag=EmbodimentTag.NEW_EMBODIMENT,
        device=args.device,
        strict=True,
    )
    print("[OK] policy loaded.")

    # 4) 打印期望
    cfgs = policy.get_modality_config()
    print("\n========== Model expects ==========")
    for mod_name, mod_cfg in cfgs.items():
        keys = list(mod_cfg.modality_keys)
        horizon = len(mod_cfg.delta_indices)
        print(f"  {mod_name:>10s} : T={horizon} keys={keys}")
    print("===================================\n")

    # 5) 构造 dummy obs
    B, H, W = 1, 480, 640
    state_dims = {
        "left_arm": 7,
        "left_hand": 6,
        "right_arm": 7,
        "right_hand": 6,
    }
    video_keys = ["head_cam_h", "wrist_cam_l", "wrist_cam_r"]

    obs = {
        "video": {
            k: np.zeros((B, 1, H, W, 3), dtype=np.uint8) for k in video_keys
        },
        "state": {
            k: np.zeros((B, 1, d), dtype=np.float32) for k, d in state_dims.items()
        },
        "language": {
            "annotation.human.action.task_description": [[args.task]],
        },
    }
    print("[dummy] video keys:", list(obs["video"].keys()))
    print("[dummy] state shapes:",
          {k: v.shape for k, v in obs["state"].items()})

    # 6) 预热
    for _ in range(args.n_warmup):
        try:
            action, info = policy.get_action(obs)
        except Exception as e:
            print("[ERR] get_action 失败，常见原因：")
            print("      - state/action 维度或键名与 leju_bimanual_dex_config 不一致")
            print("      - embodiment_tag 与微调时不一致（应为 NEW_EMBODIMENT）")
            print("      - 没有先 import leju_config.py 来注册配置")
            raise

    # 7) 测速
    timings = []
    for _ in range(args.n_bench):
        t0 = time.time()
        action, info = policy.get_action(obs)
        timings.append(time.time() - t0)

    # 8) 验证输出
    print("\n========== Model outputs ==========")
    # 预期 action key 是 action.left_arm / action.left_hand / ...
    expected = {
        "action.left_arm":   (B, 16, 7),
        "action.left_hand":  (B, 16, 6),
        "action.right_arm":  (B, 16, 7),
        "action.right_hand": (B, 16, 6),
    }
    bad = False
    seen = set()
    for k, v in action.items():
        v = np.asarray(v)
        seen.add(k)
        nan_count = int(np.isnan(v).sum())
        inf_count = int(np.isinf(v).sum())
        vmin, vmax = float(v.min()), float(v.max())
        # arm 是 RELATIVE，正常应是 |delta| < 1 rad；hand 是 ABSOLUTE
        is_rel_arm = k.endswith("left_arm") or k.endswith("right_arm")
        threshold = 1.5 if is_rel_arm else 5.0
        ok = (nan_count == 0) and (inf_count == 0) \
            and abs(vmax) < threshold and abs(vmin) < threshold
        flag = "OK " if ok else "BAD"
        exp = expected.get(k, "(unexpected key)")
        print(f"  [{flag}] {k:>22s} shape={v.shape} expected={exp}  "
              f"min={vmin:+.4f} max={vmax:+.4f}  nan={nan_count} inf={inf_count}")
        if not ok:
            bad = True
    missing = set(expected.keys()) - seen
    if missing:
        bad = True
        print(f"  [BAD] missing action keys: {missing}")
    print("===================================\n")

    print(f"[BENCH] avg inference = {np.mean(timings)*1000:.1f} ms "
          f"(min {np.min(timings)*1000:.1f}, max {np.max(timings)*1000:.1f})")
    if bad:
        print("\n[FAIL] 输出键名/形状/数值有问题，先别上真机。")
        sys.exit(1)
    print("\n[PASS] IO 验证通过，可以部署。")


if __name__ == "__main__":
    main()
