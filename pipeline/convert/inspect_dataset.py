"""检查 Kuavo LeRobot v3 或 GR00T v2.1 导出。"""

import argparse
import json
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

# 26 维：每只手 6 个手指通道；16 维：每只手 1 个开合量。
HANDS = {26: [*range(7, 13), *range(20, 26)], 16: [7, 15]}


def inspect(root):
    info = json.loads((root / "meta" / "info.json").read_text(encoding="utf-8"))
    version = info["codebase_version"]
    if version not in {"v3.0", "v2.1"}:
        raise ValueError(f"数据集版本不受支持：{version}")
    print(f"{version} · {info['total_episodes']} 条 · {info['total_frames']} 帧 · {info['fps']} Hz")
    columns = ["observation.state", "action"]
    tables = {column: [] for column in columns}
    for file in sorted((root / "data").rglob("*.parquet")):
        batch = pq.read_table(file, columns=columns)
        for column in columns:
            tables[column].extend(batch[column].to_pylist())
    for column, rows in tables.items():
        values = np.asarray(rows, dtype=np.float32)
        width = values.shape[1] if values.ndim == 2 else None
        if width not in HANDS or len(values) != info["total_frames"] or not np.isfinite(values).all():
            raise ValueError(f"{column} 帧数、维度或数值无效，应为 26 维或手压成 1 维后的 16 维")
        hands = values[:, HANDS[width]]
        if np.any((hands < 0) | (hands > 1)):
            raise ValueError(f"{column} 手指超出 0 到 1")
        print(f"{column} 最小值 {values.min(axis=0).astype(float).round(4).tolist()}")
        print(f"{column} 最大值 {values.max(axis=0).astype(float).round(4).tolist()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    inspect(parser.parse_args().dataset)
