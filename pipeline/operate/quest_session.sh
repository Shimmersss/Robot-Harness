#!/usr/bin/env bash
set -eo pipefail

workspace=/home/lab/kuavo-ros-opensource
controller_session=humanoid_robot
quest_session=vr_remote_control
controller_pattern='[/]roslaunch .*load_kuavo_real[^ ]*[.]launch( |$)'
hardware_pattern='[/]nodelet (manager __name:=nodelet_manager|load (HardwareNodelet|HumanoidControllerNodelet))'
quest_pattern='[/]roslaunch .*launch_quest3_ik[.]launch( |$)'
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
record_dir="$script_dir/../record"

usage() {
    cat <<'HELP'
用法：
  quest_session.sh start [Quest IPv4]
  quest_session.sh start-controller
  quest_session.sh stand
  quest_session.sh start-vr [--usb | --headless | Quest IPv4]
  quest_session.sh check-headless
  quest_session.sh status
  quest_session.sh record-start <任务名>
  quest_session.sh record-stop
  quest_session.sh record <任务名> [最长秒数 | --unlimited]
  quest_session.sh check <bag 路径>
  quest_session.sh stop-vr

--headless 为不戴头显、只用手柄（USB）。先用 check-headless 只读核对手柄位置，不控制机器人。
录制默认最多 30 秒。加 --unlimited 后按 Ctrl+C 停止并保存。
HELP
}

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

setup_ros() {
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/sbin:/usr/local/bin
    unset PYTHONHOME PYTHONPATH
    # shellcheck disable=SC1091
    source "$workspace/devel/setup.bash"
    export ROBOT_VERSION=45 ROS_MASTER_URI=http://kuavo_master:11311
    export ROS_IP=kuavo_master ROS_HOSTNAME=kuavo_master
}

setup_drake() {
    export PYTHONPATH="/opt/drake/lib/python3.8/site-packages${PYTHONPATH:+:$PYTHONPATH}"
    export LD_LIBRARY_PATH="/opt/drake/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
}

launch_in_tmux() {
    local session=$1 window=$2 kind=$3
    shift 3
    local -a target
    if sudo -n tmux has-session -t "=$session" 2>/dev/null; then
        target=(new-window -t "$session:")
    else
        target=(new-session -d -s "$session")
    fi
    sudo -n tmux "${target[@]}" -n "$window-$(date +%H%M%S)" -c "$workspace" \
        /bin/bash --noprofile --norc "$script_dir/quest_session.sh" _launch "$kind" "$@" 9>&-
}

confirm() {
    local answer
    if [[ ${KUAVO_SITE_CONFIRMED-} == "$command" &&
          ( $command == start-controller || $command == stand ) ]]; then
        echo '已收到网页现场确认。'
        return
    fi
    [[ -t 0 ]] || fail '请在现场可交互的下位机终端操作。'
    read -r -p "$1 输入 YES 继续：" answer && [[ $answer == YES ]] ||
        fail '已取消。'
}

has_sample() {
    timeout 3 rostopic echo -n 1 "$1" >/dev/null 2>&1
}

controller_running() {
    local pids
    pids=$(pgrep -f "$controller_pattern") && [[ $pids =~ ^[0-9]+$ ]]
}

# The vendor manual controller launch includes h12pro_autostart.launch itself.
# A systemd-managed copy may also own rosmaster, even with both H12 nodes down.
h12_monitor_owns_startup() {
    local state enabled
    state=$(systemctl show ocs2_h12pro_monitor.service -p ActiveState --value) ||
        fail '无法读取原厂 H12 服务状态。'
    case "$state" in
        inactive|failed) ;;
        active|activating|deactivating|reloading) return 0 ;;
        *) fail "原厂 H12 服务状态未知：$state" ;;
    esac
    enabled=$(systemctl is-enabled ocs2_h12pro_monitor.service 2>/dev/null) || true
    case "$enabled" in
        disabled|masked|masked-runtime|not-found) return 1 ;;
        *) return 0 ;;
    esac
}

