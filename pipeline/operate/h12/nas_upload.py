"""Background sequential SMB uploader for recorded bags. Credentials stay in a local 0600 file."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

from common import OPERATE

NAS_CONFIG = OPERATE / "h12_nas.local.json"
CHUNK_SIZE = 1024 * 1024


def load_nas_config(path=None):
    cfg_path = Path(path) if path is not None else NAS_CONFIG
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    host = str(data.get("host", "")).strip()
    share = str(data.get("share", "")).strip().strip("/\\")
    user = str(data.get("user", "")).strip()
    password = str(data.get("password", ""))
    if not host or not share or not user:
        return None
    try:
        port = int(data.get("port", 445))
    except (TypeError, ValueError):
        return None
    if not (1 <= port <= 65535):
        return None
    remote_dir = str(data.get("remote_dir", "")).strip().strip("/\\")
    return {
        "host": host,
        "port": port,
        "share": share,
        "remote_dir": remote_dir,
        "user": user,
        "password": password,
    }


def _scrub(text, cfg):
    out = str(text or "")
    secret = cfg.get("password") if isinstance(cfg, dict) else ""
    if secret:
        out = out.replace(secret, "***")
    return out.strip()


def _upload_with_smbprotocol(local_path, rel_path, cfg, on_progress):
    import smbclient

    task, filename = Path(rel_path).parts
    host = cfg["host"]
    port = cfg["port"]
    share = cfg["share"]
    base_parts = [p for p in cfg["remote_dir"].replace("\\", "/").split("/") if p]
    dir_parts = base_parts + [task]

    smbclient.register_session(
        host,
        username=cfg["user"],
        password=cfg["password"],
        port=port,
        connection_timeout=15,
    )
    kw = dict(port=port, username=cfg["user"], password=cfg["password"], connection_timeout=15)
    prefix = "\\\\%s\\%s" % (host, share)
    cur = prefix
    for part in dir_parts:
        cur = cur + "\\" + part
        try:
            smbclient.mkdir(cur, **kw)
        except OSError:
            pass

    remote_tmp = cur + "\\" + filename + ".part"
    remote_final = cur + "\\" + filename
    total = local_path.stat().st_size
    sent = 0
    on_progress(sent, total)
    try:
        with local_path.open("rb") as src, smbclient.open_file(
            remote_tmp, mode="wb", **kw
        ) as dst:
            while True:
                buf = src.read(CHUNK_SIZE)
                if not buf:
                    break
                dst.write(buf)
                sent += len(buf)
                on_progress(sent, total)
        remote_stat = smbclient.stat(remote_tmp, **kw)
        if remote_stat.st_size != total:
            raise RuntimeError(
                "远端文件大小不一致（本地 %d / 远端 %d）" % (total, remote_stat.st_size)
            )
        try:
            smbclient.remove(remote_final, **kw)
        except OSError:
            pass
        smbclient.rename(remote_tmp, remote_final, **kw)
    except Exception:
        try:
            smbclient.remove(remote_tmp, **kw)
        except OSError:
            pass
        raise


def _upload_with_smbclient_cli(local_path, rel_path, cfg, on_progress):
    cli = shutil.which("smbclient")
    if not cli:
        raise RuntimeError(
            "下位机缺少 SMB 上传组件，请安装 smbclient 或 Python smbprotocol"
        )
    task, filename = Path(rel_path).parts
    base_parts = [p for p in cfg["remote_dir"].replace("\\", "/").split("/") if p]
    dir_parts = base_parts + [task]
    total = local_path.stat().st_size
    on_progress(0, total)

    fd, auth_path = tempfile.mkstemp(prefix="kuavo-nas-", suffix=".auth")
    try:
        os.chmod(auth_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("username = %s\npassword = %s\n" % (cfg["user"], cfg["password"]))
        service = "//%s/%s" % (cfg["host"], cfg["share"])

        # Ensure remote directory tree exists step by step (ignore already-exists).
        cur = ""
        for part in dir_parts:
            cur = (cur + "/" + part) if cur else part
            subprocess.run(
                [cli, service, "-p", str(cfg["port"]), "-A", auth_path, "-c", 'mkdir "%s"' % cur],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=20,
            )

        remote_tmp = (cur + "/" + filename + ".part") if cur else (filename + ".part")
        remote_final = (cur + "/" + filename) if cur else filename
        put_res = subprocess.run(
            [
                cli,
                service,
                "-p",
                str(cfg["port"]),
                "-A",
                auth_path,
                "-c",
                'put "%s" "%s"' % (str(local_path), remote_tmp),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=1800,
        )
        if put_res.returncode != 0:
            msg = _scrub(put_res.stdout.decode(errors="replace"), cfg)
            raise RuntimeError(msg or "smbclient 上传失败")
        # Remove existing target if present, then rename .part -> .bag.
        subprocess.run(
            [cli, service, "-p", str(cfg["port"]), "-A", auth_path, "-c", 'del "%s"' % remote_final],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=20,
        )
        ren_res = subprocess.run(
            [
                cli,
                service,
                "-p",
                str(cfg["port"]),
                "-A",
                auth_path,
                "-c",
                'rename "%s" "%s"' % (remote_tmp, remote_final),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=30,
        )
        if ren_res.returncode != 0:
            msg = _scrub(ren_res.stdout.decode(errors="replace"), cfg)
            raise RuntimeError(msg or "smbclient 重命名失败")
        on_progress(total, total)
    finally:
        try:
            os.unlink(auth_path)
        except OSError:
            pass


def upload_file_to_nas(local_path, rel_path, cfg, on_progress):
    try:
        import smbclient  # noqa: F401
        has_py_smb = True
    except ImportError:
        has_py_smb = False
    if has_py_smb:
        _upload_with_smbprotocol(local_path, rel_path, cfg, on_progress)
    else:
        _upload_with_smbclient_cli(local_path, rel_path, cfg, on_progress)


class NasUploader:
    """Single-worker background upload queue so camera preview and robot control stay responsive."""

    def __init__(self, resolve_fn, config_path=None, transport=None):
        self.resolve_fn = resolve_fn
        self.config_path = config_path
        self.transport = transport or upload_file_to_nas
        self.lock = threading.Lock()
        self.queue = []
        self.current = None
        self.done = {}
        self.errors = {}
        self.worker = None

    def _cfg(self):
        return load_nas_config(self.config_path)

    def status(self):
        cfg = self._cfg()
        target = ""
        if cfg:
            target = (
                "%s/%s" % (cfg["share"], cfg["remote_dir"])
                if cfg["remote_dir"]
                else cfg["share"]
            )
        with self.lock:
            return {
                "configured": cfg is not None,
                "target": target,
                "running": self.current is not None,
                "current": dict(self.current) if self.current else None,
                "queue": list(self.queue),
                "done": dict(self.done),
                "errors": dict(self.errors),
            }

    def enqueue(self, rel_paths):
        cfg = self._cfg()
        if cfg is None:
            raise ValueError("NAS 未配置，请先在下位机配置 h12_nas.local.json")
        if not isinstance(rel_paths, list) or not rel_paths:
            raise ValueError("请先选择至少一个要上传的 bag 文件")
        if len(rel_paths) > 50:
            raise ValueError("单次最多选择 50 个文件")
        validated = []
        for raw in rel_paths:
            rel, _resolved = self.resolve_fn(raw)
            if rel not in validated:
                validated.append(rel)
        added = []
        with self.lock:
            cur_path = self.current["path"] if self.current else None
            for rel in validated:
                if rel == cur_path or rel in self.queue:
                    continue
                self.errors.pop(rel, None)
                self.queue.append(rel)
                added.append(rel)
            if self.worker is None or not self.worker.is_alive():
                self.worker = threading.Thread(target=self._run, daemon=True)
                self.worker.start()
        out = self.status()
        out["added"] = added
        return out

    def _run(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.current = None
                    return
                rel = self.queue.pop(0)
                self.current = {
                    "path": rel,
                    "sent": 0,
                    "total": 0,
                    "percent": 0,
                }
            cfg = self._cfg()
            if cfg is None:
                with self.lock:
                    self.errors[rel] = "NAS 配置已失效"
                    self.current = None
                continue

            def on_progress(sent, total):
                pct = int(sent * 100 / total) if total > 0 else 100
                with self.lock:
                    if self.current and self.current["path"] == rel:
                        self.current["sent"] = sent
                        self.current["total"] = total
                        self.current["percent"] = min(100, max(0, pct))

            try:
                _rel, local_path = self.resolve_fn(rel)
                self.transport(local_path, rel, cfg, on_progress)
                with self.lock:
                    self.done[rel] = time.time()
                    self.errors.pop(rel, None)
            except Exception as exc:
                msg = _scrub(exc, cfg) or "上传失败"
                with self.lock:
                    self.errors[rel] = msg[:240]
            finally:
                with self.lock:
                    if self.current and self.current["path"] == rel:
                        self.current = None
