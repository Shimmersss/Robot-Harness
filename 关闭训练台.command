#!/bin/bash
set -e

project_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
python="$project_dir/.venv/bin/python"

if [[ ! -x "$python" ]]; then
    echo "未找到项目 Python 环境，请在原终端关闭训练台。"
    read -r -p "按回车关闭。" _
    exit 1
fi

if ! "$python" "$project_dir/web/launch.py" --stop; then
    read -r -p "关闭未完成，按回车关闭。" _
    exit 1
fi