check_manual_h12_start() {
    local nodes
    if h12_monitor_owns_startup; then
        fail '原厂服务负责 H12。请先核实通道和原厂状态，在维护完成后按原厂流程准备控制器；控制台可复用已启动的控制器。'
    fi
    nodes=$(timeout 3 rosnode list) || fail '无法核对 ROS 节点，取消启动。'
    if grep -Eq '^/(joy_node|h12pro_channel_publisher|websocket_sdk_start_node|humanoid_plan_arm_trajectory_node)$' <<<"$nodes" ||
            pgrep -f '[/]roslaunch .*h12pro_autostart[.]launch( |$)' >/dev/null; then
        fail '检测到已有 H12 启动器或 ROS 注册，请在维护窗口核实所有者。'
    fi
}

standing() {
    controller_running &&
        [[ $(timeout 3 rosparam get /hardware/is_ready 2>/dev/null) == 1 ]] &&
        timeout 3 rosservice call /humanoid_get_current_gait_name 2>/dev/null |
            grep -Eq '^gait_name: "?stance"?$' &&
        has_sample /humanoid_mpc_observation
}

waiting_to_stand() {
    controller_running &&
        [[ $(timeout 3 rosparam get /hardware/is_ready 2>/dev/null) == 0 ]] &&
        [[ $(timeout 3 rosservice type /humanoid_controller/real_initial_start 2>/dev/null) == std_srvs/Trigger ]] &&
        has_sample /sensors_data_raw
}

motors_clear() {
    timeout 4 rostopic echo -n 1 /sensor_data_motor/motor_error_code/data |
        python3 -c '
import sys
import yaml

values = next(yaml.safe_load_all(sys.stdin), None)
valid = isinstance(values, list) and len(values) == 28 and all(value == 0 for value in values)
sys.exit(0 if valid else 1)
'
}

wait_for() {
    local deadline=$((SECONDS + $1))
    while (( SECONDS < deadline )); do
        if "$2"; then return 0; fi
        sleep 1
    done
    return 1
}

start_controller() {
    local controller_pids quest_pids
    controller_pids=$(pgrep -f "$controller_pattern" || true)
    quest_pids=$(pgrep -f "$quest_pattern" || true)
    [[ -z $controller_pids || $controller_pids =~ ^[0-9]+$ ]] || fail '发现多套实机控制器。'
    [[ -z $quest_pids || $quest_pids =~ ^[0-9]+$ ]] || fail '发现多套 Quest 进程。'
    timeout 3 rosparam list >/dev/null || fail '无法连接下位机 ROS 主节点。'
    if [[ -z $controller_pids ]]; then
        [[ -z $quest_pids ]] || fail '控制器已退出但 Quest 仍在运行。请先执行 stop-vr。'
        if pgrep -f "$hardware_pattern" >/dev/null; then
            fail '仍有硬件节点在运行，请查看现有控制台。'
        fi
        check_manual_h12_start
        confirm '确认机器人已吊挂、现场急停在手，允许启动一套实机控制器。'
        if pgrep -f "$controller_pattern|$hardware_pattern" >/dev/null; then
            fail '确认期间发现已有控制器或硬件进程。'
        fi
        launch_in_tmux "$controller_session" controller controller
        echo '已启动控制器，等待硬件反馈。'
    fi
    if standing; then
        echo '控制器正在运行，已确认站立。'
    elif [[ $(timeout 3 rosparam get /hardware/is_ready 2>/dev/null || true) == 1 ]]; then
        fail '控制器已就绪，但尚未确认站立步态，请检查现场状态。'
    elif wait_for 45 waiting_to_stand; then
        echo '控制器已准备好，等待现场执行站立。'
    else
        fail '未等到站立服务和关节反馈。请检查 humanoid_robot 控制台。'
    fi
}

stand_robot() {
    local reply
    if standing; then
        echo '已确认站立。'
        return
    fi
    if pgrep -f "$quest_pattern" >/dev/null; then
        fail '检测到 Quest 进程。请先关闭 VR，再执行站立。'
    fi
    [[ $(timeout 3 rosparam get /hardware/is_ready 2>/dev/null || true) != 1 ]] ||
        fail '控制器已就绪，但尚未确认站立步态，请检查现场状态。'
    waiting_to_stand || fail '控制器未处于待站立状态。请先启动控制器。'
    if h12_monitor_owns_startup; then
        fail '原厂 H12 负责站立转换。请先核实原厂状态，按原厂流程完成站立后再进入 VR。'
    fi
    confirm '确认双脚落点平整、吊挂与急停就绪，允许触发一次站立。'
    if ! waiting_to_stand || ! motors_clear || pgrep -f "$quest_pattern" >/dev/null; then
        fail '请检查待站立状态、电机错误码和 Quest 进程。'
    fi
    reply=$(timeout 8 rosservice call /humanoid_controller/real_initial_start) ||
        fail '站立调用异常，请检查现场姿态和控制台。'
    printf '%s\n' "$reply"
    grep -Eq '^success: [Tt]rue$' <<<"$reply" || fail '站立服务返回失败。'
    wait_for 20 standing || fail '机器人未进入站立状态，请检查控制台。'
    sleep 3
    standing || fail '站立未保持，请检查控制台。'
    echo '机器人已站稳。'
}

