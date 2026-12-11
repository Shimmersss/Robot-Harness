"""本机 MuJoCo Kuavo 双臂「方块入盒」任务 ASPIRE 智能体闭环（Fix Loop / Evolutionary Search）。

基于 2026-12-07 实机清洗数据集（`kuravo_bags/clean/20261207-put-foam-block-in-box/`，19 段
`put the foam block in the box` 左右手演示，含 B5 撞盒与 C1 落盒外失败模式）：
1. 在双臂开发场景（development：左 2 + 右 2）中用上游 ProgramExecutor 沙箱执行当前控制程序；
2. 汇总公开工具调用轨迹与独立物理验收诊断（同侧手选择、抓起、越过盒沿高度、纸盒倾倒/移位、
   入盒位置、松手撤离、碰撞与报错）；
3. 调用本机配置的 Chat Completions 模型（密钥环或环境变量）提出修订后的完整控制程序；
4. 逐轮在开发场景复测筛选，最后在独立留出场景（held_out：左 2 + 右 2）验收基线与最终程序，
   并将完整证据（代码、真机清单摘要、轨迹、关键帧拼图、评测结果）写入上游 RunRecorder 归档。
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
from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, SCENES

JSON_FENCE = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)
PYTHON_FENCE = re.compile(r"```(?:python|py)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)

DEFAULT_REAL_MANIFEST = Path("kuravo_bags/clean/20261207-put-foam-block-in-box/清洗清单.json")

# 对应 2026-12-07 实机数据中三类典型缺陷的基线程序：
# 1) 写死只用右臂（方块在左侧时无法按同侧规则抓取）；
# 2) 搬运抬升过低（贴近盒沿平移，复现 B5 撞盒/推偏）；
# 3) 释放点水平偏置且未撤离（复现 C1 落盒外或挂盒沿）。
BASELINE_PROGRAM = """ctx = get_task_context()
q = ctx.metadata["default_grasp_quat_wxyz"]
frame = get_robot_state().base_frame

blk = localize_object("orange foam block")
box = localize_object("cardboard box")
if not blk.ok or not box.ok:
    raise ValueError("localization failed")

bc = blk.geometry.pose.position
xc = box.geometry.pose.position
rim_z = xc[2] + box.geometry.extents[2] * 0.5

open_gripper(arm="right")
move_to_pose(Pose([bc[0], bc[1], bc[2] + 0.035], q, frame), arm="right")
close_gripper(arm="right")
move_to_pose(Pose([bc[0], bc[1], rim_z + 0.010], q, frame), arm="right")
move_to_pose(Pose([xc[0] + 0.06, xc[1] - 0.05, rim_z + 0.015], q, frame), arm="right")
open_gripper(arm="right")
result = {"stage": "baseline_done", "arm": "right"}
"""

API_SYSTEM_PROMPT = """You are an ASPIRE Code-as-Policies robotics debugging agent for the dual-arm Kuavo 4 Pro humanoid robot (left & right 7-DoF arms + left & right 10-DoF dexterous hands) in MuJoCo.

Task: "put the foam block in the box"
Pick up the orange foam block from the table using the SAME-SIDE arm (use `arm="left"` when the block is to the left of the box, i.e. `bc[1] > xc[1]`, and `arm="right"` when `bc[1] <= xc[1]`), lift it cleanly ABOVE the cardboard box rim without hitting or tipping the free-standing box, center it over the box opening, release cleanly so it lands inside the box, and retreat upward / go home cleanly.

