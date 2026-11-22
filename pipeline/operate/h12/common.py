"""Shared local files for the H12 capture service (Python 3.8 on the robot)."""

import json
import os
import tempfile
import time
from pathlib import Path

OPERATE = Path(__file__).resolve().parents[1]
ROOT = OPERATE.parent
RUN = ROOT / ".h12-capture"
CONFIG = OPERATE / "h12_capture.json"


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def write_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def recent(data, limit):
    return isinstance(data, dict) and 0 <= time.time() - data.get("time", 0) <= limit


def outcome(action, ok, message):
    data = dict(time=time.time(), action=action, ok=ok, message=message[-1200:])
    write_json(RUN / "result.json", data)
    print(data["message"], flush=True)
