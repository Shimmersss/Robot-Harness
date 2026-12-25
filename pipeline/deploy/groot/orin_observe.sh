#!/usr/bin/env bash
# 在上位机准备包中运行。默认只核对文件，现场确认后才可用 serve。
set -euo pipefail
cd "$(dirname "$0")"
root=/media/data/kuavo_vla-gr00t-jp5-build
ck="$root/weights/foam-box-hold2-8000-b16/checkpoint-8000"
manifest="$PWD/checkpoint.sha256"
image=sha256:b773811bbdb13e6eec5390d7b1c3a4a16e4376dc14b96de946a97ad00211404a
docker_cmd=(sudo -n docker -H "unix://$root/run/docker.sock")
test "$(findmnt -no SOURCE --mountpoint /media/data)" = /dev/nvme0n1p1
sha256sum -c SHA256SUMS
test "$(wc -l < "$manifest")" -eq 15
(cd "$ck" && sha256sum -c "$manifest")
test "$("${docker_cmd[@]}" image inspect kuavo-gr00t:jp5-foam-box --format '{{.Id}}')" = "$image"
case "${1:-check}" in
  check) echo '文件和镜像已核对，未启动服务'; exit 0 ;;
  serve) ;;
  *) exit 2 ;;
esac
listeners=$(ss -H -ltn 'sport = :5555')
if [ -n "$listeners" ]; then echo '5555 已占用，停止并核实' >&2; exit 1; fi
exec "${docker_cmd[@]}" run --rm --name kuavo-n17-observe \
    --runtime=nvidia --network=host --cpus=8 --memory=52g --shm-size=1g \
    --read-only --tmpfs /tmp:rw,nosuid,nodev,size=2g \
    --env HOME=/tmp --env HF_HOME=/tmp/hf --env HF_HUB_OFFLINE=1 --env NO_ALBUMENTATIONS_UPDATE=1 \
    --env TOKENIZERS_PARALLELISM=false --env PYTHONDONTWRITEBYTECODE=1 \
    --mount "type=bind,src=$root/gr00t-source,dst=/opt/isaac-gr00t,readonly" \
    --mount "type=bind,src=$PWD/pipeline,dst=/opt/kuavo_vla/pipeline,readonly" \
    --mount "type=bind,src=$ck,dst=/checkpoint,readonly" \
    --mount "type=bind,src=/media/data/models/nvidia/Cosmos-Reason2-2B,dst=/home/c518/lzx/GR00T/models/Cosmos-Reason2-2B,readonly" \
    --workdir /opt/kuavo_vla --entrypoint /bin/bash "$image" -c \
    'exec python -u -m pipeline.deploy.groot.policy_server --model-path /checkpoint \
    --host 127.0.0.1 --port 5555 --denoising-steps 4 --profile pipeline/deploy/groot/profiles/foam-box-20261207.json \
    --modality-config-path pipeline/gr00t/leju_config.py --linear-vision-patch --threads 4 \
    --batch-vision --cache-dit --fast-language --compile --decode-threads 3 --warmup 6'
