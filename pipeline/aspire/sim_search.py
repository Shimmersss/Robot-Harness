"""在 MuJoCo 中迭代修订和评测水瓶分割表达式。"""

import argparse
import ast
import operator
from pathlib import Path
import random

import numpy as np

from cap_harness.artifacts import RunRecorder
from pipeline.aspire.agent_api import model_settings, propose
from pipeline.aspire.sim_compare import SCENES
from pipeline.aspire.sim_observe import build_scene, capture


BASELINE = "(r > 150) & (g < 100) & (b < 100)"
ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}
COMPARISONS = {
    ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Lt: operator.lt, ast.LtE: operator.le,
}
LOGIC = {ast.BitAnd: operator.and_, ast.BitOr: operator.or_}


def parse_mask(code):
    if len(code) > 400:
        raise ValueError("表达式过长")
    try:
        tree = ast.parse(code, mode="eval").body
    except SyntaxError:
        raise ValueError("表达式语法无效") from None

    def parse(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float) and abs(node.value) <= 1000:
            return "number", lambda channels: node.value
        if isinstance(node, ast.Name) and node.id in ("r", "g", "b"):
            return "pixels", lambda channels: channels[node.id]
        if isinstance(node, ast.BinOp):
            left_type, left = parse(node.left)
            right_type, right = parse(node.right)
            operation = type(node.op)
            if operation in ARITHMETIC and "mask" not in (left_type, right_type):
                output_type = "pixels" if "pixels" in (left_type, right_type) else "number"
                return output_type, lambda channels: ARITHMETIC[operation](left(channels), right(channels))
            if operation in LOGIC and left_type == right_type == "mask":
                return "mask", lambda channels: LOGIC[operation](left(channels), right(channels))
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left_type, left = parse(node.left)
            right_type, right = parse(node.comparators[0])
            operation = type(node.ops[0])
            if operation in COMPARISONS and "mask" not in (left_type, right_type) and "pixels" in (left_type, right_type):
                return "mask", lambda channels: COMPARISONS[operation](left(channels), right(channels))
        raise ValueError("只支持 RGB 数值运算、比较和掩膜组合")

    output_type, predict = parse(tree)
    if output_type != "mask":
        raise ValueError("表达式必须输出像素掩膜")
    return predict


def observations(scene, split):
    for position, color in SCENES[split]:
        observation, truth = capture(*build_scene(scene, position, color))
        if not truth.any():
            raise RuntimeError("评测场景中的瓶子不可见")
        channels = dict(zip(("r", "g", "b"), observation.rgb.astype(np.float32).transpose(2, 0, 1)))
        yield channels, truth


def score(predict, cases):
    per_scene = []
    with np.errstate(over="raise", invalid="raise"):
        for channels, truth in cases:
            mask = predict(channels)
            tp = int(np.count_nonzero(mask & truth))
            fp = int(np.count_nonzero(mask & ~truth))
            fn = int(np.count_nonzero(~mask & truth))
            per_scene.append({"iou": tp / (tp + fp + fn), "false_positives": fp, "false_negatives": fn})
    return {"mean_iou": sum(scene["iou"] for scene in per_scene) / len(per_scene), "scenes": per_scene}


def rule(parameters):
    floor, ratio = parameters
    return f"(r > {floor}) & (r > {ratio:.2f} * g) & (r > {ratio:.2f} * b)"


def mutate(parents, rng):
    children = []
    for parent in parents:
        floor, ratio = parent["parameters"]
        for _ in range(3):
            parameters = (
                max(10, min(180, floor + rng.choice((-25, -10, 10, 25)))),
                round(max(1.05, min(3, ratio + rng.choice((-0.25, -0.1, 0.1, 0.25)))), 2),
            )
            children.append((rule(parameters), parameters))
    return children


