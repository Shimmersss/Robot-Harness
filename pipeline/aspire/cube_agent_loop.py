"""本机 MuJoCo Kuavo 小方块抓/叠任务 ASPIRE 智能体闭环（Fix Loop / Evolutionary Search）。

流程遵循 NVIDIA ASPIRE v1.0：
1. 在开发场景（development）中用上游 ProgramExecutor 沙箱执行当前 Python 控制程序；
2. 汇总公开工具调用轨迹与独立物理验收诊断（抓取高度、接触、叠放偏移、碰撞、报错）；
3. 调用本机配置的 Chat Completions 模型（密钥环或环境变量）提出修订后的完整控制程序；
4. 逐轮在开发场景复测与筛选，最后在独立留出场景（held_out）验收基线与最终选中程序，
   并将完整证据（代码、轨迹、关键帧、评测结果）写入上游 RunRecorder 归档。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from PIL import Image, ImageDraw

from cap_harness.artifacts import RunRecorder
from cap_harness.runtime import ProgramExecutor
from pipeline.aspire.agent_api import NoRedirect, model_settings
from pipeline.aspire.kuavo_cube_env import KuavoCubeEnv, SCENES

JSON_FENCE = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)
PYTHON_FENCE = re.compile(r"```(?:python|py)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)

# 对应 2026-12-02 实机 Bag 初期失败模式的基线程序：
# 1) 缺少侧后方预抓取退让，且抓取高度偏高（易抓空/推歪）；
# 2) 抬升高度不足；3) 叠放高度偏高且水平偏置，松手后未撤离。
BASELINE_PROGRAM = """ctx = get_task_context()
q = ctx.metadata["default_grasp_quat_wxyz"]
frame = get_robot_state().base_frame

y = localize_object("yellow cube")
r = localize_object("red cube")
if not y.ok or not r.ok:
    raise ValueError("localization failed")

yc = y.geometry.pose.position
rc = r.geometry.pose.position
cube_h = float(y.geometry.extents[2])

open_gripper()
move_to_pose(Pose([yc[0], yc[1], yc[2] + 0.035], q, frame))
close_gripper()
move_to_pose(Pose([yc[0], yc[1], yc[2] + 0.045], q, frame))
move_to_pose(Pose([rc[0], rc[1] + 0.035, rc[2] + cube_h + 0.050], q, frame))
open_gripper()
result = {"stage": "baseline_done"}
"""

API_SYSTEM_PROMPT = """You are an ASPIRE Code-as-Policies robotics debugging agent for the Kuavo 4 Pro humanoid robot (right 7-DoF arm + right dexterous hand) in MuJoCo.

Task: Pick up the yellow cube from the table and stack it stably on top of the red cube, then release and retreat cleanly without knocking the stack over or hitting the table.

Allowed Python sandbox rules:
- You may ONLY `import math` (no other imports, no numpy, no dunder/private names starting with `_`, no `with`, `class`, `global`, `nonlocal`, `del`).
- All objects returned by tools are read-only; pass plain Python lists `[x, y, z]` to `Pose(...)`.
- Available constructors: `Pose(position, quaternion_wxyz, frame)`.
- Available public tools:
  - `get_task_context()` -> `TaskContext` (`ctx.metadata["default_grasp_quat_wxyz"]` gives the right-hand grasp orientation: fingers +X forward, palm +Y left, thumb +Z up)
  - `get_robot_state()` -> `RobotState` (`state.base_frame` is `"base_link"`, `state.end_effector_poses["primary"]` is right-hand TCP pose)
  - `localize_object(query)` -> `LocalizationResult` (`res.ok`, `res.geometry.pose.position` = `[x, y, z]` cube center in `base_link`, `res.geometry.extents` = `[dx, dy, dz]` approx 0.052m)
  - `solve_ik(target_pose, arm="primary")` -> `IKResult`
  - `move_to_pose(target_pose, tolerance=0.015, max_steps=120, arm="primary")` -> `ExecutionResult` (`res.ok`, `res.status`, `res.error`)
  - `open_gripper(arm="primary")` / `close_gripper(arm="primary")` / `set_gripper(position, arm="primary")` (`1.0`=open, `0.0`=closed)
  - `go_home(arm="primary")`

