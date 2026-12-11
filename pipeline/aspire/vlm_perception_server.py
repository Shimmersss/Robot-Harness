"""面向纯 ASPIRE 代码即策略的 Cosmos-Reason2-2B (Qwen3-VL) 开放词汇 2D 定位与视觉验收服务。

特点：
1. 仅依赖标准库 `http.server`、`torch`、`transformers`、`PIL`、`numpy`，可直接在 `5090-2` 现有环境离线运行；
2. 对外提供与 `pipeline/aspire/real_perception.py::HttpOpenVocabSegmenter` 兼容的 `/segment` HTTP 接口，
   以及面向真机结果复核的 `/verify` 视觉验收接口；
3. 支持 `--batch-eval` 离线批量评测模式：直接对真实 Kuavo 头部相机帧做
   「橙色泡棉方块 + 中央纸盒」开放词汇定位（抗背景红椅、抗同色纸箱桌面干扰）和终帧成败判定，
   输出量化统计与带框标注拼图。
"""

from __future__ import annotations

import argparse
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import time
from typing import Any

import numpy as np
from PIL import Image, ImageDraw


DEFAULT_MODEL_PATH = "/home/c518/lzx/GR00T/models/Cosmos-Reason2-2B"


def parse_qwen_bbox_1000(text: str, width: int, height: int) -> list[int] | None:
    """从 Qwen3-VL / Cosmos-Reason2 输出中解析 0–1000 归一化框，并映射回像素 [x1, y1, x2, y2]。"""
    # 优先匹配 JSON {"bbox_2d": [x1, y1, x2, y2]} 或 [x1, y1, x2, y2]
    candidates = re.findall(
        r"\"bbox_2d\"\s*:\s*\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]",
        text,
    )
    if not candidates:
        candidates = re.findall(
            r"\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]",
            text,
        )
    if not candidates:
        return None
    x1, y1, x2, y2 = [float(v) for v in candidates[0]]
    # Qwen3-VL 坐标为 0..1000；若已像像素或 0..1 则自适应换算
    if max(abs(x1), abs(y1), abs(x2), abs(y2)) <= 1.0:
        px1, py1, px2, py2 = x1 * width, y1 * height, x2 * width, y2 * height
    elif max(x2, y2) <= 1000.0:
        px1 = x1 * width / 1000.0
        py1 = y1 * height / 1000.0
        px2 = x2 * width / 1000.0
        py2 = y2 * height / 1000.0
    else:
        px1, py1, px2, py2 = x1, y1, x2, y2

    ix1 = max(0, min(width - 1, int(round(min(px1, px2)))))
    iy1 = max(0, min(height - 1, int(round(min(py1, py2)))))
    ix2 = max(0, min(width, int(round(max(px1, px2)))))
    iy2 = max(0, min(height, int(round(max(py1, py2)))))
    if ix2 <= ix1 + 2 or iy2 <= iy1 + 2:
        return None
    return [ix1, iy1, ix2, iy2]


def bbox_to_refined_mask(rgb: np.ndarray, bbox_xyxy: list[int], prompt: str) -> np.ndarray:
    """在 VLM 给出的 2D 框内做轻量前景掩码细化，剔除四角背景像素以减少深度反投影飞点。"""
    h, w = rgb.shape[:2]
    x1, y1, x2, y2 = bbox_xyxy
    mask = np.zeros((h, w), dtype=bool)
    crop = rgb[y1:y2, x1:x2].astype(np.float32)
    if crop.size == 0:
        return mask

    r, g, b = crop[..., 0], crop[..., 1], crop[..., 2]
    key = prompt.lower()
    if any(tok in key for tok in ("orange", "foam", "block", "cube", "橙", "泡棉", "方块")):
        # 框内橙色前景：在 VLM 已排除背景红椅的前提下，只需较宽松的暖橙筛选
        fg = (r > g + 20.0) & (r > b + 35.0) & (r > 100.0)
    else:
        # 通用物体：去掉最外圈 8% 边缘，保留中心高置信区域用于稳定 3D 质心估计
        ch, cw = crop.shape[:2]
        my, mx = max(1, int(ch * 0.08)), max(1, int(cw * 0.08))
        fg = np.zeros((ch, cw), dtype=bool)
        fg[my : max(my + 1, ch - my), mx : max(mx + 1, cw - mx)] = True

    if int(fg.sum()) < max(12, int(0.05 * crop.shape[0] * crop.shape[1])):
        # 若前景像素过少，退回中心 70% 内缩框
        ch, cw = crop.shape[:2]
        my, mx = max(1, int(ch * 0.15)), max(1, int(cw * 0.15))
        fg = np.zeros((ch, cw), dtype=bool)
        fg[my : max(my + 1, ch - my), mx : max(mx + 1, cw - mx)] = True

    mask[y1:y2, x1:x2] = fg
    return mask


