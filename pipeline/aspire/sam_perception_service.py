"""5090-2 轻量 SAM2/SAM 分割服务（服务端 + 本机零重型依赖客户端与配置持久化）。

服务端运行在训练机 5090-2（`/data/ljy/kuavo_vla/sam_perception_service.py`）：
- 默认加载 `facebook/sam2.1-hiera-tiny`（约 155 MB 权重、峰值显存 < 800 MiB），
  对单张 640×480 Kuavo 头部图像按 `point_1000` / `box_1000` 提示输出像素级二值分割掩码（约 25–60 ms）；
- 提供 `GET /healthz` 与 `POST /segment` 两个 JSON 接口。

客户端运行在本机 ASPIRE 工作台与 L2 沙盒编译器内：
- 仅依赖 Python 标准库（+ 解析掩码时用 numpy/PIL），自动绕过局域网代理直连 `5090-2`；
- 端点地址持久化保存在 `runs/.platform/aspire_sam.local.json`（不进 git），支持 Web 页配置与一键测活。
"""

from __future__ import annotations

import argparse
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request

ROOT = Path(__file__).resolve().parents[2] if len(Path(__file__).resolve().parents) >= 3 else Path(__file__).resolve().parent
SAM_CONFIG_PATH = ROOT / "runs" / ".platform" / "aspire_sam.local.json"
DEFAULT_SAM_URL = "http://127.0.0.1:9102"


def _agent_api():
    from pipeline.aspire import agent_api
    return agent_api


def load_sam_config(config_path: Path | None = None) -> dict[str, Any]:
    """读取本机 SAM 远程分割服务配置（环境变量 KUAVO_ASPIRE_SAM_URL 优先）。"""
    env_url = os.environ.get("KUAVO_ASPIRE_SAM_URL", "").strip()
    path = config_path or SAM_CONFIG_PATH
    saved: dict[str, Any] = {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            saved = data
    except (OSError, ValueError):
        pass
    base_url = env_url or str(saved.get("base_url") or DEFAULT_SAM_URL).strip().rstrip("/")
    enabled = bool(saved.get("enabled", True))
    timeout_s = max(2.0, min(30.0, float(saved.get("timeout_s", 10.0))))
    return {
        "enabled": enabled,
        "base_url": base_url,
        "timeout_s": timeout_s,
        "env_override": bool(env_url),
    }


def save_sam_config(body: dict[str, Any], config_path: Path | None = None) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError("请求体必须为 JSON 对象")
    raw_url = str(body.get("base_url") or "").strip()
    base_url, _ = _agent_api().normalize_base_url(raw_url)
    enabled = bool(body.get("enabled", True))
    timeout_s = max(2.0, min(30.0, float(body.get("timeout_s", 10.0))))
    path = config_path or SAM_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"enabled": enabled, "base_url": base_url.rstrip("/"), "timeout_s": timeout_s}
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(path)
    return load_sam_config(config_path=config_path)


def check_sam_health(base_url: str | None = None, *, timeout_s: float = 3.5) -> dict[str, Any]:
    """探测 5090-2 轻量 SAM 服务是否在线（纯只读）。"""
    cfg = load_sam_config()
    url_base = (base_url or cfg["base_url"]).strip().rstrip("/")
    if not url_base:
        return {"ok": False, "base_url": "", "error": "未配置 SAM 服务地址"}
    endpoint = url_base + "/healthz"
    opener = _agent_api().build_api_opener(endpoint)
    req = Request(endpoint, headers={"Accept": "application/json", "User-Agent": "kuavo-aspire-sam/1.0"})
    t0 = time.monotonic()
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            raw = resp.read(256 * 1024).decode("utf-8", errors="replace")
        data = json.loads(raw)
        return {
            "ok": bool(data.get("ok", True)),
            "base_url": url_base,
            "model": str(data.get("model") or ""),
            "device": str(data.get("device") or ""),
            "vram_mb": data.get("vram_mb"),
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
        }
    except HTTPError as exc:
        detail = _agent_api().extract_http_error_detail(exc)
        return {"ok": False, "base_url": url_base, "error": f"HTTP {exc.code}" + (f"：{detail}" if detail else "")}
    except (URLError, OSError, ValueError) as exc:
        return {"ok": False, "base_url": url_base, "error": str(exc)}