Embodiment geometry tips (base_link frame: +X forward, +Y left, +Z up):
- `Pose(position, q, frame)` places the right hand's grasp pocket center (`r_grasp_tcp`) at `position`.
- Because the right palm faces left (+Y) and fingers point forward (+X), approaching from behind-right-above (e.g. `dx ≈ -0.06, dy ≈ -0.05, dz ≈ +0.04` relative to `yc`) before sliding straight to `[yc[0], yc[1], yc[2]]` avoids knocking the yellow cube or grazing the table.
- After `close_gripper()`, lift straight up by ~0.10–0.12 m before moving horizontally over `[rc[0], rc[1]]` so the held cube clears the red cube.
- To stack stably, move to `[rc[0], rc[1], rc[2] + cube_h + 0.006..0.010]` (where `cube_h = float(y.geometry.extents[2])`), call `open_gripper()`, then retreat back-right-up (e.g. `rc[0] - 0.05, rc[1] - 0.05, rc[2] + 0.13`) so the fingers clear the stacked cube completely.
- Always localize dynamically using `localize_object(...)`; never hardcode cube coordinates.
- Check `.ok` on perception/motion calls if needed, and assign a small dict to `result` at the end.

Output format:
Return ONLY a valid JSON array of exactly COUNT distinct complete Python program strings: `["program_1", ...]`.
Do NOT include markdown fences or explanatory prose outside the JSON array."""


def _summarize_calls(calls) -> list[dict]:
    out = []
    for c in calls[:20]:
        out.append({
            "tool": c.tool,
            "ok": c.ok,
            "failure_code": c.failure_code,
            "error": c.error_message,
        })
    return out


def evaluate_program_on_split(
    code: str,
    split: str,
    robot_xml: Path,
    hand_xml: Path,
    keyframe_dir: Path | None = None,
) -> dict:
    cases_out = []
    for case in SCENES[split]:
        env = KuavoCubeEnv(robot_xml, hand_xml, case, keyframe_dir=keyframe_dir)
        try:
            if keyframe_dir is not None:
                env.save_keyframe("start")
            executor = ProgramExecutor(env.build_registry())
            exec_res = executor.execute_program(code)
            if keyframe_dir is not None:
                env.save_keyframe("after_exec")
            phys = env.evaluate_episode()
            if keyframe_dir is not None:
                env.save_keyframe("after_hold")
            cases_out.append({
                "split": split,
                "case_id": case["id"],
                "program_ok": exec_res.ok,
                "program_error": exec_res.error.message if exec_res.error else None,
                "call_count": len(exec_res.calls),
                "calls": _summarize_calls(exec_res.calls),
                **phys,
                "success": bool(exec_res.ok and phys["success"]),
            })
        finally:
            env.close()
    passed = sum(1 for c in cases_out if c["success"])
    mean_progress = sum(c["progress_score"] for c in cases_out) / max(1, len(cases_out))
    return {
        "split": split,
        "passed": passed,
        "total": len(cases_out),
        "pass_rate": round(passed / max(1, len(cases_out)), 4),
        "mean_progress": round(mean_progress, 4),
        "cases": cases_out,
    }


def _decode_programs(raw: bytes, count: int) -> list[str]:
    if len(raw) > 256 * 1024:
        raise ValueError("模型响应过大")
    content = json.loads(raw)["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        raise ValueError("模型响应内容非字符串")
    text = content.strip()
    fenced = JSON_FENCE.fullmatch(text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list) and all(isinstance(item, str) and item.strip() for item in parsed):
            return [item.strip() for item in parsed[:count]]
    except json.JSONDecodeError:
        pass
    # 兜底：若模型直接返回了单个 ```python 代码块且 count==1
    if count == 1:
        py = PYTHON_FENCE.search(content)
        if py and py.group(1).strip():
            return [py.group(1).strip()]
    raise ValueError("模型未返回合法的 JSON 程序数组")


def propose_programs(settings: tuple[str, str, str], parents: list[dict], count: int) -> list[str]:
    endpoint, model, key = settings
    system_prompt = API_SYSTEM_PROMPT.replace("COUNT", str(count))
    opener = build_opener(NoRedirect())
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(parents, ensure_ascii=False)},
    ]
    last_err = None
    for attempt in range(2):
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.25 if count == 1 else 0.55,
        }
        request = Request(
            endpoint,
            json.dumps(payload).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        if key:
            request.add_header("Authorization", "Bearer " + key)
        try:
            with opener.open(request, timeout=60) as response:
                progs = _decode_programs(response.read(256 * 1024 + 1), count)
                if len(progs) >= 1:
                    return progs
        except HTTPError as error:
            error.close()
            raise RuntimeError(f"模型 API 返回 HTTP {error.code}") from None
        except (URLError, OSError) as exc:
            raise RuntimeError(f"模型 API 连接失败或超时：{exc}") from None
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            last_err = exc
            messages[0]["content"] = (
                system_prompt + '\nIMPORTANT: Output ONLY raw JSON array starting with [" and ending with "].'
            )
    raise RuntimeError(f"模型 API 未返回约定的控制程序 JSON：{last_err}")


def _make_summary_grid(kf_dir: Path, case_ids: list[str], out_path: Path):
    rows = []
    for cid in case_ids:
        imgs = []
        for tag in ("00-start.png", "01-after_exec.png", "02-after_hold.png"):
            p = kf_dir / f"{cid}-{tag}"
            if p.is_file():
                imgs.append((tag.split("-", 1)[1].replace(".png", ""), Image.open(p).convert("RGB")))
        if imgs:
            rows.append((cid, imgs))
    if not rows:
        return None
    tile_w, tile_h = 480, 180  # 1280x480 scaled down proportionally
    header = 22
    cols = max(len(r[1]) for r in rows)
    canvas = Image.new("RGB", (tile_w * cols, (tile_h + header) * len(rows)), (20, 22, 26))
    draw = ImageDraw.Draw(canvas)
    for r_idx, (cid, imgs) in enumerate(rows):
        y0 = r_idx * (tile_h + header)
        for c_idx, (tag, im) in enumerate(imgs):
            x0 = c_idx * tile_w
            resized = im.resize((tile_w, tile_h), Image.Resampling.BILINEAR)
            canvas.paste(resized, (x0, y0 + header))
            draw.text((x0 + 8, y0 + 4), f"{cid} · {tag} (head | side)", fill=(235, 240, 245))
    canvas.save(out_path, quality=90)
    return out_path.name


def run_closed_loop(
    robot_xml: Path,
    hand_xml: Path,
    output: Path,
    mode: str = "fix_loop",
    max_rounds: int = 3,
    use_model: bool = True,
    custom_program: Path | None = None,
) -> Path:
    settings = model_settings() if use_model and mode in ("fix_loop", "evolution") else None
    recorder = RunRecorder(
        output_root=output,
        benchmark="kuavo",
        suite="mujoco",
        task_id=0,
        task_name="cube-stack-loop",
        seed=0,
        max_steps=0,
        capture_videos=False,
        init_mode="fixed_base_right_arm_cube_stack",
    )
    try:
        seed_code = custom_program.read_text(encoding="utf-8") if custom_program else BASELINE_PROGRAM
        (recorder.root / "source/baseline_program.py").write_text(seed_code, encoding="utf-8")

        attempts: list[dict] = []

        def eval_candidate(code: str, round_idx: int, source_tag: str) -> dict:
            with recorder.span(
                "evaluate_development",
                category="evaluation",
                inputs={"round": round_idx, "source": source_tag, "code_len": len(code)},
            ) as span:
                dev = evaluate_program_on_split(code, "development", robot_xml, hand_xml)
                entry = {
                    "round": round_idx,
                    "source": source_tag,
                    "code": code,
                    "development": dev,
                }
                attempts.append(entry)
                span.output(
                    {
                        "passed": dev["passed"],
                        "total": dev["total"],
                        "mean_progress": dev["mean_progress"],
                        "cases": dev["cases"],
                    },
                    ok=dev["passed"] == dev["total"],
                )
                return entry

        baseline_entry = eval_candidate(seed_code, 0, "baseline")
        winner = baseline_entry
        parents = [baseline_entry]

        def rank_key(entry: dict) -> tuple[int, float]:
            dev = entry["development"]
            return (dev["passed"], dev["mean_progress"])

        if settings is not None and winner["development"]["passed"] < winner["development"]["total"]:
            for rnd in range(1, max_rounds + 1):
                count = 1 if mode == "fix_loop" else 3
                feedback = [
                    {
                        "round": p["round"],
                        "code": p["code"],
                        "development_passed": f"{p['development']['passed']}/{p['development']['total']}",
                        "mean_progress": p["development"]["mean_progress"],
                        "cases": [
                            {
                                "case_id": c["case_id"],
                                "success": c["success"],
                                "program_ok": c["program_ok"],
                                "program_error": c["program_error"],
                                "failure_reasons": c["failure_reasons"],
                                "max_yellow_lift_m": c["max_yellow_lift_m"],
                                "hand_grasped_yellow_steps": c["hand_grasped_yellow_steps"],
                                "final_dz_m": c["final_dz_m"],
                                "final_dxy_m": c["final_dxy_m"],
                                "yellow_red_contact_ratio": c["yellow_red_contact_ratio"],
                                "hand_touching_hold_steps": c["hand_touching_hold_steps"],
                                "table_collision_steps": c["table_collision_steps"],
                                "ik_failures": c["ik_failures"],
                                "calls": c["calls"],
                            }
                            for c in p["development"]["cases"]
                        ],
                    }
                    for p in parents
                ]
                with recorder.span(
                    "propose_program",
                    category="model",
                    inputs={"round": rnd, "mode": mode, "count": count, "parents_count": len(feedback)},
                ) as span:
                    proposed = propose_programs(settings, feedback, count)
                    span.output({"received": len(proposed), "code_lengths": [len(c) for c in proposed]})

                round_entries = [eval_candidate(code, rnd, f"model_r{rnd}_{i+1}") for i, code in enumerate(proposed)]
                pool = [*parents, *round_entries]
                pool.sort(key=rank_key, reverse=True)
                winner = max([winner, *round_entries], key=rank_key)
                if mode == "fix_loop":
                    # 保留最新一轮用于连续诊断，或已达满分直接提前收敛
                    parents = [round_entries[0]]
                else:
                    parents = pool[:2]
                if winner["development"]["passed"] == winner["development"]["total"]:
                    break

        # 用选中的最优程序在全部开发+留出场景跑一次最终验收并保存关键帧
        kf_dir = recorder.root / "media/keyframes"
        with recorder.span("validate_baseline_held_out", category="evaluation", inputs={"source": "baseline"}) as span:
            baseline_held_out = evaluate_program_on_split(seed_code, "held_out", robot_xml, hand_xml)
            span.output(baseline_held_out, ok=baseline_held_out["passed"] == baseline_held_out["total"])

        with recorder.span(
            "validate_selected_all",
            category="evaluation",
            inputs={"selected_round": winner["round"], "selected_source": winner["source"]},
        ) as span:
            selected_dev = evaluate_program_on_split(winner["code"], "development", robot_xml, hand_xml, keyframe_dir=kf_dir)
            selected_held_out = evaluate_program_on_split(winner["code"], "held_out", robot_xml, hand_xml, keyframe_dir=kf_dir)
            grid = _make_summary_grid(
                kf_dir,
                [c["id"] for c in (*SCENES["development"], *SCENES["held_out"])],
                kf_dir / "summary-grid.jpg",
            )
            span.output(
                {
                    "development": selected_dev,
                    "held_out": selected_held_out,
                    "summary_grid": grid,
                },
                ok=(selected_held_out["passed"] == selected_held_out["total"]),
            )

        (recorder.root / "source/selected_program.py").write_text(winner["code"], encoding="utf-8")

        result = {
            "metric": "cube_stack_loop",
            "mode": mode,
            "model_used": settings is not None,
            "model_name": settings[1] if settings else None,
            "rounds_run": max(a["round"] for a in attempts),
            "candidates_evaluated": len(attempts),
            "selected_round": winner["round"],
            "selected_source": winner["source"],
            "baseline_development": {
                "passed": baseline_entry["development"]["passed"],
                "total": baseline_entry["development"]["total"],
                "mean_progress": baseline_entry["development"]["mean_progress"],
            },
            "baseline_held_out": {
                "passed": baseline_held_out["passed"],
                "total": baseline_held_out["total"],
                "mean_progress": baseline_held_out["mean_progress"],
            },
            "selected_development": selected_dev,
            "selected_held_out": selected_held_out,
            "history": [
                {
                    "round": a["round"],
                    "source": a["source"],
                    "dev_passed": a["development"]["passed"],
                    "dev_total": a["development"]["total"],
                    "dev_mean_progress": a["development"]["mean_progress"],
                    "failure_summary": [c["failure_reasons"] for c in a["development"]["cases"]],
                }
                for a in attempts
            ],
            "selected_program": winner["code"],
            "summary_grid": grid,
        }
        all_held_out_ok = selected_held_out["passed"] == selected_held_out["total"]
        recorder.finalize(
            program_ok=True,
            task_success=all_held_out_ok,
            termination_reason="program_completed",
            program_result=result,
        )
    except BaseException as exc:
        recorder.close_incomplete(exc)
        raise
    return recorder.root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("robot_xml", type=Path, help="Kuavo v45 biped_s45.xml")
    parser.add_argument("--hand", type=Path, required=True, help="Kuavo v49 biped_s49.xml")
    parser.add_argument("--mode", choices=("fix_loop", "evolution", "baseline_only"), default="fix_loop")
    parser.add_argument("--max-rounds", type=int, default=3)
    parser.add_argument("--program", type=Path, help="可选：指定自定义初始控制程序文件")
    parser.add_argument("--output", type=Path, default=Path("runs/aspire/cube_loop"))
    args = parser.parse_args()

    use_model = args.mode != "baseline_only"
    run_dir = run_closed_loop(
        args.robot_xml.resolve(),
        args.hand.resolve(),
        args.output.resolve(),
        mode=args.mode,
        max_rounds=args.max_rounds,
        use_model=use_model,
        custom_program=args.program.resolve() if args.program else None,
    )
    print(run_dir)


if __name__ == "__main__":
    main()
