#!/usr/bin/env bash
# 在 Colab 临时目录内安装依赖，不修改笔记本的 Python 环境。
set -euo pipefail
steps=$1 batch=$2 device=$3 storage=$4 mode=$5 every=$6 stop=$7 windows=$8
df -h .
backend=cpu
if [[ $device == cuda ]]; then
  nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv
  backend=cu128
fi
# 网页内核可能默认把 uv 的安装目标指向系统环境。
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV
for setting in ${!UV_@} ${!PIP_@}; do unset "$setting"; done
export PYTHONNOUSERSITE=1 UV_NO_CONFIG=1 UV_SYSTEM_PYTHON=0
export SMOL_CACHE_ROOT="${SMOL_CACHE_ROOT:-/content/.kuavo-smol-cache}"
export UV_CACHE_DIR="$SMOL_CACHE_ROOT/uv"
model_key=$(python3 -c 'import drive_cache as c; print(c.MODEL_KEY)')
export HF_HOME="$SMOL_CACHE_ROOT/models/$model_key" HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false
unset HF_HUB_CACHE HUGGINGFACE_HUB_CACHE TRANSFORMERS_CACHE HF_HUB_OFFLINE
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
# 续训先检查同一计划的断点，缺失时无需下载整套 CUDA 依赖与基座。
if [[ $storage == drive ]]; then
  folder=$(python3 -c 'import drive_cache as c,sys; c.mounted(); print(c.resume_dir(*sys.argv[1:]))' "$steps" "$batch" "$windows")
  if [[ $mode == resume && ! -s "$folder/latest.pt" ]]; then
    echo '错误：Drive 没有匹配的断点，请核对总步数、批量和验证窗口数。' >&2
    exit 1
  fi
fi
python3 -u colab_env.py "$backend" "$storage"
export HF_HUB_OFFLINE=1
if [[ ${SMOL_PREPARE_ONLY:-0} == 1 ]]; then
  echo "已完成环境、数据和基座校验，未执行训练"
  exit 0
fi
args=(--device "$device" --steps "$steps" --batch "$batch" --eval-every 400 --memory-mib 10000 --save-final-only --out result)
if [[ $storage == drive ]]; then
  args+=(--resume-dir "$folder" --resume-every "$every")
  if [[ $mode == resume ]]; then
    # 训练前顺序复制到实例，避免 torch.load 在挂载盘反复随机读取。
    cp "$folder/latest.pt" resume.pt
    args+=(--resume-state resume.pt)
  fi
fi
if ((stop)); then args+=(--stop-after "$stop"); fi
if ((windows)); then args+=(--validation-windows "$windows"); fi
env/bin/python -u train.py "${args[@]}"
cd result
if (( ! stop )); then
  sha256sum "step-$steps/model.safetensors" > weights.sha256
fi
