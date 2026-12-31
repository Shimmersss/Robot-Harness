"""云端计算与录像相互独立。仅接受已落盘的 40 回合包，重启时复用已验收的文件。"""

from pathlib import Path
import json
import time
import subprocess
import sys

from finish_cloud import summary, stage
import protocol as p
import restore


def run():
    Path("study").mkdir(exist_ok=True)
    groups = restore.archived(Path("."))
    for name in list(p.pack_order())[len(groups) :]:
        loc = Path("saved") / (name + ".json")
        while not (Path("vault") / loc).is_file():
            if Path("evaluate.exit").is_file():
                raise RuntimeError("云端评测已停止")
            time.sleep(5)
        p.require(p.digest(loc) == p.digest(Path("vault") / loc), "该批未同步")
        groups.append(name)
        summary(groups)
        plan = Path("entry.py")
        if plan.is_file():
            result = subprocess.run(
                [sys.executable, "-B", str(plan), str(len(groups))], check=False
            )
            print("分析返回", result.returncode, flush=True)
    while not Path("evaluate.exit").is_file():
        time.sleep(3)
    events = [json.loads(v) for v in Path("progress.jsonl").read_text().splitlines()]
    p.require(
        events[-1]["event"] == "done" and events[-1]["trials"] == 1440, "评测未完成"
    )
    p.write(
        "raw-ready.json",
        dict(
            groups=groups,
            episodes=1440,
            hashes={g: p.digest(f"saved/{g}.json") for g in groups},
        ),
    )
    stage("raw-ready.json")
    print("全部原始数据和分数已确认", flush=True)


if __name__ == "__main__":
    run()
