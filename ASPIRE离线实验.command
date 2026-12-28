#!/bin/bash
# 双击后只启动本机 MuJoCo 页面，不加载现场训练台配置。
set -eu
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
    echo "项目 Python 环境缺失。请先按 README 准备 ASPIRE 可选依赖。"
    exit 1
fi
export HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES=''
exec .venv/bin/python -B -m web.aspire_lab --open "$@"
