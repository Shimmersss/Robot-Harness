#!/bin/bash
# 用法：EXPERIMENT=/绝对路径/experiment.json train_groot.sh <运行名> <步数> <批量> <保存间隔>
# 兼容显式 DATASETS=路径1:路径2 的旧用法。未指定数据时不回退到旧批次。
set -eu
NAME=$1; STEPS=$2; BATCH=$3; SAVE=$4
L=${GROOT_WORKDIR:?请设置 GROOT_WORKDIR 为训练机上的工作目录}
OUT=$L/runs/$NAME
mkdir -p "$OUT"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=$L/cache/hf WANDB_MODE=disabled
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export LD_LIBRARY_PATH=$L/ffmpeg7/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
if [ -n "${EXPERIMENT:-}" ]; then
  [ -z "${DATASETS:-}" ] || { echo "清单和 DATASETS 不能同时指定" >&2; exit 2; }
  DATASETS=$("$L/GR00T/.venv/bin/python" "$L/kuavo/pipeline/gr00t/experiment.py" \
    --check "$EXPERIMENT" --root "$L/datasets" --out "$OUT/experiment.json")
elif [ -e "$OUT/experiment.json" ]; then
  echo "该运行已有实验清单，不能改用 DATASETS" >&2; exit 2
fi
: "${DATASETS:?请指定 EXPERIMENT 或 DATASETS}"
cd "$L/GR00T"
exec .venv/bin/python -u "$L/kuavo/pipeline/gr00t/launch_finetune.py" adamw_bnb_8bit \
  --base-model-path models/GR00T-N1.7-3B --dataset-path "$DATASETS" \
  --embodiment-tag NEW_EMBODIMENT --modality-config-path "$L/kuavo/pipeline/gr00t/leju_config.py" \
  --num-gpus 1 --output-dir "$OUT" --max-steps "$STEPS" --global-batch-size "$BATCH" \
  --save-steps "$SAVE" --save-total-limit 1 --save-only-model \
  --dataloader-num-workers "${WORKERS:-1}" --episode-sampling-rate 1.0 \
  --no-tune-llm --no-tune-visual --tune-projector --tune-diffusion-model --no-use-wandb
