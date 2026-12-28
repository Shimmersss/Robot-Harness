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


def _askpass_helper() -> Path:
    """生成不含任何密码的最小 SSH_ASKPASS 辅助脚本（权限 0700），从子进程环境变量读取临时密码。"""
    root = Path(__file__).resolve().parent.parent
    helper_dir = root / "runs" / ".platform"
    helper_dir.mkdir(parents=True, exist_ok=True)
    helper = helper_dir / ".ssh_askpass.sh"
    content = "#!/bin/sh\nprintf '%s\\n' \"$KUAVO_SSH_PASS\"\n"
    if not helper.is_file() or helper.read_text(encoding="utf-8") != content:
        helper.write_text(content, encoding="utf-8")
    os.chmod(helper, 0o700)
    return helper


def profile(body, previous=None):
    target = body.get("target")
    port = body.get("port", 22)
    interface = body.get("interface", "")
    if not isinstance(target, str) or not re.fullmatch(r"[a-zA-Z0-9_][\w.-]{0,63}@[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", target, re.ASCII):
        raise ValueError("SSH 地址格式为 用户@主机")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("SSH 端口须在 1 到 65535 之间")
    if not isinstance(interface, str) or (interface and not re.fullmatch(r"[a-zA-Z][\w.-]{0,31}", interface, re.ASCII)):
        raise ValueError("网卡名称无效")
    password = body.get("password")
    if password is not None:
        if not isinstance(password, str) or len(password) > 256 or "\n" in password or "\r" in password:
            raise ValueError("SSH 密码格式无效（不能包含换行且不超过 256 字符）")
    clear_pw = body.get("clear_password") is True
    resolved_pw = ""
    if clear_pw:
        resolved_pw = ""
    elif password:
        resolved_pw = password
    elif (
        isinstance(previous, dict)
        and previous.get("target") == target
        and previous.get("port") == port
        and previous.get("password")
    ):
        resolved_pw = str(previous["password"])
    result = {"target": target, "port": port, "interface": interface}
    if resolved_pw:
        result["password"] = resolved_pw
    return result


def persisted_profile(selected):
    """返回持久化到本机被 git 忽略的 robot.local.json（权限 0600）的连接字段。"""
    if not selected or not isinstance(selected, dict) or not selected.get("target"):
        return None
    data = {
        "target": selected["target"],
        "port": selected.get("port", 22),
        "interface": selected.get("interface", ""),
    }
    if selected.get("password"):
        data["password"] = str(selected["password"])
    return data


def public_profile(selected):
    """返回可安全展示给前端的连接字段（绝不回传明文密码，仅告知 has_password）。"""
    if not selected or not isinstance(selected, dict):
        return selected
    if not selected.get("target"):
        return {}
    return {
        "target": selected["target"],
        "port": selected.get("port", 22),
        "interface": selected.get("interface", ""),
        "has_password": bool(selected.get("password")),
    }


def default_profile():
    target = os.environ.get("KUAVO_ROBOT_SSH")
    if target:
        return profile({"target": target, "interface": os.environ.get("KUAVO_ROBOT_INTERFACE", "")})


def ssh_env(selected, extra=None):
    """为 SSH 子进程构造环境变量；仅在存在临时密码时启用 SSH_ASKPASS。"""
    config = selected or default_profile()
    pw = config.get("password") if isinstance(config, dict) else ""
    if not pw:
        if extra is None:
            return None
        return {**os.environ, **extra}
    env = dict(os.environ)
    if extra:
        env.update(extra)
    env["SSH_ASKPASS"] = str(_askpass_helper())
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env.setdefault("DISPLAY", "none")
    env["KUAVO_SSH_PASS"] = str(pw)
    return env


def ssh_args(selected, terminal=False):
    if selected is None:
        raise ValueError("请先选择下位机 SSH")
    config = selected or default_profile()
    if config is None:
        raise ValueError("请先选择下位机 SSH")
    target, interface = config["target"], config["interface"]
    has_pw = bool(config.get("password")) and not terminal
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
    args = [
        "ssh",
        "-tt" if terminal else "-T",
        "-o",
        "BatchMode=no" if has_pw else "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ConnectTimeout=5",
        "-o",
        "ServerAliveInterval=5",
        "-o",
        "ServerAliveCountMax=2",
        "-p",
        str(config["port"]),
    ]
    if has_pw:
        args += [
            "-o",
            "NumberOfPasswordPrompts=1",
            "-o",
            "PreferredAuthentications=publickey,password,keyboard-interactive",
        ]
    if interface:
        args += ["-B", interface]
    if alias:
        args += ["-o", f"HostKeyAlias={alias}"]
    return [*args, "--", target]


def remote_command(action, quest_ip, task=None, headless=False):
    if action not in ("start", "start-controller", "stand", "start-vr", "stop-vr", "record-start", "record-stop"):
        raise ValueError("未知的现场操作")
    remote = '"$HOME/kuavo_vla/operate/quest_session.sh" ' + action
    if action in ("start", "start-vr") and headless is True:
        if quest_ip:
            raise ValueError("不戴头显需要 USB 连接，请清空 Quest 地址")
        remote += " --headless"
    elif action in ("start", "start-vr") and quest_ip:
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


def command(selected, action, quest_ip, task=None, headless=False):
    return shlex.join([*ssh_args(selected, terminal=True), remote_command(action, quest_ip, task, headless)])


def read_status(selected):
    result = subprocess.run(
        [*ssh_args(selected), '"$HOME/kuavo_vla/operate/quest_session.sh" status'],
        capture_output=True, text=True, timeout=30, env=ssh_env(selected),
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or result.stdout.strip() or "无法查询现场状态")
    return result.stdout.strip()


def list_bags(selected):
    return read_bag_list(ssh_args(selected), env=ssh_env(selected))


def read_bag_list(args, env=None):
    result = subprocess.run(
        [*args, shlex.join(["/usr/bin/python3", "-c", BAGS])],
        capture_output=True, text=True, timeout=15, env=env,
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or "无法读取下位机的录制目录")
    return json.loads(result.stdout)


def download_bag(selected, inbox, name):
    if name is not None and (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+[.]bag", name)):
        raise ValueError("请选择已保存的 .bag")
    args = ssh_args(selected)
    env = ssh_env(selected)
    match = next((item for item in read_bag_list(args, env=env) if name is None or item["file"] == name), None)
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
                stdout=stream, stderr=subprocess.PIPE, timeout=1800, env=env,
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
