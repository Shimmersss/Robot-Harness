#!/usr/bin/env bash
# 在 Google 实例自己的工作目录运行。各阶段可独立检查状态。
set -euo pipefail
phase=$1
shift
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV HF_HUB_CACHE HUGGINGFACE_HUB_CACHE TRANSFORMERS_CACHE
export MPLBACKEND=Agg OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
export PYTHONNOUSERSITE=1 HF_HUB_DISABLE_TELEMETRY=1 MUJOCO_GL=${MUJOCO_GL:-egl}
export SMOL_CACHE_ROOT="$PWD/temp-cache"
model_key=$(python3 -c 'import drive_cache as c; print(c.MODEL_KEY)')
export HF_HOME="$SMOL_CACHE_ROOT/models/$model_key" HF_HUB_OFFLINE=1
case "$phase" in
 start)
   stage=$1
   [[ $stage =~ ^[a-z_]+$ ]]
   if [[ -f $stage.pid ]] && kill -0 "$(cat "$stage.pid")" 2>/dev/null; then exit 1; fi
   rm -f "$stage.exit"
   nohup bash "$0" watch "$@" >"$stage.log" 2>&1 </dev/null &
   echo $! > "$stage.pid"
   echo "started $stage"
   ;;
 watch)
   step=$1
   trap 'echo $? > "$step.exit"' EXIT
   bash "$0" "$@"
   ;;
 setup)
   SMOL_PREPARE_ONLY=1 bash colab_train.sh 1200 12 cuda local fresh 0 0 0
   ;;
 sft)
   test -f teacher.ok
   env/bin/python -Bu sft.py "$@"
   ;;
 sim)
   bash sim.sh
   ;;
 batch)
   python3 -Bu batch.py
   ;;
 extend)
   env/bin/python -Bu extend.py
   ;;
 probe)
   env/bin/python -Bu experiment.py "$phase" "$@"
   ;;
 *) exit 2 ;;
esac
