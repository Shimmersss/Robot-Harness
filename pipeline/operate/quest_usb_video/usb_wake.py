"""Quest 3 仅在下位机 USB 数据连接期间免佩戴。无 ROS 依赖。"""

import fcntl
import os
import re
import select
import shutil
import subprocess
import sys
import time
from pathlib import Path

RUNTIME = Path.home() / "kuavo_vla/quest_video"
TOOLS = RUNTIME / "platform-tools/usr"
ADB = shutil.which("adb", path=str(TOOLS / "bin") + os.pathsep + os.environ["PATH"]) or "adb"
LIB = TOOLS / "lib/x86_64-linux-gnu"
ENV = dict(os.environ, LD_LIBRARY_PATH=f"{LIB}/android:{LIB}:" + os.getenv("LD_LIBRARY_PATH", ""))
SYS_USB = Path("/sys/bus/usb/devices")
PAUSED = RUNTIME / "wake.paused"
OWNER = RUNTIME / "wake.lock"
READY = RUNTIME / "wake.ready"

# adb -T 的输入管道随 USB 断开而关闭。忽略 adbd 发来的 HUP，让头显自己
# 交还物理传感器。即使管道没有及时关闭，收不到心跳也会退出。
DEVICE_SCRIPT = r"""
[ "$(getprop ro.product.device)" = eureka ] || exit 2
trap '' HUP PIPE
power_action() {
    am broadcast -a "com.oculus.vrpowermanager.$1" 2>/dev/null | grep -q 'Broadcast completed'
}
restore() {
    power_action automation_disable || power_action automation_disable || exit 3
}
trap restore EXIT
power_action prox_close || exit 1
input keyevent KEYCODE_WAKEUP || exit 1
echo ready
while IFS= read -r -t 10 msg && [ "$msg" = keep ]; do :; done
"""


def query(*args):
    return subprocess.check_output(
        [ADB, "-d", *args], env=ENV, stderr=subprocess.DEVNULL, timeout=2, text=True
    ).strip()


def connection():
    # 同一条线上的 ADB 重启、超时不能解除「退出 VR」。仅 USB 重新枚举才换编号。
    port = query("get-devpath")
    if not re.fullmatch(r"usb:\d+-\d+(?:\.\d+)*", port):
        return None
    dev = SYS_USB / port[4:] / "devnum"
    return f"{port}-{dev.read_text().strip()}-{dev.stat().st_ctime_ns}"


def read_marker(path):
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        return ""


def hold(token):
    with OWNER.open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        if read_marker(PAUSED) == token or connection() != token:
            return
        lock.seek(0)
        lock.truncate()
        lock.write(token)
        lock.flush()
        READY.unlink(missing_ok=True)
        with subprocess.Popen(
            [ADB, "-d", "shell", "-T", DEVICE_SCRIPT], env=ENV,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        ) as proc:
            try:
                if select.select([proc.stdout], [], [], 5)[0] and proc.stdout.readline().strip() == b"ready":
                    READY.write_text(token)
                    while read_marker(PAUSED) != token and proc.poll() is None:
                        proc.stdin.write(b"keep\n")
                        proc.stdin.flush()
                        time.sleep(0.5)
            except BrokenPipeError:
                pass
            finally:
                READY.unlink(missing_ok=True)
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                if proc.returncode:
                    print("Quest 免佩戴进程已断开或命令失败，未确认传感器恢复。", file=sys.stderr)


def ensure(start=False):
    token = connection()
    if not token:
        return "未确认"
    if read_marker(PAUSED) == token and not start:
        return "Quest 3 已退出 VR，正常休眠"
    if read_marker(READY) == token:
        return "Quest 3 在线，已请求免佩戴"
    if query("shell", "getprop", "ro.product.device") != "eureka":
        return "未确认"
    if start:
        PAUSED.unlink(missing_ok=True)
    # 独立于启动终端，不能继承现场操作锁。插线监听与手动进入共用一个 owner。
    with OWNER.open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "Quest 3 在线，正在切换佩戴感应"
    with (RUNTIME / "wake.log").open("w") as log:
        subprocess.Popen(
            [sys.executable, __file__, "hold", token], start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
        )
    return "Quest 3 在线，正在请求免佩戴"


def stop():
    try:
        token = connection()
    except (OSError, subprocess.SubprocessError):
        token = None
    token = token or read_marker(OWNER)
    if not token:
        return
    PAUSED.write_text(token)
    # 等头显侧执行完退出钩子，再向操作者报告。
    with OWNER.open("a+") as lock:
        for _ in range(60):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                time.sleep(0.1)
        raise TimeoutError("等待头显恢复佩戴感应超时")


if __name__ == "__main__":
    try:
        if sys.argv[1] == "hold":
            hold(sys.argv[2])
        elif sys.argv[1] == "start":
            print(ensure(start=True))
        elif sys.argv[1] == "stop":
            stop()
        else:
            raise SystemExit(2)
    except (OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Quest 佩戴感应操作未确认：{exc}")
