#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=================================================================
 policy_client_lite.py
   torch-free 的 GR00T 推理客户端
=================================================================
依赖: pyzmq + numpy (不依赖 torch / gr00t)

与官方 PolicyClient / ExternalRobotInferenceClient 的区别:
  官方:  request/response 用 TorchSerializer (= torch.save/torch.load + zipfile)
        因此客户端必须装 torch
  本类:  request/response 用纯 pickle (numpy 数组天然支持 pickle)
        因此客户端零 torch
配套服务端: policy_server_lite.py

线协议 (ZMQ REQ/REP, body 是 pickle.dumps 的字典):
  ping     ->  req {"endpoint":"ping"}        resp {"status":"ok"}
  action   ->  req {"endpoint":"get_action",
                    "data": <obs_dict numpy>} resp <action_dict numpy>
                                              或 {"error": "<msg>"}
  kill     ->  req {"endpoint":"kill"}        服务端关闭后立即断开
=================================================================
"""

import pickle
import time
from typing import Any, Dict, Optional

import zmq


__all__ = ["PolicyClientLite"]


class PolicyClientLite:
    """官方 PolicyClient 的零-torch 替代实现。

    用法 (与官方接口尽量保持一致):

        client = PolicyClientLite(host="<gpu>", port=5555)
        assert client.ping()
        action_dict = client.get_action(obs_dict)
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 5555,
        timeout_ms: int = 15000,
        pickle_protocol: int = 4,
    ):
        self.host = host
        self.port = port
        self.timeout_ms = int(timeout_ms)
        self.pickle_protocol = pickle_protocol

        self._ctx: Optional[zmq.Context] = None
        self._sock: Optional[zmq.Socket] = None
        self._connect()

    # -----------------------------------------------------------
    # ZMQ 底层
    # -----------------------------------------------------------
    def _connect(self):
        # 清掉旧 socket
        self._close_socket()

        self._ctx = self._ctx or zmq.Context.instance()
        sock = self._ctx.socket(zmq.REQ)
        sock.setsockopt(zmq.LINGER, 0)
        sock.setsockopt(zmq.RCVTIMEO, self.timeout_ms)
        sock.setsockopt(zmq.SNDTIMEO, self.timeout_ms)
        sock.connect(f"tcp://{self.host}:{self.port}")
        self._sock = sock

    def _close_socket(self):
        if self._sock is not None:
            try:
                self._sock.close(linger=0)
            except Exception:
                pass
            self._sock = None

    def close(self):
        self._close_socket()
        if self._ctx is not None:
            try:
                self._ctx.term()
            except Exception:
                pass
            self._ctx = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    # -----------------------------------------------------------
    # 通信原语
    # -----------------------------------------------------------
    def _call(self, endpoint: str, data: Optional[Dict[str, Any]] = None) -> Any:
        """发送 {endpoint, data}, 返回 pickle.loads 后的 response。

        失败时:
          - 超时/IO 错误 -> 重建 socket 并抛出 RuntimeError
          - 服务端返回 {"error": "..."} -> 抛出 RuntimeError
        """
        if self._sock is None:
            self._connect()

        req = {"endpoint": endpoint}
        if data is not None:
            req["data"] = data
        payload = pickle.dumps(req, protocol=self.pickle_protocol)

        try:
            self._sock.send(payload)
            raw = self._sock.recv()
        except zmq.error.Again as e:
            # 超时, REQ socket 现在状态机错乱了, 必须重建
            self._connect()
            raise RuntimeError(
                f"PolicyServer @ {self.host}:{self.port} timed out "
                f"after {self.timeout_ms} ms ({endpoint})"
            ) from e
        except zmq.ZMQError as e:
            self._connect()
            raise RuntimeError(f"ZMQ error during {endpoint}: {e}") from e

        try:
            resp = pickle.loads(raw)
        except Exception as e:
            self._connect()
            raise RuntimeError(f"failed to unpickle response from server: {e}") from e

        if isinstance(resp, dict) and "error" in resp:
            raise RuntimeError(f"PolicyServer error: {resp['error']}")
        return resp

    # -----------------------------------------------------------
    # 对外接口
    # -----------------------------------------------------------
    def ping(self) -> bool:
        """探测服务端。失败时已经自动重建 socket, 不会抛出。"""
        try:
            resp = self._call("ping")
        except Exception:
            return False
        if isinstance(resp, dict):
            return resp.get("status") == "ok"
        return False

    def wait_for_server(self, retries: int = 10, interval_s: float = 1.0) -> bool:
        """阻塞等待服务端就绪。"""
        for i in range(retries):
            if self.ping():
                return True
            time.sleep(interval_s)
        return False

    def get_action(self, obs_dict: Dict[str, Any]) -> Dict[str, Any]:
        """请求一次推理。

        Args:
            obs_dict: GR00T obs 字典 (video/state/language)，
                      数值字段必须是 numpy.ndarray, 不能是 torch.Tensor

        Returns:
            action_dict: GR00T action 字典 (与服务端返回完全一致, 通常是
                         {"action.left_arm": (1,T,7), ...})。
        """
        resp = self._call("get_action", obs_dict)
        if not isinstance(resp, dict):
            raise RuntimeError(
                f"unexpected response type {type(resp).__name__}; expected dict"
            )
        return resp

    def kill_server(self) -> bool:
        """要求服务端退出。仅在你确定不再使用时调用。"""
        try:
            self._call("kill")
            return True
        except Exception:
            # 服务端可能在响应前就退出了, 这是正常的
            return True


# ---------------------------------------------------------------
# 命令行自检
# ---------------------------------------------------------------
def _smoke_test():
    import argparse
    import numpy as np

    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--task", default="pick up the card and place it on the table")
    args = ap.parse_args()

    c = PolicyClientLite(args.host, args.port, timeout_ms=15000)
    print(f"[ping] {c.ping()}")

    B, H, W = 1, 480, 640
    obs = {
        "video": {
            "head_cam_h":  np.zeros((B, 1, H, W, 3), dtype=np.uint8),
            "wrist_cam_l": np.zeros((B, 1, H, W, 3), dtype=np.uint8),
            "wrist_cam_r": np.zeros((B, 1, H, W, 3), dtype=np.uint8),
        },
        "state": {
            "left_arm":   np.zeros((B, 1, 7), dtype=np.float32),
            "left_hand":  np.zeros((B, 1, 6), dtype=np.float32),
            "right_arm":  np.zeros((B, 1, 7), dtype=np.float32),
            "right_hand": np.zeros((B, 1, 6), dtype=np.float32),
        },
        "language": {
            "annotation.human.action.task_description": [[args.task]],
        },
    }
    t0 = time.time()
    action = c.get_action(obs)
    dt = (time.time() - t0) * 1000
    print(f"[get_action] {dt:.1f} ms")
    for k, v in action.items():
        import numpy as _np
        v = _np.asarray(v)
        print(f"  {k:>22s}  shape={v.shape}  dtype={v.dtype}")


if __name__ == "__main__":
    _smoke_test()
