#!/usr/bin/env bash
# 将「每次开机自动左臂硬限位复零」服务安装到机器人下位机（不修改 ~/kuavo-ros-opensource/ 原厂代码）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DAEMON_SRC="${SCRIPT_DIR}/kuavo_left_arm_auto_zero_daemon.py"

python3 - "${REPO_ROOT}" "${DAEMON_SRC}" <<'PY'
import json, subprocess, sys
from pathlib import Path

repo_root = Path(sys.argv[1])
daemon_src = Path(sys.argv[2])
sys.path.insert(0, str(repo_root / "web"))
import robot_ssh

cfg = json.loads((repo_root / "web" / "robot.local.json").read_text(encoding="utf-8"))
daemon_code = daemon_src.read_text(encoding="utf-8")

service_unit = """[Unit]
Description=Kuavo 4 Pro Left Arm Auto Hard-Limit Zero Restore (once per boot after standing)
After=network.target ocs2_h12pro_monitor.service

[Service]
Type=simple
User=root
KillMode=process
Environment=HOME=/home/lab
Environment=ROBOT_VERSION=45
Environment=ROS_MASTER_URI=http://kuavo_master:11311
Environment=ROS_HOSTNAME=kuavo_master
Environment=ROS_IP=kuavo_master
EnvironmentFile=-/etc/default/kuavo-left-arm-auto-zero
ExecStart=/bin/bash -lc 'source /opt/ros/noetic/setup.bash && source /home/lab/kuavo-ros-opensource/devel/setup.bash && exec python3 /home/lab/.local/bin/kuavo_left_arm_auto_zero.py'
Restart=no
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
"""

default_env = """# Kuavo 左臂开机自动复零配置
# 检测关节列表（逗号分隔，可选 L3,L5,L6,L7）
AUTO_ZERO_JOINTS=L3,L5
# 确认稳定站立后等待秒数
AUTO_ZERO_SETTLE_SEC=5.0
# 检测到跳圈并写盘后是否自动重启控制器并重新站立使新零点立即生效：
#   1 = 自动重启并重站（要求开机站立时挂好吊装保护绳，避免重启瞬间双腿失能）
#   0 = 仅自动测并写盘 arms_zero.yaml，不重启控制器（下次手动重站时生效）
AUTO_RESTART_STAND=1
"""

remote_cmd = f"""set -e
mkdir -p /home/lab/.local/bin
cat > /home/lab/.local/bin/kuavo_left_arm_auto_zero.py <<'PY_DAEMON'
{daemon_code}
PY_DAEMON
chmod +x /home/lab/.local/bin/kuavo_left_arm_auto_zero.py

if [ ! -f /etc/default/kuavo-left-arm-auto-zero ]; then
  sudo tee /etc/default/kuavo-left-arm-auto-zero >/dev/null <<'ENV_EOF'
{default_env}
ENV_EOF
fi

sudo tee /etc/systemd/system/kuavo-left-arm-auto-zero.service >/dev/null <<'UNIT_EOF'
{service_unit}
UNIT_EOF

# 为本次已经标好零的开机预先打上 done 标记，避免现在立刻重复动作；下次冷开机 /run 自动清空即生效
sudo bash -lc 'echo "installed_already_calibrated" > /run/kuavo_left_arm_auto_zero.done'

sudo systemctl daemon-reload
sudo systemctl enable kuavo-left-arm-auto-zero.service
sudo systemctl start kuavo-left-arm-auto-zero.service
sleep 1
echo "=== systemctl is-enabled ==="
systemctl is-enabled kuavo-left-arm-auto-zero.service
echo "=== systemctl status ==="
systemctl status kuavo-left-arm-auto-zero.service --no-pager -l || true
echo "=== /etc/default/kuavo-left-arm-auto-zero ==="
cat /etc/default/kuavo-left-arm-auto-zero
echo "=== /tmp/kuavo_left_arm_auto_zero.log ==="
cat /tmp/kuavo_left_arm_auto_zero.log 2>/dev/null || true
"""

proc = subprocess.run(
    robot_ssh.ssh_args(cfg) + [remote_cmd],
    env=robot_ssh.ssh_env(cfg),
    capture_output=True,
    text=True,
    timeout=30,
)
print(proc.stdout)
if proc.stderr:
    print("STDERR:", proc.stderr, file=sys.stderr)
raise SystemExit(proc.returncode)
PY
