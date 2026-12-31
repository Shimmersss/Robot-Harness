"""检查按需取图是否改变一条完整教师轨迹的策略输入和物理状态。"""

import hashlib
from pathlib import Path
import time

import numpy as np

if __package__:
    from . import field
else:
    import field


def trace(env, state, trajectory, fast):
    before = time.monotonic()
    obs = field.reset(env, state, fast=fast)
    hashes = []
    physics = []
    successes = []
    for i, a in enumerate(trajectory):
        if i % field.H == 0:
            hashes.append(field.fingerprint(obs))
        field.cameras(env, not fast or (i + 1) % field.H == 0)
        obs, r, done, _ = env.step(a.astype(float))
        physics.append(
            np.r_[
                field.collect.pack_state(obs),
                obs[field.OBJ],
                obs[field.BASKET],
                r,
                done,
            ]
        )
        successes.append(bool(env.check_success()))
    return dict(
        fingerprints=hashes,
        digest=hashlib.sha256(np.stack(physics).tobytes()).hexdigest(),
        steps=len(trajectory),
        success_last_10=all(successes[-10:]),
        first=successes.index(True) if any(successes) else None,
        seconds=round(time.monotonic() - before, 3),
    )


def main():
    folder = Path("results/cameras")
    folder.mkdir(parents=True, exist_ok=True)
    env, states = field.build()
    try:
        with np.load("packed/ep_000.npz") as demo:
            a = demo["action"]
        results = []
        for fast in (True, False, True):
            result = trace(env, states[0], a, fast)
            print(fast, result, flush=True)
            results.append(result)
        field.core.save_json(folder / "proof.json", results)
        assert all(r["success_last_10"] for r in results)
        assert all(
            r["fingerprints"] == results[0]["fingerprints"]
            and r["digest"] == results[0]["digest"]
            for r in results
        )
    finally:
        env.close()


if __name__ == "__main__":
    main()
