"""在 Mac 上只读存档静态环境，或在遥操录包期间单独记录跨机钟差。"""

import argparse
import base64
import inspect
import json
import re
import shlex
import subprocess
import time
import zlib
from collections import deque
from datetime import datetime
from pathlib import Path

from pipeline.aspire.camera_timing import CAMERA_TIMING_SOURCE, CameraSync
from pipeline.aspire.capture_checks import DEPTH_CHECK_SOURCE, valid_depth

ROOT = Path(__file__).resolve().parents[2]


def capture(seconds):
    """下位机 Python 3.8 只订阅或查询，数据通过 SSH 标准输出交回 Mac。"""
    import rospy
    from kuavo_msgs.msg import sensorsData
    from sensor_msgs.msg import CameraInfo, CompressedImage, Image, JointState

    rospy.init_node("environment_reader", anonymous=True, disable_rosout=True)
    sync = CameraSync(rospy)
    subs = sync.subscribe_metadata(repeat=True)
    if seconds:
        # 不订阅视频流，用独立计时线程已有的三路同机测量。
        end = time.monotonic() + seconds
        sent = 0
        while not rospy.is_shutdown() and time.monotonic() < end:
            for observation in sync.clock.observations[sent:]:
                print("CLOCK " + json.dumps(observation), flush=True)
                sent += 1
            time.sleep(0.1)
        return

    topics = {"head": "/head_camera/color", "depth": "/head_camera/depth"}
    topics.update({side: "/" + name + "/color" for side, name in sync.WRISTS})
    infos = {k: deque(maxlen=30) for k in topics}
    hands = deque(maxlen=200)

    def subscribe(topic, cls, callback):
        subs.append(
            rospy.Subscriber(topic, cls, callback, queue_size=4, buff_size=2**22)
        )

    subscribe("/sensors_data_raw", sensorsData, sync.add_joints)
    subscribe("/dexhand/state", JointState, hands.append)
    for key, prefix in topics.items():
        subscribe(prefix + "/camera_info", CameraInfo, infos[key].append)
        depth = key == "depth"
        subscribe(
            prefix + ("/image_raw" if depth else "/image_raw/compressed"),
            Image if depth else CompressedImage,
            lambda msg, k=key: sync.add(k, msg),
        )

    # 刚开始订阅时，第一张图的内参可能尚未接通。等测钟后再选帧，最后一起传输。
    sync.clock.ready.wait(timeout=1.7)
    groups = []
    end = time.monotonic() + 5
    last = 0
    complete = 0
    while time.monotonic() < end and not rospy.is_shutdown() and len(groups) < 8:
        time.sleep(0.03)
        keys = tuple(topics) if end - time.monotonic() > 1 else ("head", "depth")
        frames, report = sync.snapshot(keys, allow_proxy=False)
        if not frames or not valid_depth(frames["depth"]):
            continue
        stamp = frames["head"].header.stamp.to_nsec()
        if stamp <= last:
            continue
        last = stamp
        joints = sync.nearest_joints(report)
        ts = report["streams"]["head"]["stamp"]
        hand = min(
            list(hands), key=lambda h: abs(h.header.stamp.to_sec() - ts), default=None
        )
        group = {"timing": report, "images": {}}
        if joints is not None:
            group["joint_q_rad"] = list(joints.joint_data.joint_q)
            group["joint_ns"] = joints.header.stamp.to_nsec()
        if hand is not None and abs(hand.header.stamp.to_sec() - ts) <= sync.MAX_SKEW:
            group["hand_raw"] = dict(
                stamp_ns=hand.header.stamp.to_nsec(),
                position=list(hand.position),
                effort=list(hand.effort),
            )
        time.sleep(0.1)  # CameraInfo 回调可能晚于同帧图像
        for key, msg in frames.items():
            header = msg.header
            matches = [
                c
                for c in list(infos[key])
                if c.header.stamp == header.stamp
                and c.header.frame_id == header.frame_id
            ]
            image = dict(
                topic_prefix=topics[key],
                stamp_ns=header.stamp.to_nsec(),
                frame=header.frame_id,
                info_matches=len(matches),
            )
            if len(matches) == 1:
                c = matches[0]
                image["camera_info"] = dict(
                    width=c.width,
                    height=c.height,
                    model=c.distortion_model,
                    K=list(c.K),
                    D=list(c.D),
                    R=list(c.R),
                    P=list(c.P),
                )
            raw = bytes(msg.data)
            if key == "depth":
                image.update(width=msg.width, height=msg.height, encoding=msg.encoding)
                raw = zlib.compress(raw, 1)
            else:
                image["format"] = msg.format
            image["b64"] = base64.b64encode(raw).decode("ascii")
            group["images"][key] = image
        groups.append(group)
        # 保留缺内参的原始组，额外取样，绝不借邻帧补内参。
        if len(frames) == 4 and all(
            "camera_info" in im for im in group["images"].values()
        ):
            complete += 1
            if complete == 5:
                break
    for sub in subs:
        sub.unregister()
    print(
        "SCENE "
        + json.dumps(
            dict(groups=groups, clock=sync.clock.observations), allow_nan=False
        ),
        flush=True,
    )


