"""把每一阶段的权重和证据按文件校验保存到本次私有 Drive 目录。"""

from pathlib import Path
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = Path("vault")
EXCLUDE = {"images.u8", "arrays.npz", "prepared.json", "buffer.npz"}


def digest(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage(source, dest):
    fingerprint = digest(source)
    if (
        dest.exists()
        and dest.stat().st_size == source.stat().st_size
        and digest(dest) == fingerprint
    ):
        return fingerprint
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=dest.parent, suffix=".partial", delete=False
    ) as f:
        tmp = Path(f.name)
        try:
            with source.open("rb") as src:
                shutil.copyfileobj(src, f, 8 << 20)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        if digest(tmp) != fingerprint:
            raise IOError(f"云端摘要不相符 {source.name}")
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return fingerprint


def copy_phase(phase):
    if (
        not os.path.ismount("/content/drive")
        or not (ROOT / "input/SHA256SUMS").is_file()
    ):
        raise RuntimeError("Drive 挂载未就绪")
    paths = Path("results") / phase
    if not paths.is_dir():
        raise ValueError(f"缺少阶段 {phase}")
    hashes = {}
    for f in sorted(paths.rglob("*")):
        if f.is_file() and f.name not in EXCLUDE and not f.name.endswith(".tmp"):
            hashes[str(f)] = stage(f, ROOT / f)
    certificate = Path("saved") / (phase.replace("/", "-") + ".json")
    certificate.parent.mkdir(exist_ok=True)
    certificate.write_text(json.dumps(dict(saved=time.time(), hashes=hashes), indent=2))
    stage(certificate, ROOT / certificate)
    print("云盘复核", phase, len(hashes), flush=True)


if __name__ == "__main__":
    for phase in sys.argv[1:]:
        copy_phase(phase)
