"""训练机连接：SSH 端口转发、训练台接口代理和数据集同步。

连接参数不写在代码里。网页保存到 web/training.local.json（不进 git），也可用环境变量
KUAVO_TRAINING_SSH、KUAVO_TRAINING_DIR、KUAVO_TRAINING_REMOTE_PORT 指定。
设置了 KUAVO_TRAINING_PORT 时沿用已有的转发端口，不再自行启动转发。
"""

import atexit
import json
import os
from pathlib import Path
import re
import shlex
import secrets
from contextlib import suppress
import socket
import subprocess
import tarfile
from threading import Lock, Thread
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from web.dataset_files import files, manifest, digest_manifest

WEB = Path(__file__).resolve().parent
SETTINGS = WEB / "training.local.json"
LOCK = Lock()
TUNNEL = {"process": None, "port": None, "key": None}
SYNC = {}  # 数据集名称 -> 同步状态
CACHE = {}


class RemoteError(Exception):
    pass


def settings():
    try:
        stored = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        stored = {}
    result = {
        "ssh": os.environ.get("KUAVO_TRAINING_SSH") or stored.get("ssh") or "",
        "ssh_port": int(os.environ.get("KUAVO_TRAINING_SSH_PORT") or stored.get("ssh_port") or 22),
        "dir": os.environ.get("KUAVO_TRAINING_DIR") or stored.get("dir") or "",
        "remote_port": int(os.environ.get("KUAVO_TRAINING_REMOTE_PORT") or stored.get("remote_port") or 8876),
    }
    result["configured"] = bool(result["ssh"] and result["dir"])
    result["fixed_port"] = os.environ.get("KUAVO_TRAINING_PORT")
    return result


def save_settings(body):
    ssh = body.get("ssh")
    folder = body.get("dir")
    if not isinstance(ssh, str) or not re.fullmatch(r"[a-zA-Z0-9_][\w.-]{0,63}@[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", ssh, re.ASCII):
        raise ValueError("训练机 SSH 格式为 用户@主机")
    if not isinstance(folder, str) or not re.fullmatch(r"/[\w./-]{1,255}", folder, re.ASCII) or ".." in folder.split("/"):
        raise ValueError("训练机项目目录须为绝对路径，只含字母、数字、点、下划线、连字符和斜杠")
    values = {"ssh": ssh, "dir": folder.rstrip("/") or "/"}
    for key, label in (("ssh_port", "SSH 端口"), ("remote_port", "训练台端口")):
        port = body.get(key, 22 if key == "ssh_port" else 8876)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError(f"{label}须在 1 到 65535 之间")
        values[key] = port
    with LOCK:
        pending = SETTINGS.with_suffix(".tmp")
        pending.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(SETTINGS)
        stop_tunnel()
        CACHE.clear()
        SYNC.clear()
    return public_settings()


def public_settings():
    config = settings()
    return {key: config[key] for key in ("ssh", "ssh_port", "dir", "remote_port", "configured")} | {
        "tunnel": bool(config["fixed_port"]) or (TUNNEL["process"] is not None and TUNNEL["process"].poll() is None),
    }


def ssh_base(config):
    return ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=8",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3", "-p", str(config["ssh_port"])]


def stop_tunnel():
    process = TUNNEL["process"]
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
    TUNNEL.update(process=None, port=None, key=None)


atexit.register(stop_tunnel)


def free_port(preferred):
    for port in (preferred, 0):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return probe.getsockname()[1]
    raise RemoteError("本机没有可用端口")


def _get(port, route, params=None, timeout=4):
    url = f"http://127.0.0.1:{port}/api/{route}" + ("?" + urlencode(params) if params else "")
    with build_opener(ProxyHandler({})).open(url, timeout=timeout) as response:
        return json.load(response)


