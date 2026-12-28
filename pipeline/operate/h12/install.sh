#!/usr/bin/env bash
# Run as lab on the robot in a maintenance window, from an unpacked pipeline tree.
set -euo pipefail
src=$(cd "$(dirname "$0")/../.." && pwd)
root="$HOME/kuavo_vla"
[[ $(id -un) == lab && -d $root/operate && -d $root/record ]]
[[ $(realpath "$src") != "$(realpath "$root")" ]] || { echo '请从独立暂存目录安装'; exit 1; }
backup=$(mktemp -d "$root/h12-backup-XXXXXXXX")
files=(operate/quest_session.sh operate/h12_button_observer.py operate/quest_usb_video/sender.py
       operate/quest_usb_video/composite.py operate/quest_usb_video/preview_frame.py operate/quest_usb_video/session.sh
       operate/kuavo_quest_head/arm_capture.py operate/kuavo_quest_head/head_gesture.py
       operate/kuavo_quest_head/headless_frame.py operate/kuavo_quest_head/launch_quest3_ik.launch
       operate/kuavo_quest_head/capture_link.py record/console_record.sh record/record_episode.sh record/check_bag.py)
for file in "$src"/operate/h12/*; do [[ -f $file ]] && files+=("operate/h12/${file##*/}"); done
for file in "${files[@]}" operate/h12_capture.json; do
    if [[ -f "$root/$file" ]]; then
        mkdir -p "$backup/$(dirname "$file")"
        cp -p "$root/$file" "$backup/$file"
    else
        echo "$file" >> "$backup/absent"
    fi
done
# Preserve system-owned files too, including a previous project installation.
sysfiles=(/usr/local/lib/kuavo-h12/vendor_state.py
          /etc/systemd/system/ocs2_h12pro_monitor.service.d/kuavo-h12-state.conf
          /etc/systemd/system/kuavo-h12-capture.service /etc/systemd/system/kuavo-h12-preview.service)
for file in "${sysfiles[@]}"; do
    if [[ -f $file ]]; then mkdir -p "$backup/system$(dirname "$file")"; cp -p "$file" "$backup/system$file"
    else echo "$file" >> "$backup/system-absent"; fi
done
echo "回退备份：$backup"
for file in "${files[@]}"; do
    dest="$root/$file"; mkdir -p "$(dirname "$dest")"
    cp -p "$src/$file" "$dest.new"; mv -f "$dest.new" "$dest"
done
if [[ ! -e $root/operate/h12_capture.json ]]; then
    cp "$src/operate/h12/h12_capture.example.json" "$root/operate/h12_capture.json"
fi
sudo install -D -m755 "$src/operate/h12/vendor_state.py" "${sysfiles[0]}"
sudo install -D -m644 "$src/operate/h12/vendor-state.conf" "${sysfiles[1]}"
for unit in kuavo-h12-{capture,preview}.service; do
    sudo install -m644 "$src/operate/h12/$unit" "/etc/systemd/system/$unit"
done
sudo systemctl daemon-reload
echo '已安装。原厂私有只读状态入口在下一次正常维护启动后生效。'
