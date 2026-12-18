"""GR00T 推理服务（训练机上运行，需要 torch 和 gr00t）。

协议与 reference/kuavo-groot-deploy/policy_server_lite.py 兼容（ZMQ REP + pickle，端点 ping / get_action / kill），
另外：
- get_action 的观测里可以不给 "video"，改给 "video_jpeg": {话题名: JPEG 字节}。服务端按 profile 取三路话题，
  用与训练导出相同的方式（PIL 解码、头部旋转）处理成模型图像。上位机不必解码，单次请求约 0.2 MB。
- 返回的动作是 GR00T 已还原的绝对动作（手臂为绝对关节角），另加 "_server" 记录耗时和图像尺寸。
- 新增 info 端点，返回检查点、profile、去噪步数。

    python policy_server.py --model-path <checkpoint-N> --profile <profile.json> \
        --modality-config-path <leju_config.py> --host 127.0.0.1 --port 5555

默认只监听本机。机器人访问时用 SSH 端口转发，或在确认网络范围后显式改 --host。
"""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import pickle
import signal
import sys
import time
import traceback

import numpy as np
import zmq

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from pipeline.deploy.groot import mapping as M  # noqa: E402


def register_modality(path: str) -> None:
    spec = importlib.util.spec_from_file_location("kuavo_leju_config", str(Path(path).resolve()))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kuavo_leju_config"] = mod
    spec.loader.exec_module(mod)


