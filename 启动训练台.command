#!/bin/bash
set -e

project_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
python="$project_dir/.venv/bin/python"

if [[ ! -x "$python" ]]; then
    echo "未找到项目 Python 环境，请按 web/README.md 的安装步骤准备环境。"
    read -r -p "按回车关闭。" _
    exit 1
fi

if ! "$python" "$project_dir/web/launch.py"; then
    read -r -p "启动未完成，按回车关闭。" _
    exit 1
fi
