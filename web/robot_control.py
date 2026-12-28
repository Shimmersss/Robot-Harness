"""网页现场确认后的固定操作，保存本次服务运行期间的执行进度。"""

import os
import selectors
import subprocess
from threading import Lock, Thread
from time import monotonic
from uuid import UUID

from web import robot_ssh

LOCK = Lock()
jobs = {}
active = None
ACTIONS = ("start-controller", "stand", "start-vr", "stop-vr", "record-start", "record-stop")


def status():
    with LOCK:
        return dict(jobs[active]) if active else None


def start(selected, body):
    global active
    action = body.get("action")
    if not isinstance(action, str) or action not in ACTIONS:
        raise ValueError("未知的现场操作")
    if body.get("confirmed") is not True:
        raise ValueError("请先完成网页中的现场确认")
    request = body.get("request_id")
    try:
        UUID(request)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("执行请求编号无效") from None
    remote = robot_ssh.remote_command(action, body.get("quest_ip"), body.get("task"), body.get("headless"))
    args = robot_ssh.ssh_args(selected)
    env = robot_ssh.ssh_env(selected)
    remote = "env KUAVO_SITE_CONFIRMED=" + action + " " + remote
    with LOCK:
        if request in jobs:
            return dict(jobs[request])
        if (active and jobs[active]["state"] == "running"
                and (action != "stop-vr" or jobs[active]["action"] not in ("start-vr", "record-start", "record-stop"))):
            raise ValueError("已有现场操作正在执行，请等待结果")
        while len(jobs) >= 30:
            del jobs[next(iter(jobs))]
        jobs[request] = {
            "id": request, "action": action, "state": "running",
            "output": "", "returncode": None, "target": args[-1],
        }
        active = request
        Thread(target=run, args=(request, [*args, remote], env), daemon=True).start()
        return dict(jobs[request])


def run(request, args, env=None):
    def append(data):
        with LOCK:
            jobs[request]["output"] = (jobs[request]["output"] + data)[-64000:]

    code = None
    try:
        import codecs
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env) as proc:
            try:
                deadline = monotonic() + (300 if jobs[request]["action"] == "stop-vr" else 150)
                with selectors.DefaultSelector() as reader:
                    reader.register(proc.stdout, selectors.EVENT_READ)
                    while True:
                        if monotonic() >= deadline:
                            raise TimeoutError("等待下位机超时，执行结果待确认，请检查机器人状态和现场日志。")
                        if not reader.select(timeout=0.25):
                            continue
                        chunk = os.read(proc.stdout.fileno(), 65536)
                        if not chunk:
                            break
                        append(decoder.decode(chunk))
                append(decoder.decode(b"", final=True))
                code = proc.wait(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
    except (OSError, subprocess.SubprocessError) as exc:
        append("\n" + str(exc))
    with LOCK:
        state = "unknown" if code is None or code == 255 else "succeeded" if code == 0 else "failed"
        jobs[request].update(state=state, returncode=code)
