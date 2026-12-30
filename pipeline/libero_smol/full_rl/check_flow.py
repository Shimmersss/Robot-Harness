"""用真实基座及真实示范的首帧预先检查可微采样和二值条件。仅对照，不做参数更新。"""

from pathlib import Path
import time
import torch
import numpy as np

if __package__:
    from . import actors, experiment, field, recap, returns, sft
else:
    import actors
    import experiment
    import field
    import recap
    import returns
    import sft


def main():
    start = time.monotonic()
    torch.set_num_threads(1)
    torch.manual_seed(2712)
    policy = sft.core.load_policy(sft.core.BASE, "cpu").float()
    policy.eval()
    st = experiment.stats()
    _, keys, images, state, actions, valid = recap.data_arrays()
    ids, t = keys[:1].T
    arm = state[ids, t]
    pair = np.array(images[0])
    batch = sft.core.batch_inputs(policy, st, pair[:1], pair[1:], arm)
    latent = field.noise(3000, 0, 0, 1, policy.config.max_action_dim, "cpu")
    native = policy.predict_action_chunk(batch, noise=latent)
    print("原生采样", native.shape, round(time.monotonic() - start, 2), flush=True)
    out = Path("results/precheck")
    out.mkdir(exist_ok=True)
    proof = {}
    for scope in ("head", "full", "lora"):
        policy.zero_grad(set_to_none=True)
        params = actors.select(policy, scope)
        chunk = field.flow(policy, st, pair, arm[0], latent)
        torch.testing.assert_close(chunk, native, atol=1e-5, rtol=1e-5)
        raw = returns.sample_command(native[0], torch.Generator().manual_seed(100))
        loss, kl, ratio = returns.ppo_loss(chunk[0], native[0], raw, 1.0)
        loss.backward()
        report = sft.audit(policy, {}, grad=True)
        d = dict(
            allowed=sum(p.numel() for p in params.values()),
            audit=report,
            ratio=float(ratio.detach()),
            kl=float(kl.detach()),
            seconds=round(time.monotonic() - start, 2),
        )
        assert all(
            row["grad_l2"] > 0
            for row in report["groups"].values()
            if row.get("enabled")
        )
        print(scope, d["allowed"], d["ratio"], d["kl"], d["seconds"], flush=True)
        proof[scope] = d
        sft.core.save_json(out / "flow.json", proof)
    policy.zero_grad(set_to_none=True)
    action, pad = sft.fit.window(actions, valid, ids, t)
    batch = sft.core.batch_inputs(policy, st, pair[:1], pair[1:], arm)
    field.condition(batch, [1])
    batch["action"] = torch.as_tensor(
        (action - st["action"]["mean"]) / st["action"]["std"], dtype=torch.float32
    )
    batch["action_is_pad"] = torch.as_tensor(pad)
    loss, _ = policy(batch)
    loss.backward()
    record = sft.audit(policy, {}, grad=True)
    assert all(
        row["grad_l2"] > 0 for row in record["groups"].values() if row.get("enabled")
    )
    proof["recap_condition"] = dict(audit=record, loss=float(loss.detach()))
    sft.core.save_json(out / "flow.json", proof)
    print(
        "条件流匹配",
        proof["recap_condition"]["loss"],
        round(time.monotonic() - start, 2),
        flush=True,
    )


if __name__ == "__main__":
    main()
