"""清洗一次长录制：找出抓取周期，逐段质检，按清单切成短包并核对载荷。

长录制里夹着等待、故障停机和标定动作，不能整包当一条演示。流程分三步：

1. ``scan``：整包只读一遍，存下时间戳、反馈、指令、故障码和站立标志，不存图像。
2. ``propose``：由手指指令列出「合拢—松手」周期，给人写切段清单时参考。
3. ``cut``：按切段清单切包。时间戳和载荷原样保留，写完重新读取比对。

``cut`` 写出的 ``清洗清单.json`` 沿用训练台已有字段，可直接按 ``clip_sha256`` 关联回放索引。
切段清单由人确认，程序不判断有没有真的抓住方块。
"""

import argparse
import hashlib
import json
from pathlib import Path
import zlib

import numpy as np

from pipeline.convert.bag_episode import InvalidBag, _header_ns, open_ros1
from pipeline.record.check_bag import CAMERAS, COMMANDS, STATES

FAULT = "/sensor_data_motor/motor_error_code"
STANCE = "/state_estimate/estimate/is_stance"
SCAN_TOPICS = (*CAMERAS, *STATES, *COMMANDS, FAULT, STANCE)
# 训练台要求片段编号为 1–4 个大写字母加数字。
USES = ("demo", "sim", "signal", "exclude")  # signal 只留信号，不另切包
IDLE_SPEED = np.radians(0.5)  # 指令每秒变化小于该值视为停住
IDLE_MIN_S = 1.0
CAMERA_GAP_S = 0.2  # 导出按 15 Hz 就近取帧，容差 0.1 秒，拍摄间隔超过 0.2 秒就补不上
STATE_GAP_S = 0.1


def _digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def scan(bag, state_stride=10):
    """只读一遍整包。关节反馈按 state_stride 抽稀，其余话题全部保留。"""
    times = {topic: [] for topic in SCAN_TOPICS}
    values = {topic: [] for topic in (*STATES, *COMMANDS, FAULT, STANCE)}
    crc = {topic: [] for topic in CAMERAS}
    captured = {topic: [] for topic in CAMERAS}
    truncated = {topic: 0 for topic in CAMERAS}
    decoded = {}  # 故障码和站立标志几乎不变，按原始字节缓存
    with open_ros1(Path(bag), SCAN_TOPICS) as reader:
        start = reader.start_time
        end = reader.end_time
        connections = [c for c in reader.connections if c.topic in times]
        for c, stamp, raw in reader.messages(connections=connections):
            topic = c.topic
            index = len(times[topic])
            times[topic].append(stamp - start)
            if topic in CAMERAS:
                msg = reader.deserialize(raw, c.msgtype)
                payload = msg.data
                captured[topic].append(_header_ns(msg))
                crc[topic].append(zlib.crc32(payload))
                truncated[topic] += payload[:2].tobytes() == b"\xff\xd8" and payload[-2:].tobytes() != b"\xff\xd9"
            elif topic in (FAULT, STANCE):
                key = bytes(raw)
                if key not in decoded:
                    data = reader.deserialize(raw, c.msgtype).data
                    decoded[key] = float(np.max(np.abs(data)))
                values[topic].append(decoded[key])
            elif topic != STATES[0] or index % state_stride == 0:
                msg = reader.deserialize(raw, c.msgtype)
                if topic == STATES[0]:
                    values[topic].append(np.asarray(msg.joint_data.joint_q, float))
                elif topic == COMMANDS[1]:
                    values[topic].append(np.r_[msg.left_hand_position, msg.right_hand_position].astype(float))
                else:
                    values[topic].append(np.asarray(msg.position, float))
    # 旧录包脚本没录站立标志。照常扫描，由质检判为不可直接训练。
    missing = [topic for topic in SCAN_TOPICS if not times[topic] and topic not in (FAULT, STANCE)]
    if missing:
        raise InvalidBag("缺少话题：" + "、".join(missing))
    out = {"duration_s": np.array((end - start) / 1e9), "state_stride": np.array(state_stride)}
    for topic in SCAN_TOPICS:
        out["t" + topic] = np.array(times[topic]) / 1e9
    for topic in values:
        out["v" + topic] = np.array(values[topic])
    out["v" + COMMANDS[0]] = np.radians(out["v" + COMMANDS[0]])
    for topic in CAMERAS:
        # 相机时标来自上位机时钟，只用来算同一相机的帧间隔，不能直接和关节时间比较。
        out["captured" + topic] = np.array(captured[topic], dtype=np.int64)
        out["crc" + topic] = np.array(crc[topic], dtype=np.uint32)
        out["truncated" + topic] = np.array(truncated[topic])
    return out


