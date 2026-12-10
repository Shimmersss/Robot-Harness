"""平台启动 GR00T 前的本地数据与运行环境检查。"""

import json
import os
from pathlib import Path
import subprocess

from pipeline.convert.export_dataset import CAMERA_KEYS, LANGUAGE_KEY, LAYOUTS, image_key

MODALITY_CONFIG = Path(__file__).with_name("leju_config.py").resolve()


class TrainingSetupError(ValueError):
    pass


def validate_dataset(root):
    meta = root / "meta"
    try:
        info = json.loads((meta / "info.json").read_text(encoding="utf-8"))
        modality = json.loads((meta / "modality.json").read_text(encoding="utf-8"))
        if info["codebase_version"] != "v2.1" or info["total_episodes"] < 1 or info["total_frames"] < 16:
            raise TrainingSetupError("请选择含至少 16 帧的 GR00T v2.1 数据集")
        dims = {info["features"][column]["shape"][0] for column in ("observation.state", "action")}
        parts = LAYOUTS.get(dims.pop()) if len(dims) == 1 else None
        if parts is None:
            raise TrainingSetupError("状态和动作必须同为 26 维，或同为手压成 1 维后的 16 维")
        for kind, column in (("state", "observation.state"), ("action", "action")):
            for key, (start, end) in parts.items():
                group = modality[kind][key]
                if (group["start"], group["end"], group.get("original_key", column)) != (start, end, column):
                    raise TrainingSetupError(f"{kind}.{key} 的列或切片与 Kuavo 配置不符")
        for key in CAMERA_KEYS:
            camera = modality["video"][key]["original_key"]
            if camera != image_key(key) or info["features"][camera]["dtype"] != "video":
                raise TrainingSetupError(f"相机 {key} 与 Kuavo 配置不符")
        if modality["annotation"][LANGUAGE_KEY]["original_key"] != "task_index":
            raise TrainingSetupError("任务文本映射必须使用 task_index")
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise TrainingSetupError(f"GR00T 数据集元数据不完整：{exc}") from exc
    for filename in ("episodes.jsonl", "tasks.jsonl", "stats.json"):
        if not (meta / filename).is_file():
            raise TrainingSetupError(f"数据集缺少 meta/{filename}")


def runtime(project):
    repo = Path(os.environ.get("KUAVO_GROOT_REPO", project / "Isaac-GR00T")).expanduser().resolve()
    python = Path(os.environ.get("KUAVO_GROOT_PYTHON", repo / ".venv" / "bin" / "python")).expanduser()
    # 虚拟环境的 Python 可能是软链接，保留虚拟环境入口。
    python = python.absolute()
    model = Path(os.environ.get("KUAVO_GROOT_MODEL", project / "models" / "GR00T-N1.7-3B")).expanduser().resolve()
    return repo, python, model


def check_runtime(repo, python, model):
    if not (repo / "gr00t" / "experiment" / "launch_finetune.py").is_file():
        raise TrainingSetupError("这台训练台未配置 Isaac-GR00T 仓库，请设置 KUAVO_GROOT_REPO")
    if not python.is_file() or not os.access(python, os.X_OK):
        raise TrainingSetupError("找不到 GR00T 环境的 Python，请设置 KUAVO_GROOT_PYTHON")
    if not (model / "config.json").is_file() or not any(model.glob("*.safetensors")):
        raise TrainingSetupError("找不到 N1.7 基座权重，请设置 KUAVO_GROOT_MODEL 指向本地模型目录")
    try:
        result = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise TrainingSetupError("训练机未能通过 NVIDIA 显卡检查") from exc
    if not result.stdout.strip():
        raise TrainingSetupError("训练机未发现 NVIDIA 显卡")