class CosmosPerceptionEngine:
    """封装本地 Cosmos-Reason2-2B (`Qwen3VLForConditionalGeneration`) 推理。"""

    def __init__(self, model_path: str = DEFAULT_MODEL_PATH, device: str = "cuda") -> None:
        import torch
        from transformers import AutoProcessor, Qwen3VLForConditionalGeneration

        t0 = time.time()
        self.model_path = str(model_path)
        self.processor = AutoProcessor.from_pretrained(self.model_path, local_files_only=True)
        self.model = Qwen3VLForConditionalGeneration.from_pretrained(
            self.model_path,
            dtype=torch.bfloat16 if device.startswith("cuda") else torch.float32,
            device_map=device,
            local_files_only=True,
        )
        self.model.eval()
        self.load_seconds = round(time.time() - t0, 2)

    def _ask(self, image: Image.Image, prompt_text: str, max_new_tokens: int = 128) -> str:
        import torch

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": image},
                    {"type": "text", "text": prompt_text},
                ],
            }
        ]
        text = self.processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = self.processor(text=[text], images=[image], padding=True, return_tensors="pt")
        inputs = {k: v.to(self.model.device) for k, v in inputs.items()}
        with torch.inference_mode():
            out_ids = self.model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                do_sample=False,
            )
        gen = out_ids[:, inputs["input_ids"].shape[1] :]
        return self.processor.batch_decode(gen, skip_special_tokens=True)[0].strip()

    def ground_object(self, image: Image.Image, target_prompt: str) -> dict[str, Any]:
        t0 = time.time()
        key = target_prompt.lower()
        if any(tok in key for tok in ("orange", "foam", "block", "cube", "橙", "泡棉", "方块")):
            instruction = (
                "Locate the small orange foam block on the tabletop (or held by the robot hand). "
                "Ignore any red/orange chairs in the background. "
                'Return ONLY JSON in 0-1000 image coordinates: {"bbox_2d": [x1, y1, x2, y2], "label": "orange foam block"}.'
            )
        elif any(tok in key for tok in ("box", "cardboard", "bin", "纸盒", "盒")):
            instruction = (
                "Locate the small open cardboard box sitting on the white mat in the center of the tabletop. "
                "Ignore the large cardboard box used as the table and ignore boxes on the floor in the background. "
                'Return ONLY JSON in 0-1000 image coordinates: {"bbox_2d": [x1, y1, x2, y2], "label": "cardboard box"}.'
            )
        else:
            instruction = (
                f"Locate {target_prompt} in the robot workspace. "
                'Return ONLY JSON in 0-1000 image coordinates: {"bbox_2d": [x1, y1, x2, y2]}.'
            )

        raw = self._ask(image, instruction, max_new_tokens=96)
        bbox = parse_qwen_bbox_1000(raw, image.width, image.height)
        elapsed_ms = round((time.time() - t0) * 1000.0, 1)
        return {
            "ok": bbox is not None,
            "bbox_xyxy": bbox,
            "confidence": 0.92 if bbox is not None else 0.0,
            "latency_ms": elapsed_ms,
            "raw_text": raw,
        }

    def verify_task_outcome(self, image: Image.Image) -> dict[str, Any]:
        t0 = time.time()
        instruction = (
            "Look at this robot tabletop scene after a manipulation attempt to put the small orange foam block "
            "into the small open cardboard box on the white mat. Check carefully:\n"
            "1. Is the small open cardboard box still upright and not knocked over or badly tilted?\n"
            "2. Is the small orange foam block resting INSIDE the open cardboard box (not outside, not behind the box, not on the table)?\n"
            'Answer ONLY with JSON: {"box_upright": true/false, "block_inside_box": true/false, "success": true/false, "reason": "brief explanation"}.'
        )
        raw = self._ask(image, instruction, max_new_tokens=160)
        parsed = None
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0))
            except json.JSONDecodeError:
                parsed = None
        if isinstance(parsed, dict):
            success = bool(parsed.get("success", parsed.get("box_upright") and parsed.get("block_inside_box")))
            box_upright = bool(parsed.get("box_upright", success))
            block_inside = bool(parsed.get("block_inside_box", success))
            reason = str(parsed.get("reason", ""))
        else:
            low = raw.lower()
            success = ("\"success\": true" in low) or ("true" in low and "false" not in low)
            box_upright = success
            block_inside = success
            reason = raw[:160]
        return {
            "success": success,
            "box_upright": box_upright,
            "block_inside_box": block_inside,
            "reason": reason,
            "latency_ms": round((time.time() - t0) * 1000.0, 1),
            "raw_text": raw,
        }


