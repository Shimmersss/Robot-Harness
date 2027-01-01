"""给 sim_batch 录的示范逐条打分，再按类别挑出质量高、场景又铺得开的一批。不改动也不删除 bag。

    python -m pipeline.aspire.bag_quality score  runs/<目录>/batch --jobs 9
    python -m pipeline.aspire.bag_quality select runs/<目录>/batch --take normal=250 weak=30 --name 普通组

score 按原种子把物理过程重放一遍，逐物理步指令与录制时不同就报错，结果写到 quality.jsonl，可中断续跑。
select 先剔除有明显毛病的，再把每类按站位、方块位置和转角分成与条数相同的小块，每块取分数最高的一条。
只取全局最高分会偏向容易的场景，难的站位就没了。
"""

import argparse
import json
import time
from functools import partial
from multiprocessing import Pool
from pathlib import Path

import mujoco
import numpy as np

from pipeline.aspire import sim_batch
from pipeline.aspire.kuavo_box_env import HEAD_CAMERA, LEFT_WRIST_CAMERA
from pipeline.aspire.sim_demos import SceneCameras, run_episode

# 指标：(满分线, 剔除线, 权重)。数值都是越小越好，满分线以内不再区分。
LIMITS = {
    "bump_mm": (1.0, 8.0, 2),  # 合拢前把方块碰开多远
    "slip_mm": (3.0, 12.0, 2),  # 提起到松手之间，方块在手里滑动多远
    "turn_deg": (4.0, 20.0, 1),  # 同一段里方块在手里转了多少
    "drop_mm": (114.0, 125.0, 1),  # 松手时方块底面离盒底的高度，教师统一在盒沿上方松手，约 110
    "wall_mm": (-30.0, -5.0, 1),  # 方块边缘离最近盒壁的距离，取负
    "box_shift_mm": (0.5, 5.0, 1),  # 纸盒被带动多远
    "gap_rad": (0.15, 0.25, 1),  # 指令超前实际关节角
    "jerk": (2.0, 7.0, 1),  # 关节指令加速度的 99 分位，rad/s²
    "torso_mm": (-55.0, -35.0, 1),  # 离机身外壳的最近距离，取负
    "dark": (-40.0, -12.0, 2),  # 起点画面里方块周围的平均亮度（0–255），取负
    "seen_px": (-250.0, -40.0, 2),  # 起点看得见的方块像素数，取负。纠偏时头部常被手挡住，左腕看得见也算，近看按 1/15 折算
    "wrist_px": (-4000.0, -600.0, 1),  # 合拢前左腕画面里的方块像素数，取负
    "contrast": (-25.0, -6.0, 2),  # 方块与周围颜色的差，取负
}


