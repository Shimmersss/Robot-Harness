"""核对数据集内容。远端通过 SSH 使用同一段标准库程序，不安装或持久化脚本。"""

import hashlib
import json
from pathlib import Path
import sys


def files(folder):
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("数据集目录不存在或是符号链接")
    for path in sorted(folder.rglob("*")):
        if path.name == ".DS_Store" or path.name.startswith("._"):
            continue
        if path.is_symlink():
            raise ValueError("数据集包含符号链接，无法逐文件核对：" + str(path.relative_to(folder)))
        if path.is_file():
            yield path


def manifest(folder, cancelled=None):
    rows = {}
    for path in files(folder):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                if cancelled and cancelled():
                    raise InterruptedError("任务已取消")
                digest.update(chunk)
        rows["./" + path.relative_to(folder).as_posix()] = digest.hexdigest()
    return rows


def digest_manifest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def remote_action(command, root, target, staging=None):
    if not root.is_absolute() or root.resolve() != root or target.is_symlink():
        raise ValueError("目标路径不明确，请重新核对训练机存储设置")
    if target.resolve() != target or root not in target.parents:
        raise ValueError("目标超出指定工作目录")
    if command == "inspect":
        return manifest(target) if target.exists() else None
    if command == "publish":
        if not staging or staging.parent != target.parent or staging.is_symlink() or target.exists():
            raise ValueError("目标出现同名数据集，未覆盖")
        (staging / target.name).rename(target)
        staging.rmdir()
        return True
    raise ValueError("无法识别同步操作")


if __name__ == "__main__":
    try:
        print(json.dumps(remote_action(sys.argv[1], *(Path(p) for p in sys.argv[2:]))))
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
