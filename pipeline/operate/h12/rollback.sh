#!/usr/bin/env bash
# Restore precisely the files that install.sh backed up. Never touch bags.
set -euo pipefail
root="$HOME/kuavo_vla"
backup=$(realpath -- "${1:?指定安装时打印的备份目录}")
[[ $(dirname "$backup") == "$root" && $(basename "$backup") == h12-backup-* && -d $backup/operate ]]
sudo systemctl disable --now kuavo-h12-capture.service kuavo-h12-preview.service
for dir in operate record; do [[ ! -d $backup/$dir ]] || cp -a "$backup/$dir/." "$root/$dir/"; done
while IFS= read -r f; do
    case $f in operate/*|record/*) rm -f -- "$root/$f";; *) exit 1;; esac
done < <(cat "$backup/absent" 2>/dev/null || true)
sysfiles=(/usr/local/lib/kuavo-h12/vendor_state.py
          /etc/systemd/system/ocs2_h12pro_monitor.service.d/kuavo-h12-state.conf
          /etc/systemd/system/kuavo-h12-capture.service /etc/systemd/system/kuavo-h12-preview.service)
for f in "${sysfiles[@]}"; do
    if [[ -f $backup/system$f ]]; then sudo cp -p "$backup/system$f" "$f"
    elif grep -Fxq "$f" "$backup/system-absent"; then sudo rm -f -- "$f"; fi
done
sudo systemctl daemon-reload
echo '文件已恢复。原厂进程私有挂载随下一次正常维护启动更新。'
