#!/usr/bin/env bash
# Manage the console's recording separately from manually started rosbag processes.
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd)
state="$here/../.console-record"
mkdir -p "$state"
log="$state/record.log"
session=kuavo_capture
mux=(tmux -L kuavo_console_capture)
active() { "${mux[@]}" has-session -t "=$session" 2>/dev/null; }
bag_path() { sed -n 's/^录制文件：//p' "$log" 2>/dev/null | head -1; }
status() {
    local bag
    bag=$(bag_path || true)
    if active; then
        if [[ -n $bag && -f $bag.active ]]; then echo "录制中：$bag"; else echo "录制正在启动或保存。"; fi
    elif [[ -n $bag && -f $bag.active ]]; then
        echo "录制中断，未完成的文件：$bag.active"
    elif [[ -n $bag && -s $bag ]]; then
        echo "已保存：$bag"
    else
        echo '控制台当前没有录制。'
    fi
}
if [[ $1 == status ]]; then status; exit 0; fi
if [[ $1 == _run ]]; then
    exec "$here/../operate/quest_session.sh" record "$2" --unlimited >"$log" 2>&1
fi

exec 8>"$state/control.lock"
flock -w 3 8 || { echo '另一项录制操作正在执行。' >&2; exit 1; }
case $1 in
    start)
        [[ ${2:-} =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ ]] || { echo '任务名限 1–64 个字母、数字、下划线或连字符，以字母或数字开头。' >&2; exit 2; }
        if active; then status; exit 0; fi
        : > "$log"
        "${mux[@]}" new-session -d -s "$session" "$here/console_record.sh" _run "$2" 8>&-
        for ((i=0;i<160;i++)); do
            bag=$(bag_path)
            if active && [[ -n $bag && -f $bag.active ]]; then status; exit 0; fi
            active || { cat "$log" >&2; exit 1; }
            sleep .25
        done
        echo '未确认录制开始，请检查状态；如需取消，请点击结束录制。' >&2
        exit 1 ;;
    stop)
        if active; then
            "${mux[@]}" send-keys -t "=$session:" C-c
            for ((i=0;i<240;i++)); do
                active || break
                sleep .25
            done
            if active; then echo '仍在结束录制，请稍后检查状态。' >&2; exit 1; fi
        fi
        bag=$(bag_path || true)
        if [[ -z $bag ]]; then status; exit 0; fi
        if [[ -e $bag.active || ! -s $bag ]] || ! rosbag info --yaml "$bag" >/dev/null; then
            echo "未确认 bag 已完整保存：$bag" >&2
            exit 1
        fi
        status ;;
    *) exit 2 ;;
esac
