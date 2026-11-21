"""训练台共用的下位机 SSH 连接和只读 bag 传输。"""

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory

BAGS = """
import json, pathlib, re, sys
root = (pathlib.Path.home() / "kuavo_vla/bags").resolve()
if len(sys.argv) == 1:
    files = [{"file": str(p.relative_to(root)), "bytes": p.stat().st_size, "mtime": p.stat().st_mtime}
             for p in root.glob("*/*.bag") if p.is_file() and not p.is_symlink()
             and re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+[.]bag", str(p.relative_to(root)))
             and root in p.resolve().parents]
    print(json.dumps(sorted(files, key=lambda x: x["mtime"], reverse=True)))
else:
    name = sys.argv[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+[.]bag", name):
        sys.exit("无效的录制路径")
    path = root / name
    if path.is_symlink() or root not in path.resolve().parents:
        sys.exit("录制文件不在录制目录")
    with path.open("rb") as source:
        before = path.stat()
        import shutil
        shutil.copyfileobj(source, sys.stdout.buffer)
        after = path.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
            sys.exit("录制文件在传输时发生变化")
"""


def profile(body):
    target = body.get("target")
    port = body.get("port", 22)
    interface = body.get("interface", "")
    if not isinstance(target, str) or not re.fullmatch(r"[a-zA-Z0-9_][\w.-]{0,63}@[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", target, re.ASCII):
        raise ValueError("SSH 地址格式为 用户@主机")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("SSH 端口须在 1 到 65535 之间")
    if not isinstance(interface, str) or (interface and not re.fullmatch(r"[a-zA-Z][\w.-]{0,31}", interface, re.ASCII)):
        raise ValueError("网卡名称无效")
    return {"target": target, "port": port, "interface": interface}


def default_profile():
    target = os.environ.get("KUAVO_ROBOT_SSH")
    if target:
        return profile({"target": target, "interface": os.environ.get("KUAVO_ROBOT_INTERFACE", "")})


def ssh_args(selected, terminal=False):
    if selected is None:
        raise ValueError("请先选择下位机 SSH")
    config = selected or default_profile()
    if config is None:
        raise ValueError("请先选择下位机 SSH")
    target, interface = config["target"], config["interface"]
    alias = None
    if not selected:
        alias = os.environ.get("KUAVO_ROBOT_HOST_KEY")
        if wired := os.environ.get("KUAVO_ROBOT_WIRED_IP"):
            network = subprocess.run(["ifconfig", "-a"], capture_output=True, text=True, timeout=2)
            for block in re.split(r"(?m)^(?=\w+:)", network.stdout):
                if "status: inactive" not in block and re.search(r"\binet 192\.168\.26\.(?!1\s)\d+\s", block):
                    alias = alias or target.split("@")[1]
                    target = f"{target.split('@')[0]}@{wired}"
                    interface = block.split(":", 1)[0]
                    break
    args = ["ssh", "-tt" if terminal else "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2",
            "-p", str(config["port"])]
    if interface:
        args += ["-B", interface]
    if alias:
        args += ["-o", f"HostKeyAlias={alias}"]
    return [*args, "--", target]


def remote_command(action, quest_ip, task=None):
    if action not in ("start", "start-controller", "stand", "start-vr", "stop-vr", "record-start", "record-stop"):
        raise ValueError("未知的现场操作")
    remote = '"$HOME/kuavo_vla/operate/quest_session.sh" ' + action
    if action in ("start", "start-vr") and quest_ip:
        if not isinstance(quest_ip, str):
            raise ValueError("请填写 Quest 的 IPv4 地址")
        remote += " " + str(ipaddress.IPv4Address(quest_ip))
    elif action in ("start", "start-vr"):
        remote += " --usb"
    elif action == "record-start":
        if not isinstance(task, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", task):
            raise ValueError("任务名限 1–64 个字母、数字、下划线或连字符，以字母或数字开头")
        remote += " " + task
    return remote


def command(selected, action, quest_ip, task=None):
    return shlex.join([*ssh_args(selected, terminal=True), remote_command(action, quest_ip, task)])


def read_status(selected):
    result = subprocess.run([*ssh_args(selected), '"$HOME/kuavo_vla/operate/quest_session.sh" status'],
                            capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise ValueError(result.stderr.strip() or result.stdout.strip() or "无法查询现场状态")
    return result.stdout.strip()


def list_bags(selected):
    return read_bag_list(ssh_args(selected))


def read_bag_list(args):
    result = subprocess.run([*args, shlex.join(["/usr/bin/python3", "-c", BAGS])],
                            capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "无法读取下位机的录制目录")
    return json.loads(result.stdout)


def download_bag(selected, inbox, name):
    if name is not None and (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+[.]bag", name)):
        raise ValueError("请选择已保存的 .bag")
    args = ssh_args(selected)
    match = next((item for item in read_bag_list(args) if name is None or item["file"] == name), None)
    if match is None:
        raise ValueError("下位机没有这段已保存的录制")
    name = match["file"]
    inbox.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(inbox).free < match["bytes"]:
        raise ValueError("本机磁盘空间不足")
    with TemporaryDirectory(dir=inbox, prefix=".robot-bag-") as temporary:
        pending = Path(temporary) / "recording.part"
        with pending.open("wb") as stream:
            result = subprocess.run(
                [*args, shlex.join(["/usr/bin/python3", "-c", BAGS, name])],
                stdout=stream, stderr=subprocess.PIPE, timeout=1800,
            )
        if result.returncode or pending.stat().st_size != match["bytes"]:
            raise ValueError(result.stderr.decode(errors="replace").strip() or "传输不完整，未保存文件")
        with pending.open("rb") as stream:
            if stream.read(13) != b"#ROSBAG V2.0\n":
                raise ValueError("收到的文件不是 ROS1 bag")
            stream.seek(0)
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        target = inbox / "robot" / digest / Path(name).name
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(pending, target)
        except FileExistsError:
            pass
    return {"file": str(target.relative_to(inbox)), "path": str(target)}
