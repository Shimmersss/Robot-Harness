"""重放初始自主样本，逐步比对实测轨迹后补存渲染所需的状态。"""

from pathlib import Path
import hashlib
import json
import numpy as np

if __package__:
    from . import field
else:
    import field


def reconstruct(env, states, path, target):
    item = json.loads(path.with_suffix(".json").read_text())
    field.guard(item["index"], "train")
    with np.load(path.with_suffix(".npz")) as record:
        actions = record["applied"]
        source = record["positions"]
        original = record["settle"]
        starts = record["starts"]
        views = record["views"]
    obs = field.reset(env, states[item["index"]])
    if field.fingerprint(obs) != item["initial_hash"]:
        raise ValueError("初始输入不符")
    hashes = []
    lab = []
    observed = []
    movie = [env.sim.get_state().flatten()]
    for t, a in enumerate(actions):
        if t in starts:
            x = np.stack(
                [
                    field.serve.decode_rgb(field.rollout.jpeg(im))
                    for im in field.collect.pack_images(obs)
                ]
            )
            if not np.array_equal(x, views[np.searchsorted(starts, t)]):
                raise ValueError("重放画面不符")
            hashes.append(field.fingerprint(obs))
        field.cameras(env, (t + 1) % field.H == 0 and t + 1 < field.LIMIT)
        obs, r, d, _ = env.step(a.copy())
        movie.append(env.sim.get_state().flatten())
        observed.append(
            np.r_[
                field.collect.pack_state(obs),
                obs[field.OBJ],
                obs[field.BASKET],
                float(r),
                float(env.check_success()),
            ]
        )
    if not np.array_equal(observed, source):
        raise ValueError("重放物理状态不符")
    if item["success"]:
        field.cameras(env, False)
        for _ in range(20):
            env.step([0.0] * 6 + [float(actions[-1, -1])])
            lab.append(field.contact(env))
            movie.append(env.sim.get_state().flatten())
    if not np.array_equal(np.asarray(lab).reshape(-1, 3), original):
        raise ValueError("重放接触不符")
    table = np.stack(movie)
    item.update(
        movie_sha256=hashlib.sha256(table.tobytes()).hexdigest(),
        checked_inputs=len(hashes),
        exact_physics=True,
        exact_contacts=True,
        scene="experience",
    )
    np.savez_compressed(
        target.with_suffix(".npz"),
        mjstate=table,
        nq_nv=[env.sim.model.nq, env.sim.model.nv],
        positions=source,
        frames=views[:, :, ::2, ::2],
        starts=starts,
        settle=original,
        applied=actions,
    )
    field.core.save_json(target.with_suffix(".json"), item)
    print("重放核对", item["index"], item["success"], table.shape, flush=True)


def main():
    root = Path("results")
    dest = root / "examples"
    dest.mkdir(exist_ok=True)
    env, states = field.build()
    try:
        for i in [0, 8, 9]:
            reconstruct(
                env, states, root / "experience" / f"{i:03d}", dest / f"{i:03d}"
            )
    finally:
        env.close()


if __name__ == "__main__":
    main()