find_quest() {
    local quest_pids
    quest_pids=$(pgrep -f "$quest_pattern" || true)
    [[ -z $quest_pids || $quest_pids =~ ^[0-9]+$ ]] || fail '发现多套 Quest 进程。'
    if [[ -n $quest_pids && -n ${1-} ]]; then
        tr '\0' '\n' <"/proc/$quest_pids/cmdline" | grep -Fx "ip_address:=$1" >/dev/null ||
            fail '现有 Quest 进程使用其他连接配置。需要切换时请先执行 stop-vr。'
    fi
    if [[ -n $quest_pids ]]; then
        local running_headless=0
        if tr '\0' '\n' <"/proc/$quest_pids/cmdline" | grep -Fxq 'headless:=true'; then running_headless=1; fi
        [[ $running_headless == "${headless:-0}" ]] ||
            fail '现有 VR 会话的佩戴方式不同（戴头显／不戴头显）。请先锁定手臂并执行 stop-vr。'
    fi
    printf '%s' "$quest_pids"
}

start_vr() {
    local quest_pids
    local -a quest_args=()
    if [[ -n ${1-} ]]; then
        quest_args=("ip_address:=$1")
    fi
    if [[ ${headless:-0} == 1 ]]; then quest_args+=("headless:=true"); fi
    quest_pids=$(find_quest "$@") || return 1
    if [[ -n $quest_pids ]] && timeout 3 rosnode ping -c 1 /monitor_quest3 >/dev/null 2>&1; then
        fail '当前仍是旧版 VR 会话。请先锁定手臂并结束录制，然后关闭 VR，再进入 VR。'
    fi
    if ! standing || ! motors_clear; then
        fail '未确认站立或电机反馈。'
    fi
    if [[ ${usb_vr:-0} == 1 ]]; then
        KUAVO_HEADLESS=${headless:-0} "$script_dir/quest_usb_video/session.sh" start || return 1
    fi
    if [[ -z $quest_pids ]]; then
        setup_drake
        python3 -c 'from pydrake.all import MultibodyPlant' ||
            fail '无法加载本机的 Drake Python 3.8 绑定。'
        launch_in_tmux "$quest_session" quest quest "${quest_args[@]}"
    fi
    echo '机器人已站稳。打开 KUAVO_HAND_TRACK_MR，等待骨骼数据。'
    if ! wait_for 30 quest_input_ready; then
        timeout 3 rosnode ping -c 1 /quest_filtered_monitor >/dev/null 2>&1 ||
            fail 'Quest 接收节点已退出或无法响应。请检查 vr_remote_control 日志。'
        timeout 3 rosnode ping -c 1 /ik_ros_uni >/dev/null 2>&1 ||
            fail 'IK 节点已退出或无法响应。请检查 vr_remote_control 日志。'
        if [[ ${usb_vr:-0} == 1 ]]; then
            if [[ ${headless:-0} == 1 ]]; then
                fail '接收器和 IK 在线，但头显没有送来手柄数据。请检查线缆，确认头显未休眠、没有停在边界或系统提示界面。'
            fi
            fail "接收器和 IK 在线，但未收到 USB 骨骼帧。请检查线缆、USB 调试授权，并保持佩戴乐聚 MR App。"
        fi
        fail "接收器和 IK 在线，但未收到骨骼帧。连接方式：${1:-广播发现}。请核对头显 Wi-Fi 地址、MR 应用和两台设备间的网络。"
    fi
    if ! python3 - <<'PYROUTE'
import time
import rosgraph

master = rosgraph.Master("/quest_route_check")
deadline = time.monotonic() + 20
while True:
    publishers, subscribers, _ = master.getSystemState()
    pubs, subs = dict(publishers), dict(subscribers)
    raw = pubs.get("/kuavo_capture/raw_joystick", [])
    control = "/quest_joystick_data"
    if not raw and set(pubs.get(control, [])) == {"/quest_filtered_monitor"} and {
            "/ik_ros_uni", "/humanoid_quest_control_with_arm"} <= set(subs.get(control, [])):
        break
    if time.monotonic() >= deadline:
        print("原始手柄发布节点：", raw, "过滤后发布节点：", pubs.get(control, []),
              "过滤后订阅节点：", subs.get(control, []), flush=True)
        raise SystemExit(1)
    time.sleep(0.25)
PYROUTE
    then
        if [[ -z $quest_pids ]]; then stop_vr; fi
        fail '手柄路由未就绪。请保持 B 松开并查看节点信息。'
    fi
    echo '手柄路由已建立，正在等待头显持续发送新输入（最多 20 秒）。'
    if ! timeout 25 python3 - <<'PYINPUT'
import threading
import time
import rospy
from kuavo_msgs.msg import JoySticks

rospy.init_node("quest_input_check", anonymous=True, disable_signals=True)
ready = threading.Event()
start = last = None
def receive(msg):
    global start, last
    if msg._connection_header.get("callerid") != "/quest_filtered_monitor":
        return
    now = time.monotonic()
    if last is None or now - last > 0.5:
        start = now
    last = now
    if now - start >= 1:
        ready.set()

sub = rospy.Subscriber("/quest_joystick_data", JoySticks, receive, queue_size=1)
ok = ready.wait(20)
sub.unregister()
if not ok:
    print("20 秒内未收到手柄帧。" if last is None else "收到过手柄帧，但追踪数据断续。", flush=True)
raise SystemExit(0 if ok else 1)
PYINPUT
    then
        if [[ -z $quest_pids ]]; then stop_vr; fi
        if [[ ${headless:-0} == 1 ]]; then
            fail '请让头显的摄像头看得到两只手柄，并确认乐聚 MR App 位于前台，再重试。'
        fi
        fail '请保持佩戴，使乐聚 MR App 位于前台、手柄可见，再进入 VR。'
    fi
    if [[ ${headless:-0} == 1 ]]; then
        echo '手柄已连通，尚未校准，双臂不会动。站定后大臂下垂、小臂水平向前、双手与肩同宽，按住左 X 再按住右 A 约 1 秒。校准后双臂随即跟随，走动前先按 X+B 锁定。'
        return
    fi
    echo 'Quest 已连通。准备好演示后运行 record。'
}

