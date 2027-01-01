import unittest

try:
    import torch
    from lerobot.policies.act.configuration_act import ACTConfig
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.configs.types import FeatureType, PolicyFeature

    from pipeline.act.train import CHUNK, Trainer
except ImportError as error:  # 本机项目环境只装了 LeRobot 的数据读写依赖
    raise unittest.SkipTest(str(error)) from error


def policy():
    torch.manual_seed(0)
    return ACTPolicy(ACTConfig(
        input_features={"observation.state": PolicyFeature(FeatureType.STATE, (26,)),
                        **{f"observation.images.{k}": PolicyFeature(FeatureType.VISUAL, (3, 64, 64)) for k in "abc"}},
        output_features={"action": PolicyFeature(FeatureType.ACTION, (26,))}, chunk_size=CHUNK, n_action_steps=CHUNK,
        dim_model=32, dim_feedforward=32, n_heads=2, n_encoder_layers=1, n_vae_encoder_layers=1, dropout=0.0,
        pretrained_backbone_weights=None, device="cpu"))


def batch(ended):
    """ended 指明哪些样本离结尾不足 2 秒。"""
    n, ended = len(ended), torch.tensor(ended)
    pad = torch.zeros(n, 2 * CHUNK, dtype=torch.bool)
    pad[ended, CHUNK:] = True
    return {"observation.state": torch.randn(n, 2, 26), "observation.state_is_pad": torch.stack([ended & False, ended], 1),
            "action": torch.randn(n, 2 * CHUNK, 26), "action_is_pad": pad,
            **{f"observation.images.{k}": torch.rand(n, 2, 3, 64, 64) for k in "abc"}}


class TrainerTest(unittest.TestCase):
    def test_predictor_and_encoder_both_learn(self):
        model = Trainer(policy(), 1.0).train()
        loss, logs = model(batch([False, False, True]))
        loss.backward()
        self.assertIn("spread", logs)
        for part in (model.predictor.squeeze, model.predictor.step[0], model.policy.model.encoder_robot_state_input_proj):
            self.assertGreater(part.weight.grad.abs().sum().item(), 0)

    def test_samples_near_the_end_only_use_the_present(self):
        data = batch([True, True])
        model = Trainer(policy(), 1.0).train()
        torch.manual_seed(1)
        loss, logs = model(data)
        self.assertNotIn("jepa", logs)
        now = model.split(data)[0]
        plain = Trainer(policy(), None).train()
        torch.manual_seed(1)
        self.assertEqual(loss.item(), plain(now)[0].item())

    def test_all_three_start_from_the_same_weights(self):
        first = [Trainer(policy(), w).policy.state_dict() for w in (None, 0.0, 1.0)]
        for other in first[1:]:
            self.assertTrue(all(torch.equal(first[0][k], other[k]) for k in first[0]))


if __name__ == "__main__":
    unittest.main()
