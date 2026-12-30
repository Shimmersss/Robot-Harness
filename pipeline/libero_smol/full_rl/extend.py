"""在当前批处理之后串行追加同一项目的 RECAP 对照。沿用单实例与既有释放逻辑。"""

import json
import os
from pathlib import Path
import time

if __package__:
    from . import batch, calibration, vault
else:
    import batch
    import calibration
    import vault


def prepare():
    if (
        not os.path.ismount("/content/drive")
        or not Path("vault/input/SHA256SUMS").exists()
    ):
        raise RuntimeError("尚未连接本轮存储")
    if not Path("saved/value.ok").is_file():
        raise ValueError("尚未完成共享价值估计")
    root = Path("results")
    if not Path("saved/calibration.ok").is_file():
        start = time.monotonic()
        calibration.prepare(root)
        calibration.verify(root)
        (root / "calibration/completed.json").write_text(
            json.dumps(dict(stage="calibration", elapsed=time.monotonic() - start))
        )
        batch.persist("calibration")
    verified = calibration.verify(root)
    path = Path("additional.json")
    if not path.is_file():
        path.write_text(
            json.dumps(
                dict(
                    registered=time.time(),
                    queue=calibration.QUEUE,
                    parameters=verified,
                    shared_seeds=True,
                    shared_initials=True,
                ),
                indent=2,
            )
        )
    vault.stage(path, Path("vault") / path)
    print("增补计划已核验，等待主实验完成", flush=True)


def main():
    prepare()
    marker = Path("batch.exit")
    first = Path("primary.exit")
    if not first.exists():
        while not marker.exists() or not marker.read_text().strip():
            time.sleep(4)
        if int(marker.read_text()) != 0 or not all(
            Path("saved", stage + ".ok").is_file() for stage in batch.ORDER
        ):
            raise RuntimeError("主实验未正常完成")
        marker.replace(first)
    elif marker.exists():
        if int(marker.read_text()) == 0:
            return
        marker.replace(Path("extension-failed-" + str(int(time.time())) + ".exit"))
    rc = 1
    stage = "calibration"
    try:
        batch.note(queue=calibration.QUEUE, state="additional")
        for stage in calibration.QUEUE[1:]:
            if not Path("saved", stage + ".ok").is_file():
                batch.run(stage)
        batch.note(state="done", included="additional")
        rc = 0
    except Exception as e:
        batch.note(
            stage=stage, state="failed", error=type(e).__name__, included="additional"
        )
        raise
    finally:
        tmp = marker.with_suffix(".pending")
        tmp.write_text(str(rc) + "\n")
        tmp.replace(marker)


if __name__ == "__main__":
    main()
