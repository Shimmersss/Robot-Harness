"""每份提交只由其独立监督进程启动、停止、记录结果。HTTP 进程不用保存过的 PID 发信号。"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Thread
import time

ACTIVE = {"queued", "running", "stopping", "preparing"}
ROOT = Path(__file__).resolve().parents[1]


def atomic_json(path, data):
    with NamedTemporaryFile("w", dir=path.parent, prefix=".save-", delete=False, encoding="utf8") as file:
        tmp = Path(file.name)
        try:
            json.dump(data, file, ensure_ascii=False, allow_nan=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def locked(stream):
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def read_job(folder):
    return json.loads((folder / "job.json").read_text(encoding="utf8"))


def refresh_job(folder):
    job = read_job(folder)
    if job["status"] not in ACTIVE:
        return job
    if job.get("supervisor") != 2:
        # 旧版本只记录 PID，无法识别重用的 PID。明确告知操作者实际状态未知。
        return dict(job, status="lost", error="旧版任务缺少执行记录，请核对原进程。未发送停止信号。")
    try:
        with (folder / "owner.lock").open("rb") as file:
            if not locked(file):
                return job
            job = read_job(folder)
            if job["status"] not in ACTIVE:
                return job
    except FileNotFoundError:
        pass
    return dict(job, status="lost", error="监督进程已退出，任务的最终状态未知。请检查日志。")


def start(folder, job, env):
    """提交顺序由独占锁保护。工作进程继承 owner 文件描述符，服务重启不影响队列。"""
    folder.parent.mkdir(parents=True, exist_ok=True)
    with (folder.parent / ".submit.lock").open("ab") as submit:
        fcntl.flock(submit, fcntl.LOCK_EX)
        if job.get("template") == "colab_smol" and job.get("params", {}).get("one_click"):
            # 快捷文件与网页共用此锁。连续双击时直接定位已有任务，避免排入第二次付费训练。
            for saved in folder.parent.glob("*-colab_smol_*/job.json"):
                if saved.parent.is_symlink():
                    continue
                try:
                    previous = refresh_job(saved.parent)
                except (OSError, ValueError, KeyError):
                    continue
                if previous["status"] in ACTIVE and previous.get("params", {}).get("one_click"):
                    return previous
        folder.mkdir()
        with (folder / "owner.lock").open("xb") as owner, (folder / "log.txt").open("wb") as log:
            fcntl.flock(owner, fcntl.LOCK_EX)
            now = time.time()
            job.update(
                status="queued", submitted=now, submitted_ns=time.time_ns(), started=None, supervisor=2
            )
            atomic_json(folder / "job.json", job)
            try:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        str(folder),
                        str(owner.fileno()),
                        json.dumps(job, ensure_ascii=True),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=env,
                    pass_fds=(owner.fileno(),),
                    start_new_session=True,
                )
            except OSError as exc:
                job.update(status="failed", ended=time.time(), error=str(exc))
                atomic_json(folder / "job.json", job)
                return job
            Thread(target=process.wait, daemon=True).start()
    return job


def cancel(folder):
    job = refresh_job(folder)
    if job["status"] not in ACTIVE:
        return job
    (folder / "cancel").touch()
    # 请求不是完成证明。只有拥有子进程的监督进程可以确认退出。
    return dict(job, status="stopping")


def _sequence(job):
    return job.get("submitted_ns", int(job.get("submitted", 0) * 1e9)), job["id"]


def earlier_pending(folder, job):
    for meta in folder.parent.glob("*/job.json"):
        if meta.parent == folder:
            continue
        try:
            other = refresh_job(meta.parent)
            if other["status"] in ACTIVE and _sequence(other) < _sequence(job):
                return True
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            continue
    return False


def _identify_dataset(folder, job):
    if not job.get("dataset_path"):
        return
    from web.dataset_files import manifest, digest_manifest

    files = manifest(Path(job["dataset_path"]), cancelled=(folder / "cancel").exists)
    fingerprint = digest_manifest(files)
    atomic_json(folder / "dataset-manifest.json", {"sha256": fingerprint, "files": files})
    job.update(dataset_sha256=fingerprint, dataset_files=len(files))
    expected = job.get("expected_sha256")
    if expected and expected != fingerprint:
        raise ValueError("数据集内容已变化，请重新核对数据集并提交任务")


def _run(folder, job, slot):
    cancel_file = folder / "cancel"

    def update(**values):
        job.update(values)
        atomic_json(folder / "job.json", job)

    while True:
        if cancel_file.exists():
            return update(status="stopped", ended=time.time())
        if not earlier_pending(folder, job) and locked(slot):
            break
        time.sleep(0.15)
    update(status="preparing", worker_pid=os.getpid())
    try:
        _identify_dataset(folder, job)
    except InterruptedError:
        if not cancel_file.exists():
            raise
    if cancel_file.exists():
        return update(status="stopped", ended=time.time())
    # 持有队列锁直到子进程退出，即使监督进程异常结束也不会提前启动下一份任务。
    proc = subprocess.Popen(
        job["argv"],
        cwd=job["cwd"],
        stdin=subprocess.DEVNULL,
        start_new_session=True,
        pass_fds=(slot.fileno(),),
    )
    update(
        status="running",
        pid=proc.pid,
        started=time.time(),
        command_sha256=hashlib.sha256(json.dumps(job["argv"]).encode()).hexdigest(),
    )
    # Drive 任务需在释放新实例前将最后一次完整断点刷到云盘。
    stop_grace = 180 if job.get("template") == "colab_smol" else 10
    sent = None
    stop_error = False
    while proc.poll() is None:
        if cancel_file.exists() and not stop_error:
            try:
                if sent is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                    sent = time.monotonic()
                    update(status="stopping")
                elif time.monotonic() - sent > stop_grace:
                    os.killpg(proc.pid, signal.SIGKILL)
                    sent = float("inf")
            except ProcessLookupError:
                pass
            except OSError as exc:
                stop_error = True
                update(status="running", error=f"发送停止信号失败，仍在监测进程。{exc}")
        time.sleep(0.1)
    code = proc.wait()
    status = "stopped" if sent is not None else ("finished" if code == 0 else "failed")
    update(status=status, ended=time.time(), returncode=code)


def supervise(folder, owner_fd, job):
    os.set_inheritable(owner_fd, False)
    with (folder.parent / ".execution.lock").open("ab") as slot:
        try:
            _run(folder, job, slot)
        except Exception as exc:
            print(f"任务失败，{exc}", file=sys.stderr, flush=True)
            job.update(status="failed", ended=time.time(), error=str(exc))
            atomic_json(folder / "job.json", job)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    supervise(Path(sys.argv[1]), int(sys.argv[2]), json.loads(sys.argv[3]))
