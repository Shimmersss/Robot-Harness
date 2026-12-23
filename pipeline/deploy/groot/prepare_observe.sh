#!/usr/bin/env bash
# Mac 项目根目录运行，纯本地，不访问 ROS 或服务。
set -euo pipefail
out="runs/foam-box/${1:?请给出新的批次编号}"
[[ $1 =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ ]] || exit 2
mkdir -p runs/foam-box
mkdir "$out"
g=pipeline/deploy/groot
for side in left right; do
    if [[ $side = left ]]; then frames=(16 64 128 141 149 310 318); else frames=(16 42 50 64 128 197 205); fi
    .venv/bin/python -B -m pipeline.deploy.groot.check_against_bag \
        --dataset "datasets/kuavo-20261207-put-the-foam-block-in-the-box-$side-v3-groot-v21" \
        --bags runs/demo-clean-2026-12-07/clean_bags --profile "$g/profiles/foam-box-20261207.json" \
        --episodes 4 --frames "${frames[@]}" --out "$out/$side.json" > "$out/$side.log"
done
.venv/bin/python -B - "$out" <<'PY'
import json, sys
from pathlib import Path
for side, clip in [('left','B2'), ('right','C5')]:
    rows = json.loads((Path(sys.argv[1]) / (side+'.json')).read_text())['frames']
    if len(rows) != 7:
        sys.exit('抽查帧数错误')
    for r in rows:
        if not (r['clip'] == clip and r['state_max_abs'] == r['action_max_abs'] == 0
                and r['arm_cmd_max_abs_deg'] < 1e-4 and r['hand_cmd_max_abs'] == 0
                and r['head_mae'] < r['head_mae_unrotated']
                and all(r[k+'_mae'] < r[k+'_mae_other_topic'] for k in ('wrist_cam_l','wrist_cam_r'))):
            sys.exit('请复核映射 %s 帧 %s' % (clip, r['frame']))
    print(clip, '7 帧映射核对通过')
PY
kit="$out/kit"
mkdir -p "$kit/$g/profiles" "$kit/pipeline/gr00t"
cp "$g"/{mapping,client,observe,observe_arm,policy_server,accel}.py "$kit/$g/"
cp "$g/profiles/foam-box-20261207.json" "$kit/$g/profiles/"
cp pipeline/gr00t/leju_config.py "$kit/pipeline/gr00t/"
cp "$g/orin_observe.sh" "$kit/"
cp runs/gr00t-jetpack5/foam-box-hold2-checkpoint-8000.sha256 "$kit/checkpoint.sha256"
(cd "$kit" && shasum -a 256 checkpoint.sha256 orin_observe.sh pipeline/gr00t/*.py "$g"/*.py "$g"/profiles/*.json > SHA256SUMS && shasum -a 256 -c SHA256SUMS)
echo "本地准备完成 ${kit}，未上传或启动"
