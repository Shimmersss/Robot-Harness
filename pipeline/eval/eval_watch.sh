#!/bin/bash
# 用法：eval_watch.sh <运行名> <训练进程 PID> <评测参数...>
# 训练进行中，每出现一个新的 checkpoint-N 就在留出示范上做开环评测；训练结束后再扫一遍。
set -u
L=${GROOT_WORKDIR:?请设置 GROOT_WORKDIR 为训练机上的工作目录}
RUN=$1; TPID=$2; shift 2
EVAL_ARGS=("$@")  # 函数里的 $@ 是函数自己的参数，先存下来
DIR=$L/runs/$RUN
done_list=$L/evals/.$RUN.done
touch $done_list
scan() {
  for ck in $(ls -d $DIR/checkpoint-* 2>/dev/null | sort -t- -k2 -n); do
    n=${ck##*-}
    grep -qx "$n" $done_list && continue
    [ -f $ck/trainer_state.json ] || continue
    sleep 20
    while :; do
      free=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1)
      [ "$free" -ge 9000 ] && break
      echo "$(date +%T) ck$n 等显存，剩 ${free}MiB"; sleep 15
    done
    echo "$(date +%T) 评测 ck$n"
    "$(dirname "$0")/eval_groot.sh" $ck $L/evals/$RUN-ck$n-holdout "$RUN ck$n holdout" "${EVAL_ARGS[@]}" > $L/logs/eval-$RUN-ck$n.log 2>&1 \
      && echo "$n" >> $done_list && tail -1 $L/logs/eval-$RUN-ck$n.log
  done
}
while kill -0 $TPID 2>/dev/null; do scan; sleep 30; done
scan
echo "$(date +%T) 结束"
