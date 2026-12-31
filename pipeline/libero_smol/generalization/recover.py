"""核对上一轮已授权的 Drive 档案，只复制本轮推理所需的检查点与统计量。"""

from pathlib import Path
import json
import os
import tarfile
from vault import digest, stage


def recover():
    if not os.path.ismount("/content/drive"):
        raise RuntimeError("未挂载 Drive")
    base = Path("/content/drive/MyDrive/KuavoTraining/LIBERO-SmolVLA/experiments")
    data = json.loads(Path("inputs/protocol.json").read_text())
    src = base / data["archive"]
    dst = base / data["review"]
    if src == dst or not (src / "input/SHA256SUMS").is_file():
        raise ValueError("旧目录或新目录不匹配")
    dst.mkdir(exist_ok=True)
    if (dst / "inputs/protocol.json").exists() and digest(
        dst / "inputs/protocol.json"
    ) != digest(Path("inputs/protocol.json")):
        raise ValueError("该批次目录已有不同方案")
    if not Path("vault").is_symlink():
        Path("vault").symlink_to(dst, target_is_directory=True)
    if Path("vault").resolve() != dst.resolve():
        raise ValueError("本次归档目录不符")
    for path in Path("inputs").iterdir():
        if path.is_file():
            stage(path, dst / path)
    for key, expected in data["required"].items():
        if (
            Path(key).is_absolute()
            or ".." in Path(key).parts
            or Path(key).parts[0] != "results"
        ):
            raise ValueError("检查点相对路径错误")
        target = Path(key)
        if not target.is_file() or digest(target) != expected:
            if (src / key).is_file():
                stage(src / key, target)
            elif target.suffix == ".json":
                archive = src / "saved" / (target.parts[1] + ".tar")
                with tarfile.open(archive) as tf:
                    entry = tf.getmember(key)
                    if not entry.isfile() or entry.size > (1 << 20):
                        raise ValueError("模型描述文件异常")
                    target.parent.mkdir(exist_ok=True, parents=True)
                    target.write_bytes(tf.extractfile(entry).read())
            if not target.is_file() or digest(target) != expected:
                raise ValueError("已训练权重或标准化统计与留存摘要不符")
        print("已恢复", key, target.stat().st_size, flush=True)
    Path("weights-ready.json").write_text(json.dumps(data["required"], indent=1))
    stage(Path("weights-ready.json"), dst / "weights-ready.json")


if __name__ == "__main__":
    recover()
