"""用记录的执行动作重放成功回合。额外一秒由脚本保持，不改变模型的原分数。"""
import argparse
import json
from pathlib import Path

from pipeline.libero_smol.verify import replay
if __package__:
    from .score import Perturb, scene, setup
else:
    from score import Perturb, scene, setup


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--groups", default="ABCDE")
    cli.add_argument("--root", type=Path, default=Path("score"))
    args = cli.parse_args()
    env, states = setup()
    try:
        for group in args.groups:
            folder = args.root/group
            results = []
            for test in ("original", "shift", "lag"):
                report = json.loads((folder/test/"summary.json").read_text())
                assert report["completed"] == len(report["indices"])
                for row in report["episodes"]:
                    if not row["success"]:
                        continue
                    i = row["index"]
                    path = folder/test/f"ep_{i:03d}"
                    steps = json.loads((path/"trace.json").read_text())["steps"]
                    applied = json.loads((path/"applied.json").read_text())
                    actions = [dict(s, action=a) for s, a in zip(steps, applied, strict=True)]
                    proxy = Perturb(env, False)  # 记录中已含扰动，重放时不重复施加。
                    result = replay(proxy, scene(env, states[i], row["offsets"]), actions)
                    result.update(test=test, index=i, initial_match=proxy.fingerprint == row["initial_hash"])
                    print(group, test, i, result["initial_match"], result["success_flags_match"],
                          result["max_object_error_m"], result["last_gripper_direction"],
                          result["extra"] and result["extra"]["stable_last_10"], flush=True)
                    results.append(result)
            with (folder/"recheck.json").open("x") as f:
                json.dump(results, f, allow_nan=False)
    finally:
        env.close()


if __name__ == "__main__":
    main()

