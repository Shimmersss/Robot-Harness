#!/usr/bin/env bash
# Called under the Quest session lock, as the same lab user that authorized USB.
set -eo pipefail
# 锁由调用方持有。此处关闭继承的锁句柄，避免 adb 服务等常驻进程在命令结束后继续占锁。
exec 9>&-
src=$(cd "$(dirname "$0")" && pwd)
runtime="$HOME/kuavo_vla/quest_video"
cd "$runtime"
export PATH="$runtime/platform-tools/usr/bin:$PATH"
export LD_LIBRARY_PATH="$runtime/platform-tools/usr/lib/x86_64-linux-gnu/android:${LD_LIBRARY_PATH:-}"
export ADB="$(command -v adb || true)"
export PYTHONPATH="$HOME/kuavo-ros-opensource/src/manipulation_nodes/noitom_hi5_hand_udp_python/scripts:${PYTHONPATH:-}"
app=com.unity.lejukuavohandQuest3
quest_haptic_port=18000
haptic_port_file=haptic.port
headless_file=headless.on
fail() { echo "$*" >&2; exit 1; }

# Store the start time as well as the PID so stale state cannot stop another process.
running() {
    local pid born
    [[ -r $1.pid ]] && read -r pid born < "$1.pid" && [[ $pid =~ ^[0-9]+$ && -O /proc/$pid ]] &&
        [[ $(awk '{print $22}' "/proc/$pid/stat" 2>/dev/null) == "$born" ]]
}
background() {
    local name=$1
    shift
    running "$name" && return 0
    nohup "$@" </dev/null >"$name.log" 2>&1 9>&- &
    local pid=$!
    echo "$pid $(awk '{print $22}' "/proc/$pid/stat")" > "$name.pid"
    sleep .25
    running "$name" || fail "$name 启动失败，请查看 $runtime/$name.log"
}
stop_process() {
    local name=$1 wait_attempts=${2:-0} pid attempt
    if running "$name"; then
        read -r pid _ < "$name.pid"
        kill "$pid" 2>/dev/null || true
        if (( wait_attempts > 0 )); then
            for ((attempt = 0; attempt < wait_attempts; attempt++)); do
                running "$name" || break
                sleep .1
            done
            running "$name" && return 1
        fi
    fi
    rm -f -- "$name.pid"
}
valid_haptic_port() {
    [[ $1 =~ ^[0-9]{1,5}$ ]] && (( 10#$1 >= 1 && 10#$1 <= 65535 ))
}
start_haptic() {
    [[ ${KUAVO_HAPTIC:-1} != 0 ]] || return 0
    local port=${KUAVO_HAPTIC_PORT:-$quest_haptic_port}
    # 复用本次会话已登记的端口；停掉会话后才能改端口。
    if [[ -r $haptic_port_file ]]; then
        read -r port < "$haptic_port_file" || port=
    elif running haptic; then
        port=$quest_haptic_port
    fi
    if ! valid_haptic_port "$port"; then
        echo '手柄震动：本地端口须为 1 到 65535，已跳过。' >&2
        return 0
    fi
    port=$((10#$port))
    if ! "$ADB" -d forward "tcp:$port" "tcp:$quest_haptic_port"; then
        echo '手柄震动：adb forward 失败，已跳过。' >&2
        return 0
    fi
    if ! printf '%s\n' "$port" > "$haptic_port_file"; then
        "$ADB" -d forward --remove "tcp:$port" 2>/dev/null || true
        echo '手柄震动：无法登记本地端口，已跳过。' >&2
        return 0
    fi
    ( export KUAVO_HAPTIC_PORT="$port"; background haptic /usr/bin/python3 -u "$src/haptic_node.py" ) ||
        echo "手柄震动未启动，请查看 $runtime/haptic.log" >&2
}
stop_haptic() {
    local port=
    if [[ -r $haptic_port_file ]]; then
        read -r port < "$haptic_port_file" || port=
    elif [[ -r haptic.pid ]]; then
        # 兼容部署前已启动且尚未登记端口的会话。
        port=$quest_haptic_port
    fi
    # 等震动进程退出后再拆 forward，避免尚未结束的重连重新建立转发。
    if ! stop_process haptic 50; then
        echo '手柄震动进程尚未退出，暂留端口转发。' >&2
        return 0
    fi
    if valid_haptic_port "$port" && [[ -n $ADB && $("$ADB" -d get-state 2>/dev/null) == device ]] &&
        "$ADB" -d forward --remove "tcp:$port" 2>/dev/null; then
        rm -f -- "$haptic_port_file"
    fi
}
# 摘下头显后接近传感器会让它休眠，乐聚 MR App 随之停发手柄数据。以下命令见 Meta 的
# Meta XR Operator（Quest）文档；系统可能自行恢复传感器，所以会话期间持续检查。
hold_awake() {
    "$ADB" -d shell am broadcast -a com.oculus.vrpowermanager.prox_close >/dev/null
}
keep_awake() {
    local power
    while sleep "${KUAVO_AWAKE_INTERVAL:-5}"; do
        # 读不到状态时不动头显；grep -q 会让 adb 收到 SIGPIPE，所以先存下输出。
        power=$("$ADB" -d shell dumpsys power 2>/dev/null) || continue
        [[ $power == *mWakefulness=* && $power != *mWakefulness=Awake* ]] || continue
        echo "$(date +%T) 头显休眠，重新唤醒"
        hold_awake || true
        "$ADB" -d shell input keyevent KEYCODE_WAKEUP || true
        "$ADB" -d shell am start -n "$app/com.unity3d.player.UnityPlayerActivity" || true
    done
}
release_awake() {
    stop_process awake
    [[ -e $headless_file ]] || return 0
    if [[ -n $ADB && $("$ADB" -d get-state 2>/dev/null) == device ]] &&
        "$ADB" -d shell am broadcast -a com.oculus.vrpowermanager.automation_disable >/dev/null; then
        rm -f -- "$headless_file"
    else
        echo '头显的接近传感器尚未恢复，会一直亮屏耗电。请接回 USB 后再执行一次 stop-vr，或重启头显。' >&2
    fi
}
video_log() {
    local pid
    read -r pid _ < sender.pid
    readlink "/proc/$pid/fd/1"
}
video_ready() {
    running sender || return 1
    local log
    log=$(video_log) || return 1
    [[ -f $log && $(($(date +%s)-$(stat -c %Y "$log"))) -le 9 ]] || return 1
    # Each sender sample is five seconds apart. Demand fresh progress in this session.
    tail -2 "$log" | awk '
        /^media connected sent / && /head/ && /left_wrist/ && /right_wrist/ {
            received = $7
            gsub(/[^0-9]/, "", received)
            if (NR == 1) previous = received
            if (NR == 2 && previous != "" && received + 0 > previous + 0) moving = 1
        }
        END { exit !moving }'
}

case "$1" in
    status)
        if video_ready; then echo '头显 USB 视频：三路相机在线，头显已回报收包。'; else echo '未确认头显 USB 三路视频。'; fi
        ;;
    _keep-awake) keep_awake ;;
    stop)
        release_awake
        stop_haptic
        stop_process announce
        stop_process bridge
        stop_process sender
        if running relay && [[ -n $ADB && $("$ADB" -d get-state 2>/dev/null) == device ]]; then
            (cd gnirehtet-java && ./gnirehtet stop) || true
            "$ADB" -d reverse --remove tcp:17988 || true
            "$ADB" -d reverse --remove localabstract:gnirehtet || true
        fi
        stop_process relay
        ;;
    start)
        [[ -n $ADB && $("$ADB" -d get-state 2>/dev/null) == device ]] || fail '请将 Quest 接到下位机 USB 口，戴上头显并允许 USB 调试。'
        [[ $("$ADB" -d shell getprop ro.product.device | tr -d '\r') == eureka ]] || fail 'USB 设备不是本项目的 Quest 3。'
        [[ -x env/bin/python && -r gnirehtet-java/gnirehtet.jar && -s pose_stream ]] || fail "缺少 USB 视频运行环境：$runtime"
        if [[ ${KUAVO_HEADLESS:-0} == 1 ]]; then
            : > "$headless_file"
            hold_awake || fail '无法让头显在未佩戴时保持唤醒。'
            background awake /bin/bash "$src/session.sh" _keep-awake
        else
            release_awake
        fi
        "$ADB" -d shell input keyevent KEYCODE_WAKEUP
        remote_hash=$("$ADB" -d shell sha256sum /data/local/tmp/kuavo_pose_stream 2>/dev/null | cut -d' ' -f1 || true)
        if [[ $remote_hash != "$(sha256sum pose_stream | cut -d' ' -f1)" ]]; then
            "$ADB" -d push pose_stream /data/local/tmp/kuavo_pose_stream.new >/dev/null
            "$ADB" -d shell 'chmod 755 /data/local/tmp/kuavo_pose_stream.new && mv /data/local/tmp/kuavo_pose_stream.new /data/local/tmp/kuavo_pose_stream'
        fi
        background bridge /usr/bin/python3 "$src/pose_bridge.py"
        background relay java -jar "$runtime/gnirehtet-java/gnirehtet.jar" relay
        if "$ADB" -d shell ip -4 -br addr show tun0 2>/dev/null | grep -q 10.0.0.2; then
            (cd gnirehtet-java && ./gnirehtet tunnel)
        else
            (cd gnirehtet-java && ./gnirehtet start -r 192.168.26.1/32 -d 192.168.26.1)
        fi
        for attempt in {1..12}; do
            "$ADB" -d shell ip -4 -br addr show tun0 2>/dev/null | grep -q 10.0.0.2 && break
            sleep 1
        done
        "$ADB" -d shell ip -4 -br addr show tun0 | grep -q 10.0.0.2 || fail '请在头显确认 Gnirehtet USB 隧道授权后重试。'
        "$ADB" -d reverse tcp:17988 tcp:17988
        start_haptic
        background sender "$runtime/env/bin/python" -u "$src/sender.py"
        if ! video_ready; then
            if ! pgrep -f '[/]roslaunch .*launch_quest3_ik[.]launch( |$)' >/dev/null; then
                "$ADB" -d shell am force-stop "$app"
            fi
            "$ADB" -d shell am start -n "$app/com.unity3d.player.UnityPlayerActivity"
            background announce /usr/bin/python3 "$src/announce.py"
            for attempt in {1..30}; do
                video_ready && break
                sleep 1
            done
        elif ! pgrep -f '[/]roslaunch .*launch_quest3_ik[.]launch( |$)' >/dev/null; then
            # 视频可在系统界面后继续接收；姿态采集需要 MR Activity 在前台。
            "$ADB" -d shell am start -n "$app/com.unity3d.player.UnityPlayerActivity"
        fi
        video_ready || fail '未确认头显收包与三路实时图像。请保持佩戴并打开乐聚 MR App 后重试。'
        echo 'USB 三路视频就绪：上主视角、下放大左右腕拼接。'
        ;;
    *) exit 2 ;;
esac
