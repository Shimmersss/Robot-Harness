#!/usr/bin/env bash
set -eo pipefail

if [[ $# -lt 1 || $# -gt 2 || ! $1 =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]] ||
   [[ $# -eq 2 && ! $2 =~ ^[1-9][0-9]*$ ]]; then
    echo "用法：$0 <任务名（字母、数字、下划线或连字符）> [最长录制秒数]" >&2
    exit 2
fi

task=$1
duration=()
if [[ $# -eq 2 ]]; then
    duration=(--duration "$2")
fi

# shellcheck disable=SC1091
source "$HOME/kuavo-ros-opensource/devel/setup.bash"
export ROS_MASTER_URI=http://kuavo_master:11311
unset ROS_HOSTNAME
export ROS_IP=192.168.26.1

bag_root="$HOME/kuavo_vla/bags"
output_dir="$bag_root/$task"
mkdir -p -- "$output_dir"
exec 9>"$bag_root/.record.lock"
if ! flock -n 9; then
    echo "已有演示在录制。" >&2
    exit 1
fi

output="$output_dir/${task}_$(date +%Y%m%d-%H%M%S-%N).bag"
printf '录制文件：%s\n' "$output"
runner=()
if [[ -f $HOME/kuavo_vla/operate/h12_capture.json ]]; then
    runner=(python3 "$HOME/kuavo_vla/operate/h12/storage.py" record)
fi
exec "${runner[@]}" rosbag record "${duration[@]}" -O "$output" \
    /head_camera/color/image_raw/compressed \
    /left_wrist_camera/color/image_raw/compressed \
    /right_wrist_camera/color/image_raw/compressed \
    /head_camera/color/metadata \
    /left_wrist_camera/color/metadata \
    /right_wrist_camera/color/metadata \
    /sensors_data_raw \
    /dexhand/state \
    /kuavo_arm_traj \
    /control_robot_hand_position \
    /sensor_data_motor/motor_error_code \
    /state_estimate/estimate/is_stance
