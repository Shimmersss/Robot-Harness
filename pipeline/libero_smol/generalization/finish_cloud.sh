#!/usr/bin/env bash
set -eu
unset PYTHONHOME PYTHONPATH VIRTUAL_ENV HF_HUB_CACHE HUGGINGFACE_HUB_CACHE TRANSFORMERS_CACHE
export PYTHONNOUSERSITE=1 HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MPLBACKEND=Agg MUJOCO_GL=egl PYTHONDONTWRITEBYTECODE=1
export HF_HOME="$PWD/temp-cache/models"
# 只为录像进程指定同版本 NVIDIA EGL，不改变已复现的策略输入。
egl="$PWD/temp-cache/egl/usr"
export LD_LIBRARY_PATH="$egl/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH-}"
export __EGL_VENDOR_LIBRARY_FILENAMES="$egl/share/glvnd/egl_vendor.d/10_nvidia.json"
export PYOPENGL_PLATFORM=egl
if [ "${1-}" = start ];then
 if [ -s movie.pid ] && kill -0 "$(cat movie.pid)" 2>/dev/null;then echo '正在执行';exit 1;fi
 rm -f movie.exit
 nohup nice -n 8 bash "$0" run >> movie.log 2>&1 </dev/null &
 echo "$!" > movie.pid
 echo '已开始云端渲染'
else
 trap 'echo $? > movie.exit' EXIT
 for i in 1 2 3; do
  if env/bin/python -Bu finish_cloud.py;then exit 0;fi
  sleep 15
 done
 exit 1
fi
