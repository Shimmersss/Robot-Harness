"""把 LIBERO 原始示范的两路 RGB 分别编码为 MP4，保留逐帧状态与动作。"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

if __package__:
    from .collect import FRAMES, HZ, SIZE, TASK
else:
    from collect import FRAMES, HZ, SIZE, TASK


def encode(images, path):
    if images.shape != (FRAMES, SIZE, SIZE, 3) or images.dtype != np.uint8:
        raise ValueError("输入图像尺寸或类型异常")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-n", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{SIZE}x{SIZE}", "-framerate", str(HZ), "-i", "pipe:0", "-an",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16", "-preset", "fast",
           "-threads", "4", "-fps_mode", "passthrough", "-movflags", "+faststart", str(path)]
    subprocess.run(cmd, input=images.tobytes(), check=True)
    # 解码后按显示顺序逐帧核对，避免错帧、掉帧或颜色通道倒置混入训练。
    result = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-i", str(path),
                             "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                            stdout=subprocess.PIPE, check=True)
    decoded = np.frombuffer(result.stdout, np.uint8).reshape(images.shape)
    error = np.abs(images.astype(np.int16) - decoded).mean(axis=(1, 2, 3))
    if error.max() > 6:
        raise ValueError("逐帧平均像素误差超过 6")
    return np.fromfile(path, dtype=np.uint8), float(error.max())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    summary = json.loads((args.source / "summary.json").read_text())
    if (summary["task"], summary["hz"], summary["frames"]) != (TASK, HZ, FRAMES):
        raise ValueError("示范任务、频率或长度不匹配")
    args.output.mkdir(parents=True, exist_ok=False)
    summary["image_encoding"] = "mp4/h264/yuv420p/crf16"
    for row in summary["episodes"]:
        name = f"ep_{row['index']:03d}.npz"
        source = args.source / name
        if name != row["filename"] or hashlib.sha256(source.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError(f"示范校验失败 {name}")
        with TemporaryDirectory(dir=args.output) as folder, np.load(source, allow_pickle=False) as arrays:
            if bool(arrays["success"]) != row["success"]:
                raise ValueError(f"抓取结果不一致 {name}")
            data = {k: arrays[k] for k in ("state", "action", "success")}
            row["max_frame_mae"] = {}
            for key in ("main", "wrist"):
                data[key], row["max_frame_mae"][key] = encode(arrays[key], Path(folder) / f"{key}.mp4")
            temp = Path(folder) / "episode.npz"
            np.savez(temp, **data)
            row["source_sha256"] = row["sha256"]
            row["sha256"] = hashlib.sha256(temp.read_bytes()).hexdigest()
            temp.replace(args.output / name)
            print(name, (args.output / name).stat().st_size, row["max_frame_mae"], flush=True)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
