#!/bin/bash
# 用法：eval_groot.sh <检查点目录> <输出目录> <标签> [--episodes ...]
# 优先采用训练时的清单。旧检查点须显式给出 EVAL_DATASETS=路径1:路径2。
set -eu
L=${GROOT_WORKDIR:?请设置 GROOT_WORKDIR 为训练机上的工作目录}
CK=$1; OUT=$2; LABEL=$3; shift 3
manifest=$(dirname "$CK")/experiment.json
if [ -f "$manifest" ]; then
  [ -z "${EVAL_DATASETS:-}" ] || { echo "评测集已由训练清单指定" >&2; exit 2; }
  source_args=(--manifest "$manifest" --datasets-root "$L/datasets")
else
  IFS=: read -r -a datasets <<< "${EVAL_DATASETS:?未找到训练清单，旧检查点请指定 EVAL_DATASETS}"
  source_args=(--dataset-path "${datasets[@]}")
fi
cd "$L/GR00T"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=$L/cache/hf WANDB_MODE=disabled
export PYTHONPATH=$L/GR00T${PYTHONPATH:+:$PYTHONPATH}
export LD_LIBRARY_PATH=$L/ffmpeg7/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
exec .venv/bin/python -u "$L/kuavo/pipeline/eval/groot_open_loop.py" \
  --model-path "$CK" --modality-config-path "$L/kuavo/pipeline/gr00t/leju_config.py" \
  "${source_args[@]}" --out-dir "$OUT" --label "$LABEL" "$@"
