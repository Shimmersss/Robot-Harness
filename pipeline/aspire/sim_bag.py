"""把一回合仿真示范写成与真机同话题、同单位、同左右映射的 ROS1 bag。

消息定义取自一个真机录包，先提取一次模板（不进 git）：

    python -m pipeline.aspire.sim_bag <真机录包.bag>

画面 30 Hz，关节、手指和指令 100 Hz。腿、躯干和惯导沿用模板里的站立静止值，不随仿真变化。
"""

import argparse
import base64
import hashlib
import io
import json
import sqlite3
from pathlib import Path

import numpy as np
from PIL import Image

from pipeline.convert.bag_episode import CAMERA_PROFILES, read_episode
from pipeline.record.check_bag import CAMERAS, COMMANDS, STATES

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / ".venv/kuavo-assets/ros1_bag_template.json"
TOPICS = CAMERAS + STATES + COMMANDS
CAMERA_TOPICS = CAMERA_PROFILES["swapped_wrists"]
IMAGE_HZ, SIGNAL_HZ, JPEG_QUALITY = 30, 100, 90
EPOCH_NS = 1_798_761_600 * 10**9  # 仿真没有真实时间，统一从这里起算


def extract_template(bag: Path, out: Path = TEMPLATE):
    """每个话题存消息定义和一条样例。图像内容不保存。"""
    from rosbags.rosbag1 import Reader
    from rosbags.typesys import Stores, get_types_from_msg, get_typestore

    store, saved = get_typestore(Stores.EMPTY), {}
    with Reader(bag) as reader:
        wanted = [c for c in reader.connections if c.topic in TOPICS]
        for c in wanted:
            store.register(get_types_from_msg(c.msgdef.data, c.msgtype))
        for c, _, raw in reader.messages(connections=wanted):
            if c.topic in saved:
                continue
            if c.topic in CAMERAS:
                message = store.deserialize_ros1(raw, c.msgtype)
                object.__setattr__(message, "data", np.zeros(0, np.uint8))
                raw = store.serialize_ros1(message, c.msgtype)
            saved[c.topic] = {"type": c.msgtype, "definition": c.msgdef.data, "sample": base64.b64encode(bytes(raw)).decode()}
            if len(saved) == len(TOPICS):
                break
    missing = set(TOPICS) - set(saved)
    if missing:
        raise SystemExit(f"录包缺少话题：{sorted(missing)}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")


class BagWriter:
    def __init__(self, path: Path, template: Path = TEMPLATE):
        from rosbags.rosbag1 import Writer
        from rosbags.typesys import Stores, get_types_from_msg, get_typestore

        saved = json.loads(Path(template).read_text(encoding="utf-8"))
        self.store = get_typestore(Stores.EMPTY)
        for item in saved.values():
            self.store.register(get_types_from_msg(item["definition"], item["type"]))
        self.types = {k: v["type"] for k, v in saved.items()}
        self.messages = {k: self.store.deserialize_ros1(base64.b64decode(v["sample"]), v["type"]) for k, v in saved.items()}
        joints = self.messages[STATES[0]].joint_data
        self.body = np.array(joints.joint_q, float)
        for name in ("joint_v", "joint_vd", "joint_torque", "joint_current"):
            if hasattr(joints, name):
                object.__setattr__(joints, name, np.zeros_like(getattr(joints, name)))
        self.writer = Writer(path)
        self.writer.open()
        self.links = {k: self.writer.add_connection(k, v, typestore=self.store) for k, v in self.types.items()}

    def _put(self, topic, ns, **fields):
        message = self.messages[topic]
        for name, value in fields.items():
            object.__setattr__(message, name, value)
        object.__setattr__(message.header.stamp, "sec", ns // 10**9)
        object.__setattr__(message.header.stamp, "nanosec", ns % 10**9)
        self.writer.write(self.links[topic], ns, self.store.serialize_ros1(message, self.types[topic]))

    def image(self, camera, ns, rgb):
        """rgb 是转正后的画面。真机头部相机倒装，写回倒置的方向。"""
        rgb = rgb[::-1, ::-1] if camera == "head_cam_h" else rgb
        out = io.BytesIO()
        Image.fromarray(np.ascontiguousarray(rgb)).save(out, "JPEG", quality=JPEG_QUALITY)
        self._put(CAMERA_TOPICS[camera], ns, data=np.frombuffer(out.getvalue(), np.uint8))

    def signals(self, ns, state, action):
        """state、action 为训练用的 26 维：左臂 7、左手 6、右臂 7、右手 6。真机手的左右字段与实物相反。"""
        joints = self.body.copy()
        joints[12:26] = np.r_[state[:7], state[13:20]]
        data = self.messages[STATES[0]].joint_data
        object.__setattr__(data, "joint_q", joints.astype(np.asarray(data.joint_q).dtype))
        self._put(STATES[0], ns, joint_data=data)
        self._put(STATES[1], ns, position=np.rint(np.r_[state[20:26], state[7:13]] * 100).astype(float))
        self._put(COMMANDS[0], ns, position=np.degrees(np.r_[action[:7], action[13:20]]).astype(float))
        hands = np.rint(np.r_[action[20:26], action[7:13]] * 100).astype(np.uint8)
        self._put(COMMANDS[1], ns, left_hand_position=hands[:6], right_hand_position=hands[6:])

    def close(self):
        self.writer.close()


def open_episode(path: Path):
    """用真机的导入程序读取，返回内存数据库和报告。"""
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE images(camera TEXT, id INTEGER, type TEXT, data BLOB)")
    db.execute("CREATE TABLE frames(id INTEGER, stamp_ns INTEGER, head INTEGER, left_wrist INTEGER, right_wrist INTEGER, state TEXT, action TEXT)")
    return db, read_episode(path, db, "swapped_wrists", "swapped_hands")


def verify(path: Path, times_ns, states, actions, images: int) -> list[str]:
    """读回来与写入前的数值比对，返回问题列表。"""
    from pipeline.convert.sampling import sample

    db, report = open_episode(path)
    try:
        rows = db.execute("SELECT stamp_ns, state, action FROM frames ORDER BY id").fetchall()
        problems = list(report["quality_errors"])
        if report["dropped_frames"] or len(rows) != images:
            problems.append(f"对齐 {len(rows)} 帧，应为 {images} 帧")
        if any(not str(v).startswith("/") for v in report["action_sources"].values()):
            problems.append("动作不是取自指令话题")
        if rows:
            stamps = np.array([row[0] for row in rows]) + int(report["start_ns"])  # 库里存的是相对时间
            at = np.abs(stamps[:, None] - times_ns[None]).argmin(1)
            for name, column, truth in (("状态", 1, states), ("动作", 2, actions)):
                error = np.abs(np.array([json.loads(row[column]) for row in rows]) - truth[at]).max()
                if error > 1e-3:
                    problems.append(f"{name}读回相差 {error:.4f}")
            plan = sample(db, 0, len(rows) - 1)
            if not plan.report["ready"]:
                problems.append(f"不能按 15 Hz 取样：{plan.report['reason']}")
        return problems
    finally:
        db.close()


def digest(path: Path) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从真机录包提取 bag 模板")
    parser.add_argument("bag", type=Path)
    parser.add_argument("--out", type=Path, default=TEMPLATE)
    args = parser.parse_args()
    extract_template(args.bag, args.out)
    print(f"已写入 {args.out}")