def run_batch_eval(engine: CosmosPerceptionEngine, frames_dir: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    index = json.loads((frames_dir / "index.json").read_text(encoding="utf-8"))
    results = []
    tiles: list[Image.Image] = []

    for row in index:
        clip = row["id"]
        start_im = Image.open(frames_dir / row["start_img"]).convert("RGB")
        end_im = Image.open(frames_dir / row["end_img"]).convert("RGB")

        blk = engine.ground_object(start_im, "orange foam block")
        box = engine.ground_object(start_im, "cardboard box")
        ver = engine.verify_task_outcome(end_im)

        # 检查相对左右关系是否与真实操作手一致（方块在纸盒左 -> physical_left，右侧 -> physical_right）
        side_match = None
        inferred_arm = None
        if blk["ok"] and box["ok"]:
            blk_cx = 0.5 * (blk["bbox_xyxy"][0] + blk["bbox_xyxy"][2])
            box_cx = 0.5 * (box["bbox_xyxy"][0] + box["bbox_xyxy"][2])
            inferred_arm = "physical_left" if blk_cx < box_cx else "physical_right"
            side_match = inferred_arm == row["hand"]

        expected_pass = row["review"] == "pass"
        verify_match = ver["success"] == expected_pass

        item = {
            "id": clip,
            "hand": row["hand"],
            "review": row["review"],
            "block": blk,
            "box": box,
            "inferred_arm": inferred_arm,
            "side_match": side_match,
            "verify": ver,
            "verify_match": verify_match,
        }
        results.append(item)
        print(
            f"[{clip}] hand={row['hand']} inferred={inferred_arm} side_ok={side_match} "
            f"blk={blk['bbox_xyxy']} box={box['bbox_xyxy']} "
            f"verify={ver['success']} (gt={expected_pass}, match={verify_match}) "
            f"ms=({blk['latency_ms']},{box['latency_ms']},{ver['latency_ms']})",
            flush=True,
        )

        # 拼接单条可视化证据（左：首帧定位框；右：终帧验收结果）
        s_vis = start_im.copy()
        sd = ImageDraw.Draw(s_vis)
        if blk["ok"]:
            sd.rectangle(blk["bbox_xyxy"], outline=(0, 255, 80), width=4)
            sd.text((blk["bbox_xyxy"][0], max(0, blk["bbox_xyxy"][1] - 14)), "block", fill=(0, 255, 80))
        if box["ok"]:
            sd.rectangle(box["bbox_xyxy"], outline=(0, 210, 255), width=4)
            sd.text((box["bbox_xyxy"][0], max(0, box["bbox_xyxy"][1] - 14)), "box", fill=(0, 210, 255))
        sd.rectangle([0, 0, 260, 24], fill=(0, 0, 0))
        sd.text((6, 5), f"{clip} start | arm={inferred_arm}", fill=(255, 255, 255))

        e_vis = end_im.copy()
        ed = ImageDraw.Draw(e_vis)
        color = (0, 230, 80) if ver["success"] else (255, 70, 70)
        ed.rectangle([0, 0, 320, 24], fill=(0, 0, 0))
        ed.text(
            (6, 5),
            f"{clip} end | VLM={'PASS' if ver['success'] else 'FAIL'} GT={row['review'].upper()}",
            fill=color,
        )
        pair = Image.new("RGB", (640, 240))
        pair.paste(s_vis.resize((320, 240)), (0, 0))
        pair.paste(e_vis.resize((320, 240)), (320, 0))
        tiles.append(pair)

    # 拼出总览图（2 列 × ceil(N/2) 行）
    cols = 2
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * 640, rows * 240), (20, 20, 20))
    for i, tile in enumerate(tiles):
        r, c = divmod(i, cols)
        sheet.paste(tile, (c * 640, r * 240))
    sheet_path = out_dir / "cosmos_real19_eval_sheet.jpg"
    sheet.save(sheet_path, quality=88)

    n = len(results)
    summary = {
        "model_path": engine.model_path,
        "load_seconds": engine.load_seconds,
        "total_clips": n,
        "block_detected": sum(1 for r in results if r["block"]["ok"]),
        "box_detected": sum(1 for r in results if r["box"]["ok"]),
        "arm_side_correct": sum(1 for r in results if r["side_match"] is True),
        "verify_correct": sum(1 for r in results if r["verify_match"]),
        "mean_ground_latency_ms": round(
            float(np.mean([r["block"]["latency_ms"] for r in results] + [r["box"]["latency_ms"] for r in results])),
            1,
        ),
        "mean_verify_latency_ms": round(float(np.mean([r["verify"]["latency_ms"] for r in results])), 1),
        "sheet_path": str(sheet_path),
        "clips": results,
    }
    (out_dir / "cosmos_real19_eval.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def serve(engine: CosmosPerceptionEngine, host: str, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, body: dict) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(200, {"ok": True, "model": engine.model_path})
            else:
                self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            img_bytes = base64.b64decode(payload["image_png_b64"])
            image = Image.open(io.BytesIO(img_bytes)).convert("RGB")
            if self.path == "/segment":
                prompt = str(payload.get("prompt", "orange foam block"))
                res = engine.ground_object(image, prompt)
                rgb = np.asarray(image)
                if res["ok"]:
                    mask = bbox_to_refined_mask(rgb, res["bbox_xyxy"], prompt)
                else:
                    mask = np.zeros(rgb.shape[:2], dtype=bool)
                self._send_json(
                    200,
                    {
                        "ok": res["ok"],
                        "bbox_xyxy": res["bbox_xyxy"],
                        "confidence": res["confidence"],
                        "latency_ms": res["latency_ms"],
                        "mask": mask.astype(int).tolist(),
                    },
                )
            elif self.path == "/verify":
                self._send_json(200, engine.verify_task_outcome(image))
            else:
                self._send_json(404, {"ok": False, "error": "unknown endpoint"})

        def log_message(self, fmt: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    print(f"[ASPIRE Cosmos Perception] serving on http://{host}:{port} (model={engine.model_path})", flush=True)
    server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="ASPIRE Cosmos-Reason2-2B 感知与视觉验收服务")
    parser.add_argument("--model", default=DEFAULT_MODEL_PATH)
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--batch-eval", type=Path, default=None, help="离线批量评测目录（含 index.json）")
    parser.add_argument("--out-dir", type=Path, default=Path("/data/ljy/kuavo_vla/aspire_perception_eval"))
    args = parser.parse_args()

    engine = CosmosPerceptionEngine(args.model, device=args.device)
    if args.batch_eval is not None:
        summary = run_batch_eval(engine, args.batch_eval, args.out_dir)
        print(
            json.dumps({k: v for k, v in summary.items() if k != "clips"}, ensure_ascii=False, indent=2),
            flush=True,
        )
    else:
        serve(engine, args.host, args.port)


if __name__ == "__main__":
    main()
