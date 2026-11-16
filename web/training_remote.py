"""训练机连接：SSH 端口转发、训练台接口代理和数据集同步。

连接参数不写在代码里。网页保存到 web/training.local.json（不进 git），也可用环境变量
KUAVO_TRAINING_SSH、KUAVO_TRAINING_DIR、KUAVO_TRAINING_REMOTE_PORT 指定。
设置了 KUAVO_TRAINING_PORT 时沿用已有的转发端口，不再自行启动转发。
"""

import atexit
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import tarfile
from threading import Lock, Thread
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

WEB = Path(__file__).resolve().parent
SETTINGS = WEB / "training.local.json"
SKIP = {".DS_Store"}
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


def manifest(folder):
    rows = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.name not in SKIP and not path.name.startswith("._"):
            with path.open("rb") as stream:
                rows["./" + path.relative_to(folder).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return rows


def remote_manifest(config, folder):
    script = (f"cd {shlex.quote(folder)} 2>/dev/null || exit 3; "
              "find . -type f ! -name .DS_Store ! -name '._*' -print0 | sort -z | xargs -0 -r sha256sum")
    result = subprocess.run([*ssh_base(config), "--", config["ssh"], script],
                            capture_output=True, text=True, timeout=600)
    if result.returncode == 3:
        return None
    if result.returncode:
        raise RemoteError(result.stderr.strip() or "无法读取训练机上的数据集")
    rows = {}
    for line in result.stdout.splitlines():
        digest, name = line.split(maxsplit=1)
        rows[name.strip()] = digest
    return rows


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


def start_sync(source, name):
    """后台把本机数据集打包传到训练机，逐个文件核对 SHA-256 后再放到 datasets/ 下。"""
    config = settings()
    if not config["configured"]:
        raise RemoteError("先填写训练机连接")
    with LOCK:
        state = SYNC.get(name)
        if state and state["state"] == "running":
            return dict(state)
        files = [p for p in source.rglob("*") if p.is_file() and p.name not in SKIP and not p.name.startswith("._")]
        state = {"name": name, "state": "running", "phase": "检查训练机", "sent": 0,
                 "total": sum(p.stat().st_size for p in files), "files": len(files),
                 "started": time.time(), "error": None, "target": f"{config['ssh']}:{config['dir']}/datasets/{name}"}
        SYNC[name] = state
    Thread(target=_sync, args=(config, source, name, state), daemon=True).start()
    return dict(state)


def _sync(config, source, name, state):
    remote_root = f"{config['dir']}/datasets"
    target = f"{remote_root}/{name}"
    staging = f"{remote_root}/.sync-{name}-{os.getpid()}"
    try:
        local = manifest(source)
        existing = remote_manifest(config, target)
        if existing is not None:
            if existing != local:
                raise RemoteError("训练机已有同名数据集，内容和本机不同。请换名导出或在训练机上手工处理。")
            state.update(state="done", phase="训练机已有相同的数据集", sent=state["total"], ended=time.time())
            return
        state["phase"] = "传输"
        remote = (f"set -e; mkdir -p {shlex.quote(remote_root)}; rm -rf {shlex.quote(staging)}; "
                  f"mkdir {shlex.quote(staging)}; tar -xf - -C {shlex.quote(staging)}")
        process = subprocess.Popen([*ssh_base(config), "--", config["ssh"], remote],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            with tarfile.open(fileobj=Counter(process.stdin, state), mode="w|", format=tarfile.PAX_FORMAT) as archive:
                for path in sorted(source.rglob("*")):
                    if path.name in SKIP or path.name.startswith("._"):
                        continue
                    info = archive.gettarinfo(path, arcname=f"{name}/{path.relative_to(source).as_posix()}")
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    if info.isfile():
                        with path.open("rb") as stream:
                            archive.addfile(info, stream)
                    elif info.isdir():
                        archive.addfile(info)
            process.stdin.close()
        except BrokenPipeError:
            pass
        code = process.wait(timeout=600)
        if code:
            raise RemoteError("传输失败：" + process.stderr.read().decode(errors="replace").strip())
        state["phase"] = "核对 SHA-256"
        received = remote_manifest(config, f"{staging}/{name}")
        if received != local:
            raise RemoteError("训练机收到的文件与本机校验值不一致，已丢弃")
        move = (f"set -e; test ! -e {shlex.quote(target)}; mv {shlex.quote(staging + '/' + name)} {shlex.quote(target)}; "
                f"rmdir {shlex.quote(staging)}")
        result = subprocess.run([*ssh_base(config), "--", config["ssh"], move], capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise RemoteError("训练机上已出现同名数据集，未覆盖")
        CACHE.pop("overview", None)
        state.update(state="done", phase=f"已同步，{len(local)} 个文件 SHA-256 一致", ended=time.time())
    except Exception as exc:  # 后台线程把原因留给页面显示
        subprocess.run([*ssh_base(config), "--", config["ssh"], f"rm -rf {shlex.quote(staging)}"],
                       capture_output=True, timeout=60, check=False)
        state.update(state="failed", error=str(exc) or type(exc).__name__, ended=time.time())
