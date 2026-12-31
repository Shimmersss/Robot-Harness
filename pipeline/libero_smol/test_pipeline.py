"""不加载权重或仿真器，核对示范切窗、观测格式与两端传输。"""

from importlib.util import find_spec
from io import BytesIO
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HAS_DEPS = all(find_spec(name) is not None for name in ("numpy", "torch", "PIL", "scipy"))
if HAS_DEPS:
    import numpy as np
    import torch
    from scipy.spatial.transform import Rotation

    from pipeline.libero_smol import collect, rollout, serve, train


@unittest.skipUnless(HAS_DEPS, "LIBERO 离线测试需要 numpy、torch、Pillow 和 scipy")
class PipelineTest(unittest.TestCase):
    def test_window_stops_at_episode_end(self):
        actions = np.arange(2 * collect.FRAMES * 7).reshape(2, collect.FRAMES, 7)
        end = collect.FRAMES - 1
        first = collect.FRAMES - train.CHUNK
        block, pad = train.windows(actions, np.array([1, 0, 1]), np.array([first, end, end - 1]))
        self.assertEqual(pad.dtype, np.bool_)
        np.testing.assert_array_equal((~pad).sum(axis=1), [train.CHUNK, 1, 2])
        np.testing.assert_array_equal(block[0], actions[1, first:])
        np.testing.assert_array_equal(block[1, ~pad[1]], actions[0, -1:])
        np.testing.assert_array_equal(block[2, ~pad[2]], actions[1, -2:])
        self.assertTrue((block[1] == actions[0, -1]).all())

    def test_orientation_and_camera_order(self):
        self.assertIs(rollout.pack_images, collect.pack_images)
        self.assertIs(rollout.pack_state, collect.pack_state)
        self.assertEqual(collect.TASK, train.TASK)
        self.assertEqual(collect.TASK, serve.TASK)
        main = np.zeros((256, 256, 3), dtype=np.uint8)
        main[0] = [31, 97, 219]
        wrist = np.full_like(main, [194, 121, 33])
        obs = dict(agentview_image=main, robot0_eye_in_hand_image=wrist,
                   robot0_eef_pos=[0.5, -0.1, 0.2], robot0_gripper_qpos=[0.02, -0.02])
        for angle in (np.pi - 0.01, np.pi + 0.01):
            obs["robot0_eef_quat"] = Rotation.from_rotvec([angle, 0, 0]).as_quat()
            state = rollout.pack_state(obs)
            self.assertEqual(state.dtype, np.float32)
            np.testing.assert_allclose(state, [0.5, -0.1, 0.2, angle, 0, 0, 0.02, -0.02])
        scene, hand = rollout.pack_images(obs)
        np.testing.assert_array_equal(scene, main[::-1])
        np.testing.assert_array_equal(hand, wrist[::-1])

    def test_client_packet_decodes_in_training_order(self):
        # 仅连接内存中的字节流，禁止打开网络连接。分批接收测试长度前缀与短读。
        main = np.full((256, 256, 3), [220, 95, 32], dtype=np.uint8)
        wrist = np.full_like(main, [46, 109, 211])
        state = np.arange(8, dtype=np.float32)
        expected = np.arange(train.CHUNK * 7, dtype=np.float32).reshape(-1, 7)
        response = BytesIO()
        np.savez(response, action=expected, inference_s=0., server_s=0.)
        reply = response.getvalue()
        stream = BytesIO(struct.pack("!I", len(reply)) + reply)
        request = BytesIO()
        policy = rollout.Policy(port=None)
        policy.conn = SimpleNamespace(sendall=request.write, recv=lambda n: stream.read(min(n, 3)))
        with patch.object(rollout.socket, "create_connection", side_effect=AssertionError("测试禁止联网")):
            actions, timing = policy.predict((main, wrist), state, index=4, step=12)
        np.testing.assert_array_equal(actions, expected)
        packet = request.getvalue()
        self.assertEqual(struct.unpack("!I", packet[:4])[0], len(packet) - 4)
        self.assertEqual(timing["request_bytes"], len(packet) - 4)
        index, step, (scene, hand, vector) = serve.observation(packet[4:])
        self.assertEqual((index, step), (4, 12))
        np.testing.assert_array_equal(vector, state)
        np.testing.assert_allclose(scene, main, atol=3)
        np.testing.assert_allclose(hand, wrist, atol=3)

        def tokenizer(text, **kwargs):
            self.assertEqual(text, [collect.TASK + "\n"])
            return SimpleNamespace(input_ids=torch.tensor([[1]]), attention_mask=torch.tensor([[1]]))

        processor = SimpleNamespace(tokenizer=tokenizer)
        model = SimpleNamespace(vlm_with_expert=SimpleNamespace(processor=processor))
        policy = SimpleNamespace(config=SimpleNamespace(device="cpu", tokenizer_max_length=1), model=model)
        stats = {"task": collect.TASK, "state": {"mean": [1.] * 8, "std": [2.] * 8}}
        batch = train.batch_inputs(policy, stats, scene[None], hand[None], vector[None])
        for key, image in zip(train.KEYS, (scene, hand), strict=True):
            np.testing.assert_allclose(batch[key][0].numpy(), image.transpose(2, 0, 1) / 255.)
        np.testing.assert_array_equal(batch["observation.state"][0].numpy(), (state - 1.) / 2.)


if __name__ == "__main__":
    unittest.main()
