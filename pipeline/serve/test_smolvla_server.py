"""真实 ZMQ 回环与张量转换测试。预测器使用已知数值，不加载权重或设备。"""
import io
import multiprocessing
from pathlib import Path
import socket
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from pipeline.deploy.groot import mapping as M
from pipeline.deploy.groot.client import PolicyClient, PolicyError
from pipeline.serve.smolvla_server import SmolServer, action_groups, as_batch

PROFILE = Path(__file__).resolve().parents[1] / "deploy/groot/profiles/foam-box-20261207.json"


def _serve(port):
    class Predictor:
        config = SimpleNamespace(chunk_size=50, action_feature=SimpleNamespace(shape=(26,)), num_steps=10)

        def reset(self):
            pass

        def predict_action_chunk(self, batch):
            assert batch["observation.images.camera1"].shape == (1, 3, 8, 10)
            return batch["observation.state"][:, None].repeat(1, 50, 1) + 0.125

    args = SimpleNamespace(port=port, profile=PROFILE, device="cpu", model_path="local-check")
    with patch("pipeline.serve.smolvla_server.load_policy", return_value=(Predictor(), lambda a: a, lambda b: b)):
        SmolServer(args).run()


class SmolTest(unittest.TestCase):
    def setUp(self):
        self.profile = M.DeployProfile.load(PROFILE)
        self.images = {k: np.full((8, 10, 3), (255, 0, 64), dtype=np.uint8) for k in M.CAMERA_KEYS}
        self.state = np.arange(26, dtype=np.float32) / 32

    def test_grip_roundtrip(self):
        obs = M.build_observation(self.images, self.state, self.profile.task)
        batch = as_batch(obs, self.profile.task, 16)
        vector = batch["observation.state"].numpy()
        self.assertEqual(vector.shape, (1, 16))
        self.assertEqual(vector[0, 7], self.state[[7, 9, 10, 11, 12]].mean())
        np.testing.assert_allclose(batch["observation.images.camera1"][0, :, 0, 0].numpy(), [1, 0, 64 / 255])
        thumb = {"left_hand": {"action_median": 0.2}, "right_hand": {"action_median": 0.7}}
        chunk = np.broadcast_to(vector, (1, 50, 16))
        out = M.action_chunk(action_groups(chunk, 16, thumb))
        self.assertEqual(out.shape, (16, 26))
        np.testing.assert_allclose(out[0, [8, 21]], [0.2, 0.7])
        np.testing.assert_allclose(out[0, 13:20], self.state[13:20])
        with self.assertRaises(ValueError):
            action_groups(chunk, 16)

    def test_invalid_chunk(self):
        for shape in ((3, 16, 26), (1, 15, 26), (1, 16, 25)):
            with self.assertRaises(ValueError):
                action_groups(np.zeros(shape), 26)
        with self.assertRaises(ValueError):
            action_groups(np.full((1, 16, 26), np.nan), 26)

    def test_local_protocol(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        proc = multiprocessing.get_context("spawn").Process(target=_serve, args=(port,))
        proc.start()
        client = PolicyClient(port=port, timeout_ms=2000)
        try:
            self.assertTrue(client.wait(20))
            self.assertEqual(client.call("info")["profile"], self.profile.to_json())
            payload = io.BytesIO()
            Image.fromarray(self.images["head_cam_h"]).save(payload, format="JPEG")
            data = {"task": self.profile.task, "state26": self.state,
                    "video_jpeg": {topic: payload.getvalue() for topic in self.profile.camera_topics.values()}}
            for request in (data, M.build_observation(self.images, self.state, self.profile.task)):
                result = M.action_chunk(client.call("get_action", request))
                self.assertEqual(result.shape, (16, 26))
                np.testing.assert_allclose(result[0], self.state + 0.125)
            with self.assertRaises(PolicyError):
                client.call("get_action", {**data, "task": "wrong task"})
            self.assertTrue(client.ping())
            self.assertEqual(client.call("kill")["status"], "ok")
            proc.join(timeout=8)
            self.assertEqual(proc.exitcode, 0)
        finally:
            client.close()
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=5)