def search(scene, output, mode, use_model=False):
    settings = model_settings() if mode == "repair" or use_model else None
    recorder = RunRecorder(
        output_root=output, benchmark="kuavo", suite="mujoco", task_id=0,
        task_name="bottle-" + mode, seed=0, max_steps=0,
        capture_videos=False, init_mode="fixed_scene_split",
    )
    try:
        development = list(observations(scene, "development"))
        attempts = {}

        def evaluate(code, generation, parameters=None):
            if code in attempts:
                return attempts[code]
            with recorder.span("evaluate_candidate", category="evaluation", inputs={"generation": generation}) as span:
                candidate = {"generation": generation}
                try:
                    predict = parse_mask(code)
                    candidate.update(code=code, development=score(predict, development), parameters=parameters)
                except (ValueError, FloatingPointError, OverflowError) as error:
                    candidate["error"] = str(error)
                attempts[code] = candidate
                span.output(candidate, ok="development" in candidate)
                return candidate

        baseline = evaluate(BASELINE, 0)
        parents = [baseline]
        if mode == "evolution" and not settings:
            parents = [evaluate(rule(parameters), 0, parameters) for parameters in ((75, 1.5), (130, 2.0))]
        winner = baseline
        rng = random.Random(0)
        for generation in range(1, 3):
            if settings:
                count = 1 if mode == "repair" else 4
                feedback = [{k: parent[k] for k in ("code", "development")} for parent in parents]
                with recorder.span(
                    "propose_candidates", category="model",
                    inputs={"generation": generation, "count": count, "parents": feedback},
                ) as span:
                    proposals = [(code, None) for code in propose(settings, feedback, count)]
                    span.output({"received": len(proposals)})
            else:
                proposals = mutate(parents, rng)
            children = [evaluate(code, generation, parameters) for code, parameters in proposals]
            valid = [candidate for candidate in children if "development" in candidate]
            if mode == "repair":
                # 有效修订进入下一轮，最佳版本独立按开发分数保留。
                if valid:
                    parents = valid
                ranked = [winner, *valid]
            else:
                pool = {candidate["code"]: candidate for candidate in [*parents, *valid]}
                parents = sorted(pool.values(), key=lambda candidate: candidate["development"]["mean_iou"], reverse=True)[:2]
                ranked = [winner, *parents]
            winner = max(ranked, key=lambda candidate: candidate["development"]["mean_iou"])

        if settings and not any(candidate["generation"] > 0 and "development" in candidate for candidate in attempts.values()):
            raise RuntimeError("模型未生成可评测的新表达式，请查看候选追踪")
        held_out = list(observations(scene, "held_out"))
        with recorder.span("validate_held_out", category="evaluation", inputs={"code": winner["code"]}) as span:
            result = {
                "metric": "search_iou", "mode": mode, "source": "model" if settings else "local",
                "baseline": baseline["code"], "selected": winner["code"],
                "development": winner["development"]["mean_iou"],
                "held_out": score(parse_mask(winner["code"]), held_out)["mean_iou"],
                "baseline_held_out": score(parse_mask(baseline["code"]), held_out)["mean_iou"],
                "candidates": len(attempts),
            }
            span.output(result)
        expression = ast.unparse(ast.parse(winner["code"], mode="eval").body)
        (recorder.root / "source/selected_mask.py").write_text(
            f"def segment_bottle(r, g, b):\n    return {expression}\n", encoding="utf-8",
        )
        recorder.finalize(
            program_ok=True, task_success=None, termination_reason="program_completed", program_result=result,
        )
    except BaseException as error:
        recorder.close_incomplete(error)
        raise
    return recorder.root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("--mode", choices=("repair", "evolution"), required=True)
    parser.add_argument("--model", action="store_true", help="进化搜索使用模型提出候选")
    args = parser.parse_args()
    try:
        print(search(args.scene.resolve(), Path("runs/aspire") / args.mode, args.mode, args.model))
    except (ValueError, RuntimeError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