def grip_cycles(data, side, closed=55.0, opened=30.0):
    """按中指指令找合拢和松手。side 是物理侧，当前机器人的左右手字段与实物相反。"""
    if side not in ("left", "right"):
        raise ValueError("side 只能是 left 或 right")
    # 指令数组前六位是 left_hand_position，对应物理右手。
    column = 6 + 3 if side == "left" else 3
    t, v = data["t" + COMMANDS[1]], data["v" + COMMANDS[1]][:, column]
    cycles, close = [], None
    for stamp, value in zip(t, v):
        if close is None and value >= closed:
            close = stamp
        elif close is not None and value <= opened:
            cycles.append({"close_s": round(float(close), 2), "release_s": round(float(stamp), 2)})
            close = None
    if close is not None:
        cycles.append({"close_s": round(float(close), 2), "release_s": None})
    return cycles


def idle_spans(t, command, start, end):
    """指令停住超过 IDLE_MIN_S 的区间，相对录制起点。"""
    keep = (t >= start) & (t <= end)
    t, command = t[keep], command[keep]
    if len(t) < 2:
        return []
    still = np.abs(np.diff(command, axis=0)).max(1) <= IDLE_SPEED * np.maximum(np.diff(t), 1e-6)
    spans, begin = [], None
    for i, flag in enumerate([*still, False]):
        if flag and begin is None:
            begin = i
        elif not flag and begin is not None:
            if t[i] - t[begin] >= IDLE_MIN_S:
                spans.append([round(float(t[begin]), 2), round(float(t[i]), 2)])
            begin = None
    return spans


