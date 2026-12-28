"""训练台本地存储配置和切换，保持写入期间的路径一致。"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from web import collect, job_runner, training_remote
from web.jobs import BadRequest, list_jobs

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
STORAGE_LOCK = Lock()
STORAGE_SETTINGS = WEB / "storage.local.json"
STORAGE_WRITERS = 0


def load_config():
    cfg = json.loads((WEB / "commands.json").read_text(encoding="utf-8"))
    try:
        stored = json.loads(STORAGE_SETTINGS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        stored = {}
    for key in ("datasets_root", "runs_root"):
        if key in stored:
            cfg[key] = stored[key]
    cfg["datasets_path"] = (ROOT / cfg.get("datasets_root", "datasets")).resolve()
    cfg["runs_path"] = (ROOT / cfg.get("runs_root", "runs")).resolve()
    cfg["bags_path"] = Path(os.environ.get("KUAVO_BAGS_DIR", "~/Downloads/kuavo-bags")).expanduser().resolve()
    cfg["episodes_path"] = cfg["datasets_path"] / "raw-episodes"
    cfg["nvidia_converter"] = (
        Path(
            os.environ.get(
                "KUAVO_NVIDIA_CONVERTER",
                ROOT / ".venv" / "kuavo-upstream" / "convert_v3_to_v2.py",
            )
        )
        .expanduser()
        .resolve()
    )
    return cfg


@contextmanager
def storage_write():
    global STORAGE_WRITERS
    with STORAGE_LOCK:
        cfg = load_config()
        STORAGE_WRITERS += 1
    try:
        yield cfg
    finally:
        with STORAGE_LOCK:
            STORAGE_WRITERS -= 1


def save_storage(body):
    with STORAGE_LOCK:
        cfg = load_config()
        if STORAGE_WRITERS or collect.busy(cfg) or any(job["status"] in job_runner.ACTIVE for job in list_jobs(cfg)):
            raise BadRequest("请等本地训练、采集、导出或录制导入结束后再切换目录。")
        defaults = json.loads((WEB / "commands.json").read_text(encoding="utf-8"))
        roots = {}
        reset = body.get("reset") is True
        for key, fallback, label in (
            ("datasets_root", "datasets", "数据集"),
            ("runs_root", "runs", "训练输出"),
        ):
            value = defaults.get(key, fallback) if reset else body.get(key)
            if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
                raise BadRequest(f"请输入有效的{label}目录。")
            try:
                path = (ROOT / Path(value.strip()).expanduser()).resolve()
                path.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=path, prefix=".kuavo-write-check-"):
                    pass
            except (OSError, RuntimeError, ValueError) as exc:
                raise BadRequest(f"{label}目录不可用：{exc}") from exc
            roots[key] = str(path)
        if reset:
            STORAGE_SETTINGS.unlink(missing_ok=True)
        else:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=WEB, prefix=".storage-", delete=False
            ) as file:
                pending = Path(file.name)
                try:
                    json.dump(roots, file, ensure_ascii=False, indent=2)
                    file.flush()
                    pending.replace(STORAGE_SETTINGS)
                finally:
                    pending.unlink(missing_ok=True)
        training_remote.forget_sync()
        return {"datasets_path": roots["datasets_root"], "runs_path": roots["runs_root"]}
