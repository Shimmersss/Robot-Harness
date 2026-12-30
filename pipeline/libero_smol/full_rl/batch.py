"""Colab 内核上的串行训练与分阶段归档。支持从已完成的阶段继续。"""

from pathlib import Path
import json
import os
import subprocess
import tarfile
import time
import traceback

if __package__:
    from . import vault
else:
    import vault

# 每个分支先封存权重，再用新进程重新装载并评测。评测数据没有回流到训练。
ORDER = ["full", "probe", "experience", "value", "test_full"]
for scope in ("head", "lora", "full"):
    for alg in ("recap", "ppo"):
        arm = f"{alg}_{scope}"
        ORDER += [arm, "test_" + arm]
ORDER += ["head", "test_head"]


def note(**fields):
    row = dict(epoch=time.time(), **fields)
    print(json.dumps(row, ensure_ascii=False), flush=True)
    with Path("history.jsonl").open("a") as f:
        print(json.dumps(row, allow_nan=False), file=f)
    try:
        vault.stage(Path("history.jsonl"), Path("vault/history.jsonl"))
    except OSError:
        print("进度文件待补传", flush=True)


def persist(stage):
    root = Path("results") / stage
    folder = Path("saved")
    folder.mkdir(exist_ok=True)
    package = folder / (stage + ".tar")
    weight = root / "policy.safetensors"
    hashes = {}
    with tarfile.open(package.with_suffix(".tmp"), "w") as tf:
        for path in sorted(root.rglob("*")):
            if path.is_file() and path != weight and path.name not in vault.EXCLUDE:
                hashes[str(path)] = vault.digest(path)
                tf.add(path, str(path), recursive=False)
    package.with_suffix(".tmp").replace(package)
    if weight.exists():
        hashes[str(weight)] = vault.stage(weight, Path("vault") / weight)
        if (
            hashes[str(weight)]
            != json.loads((root / "weights.json").read_text())["sha256"]
        ):
            raise IOError("归档权重不匹配")
    proof = folder / (stage + ".json")
    proof.write_text(
        json.dumps(
            dict(
                stage=stage,
                hashes=hashes,
                sha256=vault.stage(package, Path("vault") / package),
                bytes=package.stat().st_size,
            ),
            indent=2,
        )
    )
    vault.stage(proof, Path("vault") / proof)
    proof.with_suffix(".ok").write_text("verified\n")


def wait_full():
    while not Path("sft.exit").is_file():
        time.sleep(15)
    if int(Path("sft.exit").read_text()) != 0:
        raise RuntimeError("初始全量训练异常退出")
    if not Path("results/full/weights.json").exists():
        raise RuntimeError("全量微调权重缺失")


def run(stage):
    started = time.time()
    root = Path("results") / stage
    done = root / ("weights.json" if stage in ("head", "full") else "completed.json")
    note(stage=stage, state="start")
    if stage == "full":
        wait_full()
    elif not done.is_file():
        if root.exists() and not (stage == "experience" or stage.startswith("test_")):
            archive = Path("attempts") / (stage + "-" + str(int(time.time())))
            archive.parent.mkdir(exist_ok=True)
            root.rename(archive)
        args = (
            ["sft.py", "--mode", "head", "--micro", "3"]
            if stage == "head"
            else ["experiment.py", stage]
        )
        with Path("jobs", stage + ".log").open("a") as f:
            subprocess.run(
                ["env/bin/python", "-Bu", *args],
                check=True,
                stdout=f,
                stderr=subprocess.STDOUT,
            )
    if not done.is_file():
        raise RuntimeError("任务结束标志缺失")
    note(stage=stage, state="computed", elapsed=round(time.time() - started, 1))
    for attempt in range(3):
        try:
            persist(stage)
            break
        except OSError:
            if attempt == 2:
                raise
            time.sleep(15)
    note(stage=stage, state="saved", elapsed=round(time.time() - started, 1))


def main():
    Path("jobs").mkdir(exist_ok=True)
    if not Path("vault/input/SHA256SUMS").is_file() or not os.path.ismount(
        "/content/drive"
    ):
        raise RuntimeError("数据归档需要本轮 Drive 挂载")
    if not Path("camera.exit").exists() or int(Path("camera.exit").read_text()) != 0:
        raise ValueError("未通过相机等价测试")
    note(queue=ORDER, state="ready")
    for stage in ORDER:
        if Path("saved", stage + ".ok").is_file():
            continue
        try:
            run(stage)
        except Exception as exc:
            note(stage=stage, state="failed", error=type(exc).__name__)
            traceback.print_exc()
            raise
    note(state="done")


if __name__ == "__main__":
    main()