def request_sam_mask(
    upright_rgb_bytes: bytes,
    *,
    point_1000: tuple[float, float] | list[float] | None = None,
    box_1000: tuple[float, float, float, float] | list[float] | None = None,
    neg_points_1000: list[list[float]] | None = None,
    base_url: str | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """向远程 SAM 分割服务发送转正 RGB 图像与 0–1000 归一化点/框提示，返回二值 PNG 掩码与元数据。"""
    cfg = load_sam_config()
    if not cfg["enabled"] and not base_url:
        raise RuntimeError("SAM 分割服务已禁用")
    url_base = (base_url or cfg["base_url"]).strip().rstrip("/")
    endpoint = url_base + "/segment"
    payload: dict[str, Any] = {
        "image_b64": base64.b64encode(upright_rgb_bytes).decode("ascii"),
    }
    if point_1000 is not None:
        payload["point_1000"] = [float(point_1000[0]), float(point_1000[1])]
    if box_1000 is not None and len(box_1000) == 4:
        payload["box_1000"] = [float(v) for v in box_1000]
    if neg_points_1000:
        payload["neg_points_1000"] = [[float(p[0]), float(p[1])] for p in neg_points_1000]

    opener = _agent_api().build_api_opener(endpoint)
    req = Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    t_out = float(timeout_s if timeout_s is not None else cfg["timeout_s"])
    try:
        with opener.open(req, timeout=t_out) as resp:
            raw = resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace")
        res = json.loads(raw)
        if not res.get("ok"):
            raise RuntimeError(str(res.get("error") or "SAM 返回失败"))
        return res
    except HTTPError as exc:
        detail = _agent_api().extract_http_error_detail(exc)
        raise RuntimeError(f"SAM 服务返回 HTTP {exc.code}" + (f"：{detail}" if detail else "")) from None
    except (URLError, OSError, ValueError) as exc:
        raise RuntimeError(f"SAM 服务连接失败：{exc}") from None


# ---------------------------------------------------------------------------
# 以下为部署在 5090-2 上的轻量 SAM2/SAM HTTP 推理服务实现
# ---------------------------------------------------------------------------


class _LightweightSAMEngine:
    """加载 SAM2.1（默认 facebook/sam2.1-hiera-base-plus）或 sam-vit-base，自动按显卡架构选最优精度。"""

    def __init__(self, model_id: str, device: str = "cuda:0") -> None:
        import torch
        import transformers

        self.model_id = model_id
        self.device = device if (device.startswith("cuda") and torch.cuda.is_available()) else "cpu"
        if self.device.startswith("cuda"):
            major, _minor = torch.cuda.get_device_capability(self.device)
            if major >= 8 and torch.cuda.is_bf16_supported():
                self.dtype = torch.bfloat16
            elif major >= 7:
                self.dtype = torch.float16
            else:
                # Pascal (sm_61, e.g. TITAN X) lacks bf16 and has 1/64-rate fp16; fp32 is full speed (~11 TFLOPS)
                self.dtype = torch.float32
        else:
            self.dtype = torch.float32
        self.is_sam2 = "sam2" in model_id.lower() and hasattr(transformers, "Sam2Model")

        if self.is_sam2:
            self.processor = transformers.Sam2Processor.from_pretrained(model_id)
            self.model = transformers.Sam2Model.from_pretrained(model_id, torch_dtype=self.dtype).to(self.device)
        else:
            self.processor = transformers.SamProcessor.from_pretrained(model_id)
            self.model = transformers.SamModel.from_pretrained(model_id, torch_dtype=self.dtype).to(self.device)
        self.model.eval()

    def vram_mb(self) -> float | None:
        import torch

        if not self.device.startswith("cuda") or not torch.cuda.is_available():
            return None
        return round(torch.cuda.memory_allocated(self.device) / (1024.0 * 1024.0), 1)

    def segment(
        self,
        image_bytes: bytes,
        *,
        point_1000: list[float] | None = None,
        box_1000: list[float] | None = None,
        neg_points_1000: list[list[float]] | None = None,
    ) -> dict[str, Any]:
        import numpy as np
        from PIL import Image
        import torch

        t0 = time.monotonic()
        im = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        w, h = im.size

        pts_px: list[list[float]] = []
        lbls: list[int] = []
        if point_1000 is not None and len(point_1000) == 2:
            px = max(0.0, min(w - 1.0, float(point_1000[0]) / 1000.0 * w))
            py = max(0.0, min(h - 1.0, float(point_1000[1]) / 1000.0 * h))
            pts_px.append([px, py])
            lbls.append(1)
        for np_pt in neg_points_1000 or []:
            if len(np_pt) == 2:
                pts_px.append([
                    max(0.0, min(w - 1.0, float(np_pt[0]) / 1000.0 * w)),
                    max(0.0, min(h - 1.0, float(np_pt[1]) / 1000.0 * h)),
                ])
                lbls.append(0)

        boxes_px = None
        if box_1000 is not None and len(box_1000) == 4:
            x1, y1, x2, y2 = [float(v) for v in box_1000]
            bx1 = max(0.0, min(w - 1.0, min(x1, x2) / 1000.0 * w))
            by1 = max(0.0, min(h - 1.0, min(y1, y2) / 1000.0 * h))
            bx2 = max(bx1 + 2.0, min(w - 1.0, max(x1, x2) / 1000.0 * w))
            by2 = max(by1 + 2.0, min(h - 1.0, max(y1, y2) / 1000.0 * h))
            boxes_px = [[[bx1, by1, bx2, by2]]]

        if not pts_px and boxes_px is None:
            pts_px = [[w * 0.5, h * 0.5]]
            lbls = [1]

        proc_kwargs: dict[str, Any] = {"images": im, "return_tensors": "pt"}
        if pts_px:
            if self.is_sam2:
                proc_kwargs["input_points"] = [[pts_px]]
                proc_kwargs["input_labels"] = [[lbls]]
            else:
                proc_kwargs["input_points"] = [pts_px]
                proc_kwargs["input_labels"] = [lbls]
        if boxes_px is not None:
            proc_kwargs["input_boxes"] = boxes_px

        inputs = self.processor(**proc_kwargs)
        inputs_dev: dict[str, Any] = {}
        for k, v in inputs.items():
            if hasattr(v, "to"):
                if getattr(v, "is_floating_point", lambda: False)():
                    inputs_dev[k] = v.to(device=self.device, dtype=self.dtype)
                else:
                    inputs_dev[k] = v.to(device=self.device)
            else:
                inputs_dev[k] = v

        with torch.inference_mode():
            outputs = self.model(**inputs_dev, multimask_output=True)

        orig_sizes = inputs["original_sizes"]
        if self.is_sam2:
            post_masks = self.processor.post_process_masks(
                outputs.pred_masks.float().cpu(),
                orig_sizes,
                binarize=True,
            )[0]
            scores = outputs.iou_scores.float().cpu().reshape(-1).numpy()
            masks_np = post_masks.reshape(-1, h, w).numpy() > 0.5
        else:
            reshaped = inputs["reshaped_input_sizes"]
            post_masks = self.processor.image_processor.post_process_masks(
                outputs.pred_masks.float().cpu(),
                orig_sizes.cpu(),
                reshaped.cpu(),
            )[0]
            scores = outputs.iou_scores.float().cpu().reshape(-1).numpy()
            masks_np = post_masks.reshape(-1, h, w).numpy() > 0.5

        best_idx = int(np.argmax(scores))
        # 对单点提示的小物体，避免误选整张桌面背景（面积 > 45% 画面且有更小高分掩码时优先选紧凑目标）
        if boxes_px is None and len(masks_np) > 1:
            areas = [int(m.sum()) for m in masks_np]
            if areas[best_idx] > 0.45 * w * h:
                compact = [i for i, a in enumerate(areas) if 25 <= a <= 0.35 * w * h]
                if compact:
                    best_idx = max(compact, key=lambda i: float(scores[i]))

        mask = masks_np[best_idx]
        ys, xs = np.where(mask)
        area_px = int(len(xs))
        if area_px > 0:
            bbox_px = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
            centroid_px = [round(float(xs.mean()), 1), round(float(ys.mean()), 1)]
        else:
            bbox_px = [0, 0, 0, 0]
            centroid_px = [w * 0.5, h * 0.5]

        mask_img = Image.fromarray((mask.astype(np.uint8) * 255), mode="L")
        buf = io.BytesIO()
        mask_img.save(buf, format="PNG", optimize=True)
        return {
            "ok": True,
            "model": self.model_id,
            "score": round(float(scores[best_idx]), 4),
            "area_px": area_px,
            "width": w,
            "height": h,
            "bbox_px": bbox_px,
            "centroid_px": centroid_px,
            "mask_png_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
        }


def run_sam_http_server(host: str, port: int, model_id: str, device: str) -> None:
    engine = _LightweightSAMEngine(model_id=model_id, device=device)
    print(f"[SAM2] 已加载 {engine.model_id} on {engine.device} (VRAM={engine.vram_mb()} MiB)，监听 http://{host}:{port}", flush=True)

    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, obj: dict[str, Any], code: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path.split("?")[0] == "/healthz":
                self._send_json({
                    "ok": True,
                    "model": engine.model_id,
                    "device": engine.device,
                    "vram_mb": engine.vram_mb(),
                })
                return
            self._send_json({"ok": False, "error": "not found"}, 404)

        def do_POST(self) -> None:
            if self.path.split("?")[0] != "/segment":
                self._send_json({"ok": False, "error": "not found"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 1 <= length <= 12 * 1024 * 1024:
                    self._send_json({"ok": False, "error": "payload size invalid"}, 413)
                    return
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                img_b64 = str(body.get("image_b64") or "")
                if not img_b64:
                    self._send_json({"ok": False, "error": "missing image_b64"}, 400)
                    return
                result = engine.segment(
                    base64.b64decode(img_b64),
                    point_1000=body.get("point_1000"),
                    box_1000=body.get("box_1000"),
                    neg_points_1000=body.get("neg_points_1000"),
                )
                self._send_json(result, 200)
            except Exception as exc:
                self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description="本机/远端 SAM2/SAM 分割 HTTP 服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9102)
    parser.add_argument("--model", default="facebook/sam2.1-hiera-base-plus")
    parser.add_argument("--device", default="cuda:0")
    args = parser.parse_args()
    run_sam_http_server(args.host, args.port, args.model, args.device)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
