"""离线生成 GR00T v2.1 训练子集。只在已配置的数据集目录内发布新目录。"""
import os
from pathlib import Path
import re

from pipeline.gr00t.experiment import dataset_path
from pipeline.gr00t.make_holdout import make_holdout
from pipeline.gr00t.training import validate_dataset


def _local_tree(path):
    # 元数据会指定分片和视频路径。读入任何文件前，排除中间目录链接、悬空链接和特殊文件。
    with os.scandir(path) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                _local_tree(entry.path)
            elif not entry.is_file(follow_symlinks=False):
                raise ValueError("源数据集含符号链接或特殊文件，请使用独立的本地副本")


def create_subset(cfg, body):
    """源名称可沿用历史目录，目标名称遵循训练台导出规则。留出编号从零开始。"""
    if not isinstance(body, dict):
        raise ValueError("请提交源数据集、新数据集名和留出编号")
    source, name, held = (body.get(key) for key in ("source", "name", "holdout"))
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise ValueError("新数据集名需以字母或数字开头，仅用字母、数字、下划线和连字符，最多 64 个字符")
    if (not isinstance(held, list) or not held or any(type(i) is not int or i < 0 for i in held)
            or len(set(held)) != len(held)):
        raise ValueError("留出编号须为不重复的非负整数列表")
    root = Path(cfg["datasets_path"])
    dst = root / name
    try:
        if root.is_symlink() or not root.is_dir():
            raise ValueError("数据集根目录不存在或为符号链接")
        src = dataset_path(root, source)
        if dst.is_symlink() or dst.exists():
            raise ValueError("新数据集名已存在，请更换名称")
        _local_tree(src)
        validate_dataset(src)
        info = make_holdout(src, dst, held, validate=validate_dataset)
    except ImportError as exc:
        raise ValueError("生成子集需要训练台的 NumPy 和 PyArrow 依赖") from exc
    except FileExistsError as exc:
        raise ValueError("新数据集名已存在，请更换名称") from exc
    except (OSError, KeyError, IndexError, TypeError, AttributeError, ArithmeticError) as exc:
        raise ValueError("无法生成训练子集，请核对原始分片、视频、统计文件和磁盘空间") from exc
    return {"name": name, "episodes": info["total_episodes"], "frames": info["total_frames"],
            "holdout": sorted(held)}
