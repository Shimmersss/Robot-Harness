#!/usr/bin/env bash
# 上位机断网容器里测推理加速，不连机器人。结果写到 evidence/n17-opt/<目录名>/。
#   orin_bench.sh bench <目录名> [bench.py 参数...]   逐方案比耗时和精度
#   orin_bench.sh soak  <目录名> <分钟>               起真实推理服务（全部加速开关），经 ZMQ 连续请求
set -euo pipefail
mode=$1; name=$2; shift 2
root=/media/data/kuavo_vla-gr00t-jp5-build
out="$root/evidence/n17-opt/$name"
mkdir -p "$out"
test "$(findmnt -no SOURCE --mountpoint /media/data)" = /dev/nvme0n1p1
data="--dataset /dataset /dataset-c5 --episode 4 4"
bench="python -u -m pipeline.deploy.groot.bench $data"
if [ "$mode" = bench ]; then
    cmd="$bench --out /evidence/bench.json $*"
elif [ "$mode" = soak ]; then
    cmd="python -u -m pipeline.deploy.groot.policy_server --model-path /checkpoint \
        --profile pipeline/deploy/groot/profiles/foam-box-20261207.json \
        --modality-config-path pipeline/gr00t/leju_config.py --linear-vision-patch --threads 4 \
        --batch-vision --cache-dit --fast-language --compile --decode-threads 3 --warmup 6 \
        > /evidence/server.log 2>&1 & pid=\$!
        $bench --out /evidence/soak.json --soak-minutes $1; kill -INT \$pid; wait \$pid"
    (while sleep 60; do   # 每分钟记一次温度和 GPU 频率
        echo "$(date +%T) $(cat /sys/class/thermal/thermal_zone*/temp 2>/dev/null | sort -n | tail -1)" \
             "$(cat /sys/devices/platform/17000000.ga10b/devfreq/17000000.ga10b/cur_freq)"
    done > "$out/thermal.log") & monitor=$!
    trap 'kill $monitor' EXIT
else
    echo "用法见文件开头" >&2; exit 2
fi
sudo -n docker -H "unix://$root/run/docker.sock" run --rm --name kuavo-n17-bench \
    --runtime=nvidia --network=none --cpus=8 --memory=52g --shm-size=1g \
    --read-only --tmpfs /tmp:rw,nosuid,nodev,size=2g \
    --env HOME=/tmp --env HF_HOME=/tmp/hf --env TOKENIZERS_PARALLELISM=false --env PYTHONDONTWRITEBYTECODE=1 \
    --mount "type=bind,src=$root/gr00t-source,dst=/opt/isaac-gr00t,readonly" \
    --mount "type=bind,src=$root/kuavo-source-opt,dst=/opt/kuavo_vla,readonly" \
    --mount "type=bind,src=$root/verification-data,dst=/dataset,readonly" \
    --mount "type=bind,src=$root/verification-data-c5,dst=/dataset-c5,readonly" \
    --mount "type=bind,src=$root/weights/foam-box-hold2-8000-b16/checkpoint-8000,dst=/checkpoint,readonly" \
    --mount "type=bind,src=/media/data/models/nvidia/Cosmos-Reason2-2B,dst=/home/c518/lzx/GR00T/models/Cosmos-Reason2-2B,readonly" \
    --mount "type=bind,src=$out,dst=/evidence" \
    --entrypoint /bin/bash kuavo-gr00t:jp5-foam-box -c "$cmd" > "$out/$mode.log" 2>&1
