#!/usr/bin/env bash
# 仅在本轮 Google 临时工作区使用，训练集和优化器均不需要。
set -euo pipefail
unset PYTHONHOME PYTHONPATH VIRTUAL_ENV HF_HUB_CACHE HUGGINGFACE_HUB_CACHE TRANSFORMERS_CACHE
export PYTHONNOUSERSITE=1 HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 MPLBACKEND=Agg MUJOCO_GL=egl PYTHONDONTWRITEBYTECODE=1
export SMOL_CACHE_ROOT="$PWD/temp-cache" HF_HOME="$PWD/temp-cache/models" UV_CACHE_DIR="$PWD/temp-cache/uv"
cmd=$1
shift
case "$cmd" in
start)
 phase=$1
 [[ "$phase" =~ ^(prepare|recover|evaluate|verify)$ ]]
 if [ -s "$phase.pid" ] && kill -0 "$(cat "$phase.pid")" 2>/dev/null;then echo '仍在执行';exit 1;fi
 rm -f "$phase.exit"
 nohup bash "$0" wrap "$@" >>"$phase.log" 2>&1 </dev/null &
 echo "$!" >"$phase.pid"; echo "启动 $phase"
 ;;
wrap)
 phase=$1;trap 'echo $? > "$phase.exit"' EXIT
 bash "$0" "$@"
 ;;
prepare)
 unset HF_HUB_OFFLINE
 export UV_NO_CONFIG=1 UV_SYSTEM_PYTHON=0
 mkdir -p temp-cache
 python3 -Bu - <<'PY'
import os, json, colab_env
from pathlib import Path
import drive_cache as cache
cache.mounted()
if not Path("env").is_symlink():
 print("环境",json.dumps(colab_env.ensure(Path(os.environ["SMOL_CACHE_ROOT"]), "cu128", False)),flush=True)
PY
 env/bin/python -Bu -c 'import drive_cache as cache; cache.prepare_models(False)'
 bash sim.sh
 ;;
recover)
 python3 -Bu recover.py
 ;;
evaluate|verify)
 export HF_HUB_OFFLINE=1
 env/bin/python -Bu evaluate.py "$cmd" "$@"
 ;;
*) exit 2;;
esac
