#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=================================================================
 policy_server_lite.py
   torch-free 客户端配套的 GR00T 推理服务端
=================================================================
这一段跑在 GPU 服务器上,**内部依赖 torch + gr00t**;
对外的 ZMQ 协议改成纯 pickle, 因此远端客户端可以零 torch。

与 gr00t.eval.run_gr00t_server 的关系:
  - 模型加载、modality 注册等完全沿用 gr00t.policy.Gr00tPolicy
  - 仅把 TorchSerializer 替换成 pickle, 其他逻辑保持一致

启动:
  cd /workspace/myvla/Isaac-GR00T
  uv run python policy_server_lite.py \
      --model-path /workspace/myvla/outputs/grootn1.7_leju \
      --modality-config-path examples/leju/leju_config.py \
      --device cuda:0 \
      --host 0.0.0.0 --port 5555

客户端使用 policy_client_lite.PolicyClientLite 连接。
=================================================================
"""

import argparse
import importlib.util
import pickle
import signal
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict

import zmq


# ---------------------------------------------------------------
def import_modality_config_file(path: str):
    """触发 leju_config.py 里的 register_modality_config(...) 注册。"""
    p = Path(path).resolve()
    if not p.exists():
        raise FileNotFoundError(p)
    spec = importlib.util.spec_from_file_location("user_modality_cfg", str(p))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["user_modality_cfg"] = mod
    spec.loader.exec_module(mod)
    print(f"[OK] modality config registered from {p}", flush=True)


# ---------------------------------------------------------------
class PolicyServerLite:
    def __init__(self, args):
        self.args = args

        # 1) 先注册 modality (微调时是怎么写的, 部署时也得照样 import)
        if args.modality_config_path:
            import_modality_config_file(args.modality_config_path)

        # 2) 加载 GR00T policy (这里需要 torch + gr00t)
        from gr00t.data.embodiment_tags import EmbodimentTag
        from gr00t.policy import Gr00tPolicy

        print(f"[INFO] loading model from {args.model_path} on {args.device} ...",
              flush=True)
        t0 = time.time()
        self.policy = Gr00tPolicy(
            model_path=args.model_path,
            embodiment_tag=EmbodimentTag.NEW_EMBODIMENT,
            device=args.device,
            strict=args.strict,
        )
        print(f"[OK] model loaded in {time.time() - t0:.1f}s", flush=True)

        # 3) 起 ZMQ REP socket
        self.ctx = zmq.Context.instance()
        self.sock = self.ctx.socket(zmq.REP)
        self.sock.setsockopt(zmq.LINGER, 0)
        bind_addr = f"tcp://{args.host}:{args.port}"
        self.sock.bind(bind_addr)
        print(f"[OK] Server is ready and listening on {bind_addr}", flush=True)

        self._running = True
        signal.signal(signal.SIGINT,  self._sigterm)
        signal.signal(signal.SIGTERM, self._sigterm)

    def _sigterm(self, *_):
        print("\n[INFO] caught SIGINT/SIGTERM, shutting down ...", flush=True)
        self._running = False

    # -----------------------------------------------------------
    def _handle_get_action(self, obs: Dict[str, Any]) -> Dict[str, Any]:
        """调用 policy.get_action, 兼容返回 dict 或 (dict, info) 两种形态。"""
        result = self.policy.get_action(obs)
        if isinstance(result, tuple):
            result = result[0]
        if not isinstance(result, dict):
            raise TypeError(
                f"Gr00tPolicy.get_action returned {type(result).__name__}; expected dict"
            )

        # action 字典里如果是 torch.Tensor, 转成 numpy 再走 pickle
        # (虽然 torch.Tensor 也能 pickle, 但客户端是 torch-free 的, 必须 detach)
        out = {}
        for k, v in result.items():
            if hasattr(v, "detach") and hasattr(v, "cpu") and hasattr(v, "numpy"):
                # torch.Tensor
                out[k] = v.detach().cpu().numpy()
            else:
                out[k] = v
        return out

    # -----------------------------------------------------------
    def run(self):
        poller = zmq.Poller()
        poller.register(self.sock, zmq.POLLIN)
        n_calls = 0
        while self._running:
            socks = dict(poller.poll(timeout=200))
            if self.sock not in socks:
                continue

            try:
                raw = self.sock.recv()
            except zmq.ZMQError as e:
                if not self._running:
                    break
                print(f"[ERR] recv failed: {e}", flush=True)
                continue

            try:
                req = pickle.loads(raw)
            except Exception as e:
                self._send_error(f"failed to unpickle request: {e}")
                continue

            if not isinstance(req, dict) or "endpoint" not in req:
                self._send_error("bad request: expect dict with 'endpoint'")
                continue

            ep = req["endpoint"]

            if ep == "ping":
                self._send({"status": "ok"})

            elif ep == "kill":
                self._send({"status": "ok"})
                print("[INFO] kill requested by client", flush=True)
                self._running = False
                break

            elif ep == "get_action":
                obs = req.get("data", {})
                t0 = time.time()
                try:
                    action = self._handle_get_action(obs)
                except Exception as e:
                    tb = traceback.format_exc()
                    print(tb, flush=True)
                    self._send_error(f"{type(e).__name__}: {e}")
                    continue
                infer_ms = (time.time() - t0) * 1000
                n_calls += 1
                if n_calls % 20 == 1:
                    print(f"[infer] #{n_calls}  {infer_ms:.0f} ms", flush=True)
                self._send(action)

            else:
                self._send_error(f"unknown endpoint: {ep}")

        self._cleanup()

    def _send(self, obj: Any):
        self.sock.send(pickle.dumps(obj, protocol=4))

    def _send_error(self, msg: str):
        print(f"[ERR] {msg}", flush=True)
        self._send({"error": msg})

    def _cleanup(self):
        try:
            self.sock.close(linger=0)
            self.ctx.term()
        except Exception:
            pass
        print("[OK] server stopped.", flush=True)


# ---------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-path", required=True,
                    help="微调好的 checkpoint 目录, e.g. /workspace/myvla/outputs/grootn1.7_leju")
    ap.add_argument("--modality-config-path", default=None,
                    help="examples/leju/leju_config.py 的路径 (内部会 register_modality_config)")
    ap.add_argument("--device", default="cuda:0")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--strict", action="store_true", default=False)
    args = ap.parse_args()

    PolicyServerLite(args).run()


if __name__ == "__main__":
    main()
