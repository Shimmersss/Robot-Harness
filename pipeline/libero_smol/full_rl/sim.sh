#!/usr/bin/env bash
# 只在本轮临时虚拟机里装实际执行仿真所需的包，复用训练解释器。
set -euo pipefail
unset HF_HUB_OFFLINE PYTHONHOME PYTHONPATH VIRTUAL_ENV
export UV_NO_CONFIG=1 UV_SYSTEM_PYTHON=0 UV_CACHE_DIR="$PWD/temp-cache/uv"
uv pip install --python env/bin/python --no-deps 'hf-libero==0.1.6' 'robosuite==1.4.0' 'bddl==1.0.1'
uv pip install --python env/bin/python 'numpy==2.2.6' 'mujoco==3.3.0' 'scipy==1.17.1' numba easydict matplotlib future 'hydra-core>=1.2,<1.4'
env/bin/python -Bu - <<'PY'
from importlib.metadata import version
from libero.libero import get_assets_path
from libero.libero.envs import OffScreenRenderEnv
from pathlib import Path
print([version(x) for x in ('numpy','mujoco','hf-libero','robosuite','torch','transformers','lerobot')])
assets=Path(get_assets_path())
assert assets.is_dir()
print("仿真资源已就绪")
PY
