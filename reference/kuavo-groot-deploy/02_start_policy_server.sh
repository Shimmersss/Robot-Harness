#!/usr/bin/env bash
# =================================================================
#  02_start_policy_server.sh   —  在 GPU 机器上启动 GR00T 推理服务 (lite)
# =================================================================
#  这是配合 torch-free 客户端的瘦服务端: 内部仍用 gr00t.Gr00tPolicy,
#  但对外协议改成纯 pickle, 客户端无需装 torch。
#
#  与官方 run_gr00t_server.py 的区别仅在于序列化层, 模型本身完全一致。
# =================================================================

set -e

MODEL_PATH="${MODEL_PATH:-/workspace/myvla/outputs/grootn1.7_leju}"
MODALITY_CFG="${MODALITY_CFG:-examples/leju/leju_config.py}"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-5555}"
DEVICE="${DEVICE:-cuda:0}"

# 切到 Isaac-GR00T 目录, modality config 用相对路径方便
cd "$(dirname "$0")/../Isaac-GR00T" 2>/dev/null || cd /workspace/Isaac-GR00T

# 让服务端能 import 到本脚本同目录的 policy_server_lite.py
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="$SCRIPT_DIR:${PYTHONPATH}"

echo "================================================="
echo " Starting GR00T policy server (lite, torch-free client)"
echo "   MODEL_PATH    = $MODEL_PATH"
echo "   MODALITY_CFG  = $MODALITY_CFG"
echo "   HOST:PORT     = $HOST:$PORT"
echo "   DEVICE        = $DEVICE"
echo "================================================="

uv run python "$SCRIPT_DIR/policy_server_lite.py" \
    --model-path "$MODEL_PATH" \
    --modality-config-path "$MODALITY_CFG" \
    --device "$DEVICE" \
    --host "$HOST" \
    --port "$PORT"
