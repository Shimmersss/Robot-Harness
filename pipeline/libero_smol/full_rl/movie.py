"""在仿真机根据逐步 MuJoCo 状态渲染双视角，不重放策略，不重新积分动作。"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time

import cv2
import numpy as np

TASK = "pick up the cream cheese and place it in the basket"
SIZE = 512
HZ = 20


def world():
    from libero.libero import benchmark
    from libero.libero.envs import OffScreenRenderEnv

    suite = benchmark.get_benchmark("libero_object")()
    task = suite.get_task_names().index(TASK.replace(" ", "_"))
    env = OffScreenRenderEnv(
        bddl_file_name=suite.get_task_bddl_file_path(task),
        camera_widths=SIZE,
        camera_heights=SIZE,
        hard_reset=False,
        control_freq=HZ,
    )
    env.seed(42)
    env.reset()
    return env


def frame(sim, state):
    sim.set_state_from_flattened(state)
    sim.forward()
    if not np.array_equal(sim.get_state().flatten(), state):
        raise ValueError("前向计算的物理状态与云端记录不一致")
    return np.concatenate(
        [
            sim.render(width=SIZE, height=SIZE, camera_name=cam)[::-1]
            for cam in ("agentview", "robot0_eye_in_hand")
        ],
        axis=1,
    )


def hash_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def render(env, src, dest, *, hardware=False):
    now = time.monotonic()
    row = json.loads(src.with_suffix(".json").read_text())
    with np.load(src, allow_pickle=False) as d:
        q = d["mjstate"]
        shape = d["nq_nv"]
        positions = d["positions"]
        refs = dict(zip(d["starts"], d["frames"], strict=True))
        tail = len(d["settle"])
    fingerprint = hashlib.sha256(q.tobytes()).hexdigest()
    if fingerprint != row["movie_sha256"]:
        raise ValueError("物理状态摘要不一致")
    if list(shape) != [env.sim.model.nq, env.sim.model.nv] or q.shape != (
        row["steps"] + tail + 1,
        1 + sum(shape),
    ):
        raise ValueError("状态维度或时长与仿真模型不符")
    if not np.isfinite(q).all() or not np.allclose(
        np.diff(q[:, 0]), 1 / HZ, atol=1e-9, rtol=0
    ):
        raise ValueError("物理步长异常")
    dest.parent.mkdir(parents=True, exist_ok=True)
    proof = dest.with_suffix(".json")
    if dest.exists() and proof.exists():
        old = json.loads(proof.read_text())
        if old["movie_sha256"] == fingerprint and old["video_sha256"] == hash_file(
            dest
        ):
            return old
        raise ValueError("已有不同的录像")
    obj = env.sim.model.joint_name2id("cream_cheese_1_joint0")
    ix = 1 + env.sim.model.jnt_qposadr[obj]
    obj_error = np.linalg.norm(
        q[1 : len(positions) + 1, ix : ix + 3] - positions[:, 8:11], axis=1
    )
    tmp = dest.with_suffix(".partial.mp4")
    tmp.unlink(missing_ok=True)
    encoder_options = (
        [
            "h264_nvenc",
            "-preset",
            "p4",
            "-tune",
            "hq",
            "-rc",
            "vbr",
            "-cq",
            "19",
            "-b:v",
            "0",
        ]
        if hardware
        else ["libx264", "-preset", "veryfast", "-crf", "19"]
    )
    args = [
        "ffmpeg",
        "-nostdin",
        "-nostats",
        "-hide_banner",
        "-loglevel",
        "error",
        "-n",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{2 * SIZE}x{SIZE}",
        "-framerate",
        str(HZ),
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        *encoder_options,
        "-threads",
        "2",
        "-g",
        str(HZ),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(tmp),
    ]
    metrics = []
    with subprocess.Popen(args, stdin=subprocess.PIPE) as encoder:
        for i, state in enumerate(q):
            rgb = frame(env.sim, state)
            if i in refs:
                thumb = cv2.resize(rgb, (256, 128), interpolation=cv2.INTER_AREA)
                ref = np.hstack(refs[i])
                err = np.abs(thumb.astype(float) - ref)
                metrics.append([float(err[:, :128].mean()), float(err[:, 128:].mean())])
            encoder.stdin.write(rgb.tobytes())
    if encoder.returncode:
        raise RuntimeError("视频编码失败")
    video = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,width,height,nb_frames,avg_frame_rate,duration",
                "-of",
                "json",
                str(tmp),
            ]
        )
    )["streams"][0]
    if (
        video["width"],
        video["height"],
        int(video["nb_frames"]),
        video["avg_frame_rate"],
        video["codec_name"],
    ) != (2 * SIZE, SIZE, len(q), "20/1", "h264"):
        raise ValueError("录像尺寸、帧数或帧率错误")
    tmp.replace(dest)
    result = dict(
        index=row["index"],
        scene=row.get("scene", row["test"]),
        seed=row["seed"],
        steps=row["steps"],
        success=row["success"],
        released=row["released"],
        hold=tail,
        frames=len(q),
        fps=HZ,
        movie_sha256=fingerprint,
        video_sha256=hash_file(dest),
        encoder=encoder_options[0],
        seconds=round(time.monotonic() - now, 3),
        size=dest.stat().st_size,
        input_distance=metrics,
        max_object_time_difference_m=float(obj_error.max()),
        average_object_time_difference_m=float(obj_error.mean()),
    )
    proof.write_text(json.dumps(result, indent=2, allow_nan=False))
    print(
        src,
        len(q),
        result["size"],
        result["seconds"],
        np.mean(metrics, axis=0),
        round(1000 * obj_error.max(), 3),
        flush=True,
    )
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("tag")
    p.add_argument("--worker", type=int, default=0)
    p.add_argument("--jobs", type=int, default=1)
    args = p.parse_args()
    root = Path("inputs") / args.tag
    sources = sorted(root.glob("**/*.npz"))
    if not sources or not 0 <= args.worker < args.jobs:
        raise ValueError("视频任务输入不完整")
    env = world()
    try:
        for src in sources[args.worker :: args.jobs]:
            render(
                env,
                src,
                Path("movie") / args.tag / src.relative_to(root).with_suffix(".mp4"),
            )
    finally:
        env.close()


if __name__ == "__main__":
    main()