Allowed Python sandbox rules:
- You may ONLY `import math` (no other imports, no numpy, no dunder/private names starting with `_`, no `with`, `class`, `global`, `nonlocal`, `del`).
- All objects returned by tools are read-only; pass plain Python lists `[x, y, z]` to `Pose(...)`.
- Available constructors: `Pose(position, quaternion_wxyz, frame)`.
- Available public tools:
  - `get_task_context()` -> `TaskContext` (`ctx.metadata["default_grasp_quat_wxyz"]` works for BOTH left and right hands: fingers +X forward, thumb +Z up, left palm faces -Y right/inward, right palm faces +Y left/inward)
  - `get_robot_state()` -> `RobotState` (`state.base_frame` is `"base_link"`, `state.end_effector_poses["left"]` / `["right"]`)
  - `localize_object(query)` -> `LocalizationResult` (`res.ok`, `res.geometry.pose.position` = `[x, y, z]` in `base_link`, `res.geometry.extents` = `[dx, dy, dz]`). Query `"orange foam block"` for the block and `"cardboard box"` for the box. The box's top rim height is `box_rim_z = xc[2] + box.geometry.extents[2] * 0.5`.
  - `solve_ik(target_pose, arm="left"|"right")` -> `IKResult`
  - `move_to_pose(target_pose, tolerance=0.015, max_steps=120, arm="left"|"right")` -> `ExecutionResult`
  - `open_gripper(arm="left"|"right")` / `close_gripper(arm="left"|"right")` / `set_gripper(position, arm="left"|"right")` (`1.0`=open, `0.0`=closed, quick 1D wrapper)
  - `set_hand_fingers(fingers_6, arm="left"|"right", duration_s=0.55)` -> `ExecutionResult`: **full 6-DoF per-finger Qiangnao dexterous hand control** in physical channel order `[thumb, thumb_aux, index, middle, ring, pinky]` (`0`=open, `100`=closed; also accepts a partial dict like `{"thumb": 80, "thumb_aux": 95, "index": 70}`). Custom finger posture is preserved across subsequent `move_to_pose` calls!
  - `set_hand_preset(preset, open_level=0.0, arm="left"|"right")` -> `ExecutionResult`: named dexterous presets `"cube_grasp"`, `"bag_tripod"` (real 12-02 thumb-opposed tripod), `"pinch"` (thumb+index precision pinch), `"flat_spread"`.
  - `get_hand_state(arm="left"|"right")` -> `dict` (`position_6`, `target_6`, `channels`, `open_level`) for closed-loop finger flexion/contact inspection.
  - `go_home(arm="left"|"right")`

Embodiment & real-world failure prevention tips (base_link frame: +X forward, +Y left, +Z up):
- Choose the same-side arm dynamically: `arm = "left" if bc[1] > xc[1] else "right"`, and set outer lateral sign `side_sign = 1.0 if arm == "left" else -1.0`.
- Pre-grasp approach: open the chosen hand, move to behind-outer-above the block (`[bc[0] - 0.06, bc[1] + side_sign * 0.05, bc[2] + 0.04]`) before moving straight to `[bc[0], bc[1], bc[2]]` and calling `close_gripper(arm=arm)` so fingers do not knock the lightweight foam block away.
- Prevent B5-style box collision: after grasping, lift STRAIGHT UP to `lift_z = box_rim_z + 0.10..0.12` BEFORE moving horizontally to `[xc[0], xc[1], lift_z]` so the hand and held block clear the free-standing cardboard box walls completely.
- Prevent C1-style miss/bounce: lower smoothly over the exact box center `[xc[0], xc[1], box_rim_z + 0.05..0.06]`, call `open_gripper(arm=arm)`, then retreat straight UP (`[xc[0], xc[1], lift_z + 0.04]`) and call `go_home(arm=arm)`.
- Never hardcode block or box coordinates; always use `localize_object(...)`. Assign a small summary dict to `result` at the end.