# 不戴头显时，校准前不发布骨骼帧，以接收器的状态话题判断数据是否到达。
quest_input_ready() {
    if [[ ${headless:-0} != 1 ]]; then quest_ready; return; fi
    timeout 3 rosnode ping -c 1 /ik_ros_uni >/dev/null 2>&1 &&
        has_sample /kuavo_vla/headless_state
}

check_headless() {
    local code=0
    pgrep -f "$quest_pattern" >/dev/null && fail 'VR 会话正在运行。请先锁定手臂并执行 stop-vr，再做只读核对。'
    trap '"$script_dir/quest_usb_video/session.sh" stop' EXIT
    KUAVO_HEADLESS=1 "$script_dir/quest_usb_video/session.sh" start || return 1
    # Ctrl+C 只结束观察程序，随后仍要恢复头显设置。
    trap : INT
    PYTHONPATH="$workspace/src/manipulation_nodes/noitom_hi5_hand_udp_python/scripts:${PYTHONPATH:-}" \
        python3 "$script_dir/kuavo_quest_head/headless_frame.py" --observe || code=$?
    trap - INT
    return "$code"
}

quest_ready() {
    timeout 3 rosnode ping -c 1 /ik_ros_uni >/dev/null 2>&1 &&
        has_sample /leju_quest_bone_poses
}

