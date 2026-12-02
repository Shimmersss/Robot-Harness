"""Arbitrate local H12 and console requests. File locks are released by the OS."""

import fcntl
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager, nullcontext

from common import CONFIG, OPERATE, RUN, outcome, read_json, recent

SCRIPT = str(OPERATE / "quest_session.sh")
ENV = dict(os.environ, KUAVO_CAPTURE_WORKER="1")


@contextmanager
def lock(name, shared=False, wait=False):
    RUN.mkdir(mode=0o700, exist_ok=True)
    with (RUN / name).open("a") as stream:
        flags = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(stream, flags if wait else flags | fcntl.LOCK_NB)
        yield


def stopping():
    try:
        with lock("stop.lock", shared=True):
            return False
    except BlockingIOError:
        return True


def allowed(action):
    config = read_json(CONFIG)
    if not config.get("enable_actions"):
        raise ValueError("按键处于只记录模式")
    data = read_json(RUN / "state.json")
    if action == "record-stop":
        if data.get("record") not in ("录制中", "启动或保存中"):
            raise ValueError("没有待结束的项目录制")
        return
    if (RUN / "estop").exists():
        raise ValueError("快速急停锁定中，请在 E中F左 或 E左F中 单独长按 D 键 1.1 秒解除")
    if not recent(data, 1.5) or not data.get("eligible"):
        raise ValueError("原厂站立、H12 通道或订阅者未确认")
    if action == "start-vr" and data["vr_present"]:
        raise ValueError("VR 会话已存在")
    if action == "record-start" and not data["vr_ready"]:
        raise ValueError("未确认项目 VR 和新输入")


def run(args, cancel=False):
    import tempfile

    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(
            [SCRIPT, *args],
            env=ENV,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        offset = 0
        while proc.poll() is None:
            chunk = os.pread(log.fileno(), 65536, offset)
            if chunk:
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
                offset += len(chunk)
            if cancel and stopping():
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                raise RuntimeError("启动请求已被退出请求取消")
            time.sleep(0.05)
        log.seek(offset)
        sys.stdout.buffer.write(log.read())
        sys.stdout.buffer.flush()
        log.seek(0)
        msg = log.read().decode(errors="replace").strip()
        if proc.returncode:
            raise RuntimeError(msg or "现场命令失败")
        return msg


def dispatch(action, args, h12):
    if action in ("stop-vr", "fault-stop"):
        if h12:
            data = read_json(RUN / "state.json")
            try:
                with lock("starting.lock"):
                    pending = False
            except BlockingIOError:
                pending = True
            if not (data.get("vr_present") or pending):
                raise ValueError("没有可退出的项目会话")
        with lock("stop.owner"), lock("stop.lock", wait=True):
            (RUN / "inhibit").touch()
            print("已登记退出并禁止接管", flush=True)
            # Immediately remove the owned command source, even during a slow save/start.
            failures = []
            try:
                run(["_interrupt-vr"])
            except RuntimeError as exc:
                failures.append(str(exc))
            with lock("operation.lock", wait=True):
                # A concurrent launch may have reached tmux just before cancellation.
                (RUN / "inhibit").touch()
                requests = [["stop-vr"]]
                if action == "stop-vr":
                    requests.append(["record-stop"])
                for request in requests:
                    try:
                        run(request)
                    except RuntimeError as exc:
                        failures.append(str(exc))
            if failures:
                raise RuntimeError("；".join(failures))
            (RUN / "session-request").unlink(missing_ok=True)
            if action == "stop-vr":
                return "项目遥操已退出，录制状态：" + run(["_record-status"])
            return "反馈过期，项目 VR 已停止，请现场确认手臂状态"
    starting = action in ("start", "start-vr")
    with lock("operation.lock"), lock("starting.lock") if starting else nullcontext():
        if h12:
            allowed(action)
            if action in ("start-vr", "record-start"):
                try:
                    gate = subprocess.run(
                        [sys.executable, str(OPERATE / "h12/gate.py")],
                        timeout=2,
                        capture_output=True,
                        text=True,
                    )
                except subprocess.TimeoutExpired:
                    raise ValueError("原厂状态复核超时")
                if gate.returncode:
                    raise ValueError(gate.stderr.strip() or "原厂状态未知")
        with lock("stop.lock", shared=True):
            if action in ("start", "start-vr"):
                (RUN / "inhibit").unlink(missing_ok=True)
                (RUN / "session-request").write_text("h12" if h12 else "console")
        try:
            return run(
                [action, *args], cancel=action in ("start", "start-vr", "record-start")
            )
        except RuntimeError as error:
            if h12 and action == "start-vr" and not stopping():
                (RUN / "inhibit").touch()
                try:
                    run(["stop-vr"])
                except RuntimeError as cleanup_error:
                    raise RuntimeError(
                        str(error) + "；启动失败后的清理也未确认：" + str(cleanup_error)
                    )
                (RUN / "session-request").unlink(missing_ok=True)
            raise


if __name__ == "__main__":
    args = sys.argv[1:]
    h12 = args[:1] == ["--h12"]
    if h12:
        args.pop(0)
    action = args.pop(0)
    if action not in (
        "start",
        "start-vr",
        "stop-vr",
        "record-start",
        "record-stop",
        "fault-stop",
    ):
        sys.exit("未知采集操作")
    try:
        if h12 and not read_json(CONFIG).get("enable_actions"):
            raise ValueError("按键处于只记录模式")
        message = dispatch(action, args, h12)
    except BlockingIOError:
        print("另一项操作正在执行", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, RuntimeError) as error:
        if not stopping() or action in ("stop-vr", "fault-stop"):
            outcome(action, False, str(error))
        sys.exit(1)
    outcome(action, action != "fault-stop", message)
