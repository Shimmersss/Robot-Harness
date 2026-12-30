"""Mac 双击入口使用的本地服务启动器。"""

import fcntl
import json
import os
from pathlib import Path
import shlex
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
URL = "http://127.0.0.1:8765"


def stop():
    if not ready():
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", 8765)) != 0:
                print("训练台已经关闭。")
                return
        raise RuntimeError("8765 端口上的服务无法确认为当前项目的训练台。")
    found = subprocess.run(
        ["/usr/sbin/lsof", "-t", "-nP", "-iTCP:8765", "-sTCP:LISTEN"],
        capture_output=True, text=True, check=False,
    )
    pids = set(found.stdout.split())
    if len(pids) != 1:
        raise RuntimeError("无法确认唯一的训练台进程。")
    pid = int(pids.pop())
    result = subprocess.run(
        ["/bin/ps", "-p", str(pid), "-o", "command="],
        capture_output=True, text=True, check=False,
    )
    if str(ROOT / "web" / "server.py") not in shlex.split(result.stdout.strip()):
        raise RuntimeError("进程启动路径不匹配，请在原终端关闭训练台。")
    os.kill(pid, signal.SIGINT)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", 8765)) != 0:
                print("训练台已关闭。")
                return
        time.sleep(0.2)
    raise RuntimeError("训练台尚未退出，请查看 runs/.platform/server.log。")


def ready():
    # 本机检测直接访问回环地址，避免系统代理干扰。
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with client.open(URL + "/api/health", timeout=1) as response:
            state = json.load(response)
        return state.get("service") == "kuavo-training" and state.get("project") == str(ROOT)
    except (OSError, ValueError, urllib.error.URLError):
        return False


def ensure_running(*, shutdown=False):
    logs = ROOT / "runs" / ".platform"
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / "server.log"
    with (logs / "launch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if shutdown:
            stop()
            return
        if not ready():
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", 8765)) == 0:
                    raise RuntimeError("8765 端口已有其他服务或旧版训练台，请先关闭原服务再重试。")
            with log_path.open("ab", buffering=0) as log:
                process = subprocess.Popen(
                    [sys.executable, str(ROOT / "web" / "server.py"), "--host", "127.0.0.1", "--port", "8765"],
                    cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    start_new_session=True, close_fds=True,
                    env={**os.environ, "PYTHONUNBUFFERED": "1"},
                )
            deadline = time.monotonic() + 20
            while not ready():
                if process.poll() is not None:
                    raise RuntimeError(f"服务启动失败，详情见 {log_path}")
                if time.monotonic() >= deadline:
                    process.terminate()
                    raise RuntimeError(f"等待服务超时，详情见 {log_path}")
                time.sleep(0.2)


def main():
    shutdown = sys.argv[1:] == ["--stop"]
    ensure_running(shutdown=shutdown)
    if shutdown:
        return
    result = subprocess.run(["/usr/bin/open", URL], check=False)
    if result.returncode:
        raise RuntimeError(f"服务已就绪，请在浏览器打开 {URL}")
    print(f"训练台已就绪，正在打开 {URL}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
