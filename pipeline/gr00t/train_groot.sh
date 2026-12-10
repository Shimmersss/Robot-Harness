#!/bin/bash
# 用法：[DATASETS=路径1:路径2] [WORKERS=1] train_groot.sh <运行名> <步数> <批量> <保存间隔>
# 左右手两套 GR00T v2.1 数据合训；冻结视觉与语言骨干，训练动作映射层和动作头；8 位 AdamW；完全离线。
set -eu
NAME=$1; STEPS=$2; BATCH=$3; SAVE=$4
L=${GROOT_WORKDIR:?请设置 GROOT_WORKDIR 为训练机上的工作目录}
OUT=$L/runs/$NAME
mkdir -p $OUT
cd $L/GR00T
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=$L/cache/hf WANDB_MODE=disabled
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export LD_LIBRARY_PATH=$L/ffmpeg7/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}  # PyAV 15.1 自带的 FFmpeg 7.1，供 torchcodec 解码
D=$L/datasets/kuavo-20261207-put-the-foam-block-in-the-box
exec .venv/bin/python -u $L/kuavo/pipeline/gr00t/launch_finetune.py adamw_bnb_8bit \
  --base-model-path models/GR00T-N1.7-3B \
  --dataset-path "${DATASETS:-$D-left-v3-groot-v21:$D-right-v3-groot-v21}" \
  --embodiment-tag NEW_EMBODIMENT \
  --modality-config-path $L/kuavo/pipeline/gr00t/leju_config.py \
  --num-gpus 1 --output-dir $OUT --max-steps $STEPS --global-batch-size $BATCH \
  --save-steps $SAVE --save-total-limit 1 --save-only-model \
  --dataloader-num-workers ${WORKERS:-1} --episode-sampling-rate 1.0 \
  --no-tune-llm --no-tune-visual --tune-projector --tune-diffusion-model --no-use-wandb
