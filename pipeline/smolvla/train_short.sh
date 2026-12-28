#!/usr/bin/env bash
# SmolVLA 短训入口，在训练机的项目目录里运行。
# 用法：train_short.sh <数据集目录> <输出目录> [步数] [批量] [设备]
# 只读复用训练机已有的 lerobot 环境和已缓存的基座权重，所有新文件写在项目目录内。
set -euo pipefail

if [[ -z "${LEROBOT_ENV:-}" ]]; then
  # 兼容已激活的环境，以及当前账号安装的常用 Conda 前缀。
  train_bin=$(command -v lerobot-train || true)
  if [[ -n "$train_bin" ]]; then
    LEROBOT_ENV=$(cd "$(dirname "$train_bin")/.." && pwd)
  else
    for prefix in "$HOME"/{miniconda3,anaconda3,miniforge3}/envs/lerobot; do
      if [[ -x "$prefix/bin/lerobot-train" ]]; then LEROBOT_ENV=$prefix; break; fi
    done
  fi
fi
if [[ -z "${LEROBOT_ENV:-}" || ! -x "$LEROBOT_ENV/bin/lerobot-train" || ! -x "$LEROBOT_ENV/bin/python" ]]; then
  echo '找不到 LeRobot 训练环境，请激活环境或设置 LEROBOT_ENV。' >&2
  exit 2
fi
if [[ "${1:-}" == --check ]]; then exit 0; fi

DATASET="${1:?缺少数据集目录}"
OUT="${2:?缺少输出目录}"
STEPS="${3:-200}"
BATCH="${4:-4}"
DEVICE="${5:-cuda}"

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CACHE="$PROJECT/runs/.smolvla-cache"
mkdir -p "$CACHE"

# 不联网，不往共享环境和共享缓存里写东西。
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export HF_DATASETS_CACHE="$CACHE/datasets"
export HF_LEROBOT_HOME="$CACHE/lerobot"
export PYTHONDONTWRITEBYTECODE=1
export TOKENIZERS_PARALLELISM=false

# 基座模型的相机名是 camera1 到 camera3，这里把 Kuavo 的三路相机对应过去。
RENAME='{"observation.images.head_cam_h":"observation.images.camera1","observation.images.wrist_cam_l":"observation.images.camera2","observation.images.wrist_cam_r":"observation.images.camera3"}'

status=0
"$LEROBOT_ENV/bin/lerobot-train" \
  --policy.path=lerobot/smolvla_base \
  --policy.push_to_hub=false \
  --policy.device="$DEVICE" \
  --dataset.repo_id="local/$(basename "$DATASET")" \
  --dataset.root="$DATASET" \
  --dataset.video_backend=pyav \
  --rename_map="$RENAME" \
  --batch_size="$BATCH" \
  --steps="$STEPS" \
  --save_freq="$STEPS" \
  --log_freq=10 \
  --num_workers=2 \
  --eval_freq=0 \
  --wandb.enable=false \
  --output_dir="$OUT" || status=$?
if [[ $status -ne 0 ]]; then
  echo "错误：lerobot-train 退出码 $status" >&2
  exit "$status"
fi

# 训练成功后在 CPU 上做一次离线推理检查，不额外占用显卡。检查失败不影响训练结果。
CKPT="$OUT/checkpoints/last/pretrained_model"
if [[ "${SMOLVLA_SKIP_EVAL:-0}" != 1 && -d "$CKPT" ]]; then
  echo "== 离线推理检查（CPU）：$CKPT"
  CUDA_VISIBLE_DEVICES="" "$LEROBOT_ENV/bin/python" "$PROJECT/pipeline/eval/smolvla_infer_check.py" \
    "$CKPT" "$DATASET" cpu || echo "离线推理检查失败，检查点仍然可用" >&2
fi