stop_vr() {
    local pids process_tty pane_ttys
    pids=$(pgrep -f "$quest_pattern" || true)
    if [[ -z $pids ]]; then
        echo 'Quest 遥操已停止。'
        return
    fi
    [[ $pids =~ ^[0-9]+$ ]] || fail '发现多套 Quest 进程，请查看原 VR 窗口。'
    process_tty=$(ps -p "$pids" -o tty= | tr -d '[:space:]')
    pane_ttys=$(sudo -n tmux list-panes -s -t "$quest_session" -F '#{pane_tty}')
    grep -Fxq "/dev/$process_tty" <<<"$pane_ttys" ||
        fail 'Quest 进程在其他终端，请在原 VR 窗口按 Ctrl+C。'
    sudo -n kill -INT "$pids"
    for ((attempt=0; attempt<45; attempt++)); do
        if ! kill_process_exists "$pids"; then
            echo 'Quest 遥操已停止。'
            return
        fi
        sleep 1
    done
    fail '等待 Quest 退出已超过 45 秒，请检查 VR 进程与手柄话题后再判断状态。'
}

verify_vr_stopped() {
    local nodes
    nodes=$(timeout 3 rosnode list) || fail '无法确认 ROS 中的 VR 命令源已经退出。'
    if grep -Eq '^/(quest_filtered_monitor|ik_ros_uni)$' <<<"$nodes"; then
        fail 'VR 命令源仍有节点注册，请检查实际进程与现场状态。'
    fi
}

kill_process_exists() {
    ps -p "$1" -o pid= >/dev/null
}

