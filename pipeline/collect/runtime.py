"""子进程用的解释器和任务目录。导入、标注、导出都放到单独进程，不占用训练台。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time

ROOT = Path(__file__).resolve().parents[2]
NEEDS = {
    "watch": ("PIL",),
    "label": ("PIL",),
    "import": ("rosbags",),
    "export": ("lerobot", "rosbags", "av", "PIL", "pyarrow"),
}
HINTS = {
    "watch": "缺少 Pillow。安装：uv pip install --python .venv/bin/python pillow",
    "label": "缺少 Pillow。安装：uv pip install --python .venv/bin/python pillow",
    "import": "缺少 rosbags。安装：uv pip install --python .venv/bin/python -r web/requirements.txt",
    "export": "缺少导出依赖。按 web/README.md 的「导出 LeRobot v3 和 GR00T v2.1」安装。",
}
CHECK = "import sys; from importlib.util import find_spec; sys.exit(any(find_spec(m) is None for m in sys.argv[1:]))"
_FOUND = {}


def candidates():
    chosen = os.environ.get("KUAVO_COLLECT_PYTHON")
    paths = [chosen] if chosen else []
    paths += [sys.executable, ROOT / ".venv/bin/python", ROOT / ".venv/harness-collection/bin/python"]
    return [str(path) for path in paths if Path(path).is_file()]


def find_python(purpose):
    """找一个装齐依赖的解释器。找不到时返回 None，不缓存，装好后马上能用。"""
    if purpose in _FOUND and Path(_FOUND[purpose]).is_file():
        return _FOUND[purpose]
    for path in candidates():
        try:
            result = subprocess.run([path, "-c", CHECK, *NEEDS[purpose]], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0:
            _FOUND[purpose] = path
            return path
    return None


def require_python(purpose):
    path = find_python(purpose)
    if path is None:
        raise ValueError(HINTS[purpose])
    return path


def write_json(path, value):
    """先写临时文件再替换，读的一方不会看到半截内容。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".write-", delete=False) as stream:
        pending = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=1)
            stream.flush()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def spawn(purpose, module, folder, config, *, low_priority=True):
    """启动后台任务。配置经标准输入传入，连接信息和密钥不出现在命令行里。"""
    python = require_python(purpose)
    folder.mkdir(parents=True, exist_ok=True)
    nice = ["nice", "-n", "10"] if low_priority and shutil.which("nice") else []
    with (folder / "log.txt").open("ab") as log:
        process = subprocess.Popen(
            [*nice, python, "-u", "-m", module, str(folder)], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=log, stderr=log, start_new_session=True,
        )
    try:
        process.stdin.write(json.dumps(config, ensure_ascii=False).encode("utf-8"))
        process.stdin.close()
    except OSError:
        pass
    return process


def alive(pid, folder):
    """进程号可能被系统复用，再核对命令行里有没有这个任务目录。"""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        found = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "stat=,command="], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return True  # 查不到时按仍在运行处理，避免重复启动
    line = found.stdout.strip()
    return bool(line) and not line.startswith("Z") and Path(folder).name in line


class Job:
    """后台任务的进度，供网页读取。"""

    def __init__(self, folder, **fields):
        self.path = Path(folder) / "job.json"
        self.data = {"id": Path(folder).name, "pid": os.getpid(), "status": "running", "started": time.time(), **fields}
        self.save()

    def update(self, **fields):
        self.data.update(fields)
        self.save()

    def save(self):
        self.data["updated"] = time.time()
        write_json(self.path, self.data)
