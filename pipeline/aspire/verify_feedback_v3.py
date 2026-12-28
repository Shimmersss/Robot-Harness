"""在本机 MuJoCo 复测固定 14 个方块入盒场景，输出两组配对记录和失败清单。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from pipeline.aspire.feedback_params_v3 import DEFAULT_PARAMS, DISTURBANCES
from pipeline.aspire.paired_v3 import HAND_XML, PROJECT, ROBOT_XML, pair_stats, write_json


DEFAULT_OUTPUT = PROJECT / "runs/aspire/v3/verification/feedback"


def verify(output: Path, *, max_attempts: int = 2) -> dict:
    if max_attempts < 1:
        raise ValueError("尝试次数须大于 0")
    if sys.platform.startswith("linux"):
        os.environ.setdefault("MUJOCO_GL", "egl")
        os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
    import mujoco
    import numpy as np
    from pipeline.aspire.feedback_v3 import run_episode
    from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, SCENES

    if not (ROBOT_XML.is_file() and HAND_XML.is_file()):
        raise FileNotFoundError("请按 README 准备本机 Kuavo v45、v49 模型资产")
    output.mkdir(parents=True, exist_ok=True)
    files = ["episodes.jsonl", "diagnostics.json", "summary.json", "reproduce.md"]
    if any((output / file).exists() for file in files):
        raise FileExistsError("目录已包含验收证据，请用 --output 指定新目录")
    source_files = ("feedback_v3.py", "feedback_rgbd_v3.py", "feedback_params_v3.py",
                    "kuavo_box_env.py", "qiangnao_mapping.py", "verify_feedback_v3.py")
    versions = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                for name in source_files}
    rows, issues = [], []
    with (output / "episodes.jsonl").open("x", encoding="utf-8") as stream:
        for split in ("development", "held_out", "hard_eval"):
            for case in SCENES[split]:
                env = KuavoBoxEnv(ROBOT_XML, HAND_XML, case)
                try:
                    for fault in DISTURBANCES:
                        for feedback in (False, True):
                            env.reset()
                            run = run_episode(env, feedback=feedback, disturbance=fault,
                                              max_attempts=max_attempts)
                            metrics = run["evaluation"]
                            row = {
                                "split": split, "case_id": case["id"], "pair": f"{case['id']}/{fault}",
                                "role": "feedback" if feedback else "baseline",
                                **{k: run[k] for k in ("disturbance", "arm", "attempts", "success",
                                                       "fitness_score", "recovered", "failure_reason")},
                                "events": [event["type"] for event in run["events"]],
                                "observation_count": len(run["trace"]),
                                "evaluation": metrics,
                            }
                            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False,
                                                    separators=(",", ":")) + "\n")
                            stream.flush()
                            rows.append(row)
                            if not run["success"] or metrics["diagnoses"]:
                                issues.append({"line": len(rows), "pair": row["pair"], "role": row["role"],
                                               "failure_reason": run["failure_reason"],
                                               "diagnoses": metrics["diagnoses"]})
                finally:
                    env.close()
                print(f"{case['id']} 完成，累计 {len(rows)} 个回合", flush=True)

    stats = pair_stats(rows)
    stats.update({
        "schema": "aspire.feedback.verification.v3", "max_attempts": max_attempts, "params": DEFAULT_PARAMS,
        "mujoco": mujoco.__version__, "numpy": np.__version__, "source_sha256": versions,
        "by_split": {split: pair_stats([r for r in rows if r["split"] == split])
                     for split in ("development", "held_out", "hard_eval")},
    })
    write_json(output / "diagnostics.json", issues)
    write_json(output / "summary.json", stats)
    (output / "reproduce.md").write_text(
        "# 本机 MuJoCo 回归复现\n\n在项目根目录使用已配置 ASPIRE 的环境运行。\n\n"
        "```bash\nexport PYTHONPATH=\"$PWD/.venv/aspire-upstream/src:$PWD\"\n"
        f".venv/bin/python -m pipeline.aspire.verify_feedback_v3 --max-attempts {max_attempts} "
        "--output \"$(mktemp -d)\"\n```\n\n"
        "每个回合保存为 episodes.jsonl 中的一行。diagnostics.json 的 line 从 1 开始，"
        "包含未通过的回合及验收通过但有诊断的回合。summary.json 给出运行版本和分组统计。\n",
        encoding="utf-8",
    )
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="独立输出目录，已有证据不会覆盖")
    parser.add_argument("--max-attempts", type=int, default=2, help="反馈组每回合尝试次数上限")
    args = parser.parse_args()
    result = verify(args.output, max_attempts=args.max_attempts)
    print(f"输出目录 {args.output}")
    print(json.dumps(result["per_disturbance"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
