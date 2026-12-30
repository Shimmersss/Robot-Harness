"""按 ASPIRE 示范的相对关键位姿扩增，所有轨迹在 LIBERO 中重新执行。"""
import argparse
import hashlib
import json
from pathlib import Path
import time
import numpy as np
from pipeline.libero_smol.aspire_teacher import Panda, PandaController
from pipeline.libero_smol.collect import TASK, HZ, SIZE, pack_images, pack_state
from pipeline.libero_smol.rollout import video

# 每 20 例中 10 个普通、3 个偏差、2 个空抓、3 个搬运偏差和 2 个掉落。
KINDS = ["clean"] * 10 + ["offset"] * 3 + ["miss"] * 2 + ["lag"] * 3 + ["drop"] * 2


def scene(env, state, offsets):
    q = state.copy()
    model = env.sim.model
    for name, delta in zip(("cream_cheese_1", "basket_1"), offsets, strict=True):
        joint = model.joint_name2id(name + "_joint0")
        assert model.jnt_type[joint] == 0 and len(q) == 1 + model.nq + model.nv
        start = 1 + model.jnt_qposadr[joint]
        q[start:start+2] += delta
    return q


def spec(group, i, trial):
    # C 和 D 共用场景种子。D 是 E 的前 200 条。B 只使用原训练摆位。
    rng = np.random.default_rng([8602, i, trial])
    source = i if group == "B" else int(rng.integers(32))
    scale = .006 if i % 20 < 6 else .019
    xy = rng.uniform(-scale, scale, (2, 2))
    xy[0, 1] *= .62
    xy[1, 0] *= 1.9
    if group == "B":
        xy[:] = 0
    kind = KINDS[i % 20] if group != "B" else KINDS[10 + i % 10]
    if group == "C":
        kind = "clean"
    return source, xy, kind, rng


def targets(seed_root, template, rng, group):
    # 从未遮挡的预抓观测和抬升观测中恢复物体坐标系内的抓点、放置点。
    path = seed_root / f"source_{template:03d}" / "trace.json"
    demo = json.loads(path.read_text())
    assert demo["metrics"]["success"] and demo["metrics"]["corrected"]
    obs = demo["observations"]
    grip = next(o for o in obs if o["stage"] == "approach")
    lift = [o for o in obs if o["stage"] == "lift"][-1]
    place = next(o for o in obs if o["stage"] == "release")
    offset = np.subtract(grip["target_xyz"], grip["block_xyz"])
    release = np.subtract(place["target_xyz"][:2], lift["box_xyz"][:2])
    jitter = rng.uniform(-1, 1, 5) if group != "B" else np.zeros(5)
    return dict(grasp_dx=offset[0]+.003*jitter[0], grasp_dy=-offset[1], grasp_dz=offset[2],
                approach_back=0., approach_side=0., approach_up=.12+.006*jitter[1],
                lift_clearance=lift["target_xyz"][2]-lift["rim_z"]+.006*jitter[2],
                release_clearance=place["target_xyz"][2]-lift["rim_z"],
                release_dx=release[0]+.008*jitter[3], release_dy=-release[1]+.008*jitter[4])


class Teacher(Panda):
    """偏差只作用于执行端。保存动作前观测、老师指令和物理执行值。"""

    def drive(self, xyz, count, *, valid=True, transfer=False):
        if self.stage == "grasp" and self.kind == "drop" and not self.hit:
            # 刚离桌即滑落。故障动作与无意义的继续抬升不参加监督。
            self.hit = True
            super().drive(xyz, 7)
            self.grip = -1.
            super().drive(xyz, count-7, valid=False)
            return
        if transfer and self.kind == "lag" and not self.hit:
            # 搬运中横向受扰，再由末端反馈回到篮子上方。
            self.hit = True
            super().drive(xyz, 15, transfer=True)
            self.before = float(np.linalg.norm(xyz[:2]-self.obs["robot0_eef_pos"][:2]))
            super().drive(xyz, count-15)
            self.after = float(np.linalg.norm(xyz[:2]-self.obs["robot0_eef_pos"][:2]))
            return
        super().drive(xyz, count, valid=valid, transfer=transfer)

    def move(self, xyz):
        if self.stage == "retry":
            target = np.asarray(xyz)
            self.drive(target, 25)
        elif self.stage == "initial" and self.kind == "offset":
            # 用正常接近开局，后段注入偏差。跳过错误指令，保留后续重定位。
            target = np.asarray(xyz)
            self.drive(target-self.bias, 18)
            self.drive(target, 14, valid=False)
        else:
            super().move(xyz)