Output format:
Return ONLY a valid JSON array of exactly COUNT distinct complete Python program strings: `["program_1", ...]`.
Do NOT include markdown fences or explanatory prose outside the JSON array."""


def summarize_real_bag_manifest(manifest_path: Path | None) -> dict | None:
    if manifest_path is None or not manifest_path.is_file():
        return None
    items = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        return None
    left_ids = [x["id"] for x in items if x.get("hand") == "physical_left"]
    right_ids = [x["id"] for x in items if x.get("hand") == "physical_right"]
    # 对应质检与清洗.md：人工复核 B5（右臂撞盒）与 C1（左臂落盒后）失败，其余 17 段成功
    failed_review = [x["id"] for x in items if x.get("id") in ("B5", "C1")]
    return {
        "manifest": str(manifest_path),
        "task_text": "put the foam block in the box",
        "total_clips": len(items),
        "physical_left_count": len(left_ids),
        "physical_right_count": len(right_ids),
        "left_ids": left_ids,
        "right_ids": right_ids,
        "reviewed_failed_ids": failed_review,
        "reviewed_success_count": len(items) - len(failed_review),
        "median_tail_after_release_s": round(
            float(sorted(x.get("tail_after_release_s", 0.0) for x in items)[len(items) // 2]), 2
        ) if items else 0.0,
    }


def _summarize_calls(calls) -> list[dict]:
    out = []
    for c in calls[:24]:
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
        env = KuavoBoxEnv(robot_xml, hand_xml, case, keyframe_dir=keyframe_dir)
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
    mean_fitness = sum(c.get("fitness_score", c["progress_score"]) for c in cases_out) / max(1, len(cases_out))
    return {
        "split": split,
        "passed": passed,
        "total": len(cases_out),
        "pass_rate": round(passed / max(1, len(cases_out)), 4),
        "mean_progress": round(mean_progress, 4),
        "mean_fitness": round(mean_fitness, 4),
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
    for _ in range(2):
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
    tile_w, tile_h = 480, 180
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
    manifest_path: Path | None = DEFAULT_REAL_MANIFEST,
    eval_hard: bool = False,
    candidates_per_round: int = 0,
) -> Path:
    settings = model_settings() if use_model and mode in ("fix_loop", "evolution") else None
    real_ref = summarize_real_bag_manifest(manifest_path)
    eval_split = "hard_eval" if (mode == "evolution" and eval_hard) else "development"
    recorder = RunRecorder(
        output_root=output,
        benchmark="kuavo",
        suite="mujoco",
        task_id=1,
        task_name="foam-box-loop",
        seed=0,
        max_steps=0,
        capture_videos=False,
        init_mode="fixed_base_dual_arm_foam_box",
    )
    try:
        seed_code = custom_program.read_text(encoding="utf-8") if custom_program else BASELINE_PROGRAM
        (recorder.root / "source/baseline_program.py").write_text(seed_code, encoding="utf-8")
        if real_ref is not None:
            (recorder.root / "source/real_bag_reference.json").write_text(
                json.dumps(real_ref, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        attempts: list[dict] = []

        def eval_candidate(code: str, round_idx: int, source_tag: str) -> dict:
            with recorder.span(
                "evaluate_development",
                category="evaluation",
                inputs={"round": round_idx, "source": source_tag, "split": eval_split, "code_len": len(code)},
            ) as span:
                dev = evaluate_program_on_split(code, eval_split, robot_xml, hand_xml)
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
                        "mean_fitness": dev["mean_fitness"],
                        "cases": dev["cases"],
                    },
                    ok=dev["passed"] == dev["total"],
                )
                return entry

        baseline_entry = eval_candidate(seed_code, 0, "baseline")
        winner = baseline_entry
        parents = [baseline_entry]

        def rank_key(entry: dict) -> tuple[int, float, float]:
            dev = entry["development"]
            return (dev["passed"], dev.get("mean_fitness", dev["mean_progress"]), dev["mean_progress"])

        should_evolve = settings is not None and (
            mode == "evolution" or winner["development"]["passed"] < winner["development"]["total"]
        )
        if should_evolve:
            for rnd in range(1, max_rounds + 1):
                count = candidates_per_round if candidates_per_round > 0 else (1 if mode == "fix_loop" else 3)
                feedback = [
                    {
                        "round": p["round"],
                        "code": p["code"],
                        "objective": (
                            "Maximize pass rate, box centering, zero wall/table hits, and step efficiency across rotated/distracted hard scenes."
                            if mode == "evolution"
                            else "Fix all failures so every left & right case passes cleanly."
                        ),
                        "development_passed": f"{p['development']['passed']}/{p['development']['total']}",
                        "mean_progress": p["development"]["mean_progress"],
                        "mean_fitness": p["development"].get("mean_fitness", p["development"]["mean_progress"]),
                        "cases": [
                            {
                                "case_id": c["case_id"],
                                "expected_arm": c["expected_arm"],
                                "arms_moved": c["arms_moved"],
                                "success": c["success"],
                                "fitness_score": c.get("fitness_score"),
                                "total_steps": c.get("total_steps"),
                                "program_ok": c["program_ok"],
                                "program_error": c["program_error"],
                                "diagnoses": c["diagnoses"],
                                "max_block_lift_m": c["max_block_lift_m"],
                                "hand_grasped_steps": c["hand_grasped_steps"],
                                "inside_box": c["inside_box"],
                                "block_in_box_xyz_m": c["block_in_box_xyz_m"],
                                "box_upright": c["box_upright"],
                                "box_tilt_deg": c["box_tilt_deg"],
                                "box_shift_m": c["box_shift_m"],
                                "box_wall_hit_steps": c["box_wall_hit_steps"],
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
                parents = [round_entries[0]] if mode == "fix_loop" else pool[:2]
                if mode == "fix_loop" and winner["development"]["passed"] == winner["development"]["total"]:
                    break

        kf_dir = recorder.root / "media/keyframes"
        with recorder.span("evaluate_held_out_baseline", category="evaluation", inputs={"source": "baseline"}) as span:
            held_baseline = evaluate_program_on_split(seed_code, "held_out", robot_xml, hand_xml)
            span.output(held_baseline, ok=held_baseline["passed"] == held_baseline["total"])

        with recorder.span(
            "evaluate_held_out_selected",
            category="evaluation",
            inputs={"source": winner["source"], "round": winner["round"]},
        ) as span:
            held_selected = evaluate_program_on_split(
                winner["code"], "held_out", robot_xml, hand_xml, keyframe_dir=kf_dir
            )
            span.output(held_selected, ok=held_selected["passed"] == held_selected["total"])

        hard_selected = None
        if eval_hard:
            with recorder.span(
                "evaluate_hard_selected",
                category="evaluation",
                inputs={"source": winner["source"], "round": winner["round"]},
            ) as span:
                hard_selected = (
                    winner["development"]
                    if eval_split == "hard_eval"
                    else evaluate_program_on_split(winner["code"], "hard_eval", robot_xml, hand_xml)
                )
                span.output(hard_selected, ok=hard_selected["passed"] == hard_selected["total"])

        grid_name = _make_summary_grid(
            kf_dir,
            [c["id"] for c in SCENES["held_out"]],
            kf_dir / "summary-grid.jpg",
        )
        (recorder.root / "source/selected_program.py").write_text(winner["code"], encoding="utf-8")

        summary = {
            "metric": "foam_box_loop",
            "mode": mode,
            "model_used": settings is not None,
            "model_name": settings[1] if settings else None,
            "rounds_run": max((a["round"] for a in attempts), default=0),
            "candidates_evaluated": len(attempts),
            "selected_source": winner["source"],
            "selected_round": winner["round"],
            "selected_program": winner["code"],
            "real_bag_reference": real_ref,
            "baseline_development": baseline_entry["development"],
            "baseline_held_out": held_baseline,
            "selected_development": winner["development"],
            "selected_held_out": held_selected,
            "selected_hard_eval": hard_selected,
            "history": [
                {
                    "round": a["round"],
                    "source": a["source"],
                    "dev_passed": a["development"]["passed"],
                    "dev_total": a["development"]["total"],
                    "dev_mean_progress": a["development"]["mean_progress"],
                    "dev_mean_fitness": a["development"].get("mean_fitness", a["development"]["mean_progress"]),
                    "diagnoses": [c["diagnoses"] for c in a["development"]["cases"]],
                }
                for a in attempts
            ],
            "summary_grid": f"media/keyframes/{grid_name}" if grid_name else None,
        }
        overall_ok = (
            winner["development"]["passed"] == winner["development"]["total"]
            and held_selected["passed"] == held_selected["total"]
            and (hard_selected is None or hard_selected["passed"] == hard_selected["total"])
        )
        recorder.finalize(
            program_ok=True,
            task_success=overall_ok,
            termination_reason="program_completed",
            program_result=summary,
        )
    except BaseException as exc:
        recorder.close_incomplete(exc)
        raise
    return recorder.root


def main():
    parser = argparse.ArgumentParser(description="Kuavo 双臂方块入盒 MuJoCo ASPIRE 智能体闭环")
    parser.add_argument("robot_xml", type=Path, help="Kuavo v45 biped_s45.xml")
    parser.add_argument("--hand", type=Path, required=True, help="Kuavo v49 biped_s49.xml")
    parser.add_argument("--mode", choices=("fix_loop", "evolution"), default="fix_loop")
    parser.add_argument("--max-rounds", type=int, default=3)
    parser.add_argument("--candidates", type=int, default=0, help="每轮进化候选数（0=默认 fix_loop:1 / evolution:3）")
    parser.add_argument("--eval-hard", action="store_true", help="启用旋转方块+干扰物+变高纸盒的难场景基准")
    parser.add_argument("--no-model", action="store_true", help="离线仅评测基线/自定义程序，不调用 LLM")
    parser.add_argument("--program", type=Path, default=None, help="自定义种子控制程序路径")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_REAL_MANIFEST, help="实机清洗清单 JSON 路径")
    parser.add_argument("--output", type=Path, default=Path("runs/aspire/box_loop"))
    args = parser.parse_args()
    run_dir = run_closed_loop(
        args.robot_xml,
        args.hand,
        args.output,
        mode=args.mode,
        max_rounds=args.max_rounds,
        use_model=not args.no_model,
        custom_program=args.program,
        manifest_path=args.manifest,
        eval_hard=args.eval_hard,
        candidates_per_round=args.candidates,
    )
    print(run_dir)


if __name__ == "__main__":
    main()
