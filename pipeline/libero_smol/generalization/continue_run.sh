#!/usr/bin/env bash
# 新实例完成挂载和原始记录的恢复后，按原协议继续本次实验。
set -euo pipefail
if [ "${1-}" = start ];then
 if [ -s continue_run.pid ] && kill -0 "$(cat continue_run.pid)" 2>/dev/null;then echo '已有恢复进程';exit 1;fi
 test ! -e evaluate.pid
 nohup bash "$0" run > continue_run.log 2>&1 </dev/null &
 echo "$!" > continue_run.pid
 echo '等待恢复'
 exit 0
fi
trap 'echo $? > continue_run.exit' EXIT
for phase in recover restore prepare render_env;do
 while ! test -s "$phase.exit";do sleep 3;done
 if [ "$(cat "$phase.exit")" != 0 ];then echo "$phase 未完成";exit 1;fi
done
env/bin/python -B - <<'PY'
from pathlib import Path
import os, restore, protocol as p, vault
groups=restore.archived(Path('.'))
info=p.read('restored.json')
p.require(info['log_sha256']==p.digest('progress.jsonl')==p.digest('vault/progress.jsonl'),"旧日志不匹配")
p.require(os.path.ismount('/content/drive'),"云盘未挂载")
for name in ('evaluate.py','restore.py','finish_cloud.py','tally.py','continue_run.sh','render_env.sh','ingest.py','finish_cloud.sh','instance.sh','recover.py','enrich.py','compare.py','evidence.py','support.py','protocol.py'):
 vault.stage(Path(name),Path('vault/resumes')/f"{info['rows']:04d}"/'source'/name)
print("恢复的回合数",info['rows'],"待补批次",len(list(p.pack_order()))-len(groups),flush=True)
PY
bash instance.sh start evaluate
rm -f oldmovies.exit oldmovies.pid
nohup bash -c 'python3 -Bu restore.py movies; echo $? > oldmovies.exit' >oldmovies.log 2>&1 </dev/null &
echo "$!" > oldmovies.pid
nohup bash -c 'env/bin/python -Bu tally.py; echo $? > tally.exit' > tally.log 2>&1 </dev/null &
echo "$!" > tally.pid
bash finish_cloud.sh start
