"""对 ASPIRE 控制程序执行多随机种子双臂压力测试（默认 20 个未见过场景：左 10 + 右 10）。"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
UPSTREAM_SRC = REPO_ROOT / ".venv" / "aspire-upstream" / "src"
for _p in (REPO_ROOT, UPSTREAM_SRC):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from cap_harness.runtime import ProgramExecutor
from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, sample_randomized_case


def _eval_one(task: tuple[str, str, str, int, str]) -> dict:
    robot_xml_s, hand_xml_s, code, seed, side = task
    case = sample_randomized_case(seed, side=side)
    env = KuavoBoxEnv(Path(robot_xml_s), Path(hand_xml_s), case, record_fps=0)
    try:
        res = ProgramExecutor(env.build_registry()).execute_program(code)
        ev = env.evaluate_episode()
        return {
            "seed": seed,
            "case_id": case["id"],
            "expected_arm": side,
            "program_ok": bool(res.ok),
            "program_error": res.error,
            "success": bool(res.ok and ev["success"]),
            "progress_score": ev["progress_score"],
            "fitness_score": ev["fitness_score"],
            "max_block_lift_m": ev["max_block_lift_m"],
            "box_tilt_deg": ev["box_tilt_deg"],
            "box_wall_hit_steps": ev["box_wall_hit_steps"],
            "diagnoses": ev["diagnoses"],
        }
    finally:
        env.close()


def run_stress_test(
    robot_xml: Path,
    hand_xml: Path,
    program_path: Path,
    *,
    num_scenes: int = 20,
    seed_start: int = 100,
    workers: int = 4,
) -> dict:
    code = program_path.read_text(encoding="utf-8")
    tasks = [
        (str(robot_xml), str(hand_xml), code, seed_start + i, "left" if i % 2 == 0 else "right")
        for i in range(num_scenes)
    ]
    if workers <= 1:
        rows = [_eval_one(t) for t in tasks]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(_eval_one, tasks))

    passed = sum(1 for r in rows if r["success"])
    left_rows = [r for r in rows if r["expected_arm"] == "left"]
    right_rows = [r for r in rows if r["expected_arm"] == "right"]
    return {
        "program_path": str(program_path),
        "total": len(rows),
        "passed": passed,
        "pass_rate": round(passed / max(1, len(rows)), 4),
        "left_passed": f"{sum(1 for r in left_rows if r['success'])}/{len(left_rows)}",
        "right_passed": f"{sum(1 for r in right_rows if r['success'])}/{len(right_rows)}",
        "mean_fitness": round(sum(r["fitness_score"] for r in rows) / max(1, len(rows)), 4),
        "max_box_tilt_deg": round(max((r["box_tilt_deg"] for r in rows), default=0.0), 2),
        "failed_cases": [r for r in rows if not r["success"]],
        "cases": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="ASPIRE 双臂方块入盒 20 场景随机压力测试")
    parser.add_argument("robot_xml", type=Path)
    parser.add_argument("--hand", type=Path, required=True)
    parser.add_argument("--program", type=Path, required=True)
    parser.add_argument("--scenes", type=int, default=20)
    parser.add_argument("--seed-start", type=int, default=100)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    report = run_stress_test(
        args.robot_xml.resolve(),
        args.hand.resolve(),
        args.program.resolve(),
        num_scenes=args.scenes,
        seed_start=args.seed_start,
        workers=args.workers,
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
