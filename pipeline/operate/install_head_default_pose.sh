#!/usr/bin/env bash
# 将「开机/重站后默认低头 22°」守护服务安装到机器人下位机（不修改 ~/kuavo-ros-opensource/ 原厂代码）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DAEMON_SRC="${SCRIPT_DIR}/kuavo_head_default_pose_daemon.py"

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
Description=Kuavo 4 Pro Default Head Pitch on Controller Standup (22 deg)
After=network.target ocs2_h12pro_monitor.service

[Service]
Type=simple
User=root
KillMode=control-group
Environment=HOME=/home/lab
Environment=ROBOT_VERSION=45
Environment=ROS_MASTER_URI=http://kuavo_master:11311
Environment=ROS_HOSTNAME=kuavo_master
Environment=ROS_IP=kuavo_master
EnvironmentFile=-/etc/default/kuavo-head-default-pose
ExecStart=/bin/bash -lc 'source /opt/ros/noetic/setup.bash && source /home/lab/kuavo-ros-opensource/devel/setup.bash && exec python3 /home/lab/.local/bin/kuavo_head_default_pose.py'
Restart=always
RestartSec=3
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
"""

default_env = """# Kuavo 开机/站立后默认头部视角配置（单位：度，正值低头）
DEFAULT_HEAD_YAW_DEG=0.0
DEFAULT_HEAD_PITCH_DEG=22.0
# 稳定站立后等待秒数
HEAD_SETTLE_SEC=2.0
# 平滑低头角速度（度/秒）
HEAD_RAMP_SPEED_DPS=15.0
# 已在目标角度容差内时不动作（度）
HEAD_TOLERANCE_DEG=1.5
# 头部力矩安全保护阈值（N·m）
HEAD_MAX_TORQUE_NM=2.0
"""

remote_cmd = f"""set -e
mkdir -p /home/lab/.local/bin
cat > /home/lab/.local/bin/kuavo_head_default_pose.py <<'PY_DAEMON'
{daemon_code}
PY_DAEMON
chmod +x /home/lab/.local/bin/kuavo_head_default_pose.py

if [ ! -f /etc/default/kuavo-head-default-pose ]; then
  sudo tee /etc/default/kuavo-head-default-pose >/dev/null <<'ENV_EOF'
{default_env}
ENV_EOF
fi

sudo tee /etc/systemd/system/kuavo-head-default-pose.service >/dev/null <<'UNIT_EOF'
{service_unit}
UNIT_EOF

sudo systemctl daemon-reload
sudo systemctl enable kuavo-head-default-pose.service
sudo systemctl restart kuavo-head-default-pose.service
sleep 4
echo "=== systemctl is-enabled ==="
systemctl is-enabled kuavo-head-default-pose.service
echo "=== systemctl status ==="
systemctl status kuavo-head-default-pose.service --no-pager -l || true
echo "=== /etc/default/kuavo-head-default-pose ==="
cat /etc/default/kuavo-head-default-pose
echo "=== /run/kuavo_head_default_pose.json ==="
cat /run/kuavo_head_default_pose.json 2>/dev/null || true
"""

proc = subprocess.run(
    robot_ssh.ssh_args(cfg) + [remote_cmd],
    env=robot_ssh.ssh_env(cfg),
    capture_output=True,
    text=True,
    timeout=45,
)
print(proc.stdout)
if proc.stderr:
    print("STDERR:", proc.stderr, file=sys.stderr)
raise SystemExit(proc.returncode)
PY