def quality(data, start, end):
    """一段的客观检查。只看信号，不判断抓取成败。"""
    issues, gaps, capture = [], {}, {}
    for topic in (*CAMERAS, *STATES, *COMMANDS):
        t = data["t" + topic]
        # 两端也算间隔，避免片段边缘没有数据却显示正常。
        inside = np.r_[start, t[(t >= start) & (t <= end)], end]
        gaps[topic] = round(float(np.diff(inside).max()), 3)
        if topic in CAMERAS:
            continue
        if gaps[topic] > STATE_GAP_S:
            issues.append(f"{topic} 最长间隔 {gaps[topic]} 秒")
    # 画面晚到可以按拍摄时标重新对齐，丢帧补不回来，两种情况分开记。
    for topic in CAMERAS:
        t, captured = data["t" + topic], data["captured" + topic]
        inside = np.flatnonzero((t >= start) & (t <= end))
        steps = np.array([])
        if len(inside):
            # 连同片段外紧邻的一帧一起算，片头片尾缺帧才看得出来。
            steps = np.diff(captured[max(inside[0] - 1, 0): inside[-1] + 2]) / 1e9
            # 录制在片段边缘才开始或已经结束，没有邻帧，只能按到达时间算。
            edges = [t[0] - start] * (inside[0] == 0) + [end - t[-1]] * (inside[-1] == len(t) - 1)
            steps = np.r_[steps, [e for e in edges if e > CAMERA_GAP_S]]
        capture[topic] = {
            "max_gap_s": round(float(steps.max()), 3) if len(steps) else None,
            "gaps": int(np.count_nonzero(steps > CAMERA_GAP_S)),
            "backwards": int(np.count_nonzero(steps <= 0)),
        }
        if not len(steps) or capture[topic]["gaps"] or capture[topic]["backwards"]:
            issues.append(f"{topic} 丢帧 {capture[topic]['gaps']} 处，拍摄间隔最长 {capture[topic]['max_gap_s']} 秒"
                          + ("，时标有倒退" if capture[topic]["backwards"] else ""))
    frozen = {}
    for topic in CAMERAS:
        t = data["t" + topic]
        codes = data["crc" + topic][(t >= start) & (t <= end)]
        frozen[topic] = int(np.count_nonzero(np.diff(codes.astype(np.int64)) == 0))
        if frozen[topic]:
            issues.append(f"{topic} 有 {frozen[topic]} 帧与上一帧相同")
    window = lambda topic: (data["t" + topic] >= start) & (data["t" + topic] <= end)
    # 没采到不等于没有故障，两种情况分开报。
    for topic, label in ((FAULT, "电机故障码"), (STANCE, "站立标志")):
        t = data["t" + topic][window(topic)]
        gaps[topic] = round(float(np.diff(np.r_[start, t, end]).max()), 3)
        if not len(t):
            issues.append(f"没有采到{label}")
        elif gaps[topic] > STATE_GAP_S:
            issues.append(f"{label}最长间隔 {gaps[topic]} 秒")
    codes = data["v" + FAULT][window(FAULT)]
    faults = int(np.count_nonzero(codes)) if len(codes) else None
    if faults:
        issues.append(f"{faults} 条电机故障码非零")
    stance = data["v" + STANCE][window(STANCE)]
    standing = bool(len(stance) and np.all(stance == 1))
    if len(stance) and not standing:
        issues.append("站立标志不全为 1")
    t_state = data["t" + STATES[0]][:: int(data["state_stride"])]
    state = data["v" + STATES[0]][:, 12:26]
    t_cmd, command = data["t" + COMMANDS[0]], data["v" + COMMANDS[0]]
    keep = (t_state >= max(start, t_cmd[0])) & (t_state <= min(end, t_cmd[-1]))
    error = 0.0
    if keep.any():
        latest = np.searchsorted(t_cmd, t_state[keep], side="right") - 1
        error = float(np.abs(state[keep] - command[latest]).max())
    both = np.c_[command[: len(data["v" + COMMANDS[1]])],
                 np.radians(data["v" + COMMANDS[1]][: len(command)])]
    spans = idle_spans(t_cmd[: len(both)], both, start, end)
    return {
        "training_ready": not issues, "max_gap_s": gaps, "capture": capture, "frozen_frames": frozen, "motor_faults": faults, "standing": standing,
        "max_tracking_error_rad": round(error, 4), "idle_spans_s": spans,
        "idle_ratio": round(sum(b - a for a, b in spans) / (end - start), 3), "issues": issues,
    }


def check_segments(segments, duration):
    """清单出错时在读写大文件之前报出来。"""
    import re

    seen, previous = set(), None
    for item in sorted(segments, key=lambda s: s["start_s"]):
        name = item["id"]
        if not re.fullmatch(r"[A-Z]{1,4}[0-9]{1,6}", name) or name in seen:
            raise ValueError(f"片段编号无效或重复：{name}")
        seen.add(name)
        if item["use"] not in USES:
            raise ValueError(f"{name} 的 use 只能是 {'、'.join(USES)}")
        if not 0 <= item["start_s"] < item["end_s"] <= duration:
            raise ValueError(f"{name} 的起止时间超出录制")
        if previous and item["start_s"] < previous["end_s"]:
            raise ValueError(f"{name} 与 {previous['id']} 重叠")
        for key in ("close_s", "release_s"):
            if item.get(key) is not None and not item["start_s"] <= item[key] <= item["end_s"]:
                raise ValueError(f"{name} 的 {key} 不在片段内")
        previous = item


def _payload_hash(messages):
    total, count = hashlib.sha256(), 0
    for connection, stamp, raw in messages:
        total.update(f"{connection.topic}|{stamp}|{len(raw)}|".encode())
        total.update(raw)
        count += 1
    return total.hexdigest(), count