class Server:
    def __init__(self, args):
        self.args = args
        self.map = map   # 逐张解码；parallel_decode 换成线程池
        self.profile = M.DeployProfile.load(args.profile)
        opt = lambda name: getattr(args, name, None)  # noqa: E731  # 测试脚本可以只给一部分参数
        from pipeline.deploy.groot import accel

        if opt("threads"):
            accel.limit_threads(args.threads)
        register_modality(args.modality_config_path)
        from gr00t.data.embodiment_tags import EmbodimentTag
        from gr00t.policy.gr00t_policy import Gr00tPolicy

        t0 = time.time()
        self.policy = Gr00tPolicy(embodiment_tag=EmbodimentTag.NEW_EMBODIMENT,
                                  model_path=args.model_path, device=args.device)
        self.policy.model.action_head.num_inference_timesteps = args.denoising_steps
        if opt("linear_vision_patch"):
            accel.linear_vision_patch(self.policy)
        backend = "cudagraphs" if opt("compile") else None
        if opt("batch_vision"):
            accel.batch_vision(self.policy, backend)
        if opt("cache_dit"):
            accel.cache_dit(self.policy, backend)
        if opt("fast_language"):
            accel.fast_backbone(self.policy, backend)
        if opt("decode_threads"):
            self.parallel_decode(args.decode_threads)
        print("[OK] 模型加载 %.1f s：%s" % (time.time() - t0, args.model_path), flush=True)
        if opt("warmup"):
            self.warmup(args.warmup)
        self.calls = 0
        self.running = True

    def parallel_decode(self, threads: int) -> None:
        """多线程解码 JPEG。PIL 解码时不占 Python 全局锁。"""
        from concurrent.futures import ThreadPoolExecutor

        self.map = ThreadPoolExecutor(max_workers=threads).map

    def warmup(self, n: int) -> None:
        """用假数据跑几次，把首次请求的开销（含编译）放在接真实请求之前。"""
        images = {k: np.zeros((480, 640, 3), np.uint8) for k in M.CAMERA_KEYS}
        obs = M.build_observation(images, np.zeros(26, np.float32), self.profile.task)
        for _ in range(n):
            t0 = time.time()
            self.policy.get_action(obs)
            print("[warmup] %.0f ms" % ((time.time() - t0) * 1000), flush=True)

    def observation(self, data: dict) -> dict:
        if "video_jpeg" in data:
            jpeg = data["video_jpeg"]
            for key in M.CAMERA_KEYS:
                if self.profile.topic_for(key) not in jpeg:
                    raise M.MappingError("缺少相机话题 %s" % self.profile.topic_for(key))

            def load(key):
                return M.model_image(key, M.decode_jpeg(jpeg[self.profile.topic_for(key)]), self.profile)

            images = dict(zip(M.CAMERA_KEYS, self.map(load, M.CAMERA_KEYS)))
            state = data["state26"]
            task = data.get("task", self.profile.task)
            if task != self.profile.task:
                raise M.MappingError("任务描述 %r 与训练数据 %r 不同" % (task, self.profile.task))
            return M.build_observation(images, state, task)
        return data  # 与 policy_server_lite 相同的已处理观测

    def get_action(self, data: dict) -> dict:
        t0 = time.time()
        obs = self.observation(data)
        t1 = time.time()
        action, _ = self.policy.get_action(obs)
        t2 = time.time()
        out = {k: np.asarray(v, dtype=np.float32) for k, v in action.items()}
        out["_server"] = {"decode_ms": (t1 - t0) * 1000, "infer_ms": (t2 - t1) * 1000,
                          "image_shapes": {k: list(v.shape) for k, v in obs["video"].items()}}
        return out

    def run(self):
        ctx = zmq.Context.instance()
        sock = ctx.socket(zmq.REP)
        sock.setsockopt(zmq.LINGER, 0)
        addr = "tcp://%s:%d" % (self.args.host, self.args.port)
        sock.bind(addr)
        print("[OK] 推理服务就绪 %s" % addr, flush=True)
        signal.signal(signal.SIGINT, self.stop)
        signal.signal(signal.SIGTERM, self.stop)
        poller = zmq.Poller()
        poller.register(sock, zmq.POLLIN)
        while self.running:
            if sock not in dict(poller.poll(200)):
                continue
            try:
                req = pickle.loads(sock.recv())
                ep = req.get("endpoint")
                if ep == "ping":
                    resp = {"status": "ok"}
                elif ep == "info":
                    resp = {"model_path": self.args.model_path, "profile": self.profile.to_json(),
                            "denoising_steps": self.args.denoising_steps, "calls": self.calls}
                elif ep == "get_action":
                    resp = self.get_action(req.get("data") or {})
                    self.calls += 1
                    if self.calls % 50 == 1:
                        print("[infer] #%d 解码 %.0f ms 推理 %.0f ms" % (
                            self.calls, resp["_server"]["decode_ms"], resp["_server"]["infer_ms"]), flush=True)
                elif ep == "kill":
                    resp = {"status": "ok"}
                    self.running = False
                else:
                    resp = {"error": "未知端点 %s" % ep}
            except Exception as e:  # 出错也要回包，否则客户端的 REQ 会卡住
                traceback.print_exc()
                resp = {"error": "%s: %s" % (type(e).__name__, e)}
            sock.send(pickle.dumps(resp, protocol=4))
        sock.close(linger=0)
        print("[OK] 服务已停止", flush=True)

    def stop(self, *_):
        self.running = False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-path", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--modality-config-path", required=True)
    ap.add_argument("--device", default="cuda:0")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--denoising-steps", type=int, default=4)
    # 加速开关，默认全关，见 accel.py
    ap.add_argument("--linear-vision-patch", action="store_true", help="图像块用线性投影代替 Conv3d")
    ap.add_argument("--threads", type=int, default=0, help="CPU 线程数，0 为不限制")
    ap.add_argument("--batch-vision", action="store_true", help="多路相机合批做视觉编码")
    ap.add_argument("--cache-dit", action="store_true", help="动作头缓存 K/V 和时间步参数")
    ap.add_argument("--fast-language", action="store_true", help="语言侧缓存位置编码，不算词表层和生成缓存")
    ap.add_argument("--compile", action="store_true", help="用 cudagraphs 编译上面三项中已启用的；要配合 --warmup")
    ap.add_argument("--decode-threads", type=int, default=0, help="JPEG 解码线程数，0 为逐张解码")
    ap.add_argument("--warmup", type=int, default=0, help="接请求前用假数据预热几次")
    Server(ap.parse_args()).run()


if __name__ == "__main__":
    main()
