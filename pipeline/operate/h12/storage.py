"""Admission, protected disk reserve and copy-only interrupted bag recovery."""

import argparse
import fcntl
import math
import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from common import CONFIG, ROOT, RUN, outcome, read_json, write_json


def limits():
    config = read_json(CONFIG)
    rate, minutes, reserve = [
        float(config[k])
        for k in ("record_mib_per_second", "record_minutes", "reserve_mib")
    ]
    if not all(math.isfinite(x) and x > 0 for x in (rate, minutes, reserve)):
        raise ValueError("磁盘预算必须为正数")
    return int((rate * 60 * minutes + reserve) * 1048576), int(reserve * 1048576)


def admit():
    bags = ROOT / "bags"
    start, reserve = limits()
    if shutil.disk_usage(bags).free < start:
        raise RuntimeError("磁盘余量不足，开录需要 %.1f GiB" % (start / 2**30))
    return reserve


def record(command):
    bags = ROOT / "bags"
    reserve = admit()
    low = False
    proc = subprocess.Popen(command, start_new_session=True)
    signalled = False

    def stop(*_):
        nonlocal signalled
        if proc.poll() is None and not signalled:
            signalled = True
            try:
                os.killpg(proc.pid, signal.SIGINT)
            except ProcessLookupError:
                pass

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    try:
        while proc.poll() is None:
            if shutil.disk_usage(bags).free <= reserve:
                low = True
                print("低磁盘余量：已请求结束并保存", flush=True)
                stop()
                break
            time.sleep(0.5)
    finally:
        if proc.poll() is None:
            stop()
        returncode = proc.wait()
    if low:
        bag = Path(command[command.index("-O") + 1])
        ok = verify(bag)
        outcome(
            "record-stop",
            ok,
            ("低磁盘余量，已保存：" if ok else "低磁盘余量，保存未确认：") + str(bag),
        )
        return 0 if ok else 1
    return returncode


def verify(path):
    path = Path(path)
    ok = (
        path.is_file()
        and subprocess.run(
            [
                "python3",
                str(ROOT / "record/check_bag.py"),
                "--require-continuous",
                str(path),
            ]
        ).returncode
        == 0
    )
    write_json(RUN / "bag-check.json", dict(file=str(path), ok=ok, time=time.time()))
    return ok


def saved_state(path):
    check = read_json(RUN / "bag-check.json")
    if check.get("file") != str(path):
        return "已落盘待检查"
    return "已保存" if check.get("ok") else "数据检查失败"


def recover(file):
    path = Path(file).resolve(strict=True)
    bags = (ROOT / "bags").resolve()
    if (
        bags not in path.parents
        or not path.name.endswith(".bag.active")
        or not path.is_file()
    ):
        raise ValueError("仅恢复 bags 下的 .bag.active 文件")
    with (bags / ".record.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        busy = subprocess.run(["fuser", str(path)], capture_output=True)
        if busy.returncode != 1 or busy.stderr.strip():
            raise RuntimeError("无法确认原文件无人使用")
        if shutil.disk_usage(bags).free < 3 * path.stat().st_size + limits()[1]:
            raise RuntimeError("恢复副本空间不足")
        dest = Path(tempfile.mkdtemp(prefix="recovery-", dir=bags)) / path.stem
        print("恢复副本：", dest, flush=True)
        shutil.copyfile(path, dest)
        subprocess.run(["rosbag", "reindex", str(dest)], check=True)
        subprocess.run(["rosbag", "info", str(dest)], check=True)
        subprocess.run(
            [
                "python3",
                str(ROOT / "record/check_bag.py"),
                "--require-continuous",
                str(dest),
            ],
            check=True,
        )


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["admit"]:
        admit()
        sys.exit(0)
    if sys.argv[1] == "record":
        sys.exit(record(sys.argv[2:]))
    if len(sys.argv) == 3 and sys.argv[1] == "verify":
        sys.exit(0 if verify(sys.argv[2]) else 1)
    if len(sys.argv) == 3 and sys.argv[1] == "describe":
        print(saved_state(sys.argv[2]) + "：" + sys.argv[2])
        sys.exit(0)
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["recover"])
    parser.add_argument("bag")
    recover(parser.parse_args().bag)