command=${1-}
case $command in
    -h|--help|'') usage; exit 0 ;;
    start|start-vr) [[ $# -le 2 ]] || fail "$command 最多接受一个 Quest IPv4 参数。" ;;
    status|start-controller|stand|stop-vr|check-headless) [[ $# -eq 1 ]] || fail "$command 不接受参数。" ;;
    record-start) [[ $# -eq 2 ]] || fail "请填写录制任务名。" ;;
    record-stop) [[ $# -eq 1 ]] || fail "结束录制不接受参数。" ;;
    record) [[ $# -ge 2 && $# -le 3 ]] || fail '用法：record <任务名> [最长秒数 | --unlimited]' ;;
    check) [[ $# -eq 2 ]] || fail 'check 需要一个 bag 路径。' ;;
    _interrupt-vr|_record-status) [[ ${KUAVO_CAPTURE_WORKER:-} == 1 && $# == 1 ]] || exit 2 ;;
    _launch) [[ $# -ge 2 && $EUID -eq 0 ]] || fail '这是 root 控制台的启动入口。' ;;
    *) usage >&2; exit 2 ;;
esac
shift
if [[ -f "$script_dir/h12_capture.json" && ${KUAVO_CAPTURE_WORKER:-} != 1 ]]; then
    case $command in
        start|start-vr|stop-vr|record-start|record-stop)
            exec python3 "$script_dir/h12/dispatch.py" "$command" "$@" ;;
    esac
fi
setup_ros

case $command in
    _interrupt-vr)
        hold_ok=1
        if pgrep -f "$quest_pattern" >/dev/null; then
            # The dispatcher has already inhibited new targets. Bound the feedback
            # check so a failed query cannot keep the VR command source running.
            report=$(timeout 2 rosservice call /ik_ros_uni/capture_hold_status 2>/dev/null || true)
            printf '%s\n' "$report"
            grep -Eiq '^success: true$' <<<"$report" || hold_ok=0
        fi
        stop_vr
        verify_vr_stopped
        if [[ $hold_ok != 1 ]]; then
            fail '已停止项目 VR 进程，但未确认实测锁臂反馈。请现场检查双臂，必要时使用实体急停。'
        fi
        ;;
    _record-status) exec "$record_dir/console_record.sh" status ;;
    _launch)
        case $1 in
            controller)
                check_manual_h12_start
                exec roslaunch humanoid_controllers load_kuavo_real.launch joystick_type:=h12 start_way:=manual
                ;;
            quest)
                [[ ! -f $script_dir/../.h12-capture/inhibit || ! -f $script_dir/h12_capture.json ]] ||
                    fail '退出优先，已取消延迟的 VR 启动。'
                shift
                setup_drake
                export ROS_PACKAGE_PATH="$script_dir:${ROS_PACKAGE_PATH:-}"
                source_launch="$(rospack find noitom_hi5_hand_udp_python)/launch/launch_quest3_ik.launch"
                routed_launch=$(mktemp --suffix=.launch)
                trap 'rm -f -- "$routed_launch"' EXIT
                python3 "$script_dir/kuavo_quest_head/route_monitor.py" "$source_launch" "$routed_launch"
                roslaunch "$script_dir/kuavo_quest_head/launch_quest3_ik.launch" routed_launch:="$routed_launch" "$@"
                ;;
            *) fail '未知的启动类型。' ;;
        esac
        ;;
    start|start-controller|stand|start-vr|stop-vr|check-headless)
        [[ $EUID -ne 0 ]] || fail '请以 lab 用户运行此命令。'
        session_lock="$HOME/kuavo_vla/.quest_session.lock"
        exec 9>>"$session_lock"
        if ! flock -n 9; then
            exec 9>&-
            echo '现场操作锁被占用，本次操作未执行。打开锁文件的进程（PID、运行时间、名称）：' >&2
            local_pids=$(fuser "$session_lock" 2>/dev/null | xargs || true)
            if [[ -n $local_pids ]]; then
                ps -o pid=,etime=,comm= -p "${local_pids// /,}" >&2 || true
            fi
            fail '请等待正在执行的启停或维护任务结束，再检查状态。'
        fi
        if [[ ( $command == start || $command == start-vr ) && ( ${1-} == --usb || ${1-} == --headless ) ]]; then
            usb_vr=1
            if [[ $1 == --headless ]]; then headless=1; fi
            set -- 127.0.0.1
        fi
        if [[ $command == start || $command == start-vr ]] && [[ -z ${1-} && -f $script_dir/quest_ipv4 ]]; then
            set -- "$(cat -- "$script_dir/quest_ipv4")"
        fi
        if [[ $command == start || $command == start-vr ]] && [[ -n ${1-} ]]; then
            python3 -c 'import ipaddress, sys; ipaddress.IPv4Address(sys.argv[1])' "$1" 2>/dev/null ||
                fail '请填写头显 Wi-Fi 设置中的 IPv4 地址。'
        fi
        case $command in
            start) find_quest "$@" >/dev/null; start_controller; stand_robot; start_vr "$@" ;;
            start-controller) start_controller ;;
            stand) stand_robot ;;
            start-vr) start_vr "$@" ;;
            check-headless) check_headless ;;
            stop-vr)
                stop_vr
                if [[ -f $script_dir/h12_capture.json ]]; then verify_vr_stopped; fi
                if [[ -d $HOME/kuavo_vla/quest_video && -x $script_dir/quest_usb_video/session.sh ]]; then
                    "$script_dir/quest_usb_video/session.sh" stop
                fi ;;
        esac
        ;;
    record-start) exec "$record_dir/console_record.sh" start "$1" ;;
    record-stop) exec "$record_dir/console_record.sh" stop ;;
    status)
        if h12_monitor_owns_startup; then echo 'H12 启动归属：原厂服务。'; fi
        if timeout 3 rosnode ping -c 1 /joy_node >/dev/null 2>&1 &&
                timeout 3 rosnode ping -c 1 /h12pro_channel_publisher >/dev/null 2>&1 &&
                timeout 4 rostopic echo -n 1 /h12pro_channel/sbus_state 2>/dev/null | grep -qx '1'; then
            echo 'H12 两节点可达，通道有有效帧；需另行核实原厂状态机。'
        else
            echo '未确认 H12 节点与有效帧，请勿试按。'
        fi
        "$record_dir/console_record.sh" status
        if [[ -d $HOME/kuavo_vla/quest_video && -x $script_dir/quest_usb_video/session.sh ]]; then
            "$script_dir/quest_usb_video/session.sh" status
        fi
        if controller_running; then echo '实机控制器运行中。'; else echo '未发现唯一的实机控制器进程。'; fi
        if standing; then echo '站立反馈正常。'; else echo '未确认站立反馈。'; fi
        if quest_ready; then echo 'Quest 骨骼帧和 IK 正常。'; else echo '未确认 Quest 骨骼帧和 IK。'; fi
        ;;
    record)
        [[ $EUID -ne 0 ]] || fail '请以 lab 用户录制。'
        standing || fail '未确认站立反馈。'
        motors_clear || fail '未确认 28 项电机错误码全为零。'
        quest_ready || fail '未确认 Quest 骨骼帧和 IK。不戴头显时请先按住 X+A 校准。'
        if [[ ${2-} == --unlimited ]]; then
            exec "$record_dir/record_episode.sh" "$1"
        fi
        exec "$record_dir/record_episode.sh" "$1" "${2:-30}"
        ;;
    check)
        exec python3 "$record_dir/check_bag.py" --require-continuous "$1"
        ;;
esac
