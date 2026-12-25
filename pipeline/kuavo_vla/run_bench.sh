#!/bin/bash
# Kuavo-VLA-1.0 离线推理测试（3090）。会占用显卡，运行前先征得用户同意。
# 只读权重和样本，不连机器人；缓存全部写在本目录。用法：bash run_bench.sh <输出名> [bench_infer.py 的其他参数]
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"; R=$PWD
out=$R/results/${1:?请给出输出名}; shift
[ ! -e "$out" ] || { echo "已存在：$out" >&2; exit 1; }
export TMPDIR=$R/tmp HF_HOME=$R/cache/hf HF_HUB_OFFLINE=1 TRITON_HOME=$R/cache TRITON_CACHE_DIR=$R/cache/triton
export QWEN3VL_PATH=$R/qwen3-vl-4b-config PYTHONPATH=$R/lingbot-vla-v2 PYTHONDONTWRITEBYTECODE=1
export WANDB_MODE=disabled TOKENIZERS_PARALLELISM=false XDG_CACHE_HOME=$R/cache/xdg
cd lingbot-vla-v2
exec "$R/.venv/bin/python" -u "$R/pipeline/kuavo_vla/bench_infer.py" \
    --model "$R/weights/LET-KUAVO-VLA-1.0-models/model/hf_ckpt" --norm "$R/weights/LET-KUAVO-VLA-1.0.json" \
    --samples "$R/samples/samples-left.npz" "$R/samples/samples-right.npz" --out "$out" "$@"