def tunnel_port():
    """返回转发到训练机训练台的本机端口，需要时启动 SSH 转发。"""
    config = settings()
    if config["fixed_port"]:
        return int(config["fixed_port"])
    if not config["configured"]:
        raise RemoteError("先在「新建训练」填写训练机连接")
    key = (config["ssh"], config["ssh_port"], config["remote_port"])
    with LOCK:
        process = TUNNEL["process"]
        if process is not None and process.poll() is None and TUNNEL["key"] == key:
            return TUNNEL["port"]
        stop_tunnel()
        port = free_port(config["remote_port"])
        process = subprocess.Popen(
            [*ssh_base(config), "-N", "-o", "ExitOnForwardFailure=yes",
             "-L", f"127.0.0.1:{port}:127.0.0.1:{config['remote_port']}", "--", config["ssh"]],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True,
        )
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if process.poll() is not None:
                message = process.stderr.read().decode(errors="replace").strip()
                raise RemoteError("训练机 SSH 转发失败：" + (message or f"退出码 {process.returncode}"))
            try:
                health = _get(port, "health", timeout=1)
            except (OSError, ValueError):
                time.sleep(0.3)
                continue
            if health.get("service") != "kuavo-training":
                process.terminate()
                raise RemoteError("训练机端口上不是训练台服务")
            TUNNEL.update(process=process, port=port, key=key)
            return port
        process.terminate()
        raise RemoteError("训练机训练台没有响应，确认它在训练机上运行并监听 "
                          f"127.0.0.1:{config['remote_port']}")


