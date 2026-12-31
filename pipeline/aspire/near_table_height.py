"""近桌手高的离线修正：比较几种公式，并把剩余误差放进仿真看能否抓住。不连接机器人。

机器人按关节角推算的手高，近桌时比实测高 4.5–17.6 mm。这里的公式都没有通过空手段的检验，
只能作粗修正的参考，不能写进机器人或据此改关节零位。

    PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.near_table_height --sim
"""

import argparse
import json
from multiprocessing import Pool
from pathlib import Path

import mujoco
import numpy as np
from scipy.optimize import least_squares

from pipeline.aspire.paired_v3 import ROBOT_XML

DATA = Path(__file__).with_name("near_table_height_left.json")
METHODS = {"none": "不修正", "constant": "统一减常数", "side": "按左右位置", "joints": "肩肘四关节零位"}
NEAR_M = 0.075


class HeightModel:
    """由左臂关节角推算手心位置和离桌高度，再按所选公式修正。"""

    def __init__(self, data=None):
        self.source = data or json.loads(DATA.read_text(encoding="utf-8"))
        self.plane = np.array(self.source["table_plane_in_base"])
        self.palm = np.array(self.source["palm_center_in_l7_m"])
        self.model = mujoco.MjModel.from_xml_path(str(ROBOT_XML))
        self.data = mujoco.MjData(self.model)
        self.index = [self.model.joint(f"zarm_l{i}_joint").qposadr[0] for i in range(1, 8)]

    def position(self, joints) -> np.ndarray:
        """手心在基座系的位置。"""
        d = self.data
        d.qpos[self.index] = joints
        mujoco.mj_kinematics(self.model, d)
        base, hand = d.body("base_link"), d.body("zarm_l7_link")
        world = hand.xpos + hand.xmat.reshape(3, 3) @ self.palm
        return base.xmat.reshape(3, 3).T @ (world - base.xpos)

    def height(self, joints) -> float:
        return float(self.position(joints) @ self.plane[:3] + self.plane[3])

    def fit(self, stops, method):
        """返回 joints -> 修正后的离桌高度。"""
        if method == "none":
            return self.height
        measured = np.array([s["measured_m"] for s in stops])
        joints = [np.array(s["arm_rad"]) for s in stops]
        if method == "joints":
            def corrected(x, q):
                return self.height(q + np.r_[x[:4], 0, 0, 0]) + x[4] / 100

            def residual(x):
                error = [corrected(x, q) - m for q, m in zip(joints, measured)]
                # 零位偏差按 0.04 rad 量级约束，避免数据分不清的关节互相抵消。
                return np.r_[np.array(error) * 500, x[:4] / 0.04, x[4] / 0.5]

            x = least_squares(residual, np.zeros(5)).x
            return lambda q: corrected(x, np.asarray(q))
        if method not in ("constant", "side"):
            raise ValueError(f"没有名为 {method!r} 的修正方式，可选 {sorted(METHODS)}")

        def features(q):
            return np.array([1.0] if method == "constant" else [1.0, self.position(q)[1] - 0.3])

        a = np.array([features(q) for q in joints])
        excess = np.array([self.height(q) for q in joints]) - measured
        ridge = np.diag([1e-5, 2e-4][:a.shape[1]]) * len(stops)
        w = np.linalg.solve(a.T @ a + ridge, a.T @ excess)
        return lambda q: self.height(q) - float(w @ features(q))


def errors_mm(predict, stops) -> np.ndarray:
    """推算减实测。正值表示手其实更低。"""
    return np.array([(predict(s["arm_rad"]) - s["measured_m"]) * 1000 for s in stops])


def held_out(heights, method) -> dict:
    """每次留出一轮抓取，用其余轮次拟合。返回各轮停点的误差。"""
    stops = heights.source["block_top"]["stops"]
    result = {}
    for name in dict.fromkeys(s["round"] for s in stops):
        predict = heights.fit([s for s in stops if s["round"] != name], method)
        result[name] = errors_mm(predict, [s for s in stops if s["round"] == name])
    return result


def _stats(errors) -> dict:
    return {"rms_mm": round(float(np.sqrt(np.mean(errors**2))), 1),
            "bias_mm": round(float(np.mean(errors)), 1), "max_mm": round(float(np.abs(errors).max()), 1)}


def report(heights) -> dict:
    stops = heights.source["block_top"]["stops"]
    near = np.array([s["measured_m"] < NEAR_M for s in stops])
    rows = {}
    for method in METHODS:
        errors = np.concatenate(list(held_out(heights, method).values()))
        rows[method] = {
            "held_out": _stats(errors), "held_out_near": _stats(errors[near]),
            "empty_hand": _stats(errors_mm(heights.fit(stops, method), heights.source["empty_hand"]["stops"])),
        }
    return rows


def _grasp(job):
    from pipeline.aspire import low_table_pinch as pinch

    method, name, error_mm = job
    case = next(c for c in pinch.real_cases() if c["id"].endswith(name))

    class Shifted(pinch.PinchSimulation):
        def reach(self, xyz):
            super().reach(np.asarray(xyz) - [0, 0, error_mm / 1000])

    env = pinch.KuavoBoxEnv(pinch.ROBOT_XML, pinch.HAND_XML, case, real_dynamics=True)
    try:
        result = pinch.run_episode(env, simulation=Shifted, max_attempts=1)
    finally:
        env.close()
    return method, name, result["success"], result["evaluation"]["table_collision_steps"] > 0


def simulate(heights, jobs=5) -> dict:
    """把每次抓取合拢前的留出误差加到仿真下降高度上。"""
    work = [(m, name, float(e[-1])) for m in METHODS for name, e in held_out(heights, m).items()]
    with Pool(jobs) as pool:
        rows = pool.map(_grasp, work, chunksize=1)
    return {m: {"success": sum(r[2] for r in rows if r[0] == m), "total": sum(r[0] == m for r in rows),
                "touched_table": sum(r[3] for r in rows if r[0] == m),
                "failed": [r[1] for r in rows if r[0] == m and not r[2]]} for m in METHODS}


def main():
    parser = argparse.ArgumentParser(description="近桌手高修正的留出检验")
    parser.add_argument("--sim", action="store_true", help="把剩余误差放进低桌仿真，约半分钟")
    parser.add_argument("--jobs", type=int, default=5)
    args = parser.parse_args()
    heights = HeightModel()
    grasps = simulate(heights, args.jobs) if args.sim else {}
    for method, row in report(heights).items():
        row.update({"simulation": grasps[method]} if grasps else {})
        print(METHODS[method], json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
