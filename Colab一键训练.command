#!/bin/bash
set -e
cd -- "$(dirname -- "$0")"
if ! .venv/bin/python -B -m pipeline.libero_smol.colab_shortcut "$@"; then
    read -r -p "请核对上方提示，按回车关闭。" _ || true
    exit 1
fi