def api(route, params=None, body=None, timeout=4):
    port = tunnel_port()
    url = f"http://127.0.0.1:{port}/api/{route}" + ("?" + urlencode(params) if params else "")
    request = Request(url, data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"} if body is not None else {})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as exc:
        try:
            message = json.load(exc).get("error")
        except ValueError:
            message = None
        raise RemoteError(message or f"训练机返回 HTTP {exc.code}") from exc
    except OSError as exc:
        stop_tunnel()
        raise RemoteError(f"训练机训练台无法访问：{exc}") from exc


def cached(key, seconds, compute):
    now = time.monotonic()
    hit = CACHE.get(key)
    if hit and now - hit[0] < seconds:
        if isinstance(hit[1], Exception):
            raise hit[1]
        return hit[1]
    try:
        value = compute()
    except Exception as exc:
        CACHE[key] = (now, exc)
        raise
    CACHE[key] = (now, value)
    return value


def overview(max_age=0):
    return cached("overview", max_age, lambda: api("overview", timeout=8))


def forget_sync():
    with LOCK:
        SYNC.clear()


def diff_manifest(local, existing):
    changed = sorted(k for k in local.keys() & existing.keys() if local[k] != existing[k])
    parts = {"missing": sorted(local.keys() - existing.keys()), "extra": sorted(existing.keys() - local.keys()),
             "changed": changed}
    return {k: {"count": len(v), "paths": v[:10]} for k, v in parts.items()}


def dataset_root(config, reported, expected=None):
    """只向用户配置的项目目录内同步，使用远端服务解析后的实际存储路径。"""
    if not isinstance(reported, str) or not reported or (expected is not None and expected != reported):
        raise RemoteError("远端数据目录已变化，请刷新数据集列表")
    root = Path(reported)
    project = Path(config["dir"])
    if (not root.is_absolute() or not project.is_absolute() or project == Path("/") or
            ".." in root.parts or project not in root.parents or any(ord(c) < 32 for c in reported)):
        raise RemoteError("训练机数据目录必须位于指定的项目工作目录内")
    return str(root)


def _remote_files(config, command, *args):
    program = (WEB / "dataset_files.py").read_text(encoding="utf-8")
    script = shlex.join(["python3", "-c", program, command, config["dir"], *args])
    result = subprocess.run([*ssh_base(config), "--", config["ssh"], script],
                            capture_output=True, text=True, timeout=600)
    if result.returncode:
        raise RemoteError(result.stderr.strip() or "训练机数据集操作失败")
    return json.loads(result.stdout)


def remote_manifest(config, folder):
    return _remote_files(config, "inspect", folder)


class Counter:
    def __init__(self, stream, state):
        self.stream, self.state = stream, state

    def write(self, data):
        self.stream.write(data)
        self.state["sent"] += len(data)
        return len(data)

    def flush(self):
        self.stream.flush()


def sync_status(name):
    with LOCK:
        state = SYNC.get(name)
        return dict(state) if state else None


def start_sync(source, name, *, verify_only=False, expected_root=None):
    """后台把本机数据集打包传到训练机，逐个文件核对 SHA-256 后再发布到服务实际使用的目录。"""
    config = settings()
    if not config["configured"]:
        raise RemoteError("先填写训练机连接")
    if name in ("", ".", "..") or Path(name).name != name or any(ord(c) < 32 for c in name):
        raise RemoteError("无效的数据集名称")
    remote_root = dataset_root(config, overview().get("datasets_path"), expected_root)
    with LOCK:
        if settings() != config:
            raise RemoteError("连接发生变化，请刷新后重试")
        state = SYNC.get(name)
        if state and state["state"] == "running":
            return dict(state)
        paths = list(files(source))
        state = {"name": name, "state": "running", "phase": "检查训练机", "sent": 0,
                 "total": sum(p.stat().st_size for p in paths), "files": len(paths),
                 "started": time.time(), "error": None, "target": f"{remote_root}/{name}",
                 "verify_only": verify_only, "root": remote_root}
        SYNC[name] = state
    Thread(target=_sync, args=(config, source, name, state), daemon=True).start()
    return dict(state)


def _sync(config, source, name, state):
    remote_root, target = state["root"], state["target"]
    staging = f"{remote_root}/.sync-{secrets.token_hex(16)}"
    uploading = False
    try:
        local = manifest(source)
        if not local:
            raise RemoteError("本机数据集为空")
        state["sha256"] = digest_manifest(local)
        existing = remote_manifest(config, target)
        if existing is not None:
            if existing != local:
                state.update(state="conflict", phase="同名文件内容不同", diff=diff_manifest(local, existing),
                             ended=time.time())
                return
            state.update(state="done", phase="训练机已有相同的数据集", sent=state["total"], ended=time.time())
            return
        if state.get("verify_only"):
            state.update(state="missing", phase="远端没有此数据集", ended=time.time())
            return
        state["phase"] = "传输"
        uploading = True
        remote = (f"set -e; mkdir -p {shlex.quote(remote_root)}; "
                  f"mkdir {shlex.quote(staging)}; tar -xf - -C {shlex.quote(staging)}")
        process = subprocess.Popen([*ssh_base(config), "--", config["ssh"], remote],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            with process.stdin:
                with tarfile.open(fileobj=Counter(process.stdin, state), mode="w|",
                                  format=tarfile.PAX_FORMAT, dereference=True) as archive:
                    for path in files(source):
                        info = archive.gettarinfo(path, arcname=f"{name}/{path.relative_to(source).as_posix()}")
                        info.uid = info.gid = 0
                        info.uname = info.gname = ""
                        with path.open("rb") as stream:
                            archive.addfile(info, stream)
            code = process.wait(timeout=600)
        except BaseException:
            if process.poll() is None:
                process.kill()
            process.wait()
            raise
        if code:
            raise RemoteError("传输失败：" + process.stderr.read().decode(errors="replace").strip())
        state["phase"] = "核对 SHA-256"
        received = remote_manifest(config, f"{staging}/{name}")
        if received != local:
            raise RemoteError("训练机收到的文件与本机校验值不一致，已丢弃")
        _remote_files(config, "publish", target, staging)
        CACHE.pop("overview", None)
        state.update(state="done", phase=f"已同步，{len(local)} 个文件 SHA-256 一致", ended=time.time())
    except Exception as exc:  # 后台线程把原因留给页面显示
        if uploading:
            with suppress(OSError, subprocess.SubprocessError):
                subprocess.run([*ssh_base(config), "--", config["ssh"], f"rm -rf -- {shlex.quote(staging)}"],
                               capture_output=True, timeout=60, check=False)
        state.update(state="failed", error=str(exc) or type(exc).__name__, ended=time.time())
