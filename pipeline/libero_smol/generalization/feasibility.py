"""让已存在的 ASPIRE 几何老师独立尝试 96 个场景，不筛选或修正任何策略结果。"""

from pathlib import Path
import argparse

import numpy as np

from pipeline.libero_smol.aspire_teacher import Panda, PandaController

if __package__:
    from . import protocol as p
else:
    import protocol as p


def contacts(env):
    m, d = env.sim.model, env.sim.data
    obj = m.body_name2id("cream_cheese_1_main")
    names = set()
    for i in range(d.ncon):
        c = d.contact[i]
        a, b = m.geom_bodyid[c.geom1], m.geom_bodyid[c.geom2]
        if c.efc_address >= 0 and obj in (a, b):
            names.add(m.body_id2name(b if a == obj else a) or "")
    return [
        bool(env.check_success()),
        "basket_1_main" in names,
        any(k.startswith("gripper0_") for k in names),
        "floor" in names,
    ]


class Trace:
    """只记录老师执行后的状态与接触，不改变动作。"""

    def __init__(self, env):
        self.sim = env.sim
        self.env = env
        self.path = [env.sim.get_state().flatten()]
        self.touch = [contacts(env)]

    def step(self, action):
        out = self.env.step(action)
        self.path.append(self.sim.get_state().flatten())
        self.touch.append(contacts(self.env))
        return out

    def check_success(self):
        return self.env.check_success()


def run(env, start, scene, variant, angle=0.0, nearer=False):
    gripper = env.env.robots[0].gripper
    gripper.current_action = np.zeros(gripper.dof)
    sim = Panda(env, start.copy(), np.zeros(3), False, 1.0)
    if angle:
        # 补充可行性试验用同一个倾角，既不访问模型结果，也不剔除任何场景。
        from scipy.spatial.transform import Rotation

        sim.orientation = Rotation.from_euler("y", angle) * sim.orientation
    trace = Trace(env)
    sim.env = trace
    params = dict(
        grasp_dx=-0.027 if nearer else -0.017,
        grasp_dy=0.0,
        grasp_dz=-0.003,
        approach_back=0.0,
        approach_side=0.0,
        approach_up=0.12,
        lift_clearance=0.09,
        release_clearance=0.041,
        release_dx=-0.005,
        release_dy=0.0,
    )
    controller = PandaController(sim, params, True, None)
    reason = controller.run(1)
    n = len(sim.actions)
    p.require(n + 1 == len(trace.path), "老师轨迹步数错误")
    for _ in range(20):
        trace.step([0.0] * 6 + [float(sim.grip)])
    q = np.stack(trace.path)
    t = np.array(trace.touch)
    good = bool((t[-10:, :2].all()) and not t[-10:, 2:].any())
    meta = dict(
        scene=scene,
        test=variant,
        tilt_rad=angle,
        grasp_dx_m=params["grasp_dx"],
        start_sha=p.fingerprint(start),
        states_sha=p.fingerprint(q),
        end_reason=reason or "finished",
        steps=n,
        hit=bool(t[:, 0].any()),
        released_off_table=good,
        height_m=float(q[:, 12].max() - q[0, 12]),
        pose=q[0].tolist(),
        hold=t[-20:].tolist(),
        stages=[x["stage"] for x in controller.trace],
    )
    return meta, dict(
        mjstate=q, contacts=t, actions=np.array([u["applied"] for u in sim.actions])
    )


def main():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(p.TASK.replace(" ", "_"))
    inp = Path("inputs/scenes.npz")
    p.require(
        p.digest(inp) == p.read("inputs/protocol.json")["master_state"], "方案外的状态"
    )
    master = np.load(inp)["scenes"]
    env = OffScreenRenderEnv(
        bddl_file_name=suite.get_task_bddl_file_path(task),
        camera_widths=256,
        camera_heights=256,
        hard_reset=False,
        control_freq=20,
    )
    flags = argparse.ArgumentParser()
    flags.add_argument("--tilt", type=float, choices=[0, -0.22, -0.40], default=0.0)
    flags.add_argument("--nearer", action="store_true")
    options = flags.parse_args()
    angle = options.tilt
    if options.nearer and angle != -0.40:
        flags.error("补充近侧抓点检查固定使用 -0.40 弧度")
    dest = Path(
        "nearer"
        if options.nearer
        else {0.0: "feasibility", -0.22: "tilt", -0.40: "tilt40"}[angle]
    )
    dest.mkdir(exist_ok=True)
    try:
        p.check_world(env.sim.model)
        rows = []
        for scene in p.SCENES:
            for j, test in enumerate(p.CONDITIONS):
                path = dest / f"s{scene:02d}-{test}.npz"
                start = master[scene - 1, j]
                if path.exists() and path.with_suffix(".json").exists():
                    row = p.read(path.with_suffix(".json"))
                    with np.load(path) as z:
                        p.require(
                            row["states_sha"] == p.fingerprint(z["mjstate"])
                            and row["start_sha"] == p.fingerprint(start),
                            "原始记录不符",
                        )
                else:
                    row, arrays = run(env, start, scene, test, angle, options.nearer)
                    np.savez_compressed(path, **arrays)
                    p.write(path.with_suffix(".json"), row)
                rows.append(row)
                print(
                    "检查",
                    scene,
                    test,
                    row["end_reason"],
                    row["steps"],
                    row["released_off_table"],
                    flush=True,
                )
        p.write(dest / "check.json", rows)
    finally:
        env.close()


if __name__ == "__main__":
    main()