class Watch:
    """跟着物理过程量方块的位移、手里的滑动和松手高度，并在两个时刻看画面。"""

    def __init__(self, env, ep, marks, start_s):
        self.env, self.ep, self.marks, self.start_s = env, ep, marks, start_s
        self.dt, data = env.model.opt.timestep, env.data
        self.block, self.box, self.wrist = data.body("foam_block"), data.body("cardboard_box"), data.body("zarm_l7_link")
        self.home, self.trace, self.out, self.hold, self.seen = self.block.xpos.copy(), [], {}, None, set()
        self.slip = self.turn = self.gap = 0.0
        self.cameras = SceneCameras(env, ep["case"]["look"], ep["seed"])
        self.renderer = mujoco.Renderer(env.model, 480, 640)
        self.renderer.enable_segmentation_rendering()

    def _in_hand(self):
        rotation = self.wrist.xmat.reshape(3, 3).T
        return rotation @ (self.block.xpos - self.wrist.xpos), rotation @ self.block.xmat.reshape(3, 3)

    def _look(self, camera):
        rgb = self.cameras.read()[camera].astype(float)
        self.renderer.update_scene(self.env.data, camera=camera)
        ids = self.renderer.render()
        mask = (ids[..., 0] == self.env.block_geom) & (ids[..., 1] == mujoco.mjtObj.mjOBJ_GEOM)
        if camera == HEAD_CAMERA:
            mask = mask[::-1, ::-1]
        return rgb, mask

    def _once(self, name, t, due):
        if name in self.seen or t < due - 1e-9:
            return False
        self.seen.add(name)
        return True

    def step(self, step, command, level):
        t = step * self.dt
        self.trace.append(np.r_[command, level])
        if step % 5 == 0:
            arm = self.env.data.qpos[self.env.arm_qpos["left"]]
            self.gap = max(self.gap, float(np.abs(command - arm).max()))
        if self._once("start", t, self.start_s):
            views = [(*self._look(HEAD_CAMERA), 1), (*self._look(LEFT_WRIST_CAMERA), 15)]
            rgb, mask, scale = max(views, key=lambda v: v[1].sum() / v[2])
            self.out.update(seen_px=int(mask.sum() / scale), head_px=int(views[0][1].sum()), contrast=0.0, dark=0.0)
            rows, cols = np.nonzero(mask)
            if len(rows):
                near = np.zeros_like(mask)
                near[max(rows.min() - 12, 0):rows.max() + 13, max(cols.min() - 12, 0):cols.max() + 13] = True
                around = near & ~mask
                self.out["contrast"] = round(float(np.linalg.norm(rgb[mask].mean(0) - rgb[around].mean(0))), 1)
                self.out["dark"] = round(float(rgb[near].mean()), 1)
        if self._once("close", t, self.marks["close"]):
            self.out["bump_mm"] = round(float(np.linalg.norm(self.block.xpos[:2] - self.home[:2])) * 1000, 1)
            self.out["wrist_px"] = int(self._look(LEFT_WRIST_CAMERA)[1].sum())
        if self._once("held", t, self.marks["lift"] + 0.3):  # 刚提起时还在受力变形，过一会儿再开始比
            self.hold = self._in_hand()
        if self.hold is not None and "release" not in self.seen and step % 10 == 0:
            point, rotation = self._in_hand()
            self.slip = max(self.slip, float(np.linalg.norm(point - self.hold[0])))
            cosine = (np.trace(self.hold[1].T @ rotation) - 1) / 2
            self.turn = max(self.turn, float(np.degrees(np.arccos(np.clip(cosine, -1, 1)))))
        if self._once("release", t, self.marks["release"]):
            floor = self.box.xpos[2] + self.env.scene.box_floor
            self.out["drop_mm"] = round((float(self.block.xpos[2]) - self.env.scene.block_half[2] - floor) * 1000, 1)

    def verdict(self):
        self.renderer.close()
        return []


def score(source: Path, row: dict) -> dict:
    found, begun = [], row["train_start_s"]

    def tap(env, ep, marks):
        found.append((env, Watch(env, ep, marks, begun)))
        return found[-1][1]

    ended = {}
    from pipeline.aspire.kuavo_box_env import KuavoBoxEnv

    original = KuavoBoxEnv.evaluate_episode

    def keep(env):
        ended.update(original(env))
        return ended

    KuavoBoxEnv.evaluate_episode = keep
    try:
        again = run_episode(row["seed"], None, episode=row["episode"], tap=tap)
    finally:
        KuavoBoxEnv.evaluate_episode = original
    env, watch = found[0]
    trace = np.array(watch.trace)
    with np.load((source / row["bag"]).with_suffix(".npz")) as saved:
        same = np.array_equal(trace, saved["commands"]) and np.array_equal(again["block_end"], saved["final_block"])
    if not same:
        raise RuntimeError("重放结果与录制时不同，不能用来打分")
    speed = np.diff(trace[round(begun / 0.002)::10, :7], axis=0) / 0.02
    inside, scene = np.abs(ended["block_in_box_xyz_m"][:2]), env.scene
    clear = (np.array(scene.box_outer[:2]) / 2 - scene.box_wall - max(scene.block_half[:2]) - inside).min()
    return {"group": row["group"], "seed": row["seed"], **watch.out,
            "slip_mm": round(watch.slip * 1000, 1), "turn_deg": round(watch.turn, 1), "wall_mm": round(-float(clear) * 1000, 1),
            "box_shift_mm": round(ended["box_shift_m"] * 1000, 1), "gap_rad": round(watch.gap, 3), "torso_mm": -row["torso_mm"],
            "jerk": round(float(np.percentile(np.abs(np.diff(speed, axis=0) / 0.02), 99)), 2),
            "seconds": round(row["seconds"] - begun, 2)}


def _job(source, row):
    try:
        return score(source, row)
    except Exception as error:  # 单条出错不拖垮整批
        return {"group": row["group"], "seed": row["seed"], "error": f"{type(error).__name__}: {error}"}


def load(source: Path) -> dict:
    path = source / "quality.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []
    return {(r["group"], r["seed"]): r for r in rows if "error" not in r}