def run(env, states, seeds, group, i, trial):
    source, xy, kind, rng = spec(group, i, trial)
    template = source if group == "B" else int(rng.integers(20))
    params = targets(seeds, template, rng, group)
    bias = np.zeros(3)
    if kind == "offset":
        bias[:2] = [rng.uniform(-.015, .015), rng.choice([-1, 1])*rng.uniform(.023, .036)]
    lag = float(rng.uniform(.43, .76)) if kind == "lag" else 1.
    sim = Teacher(env, scene(env, states[source], xy), bias, kind == "miss", lag)
    sim.kind, sim.hit = kind, False
    start = [sim.obs[k+"_1_pos"].tolist() for k in ("cream_cheese", "basket")]
    ctrl = PandaController(sim, params, True, None)
    reason = ctrl.run(2 if kind != "clean" else 1)
    actions = sim.actions
    peak = max((a["object_after"][2] - sim.z0 for a in actions), default=0.)
    stable = len(actions) >= 10 and all(a["success"] for a in actions[-10:])
    events = [e["type"] for e in ctrl.events]
    stages = [o["stage"] for o in ctrl.trace]
    witnessed = {"offset": "realign" in stages, "miss": "retry" in events,
                 "drop": sim.hit and "retry" in events and any(
                     a["object_after"][2]-sim.z0 > .015 for a in actions[:80]),
                 "lag": sim.hit and getattr(sim, "after", 1.) < .035 and
                 getattr(sim, "before", 0.) > .08, "clean": True}[kind]
    ok = bool(stable and peak > .1 and witnessed)
    meta = dict(group=group, index=i, source=source, template=template, trial=trial, kind=kind,
                offsets=xy.tolist(), start=start, params=params, reason=reason, events=events,
                attempts=ctrl.attempt, peak=peak, steps=len(actions), success=ok, stable=stable,
                bias=bias.tolist(), lag=lag, lag_errors=[getattr(sim, k, None) for k in ("before", "after")])
    return sim, ctrl, meta


def save(folder, sim, ctrl, meta):
    # 双视角并排，编码参数与基线一致。最后一帧为最后一次动作后的观测。
    folder.mkdir(parents=True)
    movie = folder/"views.mp4"
    with video(movie) as stream:
        for pair in sim.frames:
            stream.stdin.write(np.concatenate(pair, axis=1).tobytes())
        stream.stdin.write(np.concatenate(pack_images(sim.obs), axis=1).tobytes())
    if stream.returncode:
        raise RuntimeError("视频写入失败")
    meta["video_hash"] = hashlib.sha256(movie.read_bytes()).hexdigest()
    valid = np.array([s["valid"] for s in sim.actions])
    # 人为制造空抓后不教模型空手搬运。
    if meta["kind"] == "miss":
        valid[54:102] = False
    path = folder/"data.npz"
    np.savez_compressed(path, state=np.stack(sim.states), final_state=pack_state(sim.obs),
                        action=np.array([s["command"] for s in sim.actions], np.float32),
                        valid=valid, applied=np.array([s["applied"] for s in sim.actions], np.float32),
                        object_pos=np.array([s["object_after"] for s in sim.actions]),
                        success=np.array([s["success"] for s in sim.actions]))
    meta["hash"] = hashlib.sha256(path.read_bytes()).hexdigest()
    meta["valid"] = int(valid.sum())
    (folder/"trace.json").write_text(json.dumps(dict(events=ctrl.events, observations=ctrl.trace),
                                                allow_nan=False, ensure_ascii=False))
    (folder/"meta.json").write_text(json.dumps(meta, allow_nan=False))


def setup():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv
    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    env = OffScreenRenderEnv(bddl_file_name=suite.get_task_bddl_file_path(task), camera_widths=SIZE,
                             camera_heights=SIZE, hard_reset=False, control_freq=HZ)
    return env, suite.get_task_init_states(task)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--seeds", default=Path("../smol-aspire/extra"), type=Path)
    cli.add_argument("--worker", type=int, default=0)
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--limit", type=int, default=1000)
    cli.add_argument("--probe", action="store_true")
    args = cli.parse_args()
    tasks = [("B", i) for i in range(32)]
    tasks += [("E", i) for i in range(args.limit)]
    if args.probe:
        tasks = [("E", i) for i in (19, 14, 10, 15, 0, 6)]
    env, states = setup()
    try:
        for group, i in tasks[args.worker::args.jobs]:
            folder = args.out/group/f"{i:04d}"
            if (folder/"meta.json").exists():
                continue
            tic = time.monotonic()
            for trial in range(30):
                sim, ctrl, m = run(env, states, args.seeds, group, i, trial)
                pair = group == "E" and i < 200 and m["kind"] != "clean"
                if m["success"] and pair:
                    clean, base_ctrl, base = run(env, states, args.seeds, "C", i, trial)
                    if base["success"]:
                        # 同一环境下，第二次运行前先保留第一个回合的最后观测。
                        save(args.out/"C"/f"{i:04d}", clean, base_ctrl, base)
                    else:
                        m["success"] = False
                if m["success"]:
                    save(folder, sim, ctrl, m)
                print(group, i, m["kind"], trial, m["success"], m["events"], m["steps"],
                      round(m["peak"], 3), round(time.monotonic()-tic, 2), flush=True)
                if m["success"] or args.probe:
                    break
            else:
                raise RuntimeError(f"未找到合格示范 {group} {i}")
    finally:
        env.close()


if __name__ == "__main__":
    main()