def ssh_command():
    # 登录目标仅取本机表格的下位机行，绝不执行文档里的命令。
    rows = (ROOT / "machines.md").read_text(encoding="utf-8").splitlines()
    row = next((s for s in rows if re.match(r"^\|\s*下位机\s*\|", s)), "")
    match = re.search(r"`ssh -B en0 ([\w.-]+@[\w.-]+)`", row)
    if not match:
        raise SystemExit("请核对 machines.md 的下位机行与登录模板。")
    target = match[1]
    args = [
        "ssh",
        "-T",
        "-B",
        "en0",
        "-oBatchMode=yes",
        "-oConnectTimeout=5",
        "-oStrictHostKeyChecking=yes",
        "-oUpdateHostKeys=no",
        "-oPreferredAuthentications=publickey",
        "-oServerAliveInterval=5",
        "-oServerAliveCountMax=2",
    ]
    # 地址变化时只承认已经登记的下位机主机密钥。不会接受未知密钥或修改训练台配置。
    saved = ROOT / "web/robot.local.json"
    if saved.is_file():
        alias = (
            json.loads(saved.read_text(encoding="utf-8"))
            .get("target", "")
            .partition("@")[2]
        )
        if re.fullmatch(r"[\w.-]+", alias):
            args.append("-oHostKeyAlias=" + alias)
    remote = 'source "$HOME/kuavo-ros-opensource/devel/setup.bash" && exec python3 -B -'
    return [*args, "--", target, "bash -c " + shlex.quote(remote)]


def save_scene(path, data):
    import numpy as np
    from PIL import Image

    for index, group in enumerate(data["groups"]):
        for key, image in group["images"].items():
            raw = base64.b64decode(image.pop("b64"), validate=True)
            if key == "depth":
                depth = np.frombuffer(zlib.decompress(raw), dtype="<u2")
                file = path / f"{index:02}_depth_raw.npy"
                np.save(file, depth.reshape(image["height"], image["width"]))
            else:
                file = path / f"{index:02}_{key}.jpg"
                file.write_bytes(raw)
                with Image.open(file) as rgb:
                    rgb.load()
                    if rgb.format != "JPEG":
                        raise ValueError("彩色图编码与预期不符")
            image["file"] = file.name
    (path / "scene.json").write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label", help="本次摆位或场次编号，如 board、empty、P5")
    parser.add_argument("--clock-seconds", type=int, help="只测钟，不采图，单位秒")
    args = parser.parse_args()
    seconds = args.clock_seconds
    if seconds is not None and seconds <= 0:
        parser.error("只测钟模式的秒数须为正整数。")
    if not re.fullmatch(r"[\w-]{1,64}", args.label):
        parser.error("用字母、数字、汉字、短横线或下划线命名，最多 64 字。")
    cmd = ssh_command()
    source = (
        CAMERA_TIMING_SOURCE
        + DEPTH_CHECK_SOURCE
        + "import base64, zlib\n"
        + inspect.getsource(capture)
        + f"\ncapture({seconds})\n"
    )
    folder = (
        ROOT
        / "runs/sim2real"
        / (datetime.now().strftime("%Y%m%d-%H%M%S-%f_") + args.label)
    )
    folder.mkdir(parents=True, mode=0o700)
    print("本机目录", folder.relative_to(ROOT), flush=True)
    count = 0
    with subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            proc.stdin.write(source)
            proc.stdin.close()
            for line in proc.stdout:
                if seconds and line.startswith("CLOCK "):
                    sample = json.loads(line[6:])
                    with (folder / "clock.jsonl").open("a", encoding="utf-8") as f:
                        print(json.dumps(sample), file=f)
                    count += 1
                    if count == 1:
                        print("已收到首条跨机测钟记录。", flush=True)
                elif not seconds and line.startswith("SCENE "):
                    data = json.loads(line[6:])
                    save_scene(folder, data)
                    count = len(data["groups"])
                    for i, g in enumerate(data["groups"]):
                        images = g["images"]
                        n = sum("camera_info" in v for v in images.values())
                        print(
                            f"{i:02}  图像 {len(images)}/4  同帧内参 {n}/4  "
                            f"关节 {len(g.get('joint_q_rad', []))}/28  测钟 {g['timing']['clock']['source']}"
                        )
        except BaseException:
            proc.kill()
            raise
    if proc.returncode or not count:
        raise SystemExit(
            "没有取得完整返回，请核对下位机连接、相机和时钟。已收到的记录保留在上述目录。"
        )
    print("已存测钟条数" if seconds else "已存静态组数", count)


if __name__ == "__main__":
    main()