def cut_clip(source, target, start_s, end_s):
    """切出 [start_s, end_s]，保留全部话题、时间戳和载荷，写完重新读取比对。"""
    from rosbags.rosbag1 import Reader, Writer

    target = Path(target)
    if target.exists():
        raise FileExistsError(f"{target.name} 已存在，不覆盖")
    pending = target.with_suffix(".partial")
    pending.unlink(missing_ok=True)
    with Reader(Path(source)) as reader:
        begin = reader.start_time + round(start_s * 1e9)
        # Reader 的 stop 是开区间。
        stop = reader.start_time + round(end_s * 1e9) + 1
        with Writer(pending) as writer:
            links = {}

            def copy():
                for c, stamp, raw in reader.messages(start=begin, stop=stop):
                    if c.id not in links:
                        links[c.id] = writer.add_connection(
                            c.topic, c.msgtype, msgdef=c.msgdef.data, md5sum=c.digest,
                            callerid=c.ext.callerid, latching=c.ext.latching)
                    writer.write(links[c.id], stamp, raw)
                    yield c, stamp, raw

            expected = _payload_hash(copy())
    with Reader(pending) as reader:
        actual = _payload_hash(reader.messages())
    if expected != actual:
        raise InvalidBag(f"{target.name} 重新读取后载荷不一致，已保留 {pending.name}")
    pending.rename(target)
    return {"clip": target.name, "messages": actual[1], "payload_hash_match": True,
            "clip_sha256": _digest(target), "bytes": target.stat().st_size}


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="清洗一次长录制：扫描、找周期、按清单切段")
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("scan", help="整包只读一遍，存下不含图像的信号")
    p.add_argument("bag", type=Path)
    p.add_argument("output", type=Path)
    p = sub.add_parser("propose", help="列出合拢和松手的时刻")
    p.add_argument("scan", type=Path)
    p.add_argument("--side", required=True, choices=("left", "right"), help="物理侧")
    p = sub.add_parser("cut", help="按切段清单切包并质检")
    p.add_argument("bag", type=Path)
    p.add_argument("scan", type=Path)
    p.add_argument("segments", type=Path)
    p.add_argument("output", type=Path, help="输出目录，会写入 clean_bags/ 和清洗清单")
    p.add_argument("--check", action="store_true", help="只质检，不切包")
    args = parser.parse_args()

    if args.action == "scan":
        args.output.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(args.output, **scan(args.bag))
        return
    with np.load(args.scan) as file:
        data = {key: file[key] for key in file.files}
    if args.action == "propose":
        print(json.dumps(grip_cycles(data, args.side), ensure_ascii=False, indent=1))
        return
    segments = json.loads(args.segments.read_text(encoding="utf-8"))
    check_segments(segments, float(data["duration_s"]))
    report = [{**item, "quality": quality(data, item["start_s"], item["end_s"])} for item in segments]
    args.output.mkdir(parents=True, exist_ok=True)
    write_json(args.output / f"质检-{args.bag.parent.name}.json", report)
    for item in report:
        print(item["id"], item["use"], f"{item['end_s'] - item['start_s']:.1f}s",
              "停住", item["quality"]["idle_ratio"], "；".join(item["quality"]["issues"]) or "可用于训练")
    if args.check:
        return
    bags = args.output / "clean_bags"
    bags.mkdir(exist_ok=True)
    source_digest = _digest(args.bag)
    manifest = args.output / "清洗清单.json"
    records = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else []
    for item in report:
        if item["use"] in ("signal", "exclude"):
            continue
        name = f"{args.bag.parent.name}_{item['id']}.bag"
        clip = cut_clip(args.bag, bags / name, item["start_s"], item["end_s"])
        records.append({**item, "source": args.bag.parent.name + "/" + args.bag.name,
                        "source_sha256": source_digest, **clip})
        write_json(manifest, records)
        print("已写", name, clip["messages"], "条")


if __name__ == "__main__":
    main()
