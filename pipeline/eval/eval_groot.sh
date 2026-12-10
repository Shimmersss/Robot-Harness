#!/bin/bash
# 用法：eval_groot.sh <检查点目录> <输出目录> <标签> [--episodes ...]
set -eu
L=${GROOT_WORKDIR:?请设置 GROOT_WORKDIR 为训练机上的工作目录}
CK=$1; OUT=$2; LABEL=$3; shift 3
cd $L/GR00T
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=$L/cache/hf WANDB_MODE=disabled
export PYTHONPATH=$L/GR00T${PYTHONPATH:+:$PYTHONPATH}
export LD_LIBRARY_PATH=$L/ffmpeg7/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
D=$L/datasets/kuavo-20261207-put-the-foam-block-in-the-box
exec .venv/bin/python -u $L/kuavo/pipeline/eval/groot_open_loop.py \
  --model-path $CK --modality-config-path $L/kuavo/pipeline/gr00t/leju_config.py \
  --dataset-path $D-left-v3-groot-v21 $D-right-v3-groot-v21 --out-dir $OUT --label "$LABEL" "$@"
