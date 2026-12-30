"""ASPIRE 3.0 通过仿真分割图和深度图指导 LIBERO Panda 采集纠偏演示。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from scipy.spatial.transform import Rotation

from pipeline.aspire.feedback_rgbd_v3 import _box_geometry, _points
from pipeline.aspire.feedback_v3 import FeedbackController
from pipeline.libero_smol.collect import FRAMES, HZ, SETTLE, SIZE, TASK, pack_images, pack_state, reset
from pipeline.libero_smol.pack import encode


def camera(sim, name, size=512):
    """MuJoCo 的 OpenGL 深度缓冲转为以米计的光轴深度，光学坐标 y 朝下。"""
    j = sim.model.camera_name2id(name)
    pose = np.eye(4)
    pose[:3, :3] = sim.data.cam_xmat[j].reshape(3, 3) @ np.diag([1, -1, -1])
    pose[:3, 3] = sim.data.cam_xpos[j]
    f = size * .5 / np.tan(np.deg2rad(sim.model.cam_fovy[j] * .5))
    c = (size - 1) / 2
    k = np.array([[f, 0, c], [0, f, c], [0, 0, 1]])
    seg, z = sim.render(size, size, camera_name=name, segmentation=True, depth=True)
    near = sim.model.vis.map.znear * sim.model.stat.extent
    far = sim.model.vis.map.zfar * sim.model.stat.extent
    depth = near / (1. - z[::-1].astype(float) * (1. - near / far))
    return seg[::-1, :, 1], depth, k, pose


def localize(sim, wrist):
    """分割仅用于老师。初始用场景视角，预抓时优先采用腕部近景。"""
    cheese, basket = (sim.model.geom_name2id(key) for key in ("cream_cheese_1_g0", "basket_1_g0"))
    labels, *calib = camera(sim, "agentview")
    box, rim, span = _box_geometry(_points(labels == basket, *calib))
    points = _points(labels == cheese, *calib)
    source = "agentview"
    if wrist:
        hand, *calib = camera(sim, "robot0_eye_in_hand", 384)
        close = _points(hand == cheese, *calib)
        if len(close) >= 100 and np.ptp(close[:, 0]) > .070 and np.ptp(close[:, 1]) > .035:
            points = close
            source = "wrist"
    block = None
    if len(points) >= 12:
        lo, hi = np.percentile(points, [1, 99], axis=0)
        block = [float(v) for v in (lo[:2] + hi[:2]) / 2] + [float(hi[2] - .0095)]
    return dict(block_pixels=len(points), block_xyz=block, box_xyz=box,
                box_span_xy=span, rim_z=rim, view=source)


class PandaController(FeedbackController):
    """沿用 ASPIRE 对准、空抓判断、撤离重抓、复查搬运和释放逻辑。"""

    def observe(self, stage, message, *, target=None):
        sim = self.sim
        frame = localize(sim.env.sim, stage in ("approach", "realign"))
        if stage == "initial" and frame["block_xyz"]:
            # 第一次定位带有平面偏差。后续复测不读取注入量。
            frame["block_xyz"] = (np.array(frame["block_xyz"]) + sim.bias).tolist()
        sim.stage = stage
        frame.update(stage=stage, attempt=self.attempt, step=len(sim.actions),
                     tcp_xyz=sim.obs["robot0_eef_pos"].tolist(), target_xyz=target)
        self.trace.append(frame)
        return frame


class Panda:
    arm = "right"  # 单臂，侧向偏移量取零

    def __init__(self, env, initial, bias, miss, lag):
        self.env, self.bias, self.miss, self.lag = env, bias, miss, lag
        self.obs = reset(env, initial)
        self.grip = -1.
        self.place = None
        self.actions, self.frames, self.states = [], [], []
        self.stage = "initial"
        self.orientation = Rotation.from_euler("x", np.pi)
        self.z0 = float(self.obs["cream_cheese_1_pos"][2])

    def drive(self, xyz, count, *, valid=True, transfer=False):
        """记录命令与执行前观测。搬运阻滞只改仿真执行值，保留老师发出的控制命令。"""
        for t in range(count):
            obs = self.obs
            self.frames.append(pack_images(obs))
            self.states.append(pack_state(obs))
            delta = (xyz - obs["robot0_eef_pos"]) * 18.
            rot = (self.orientation * Rotation.from_quat(obs["robot0_eef_quat"]).inv()).as_rotvec()
            cmd = np.r_[np.clip(delta, -.65, .65), np.clip(rot * 2, -.5, .5), self.grip].astype(np.float32)
            applied = cmd.copy()
            if transfer and t < 15:
                applied[1] *= self.lag
            self.obs, _, _, _ = self.env.step(applied.astype(float))
            self.actions.append(dict(stage=self.stage, command=cmd.tolist(), applied=applied.tolist(),
                                     valid=bool(valid), tcp_after=self.obs["robot0_eef_pos"].tolist(),
                                     object_after=self.obs["cream_cheese_1_pos"].tolist(),
                                     success=bool(self.env.check_success())))

    def move(self, xyz):
        # 根据上次观测所在的决策阶段实现对应的 Panda 运动原语。
        xyz = np.asarray(xyz)
        if self.stage in ("initial", "retry"):
            self.drive(xyz, 32 if self.stage == "initial" else 18,
                       valid=self.stage != "initial" or not np.any(self.bias))
        elif self.stage == "approach" and xyz[2] > .06:
            self.drive(xyz, 10)
        elif self.stage in ("approach", "realign"):
            self.target = xyz
            self.drive(xyz, 22)
        elif self.stage == "grasp":
            self.drive(xyz, 30)
        elif self.stage == "lift":
            self.drive(xyz, 48, transfer=True)
        elif self.stage == "transfer":
            self.place = xyz
            self.drive(xyz, 12)
        elif self.stage == "release":
            self.drive(xyz, 12)
        else:
            raise ValueError(f"未知运动阶段 {self.stage}")

    def open(self):
        self.grip = -1.
        # 途中掉落时控制器直接要求撤离，此时没有放置目标，不能返回旧抓点。
        if self.stage == "transfer" and self.place is not None:
            self.drive(self.place, 20)
            self.place = None

    def close(self):
        self.grip = -1. if self.miss else 1.
        self.drive(self.target, 18, valid=not self.miss)
        self.miss = False

    def after_lift(self):
        pass

    def home(self):
        if self.stage in ("lift", "transfer"):
            self.drive(self.obs["robot0_eef_pos"] + [0., 0., .025], 8)


def episode(env, initial, index, feedback=True):
    # 训练初态专用。每四条有一次空抓，其余在首帧注入抓点误差。
    if not 0 <= index < 32:
        raise ValueError("纠偏示范仅允许来自训练初态")
    rng = np.random.default_rng(719 + index)
    miss = index % 4 == 3
    bias = np.zeros(3) if miss else np.r_[rng.uniform(-.018, .018),
                                         rng.choice([-1, 1]) * rng.uniform(.019, .037), 0.]
    lag = float(rng.uniform(.42, .86))
    sim = Panda(env, initial, bias, miss, lag)
    params = dict(grasp_dx=-.017, grasp_dy=0., grasp_dz=-.003,
                  approach_back=0., approach_side=0., approach_up=.12,
                  lift_clearance=.09, release_clearance=.041, release_dx=-.005, release_dy=0.)
    control = PandaController(sim, params, feedback, None)
    reason = control.run(2)
    a = sim.actions
    lift = max((r["object_after"][2] - sim.z0 for r in a), default=0.)
    stable = len(a) >= FRAMES and all(r["success"] for r in a[-10:])
    events = [e["type"] for e in control.events]
    corrected = "retry" in events if miss else "correction" in events and "realign" in [t["stage"] for t in control.trace]
    metrics = dict(source_index=index, success=stable and lift > .1, corrected=corrected,
                   attempts=control.attempt, bias_m=bias.tolist(), empty_grasp=miss, lag=lag,
                   max_lift_m=lift, event_types=events, reason=reason, steps=len(a), feedback=feedback)
    trace = dict(metrics=metrics, events=control.events, observations=control.trace, actions=a)
    return sim, trace


def save_demo(folder, sim, trace, index):
    from pipeline.libero_smol.rollout import video

    meta = trace["metrics"]
    item = folder / f"source_{meta['source_index']:03d}"
    item.mkdir()
    with video(item / "rollout.mp4") as stream:
        for pair in sim.frames:
            stream.stdin.write(np.concatenate(pair, axis=1).tobytes())
        stream.stdin.write(np.concatenate(pack_images(sim.obs), axis=1).tobytes())
    if stream.returncode:
        raise RuntimeError("示范录像写入失败")
    (item / "trace.json").write_text(json.dumps(trace, allow_nan=False, ensure_ascii=False))
    if not (meta["feedback"] and meta["success"] and meta["corrected"]):
        return None
    # 最后 188 步从真实动作轨迹连续截取，包含重定位或空抓后的撤离重抓。
    actions = sim.actions[-FRAMES:]
    valid = np.array([r["valid"] for r in actions], dtype=bool)
    arrays = dict(state=np.stack(sim.states[-FRAMES:]), action_valid=valid, success=True,
                  action=np.array([r["command"] for r in actions], np.float32))
    path = folder / f"ep_{index:03d}.npz"
    row = dict(**meta, index=index, split="train", filename=path.name, max_frame_mae={},
               start=len(sim.actions)-FRAMES, valid_actions=int(valid.sum()))
    with TemporaryDirectory(dir=folder) as tmp:
        for j, key in enumerate(("main", "wrist")):
            images = np.stack([pair[j] for pair in sim.frames[-FRAMES:]])
            arrays[key], row["max_frame_mae"][key] = encode(images, Path(tmp) / f"{key}.mp4")
        temp = Path(tmp) / path.name
        np.savez(temp, **arrays)
        row["sha256"] = hashlib.sha256(temp.read_bytes()).hexdigest()
        temp.replace(path)
    return row


def main():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--indices", type=int, nargs="+", default=list(range(32)))
    cli.add_argument("--no-feedback", action="store_true", help="同扰动下关闭反馈，仅录对照")
    args = cli.parse_args()
    if len(set(args.indices)) != len(args.indices) or any(not 0 <= i < 32 for i in args.indices):
        cli.error("需要不重复的 0–31 训练初态")
    args.out.mkdir(parents=True)
    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    states = suite.get_task_init_states(task)
    env = OffScreenRenderEnv(bddl_file_name=suite.get_task_bddl_file_path(task), camera_widths=SIZE,
                             camera_heights=SIZE, hard_reset=False, control_freq=HZ)
    rows, trials = [], []
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = None
            for i in args.indices:
                sim, trace = episode(env, states[i], i, not args.no_feedback)
                trials.append(trace["metrics"])
                print(json.dumps(trials[-1], allow_nan=False), flush=True)
                if pending and (row := pending.result()):
                    rows.append(row)
                pending = pool.submit(save_demo, args.out, sim, trace, len(rows))
            if pending and (row := pending.result()):
                rows.append(row)
    finally:
        env.close()
    summary = dict(task=TASK, hz=HZ, frames=FRAMES, settle_steps=SETTLE, trials=trials, episodes=rows,
                   teacher="ASPIRE 3.0", image_encoding="mp4/h264/yuv420p/crf16")
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False))
    print("成功", sum(t["success"] for t in trials), "总数", len(trials), "写入训练集", len(rows))


if __name__ == "__main__":
    main()
