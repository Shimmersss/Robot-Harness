"""推理服务客户端：ZMQ REQ + pickle，只依赖 pyzmq。兼容 Python 3.8。

协议与 reference/kuavo-groot-deploy/policy_client_lite.py 相同：
  {"endpoint": "ping"}                     -> {"status": "ok"}
  {"endpoint": "get_action", "data": obs}  -> 动作字典，出错时为 {"error": "..."}
  {"endpoint": "info"}                     -> 服务端的检查点、profile 等信息（本项目的 policy_server.py 才有）
"""

from __future__ import annotations

import pickle
import time


class PolicyError(RuntimeError):
    pass


class PolicyClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 5555, timeout_ms: int = 5000):
        import zmq  # 延迟导入：只用映射和离线逻辑时不需要 pyzmq

        self.zmq = zmq
        self.addr = "tcp://%s:%d" % (host, port)
        self.timeout_ms = int(timeout_ms)
        self.ctx = zmq.Context.instance()
        self.sock = None
        self._connect()

    def _connect(self):
        if self.sock is not None:
            self.sock.close(linger=0)
        zmq = self.zmq
        self.sock = self.ctx.socket(zmq.REQ)
        self.sock.setsockopt(zmq.LINGER, 0)
        self.sock.setsockopt(zmq.RCVTIMEO, self.timeout_ms)
        self.sock.setsockopt(zmq.SNDTIMEO, self.timeout_ms)
        self.sock.connect(self.addr)

    def call(self, endpoint: str, data=None):
        req = {"endpoint": endpoint}
        if data is not None:
            req["data"] = data
        try:
            self.sock.send(pickle.dumps(req, protocol=4))
            resp = pickle.loads(self.sock.recv())
        except self.zmq.ZMQError as e:
            self._connect()  # REQ 套接字超时后状态错乱，必须重建
            raise PolicyError("%s %s 失败：%s" % (self.addr, endpoint, e))
        if isinstance(resp, dict) and "error" in resp:
            raise PolicyError("服务端错误：%s" % resp["error"])
        return resp

    def ping(self) -> bool:
        try:
            return self.call("ping").get("status") == "ok"
        except PolicyError:
            return False

    def wait(self, seconds: float) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            if self.ping():
                return True
            time.sleep(1.0)
        return False

    def close(self):
        if self.sock is not None:
            self.sock.close(linger=0)
            self.sock = None
