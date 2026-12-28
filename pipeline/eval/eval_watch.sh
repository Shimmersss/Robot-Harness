#!/bin/bash
# 用法：eval_watch.sh <运行名> <训练进程 PID> [旧数据集的评测参数...]
# 只把实际通过的评测记为已完成。保留旧版显式数据集入口。
set -eu
L=${GROOT_WORKDIR:?请设置 GROOT_WORKDIR 为训练机上的工作目录}
RUN=$1; TPID=$2; shift 2
DIR=$L/runs/$RUN
if [ ! -f "$DIR/experiment.json" ] && [ -z "${EVAL_DATASETS:-}" ]; then
  echo "需要训练清单，旧检查点请指定 EVAL_DATASETS" >&2; exit 2
fi
mkdir -p "$L/evals" "$L/logs"
scan() {
  local failed=0
  for ck in "$DIR"/checkpoint-*; do
    [ -f "$ck/trainer_state.json" ] || continue
    n=${ck##*-}
    out=$L/evals/$RUN-ck$n
    [ ! -f "$out/summary.json" ] || continue
    sleep 20
    while [ -f "$ck/trainer_state.json" ]; do
      free=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1)
      [ "$free" -ge 9000 ] && break
      echo "$(date +%T) ck$n 等显存，剩 ${free}MiB"; sleep 15
    done
    [ -f "$ck/trainer_state.json" ] || { echo "检查点 ck$n 已被训练器轮换，未评测" >&2; continue; }
    echo "$(date +%T) 评测 ck$n"
    log=$L/logs/eval-$RUN-ck$n.log
    if "$(dirname "$0")/eval_groot.sh" "$ck" "$out" "$RUN ck$n" "$@" > "$log" 2>&1; then
      tail -1 "$log"
    else
      echo "评测 ck$n 失败，请检查评测日志" >&2; failed=1
    fi
  done
  return "$failed"
}
while kill -0 "$TPID" 2>/dev/null; do scan "$@" || true; sleep 30; done
scan "$@"
echo "$(date +%T) 结束"