def run(source: Path, jobs=9, limit=None):
    done = load(source)
    rows = [r for r in sim_batch.load(source) if r["kept"] and (r["group"], r["seed"]) not in done]
    if limit:  # 每类各取几条，先看指标合不合理
        rows = [r for g in sim_batch.SEEDS for r in [x for x in rows if x["group"] == g][:limit]]
    began = time.time()
    with Pool(jobs, maxtasksperchild=20) as pool, open(source / "quality.jsonl", "a", encoding="utf-8") as log:
        for count, item in enumerate(pool.imap_unordered(partial(_job, source), rows), 1):
            log.write(json.dumps(item, ensure_ascii=False) + "\n")
            log.flush()
            if "error" in item or count % 50 == 0 or count == len(rows):
                print(f"[{count}/{len(rows)} {time.time() - began:.0f}s] {item.get('error', '')}", flush=True)


def grade(item: dict) -> tuple[float, list[str]]:
    """0–100 分和剔除原因。"""
    lost = total = 0.0
    bad = []
    for key, (good, limit, weight) in LIMITS.items():
        value = -item[key] if good < 0 and key not in ("torso_mm", "wall_mm") else item[key]
        lost += weight * float(np.clip((value - good) / (limit - good), 0, 1))
        total += weight
        if value > limit:
            bad.append(key)
    return round(100 * (1 - lost / total), 1), bad


def place(row: dict) -> np.ndarray:
    """场景在哪里：方块和盒子相对机器人的位置、方块转角、桌沿距离和朝向。"""
    case = row["episode"]["case"]
    table = case["overrides"]["table"]
    return np.array([*case["block_xy"], case["block_yaw_deg"], *case["box_xy"], table["near_edge_x_m"], table["yaw_deg"]])


def spread(points: np.ndarray, scores: np.ndarray, count: int) -> list[int]:
    """反复沿最分散的方向对半切，切成 count 块，每块人数相近，各取最高分。"""
    def cut(index, parts):
        if parts == 1:
            return [int(index[np.argmax(scores[index])])]
        axis = np.argmax(np.ptp(points[index], axis=0))
        index = index[np.argsort(points[index, axis], kind="stable")]
        left = parts // 2
        at = round(len(index) * left / parts)
        return cut(index[:at], left) + cut(index[at:], parts - left)

    if len(points) < count:
        raise SystemExit(f"合格的只有 {len(points)} 条，不够 {count} 条")
    return cut(np.arange(len(points)), count)


def select(source: Path, take: dict[str, int], name: str) -> dict:
    quality, picked, report = load(source), [], {}
    for group, count in take.items():
        rows = sorted((r for r in sim_batch.load(source) if r["kept"] and r["group"] == group), key=lambda r: r["seed"])
        missing = [r["seed"] for r in rows if (group, r["seed"]) not in quality]
        if missing:
            raise SystemExit(f"{group} 还有 {len(missing)} 条没打分")
        graded = [(r, *grade(quality[group, r["seed"]])) for r in rows]
        clean = [(r, s) for r, s, bad in graded if not bad]
        points = np.array([place(r) for r, _ in clean])
        scores = np.array([s for _, s in clean])
        chosen = spread((points - points.mean(0)) / points.std(0).clip(1e-9), scores, count)
        picked += [{"group": group, "seed": clean[i][0]["seed"], "score": clean[i][1]} for i in chosen]
        report[group] = {"total": len(rows), "clean": len(clean), "taken": count, "mean_all": round(float(np.mean([s for _, s, _ in graded])), 1),
                         "mean_taken": round(float(scores[chosen].mean()), 1)}
    result = {"name": name, "limits": LIMITS, "report": report, "picked": picked}
    (source / f"selection-{name}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return result


def main():
    parser = argparse.ArgumentParser(description="示范质量打分和挑选")
    parser.add_argument("mode", choices=["score", "select"])
    parser.add_argument("source", type=Path)
    parser.add_argument("--jobs", type=int, default=9)
    parser.add_argument("--limit", type=int, help="每类只打几条")
    parser.add_argument("--take", nargs="+", metavar="组=条数")
    parser.add_argument("--name")
    args = parser.parse_args()
    if args.mode == "score":
        run(args.source, args.jobs, args.limit)
    elif not args.take or not args.name:
        parser.error("select 需要 --take 和 --name")
    else:
        select(args.source, {k: int(v) for k, _, v in (item.partition("=") for item in args.take)}, args.name)


if __name__ == "__main__":
    main()
