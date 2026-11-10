# GR00T N1.7 (leju_bimanual_dex) 部署到 Kuavo 4 Pro Max B (上下位机零 torch 版)

> 模型微调用 `examples/leju/leju_config.py`,modality 如下:
>
> ```
> video    : head_cam_h, wrist_cam_l, wrist_cam_r            (T=1)
> state    : left_arm(7), left_hand(6),
>            right_arm(7), right_hand(6)                     (T=1) → 26 维
> action   : 同 state,  T=16
>             arm  -> RELATIVE delta (NON_EEF 关节空间)
>             hand -> ABSOLUTE
> language : "annotation.human.action.task_description"
> ```
>
> **模型不预测头部,也不预测行走**,所以本部署只控双臂 + 双手。

## 与原版的区别

原版的 `PolicyClient` 走 `gr00t.policy.server_client.PolicyClient`,这条路径序列化层用的是
`TorchSerializer` (= `torch.save`/`torch.load` + zipfile),所以**客户端为了序列化也得装 torch**。
为了让上位机 Orin 和下位机 NUC 真正不需要 torch,本版本做了一件事:

| 层 | 原版 | 本版 |
|---|---|---|
| GPU 服务端 | `gr00t/eval/run_gr00t_server.py` | `policy_server_lite.py` (本仓库) |
| 上位机客户端 | `gr00t.policy.server_client.PolicyClient` | `policy_client_lite.PolicyClientLite` (本仓库) |
| 线协议 | ZMQ + `TorchSerializer` | ZMQ + 纯 `pickle` |
| 上位机依赖 torch | **是** | **否** |

模型本体、模型加载逻辑、modality 注册全部沿用 `gr00t.Gr00tPolicy`,只换了序列化层。

## 文件清单

| 文件 | 跑在哪 | 作用 | 是否依赖 torch |
|---|---|---|---|
| `01_test_model_io.py` | 训练机 / GPU | 离线 IO 验证 (键名/维度/T=16/NaN) | 依赖 |
| `policy_server_lite.py` | GPU 机 | torch-free 客户端配套的瘦推理服务 | **依赖** (内部仍调 Gr00tPolicy) |
| `02_start_policy_server.sh` | GPU 机 | 启动上面的服务 | — |
| `policy_client_lite.py` | 上位机 | 纯 pickle/ZMQ 的客户端,替代官方 PolicyClient | **不依赖** |
| `kuavo_groot_adapter.py` | 上 + 下位机 | ROS 消息 ↔ GR00T 字典互转,含 anchor 解码、限位、平滑 | 不依赖 |
| `03_upper_machine_node.py` | 上位机 (Orin) | 推理 + 发布 `/groot/cmd/*` 中间话题 | **不依赖** |
| `04_lower_machine_node.py` | 下位机 (NUC) | 安全过滤后转发到 `/kuavo_arm_traj` / `/control_robot_hand_position` | 不依赖 |
| `requirements-lite.txt` | 上 + 下位机 | 最小依赖 (numpy + pyzmq + opencv) | — |

## RELATIVE arm 的处理(最容易踩的坑)

模型输出 `action.left_arm`/`action.right_arm` 是 **NON_EEF RELATIVE delta**,不是绝对关节角。约定:

```
chunk = policy.get_action(obs)         # 16 步
anchor = 推理瞬间真实 arm 关节角        # 快照
for t in range(execution_horizon):
    arm_target[t]  = anchor + chunk['action.{l,r}_arm'][0, t]   # 加 anchor 才是绝对值
    hand_target[t] = chunk['action.{l,r}_hand'][0, t]            # 直接是绝对
```

由 `kuavo_groot_adapter.decode_action_chunk()` 完成。
如果改成"按上一帧 target 累加 delta",长时间会漂移,**不要这么做**。

## 安装

### GPU 训练/推理机
按官方 README 装好 Isaac-GR00T (torch + gr00t),把本目录拷到 `Isaac-GR00T` 旁边。

### 上位机 Orin / 下位机 NUC (零 torch)
```bash
pip install -r requirements-lite.txt
sudo apt install ros-noetic-rospy ros-noetic-sensor-msgs \
                 ros-noetic-std-msgs ros-noetic-std-srvs
```

## 测试流程

### 0. 训练机离线验证 (GPU 机, 仍要 torch)

```bash
cd /workspace/myvla/Isaac-GR00T
uv run python 01_test_model_io.py \
    --model-path /workspace/myvla/outputs/grootn1.7_leju \
    --modality-config-path examples/leju/leju_config.py \
    --device cuda:0
```
看到下面四个键齐全才算过:
```
action.left_arm   shape=(1,16,7)
action.left_hand  shape=(1,16,6)
action.right_arm  shape=(1,16,7)
action.right_hand shape=(1,16,6)
[PASS] IO 验证通过
```

### 1. 启动推理服务(GPU 机)

```bash
export MODEL_PATH=/workspace/myvla/outputs/grootn1.7_leju
bash 02_start_policy_server.sh
```

终端会先看到 `Loading model ...`,等到出现下面这一行就说明服务已就绪:
```
[OK] Server is ready and listening on tcp://0.0.0.0:5555
```

如果想跨网段访问,确认 GPU 机防火墙放开了 5555/tcp,以及在 LAN 内可达。

#### 1.1 在 GPU 机本地用纯客户端自测一下

```bash
# 在另一台 (或同一台) 装好 pyzmq + numpy 的机器
python policy_client_lite.py --host <GPU机IP> --port 5555
```B



看到每个 `action.*` 的 shape 即说明 wire 协议没问题。

### 2. 下位机: 启动 Kuavo controller

```bash
ssh lab@192.168.26.1
cd ~/kuavo-ros-opensource
source devel/setup.bash
roslaunch humanoid_controllers load_kuavo_real.launch
```

### 3. 下位机: 启动执行节点 (零 torch)

```bash
python 04_lower_machine_node.py --execute-rate 50
```

### 4. 上位机: 启动相机 + 推理节点 (零 torch)

```bash
export ROS_MASTER_URI=http://192.168.26.1:11311
export ROS_IP=<上位机IP>
python 03_upper_machine_node.py \
    --policy-host <GPU机IP> --policy-port 5555 \
    --task "deliver the card to the table" \
    --action-hz 10 --execution-horizon 8
```

## 紧急停止

任何机器上:

```bash
rostopic pub /groot/estop std_msgs/Bool "data: true" -1
# 解除
rostopic pub /groot/estop std_msgs/Bool "data: false" -1
```

## 关键参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--action-hz` (上位机) | 10 | chunk 内每步下发频率 |
| `--execution-horizon` (上位机) | 8 | 16 步 chunk 中执行前 8 步就重新推理(推理更敏捷)|
| `--smooth-alpha` (上位机) | 0.5 | 一阶低通系数, 越小越柔 |
| `--policy-timeout-ms` (上位机) | 15000 | 单次 get_action 等待上限,超时即重连 |
| `--policy-retries` (上位机) | 30 | 启动时等待服务端就绪的最多次数 (1s 间隔) |
| `--execute-rate` (下位机) | 50 | 向 `/kuavo_arm_traj` 转发频率 |
| `MAX_ARM_STEP_RAD` (下位机源码) | 0.15 | 单帧关节增量上限 |

## 任务文本

`--task` 必须**与微调数据集中标注一致**(同义但不同措辞可能让任务失败)。`modality.json` 里只有
`annotation.human.action.task_description` 一个字段;如果数据集里的标注是中文,这里也要传中文。

## 线协议详情

如果你需要自己实现客户端,或者要在 C++ 上接,wire 协议很简单:

* 传输:ZMQ REQ/REP, `tcp://<host>:<port>` (默认 5555)
* body:`pickle.dumps(...)` (Python pickle protocol 4)

请求:
```python
{"endpoint": "ping"}                              # 探活
{"endpoint": "get_action", "data": <obs_dict>}    # 推理
{"endpoint": "kill"}                              # 关闭服务端
```

响应:
```python
{"status": "ok"}                  # ping/kill 的成功响应
<action_dict>                     # get_action 的成功响应, 例如:
                                  # {"action.left_arm": np.ndarray(1,16,7), ...}
{"error": "<msg>"}                # 出错时
```

obs_dict 形态与 `obs` 一致:
```python
{
  "video":    {"head_cam_h":  np.uint8 (1,1,H,W,3), "wrist_cam_l": ..., "wrist_cam_r": ...},
  "state":    {"left_arm":    np.float32 (1,1,7),   "left_hand":   np.float32 (1,1,6), ...},
  "language": {"annotation.human.action.task_description": [["..."]]},
}
```

## 常见踩坑

1. **`/sensors_data_raw` 切片不对**:默认按 ROBOT_VERSION=42 的实物布局
   `[左腿6, 右腿6, 左臂7, 右臂7, 头2]`。如果你的机器是 4.5 或别的版本,
   `rostopic echo /sensors_data_raw -n 1` 看一下 `name[]` 字段确认。
   不对的话改 `kuavo_groot_adapter.py` 顶部的几个 slice。
2. **灵巧手归一化**:如果你训练数据中 `left_hand/right_hand` 是 0~1 归一化值,
   adapter 里的 `HAND_LIMITS = [[0,1]]*6` 直接合适;如果训练数据存的是关节弧度,
   那 `HAND_LIMITS` 改成实际弧度范围,且 `/control_robot_hand_position` 那侧的下位机
   也要按弧度接,必要时再做一层换算。
3. **任务文本键名**:本仓库用的是
   `obs["language"]["annotation.human.action.task_description"]`。
   有些示例用的是 `obs["language"]["task"]`,那是 `BASIC_CONFIG`,跟 leju 配置不通用。
4. **客户端启动早于服务端**:`PolicyClientLite.wait_for_server()` 会自动等待最多 30 秒
   (`--policy-retries 30`)。如果服务端加载模型超过 30 秒,把这个值开大。
5. **`pickle` 安全性**:wire 用了 pickle,所以**只能在可信内网里跑**。生产环境
   要么放在专用网段,要么换成 msgpack-numpy (协议头改一下就行)。
6. **第一次先吊机器人**,且把 `--action-hz` 调小到 5、`--execution-horizon` 调小到 4
   先观察一遍 chunk 的运动方向,确认 anchor 与 RELATIVE 解码方向正确。
7. **服务端日志不刷**:`policy_server_lite.py` 默认只在每 20 次推理时刷一行
   `[infer] #N  XX ms` 日志,避免日志爆;前 20 次会都打一行,然后才稀疏。



相机：
export LEFT_WRIST_CAMERA_SERIAL_NO=323622273292
export RIGHT_WRIST_CAMERA_SERIAL_NO=323622272860
roslaunch dynamic_biped load_robot_head.launch use_orbbec:=true enable_wrist_camera:=true

上位机：
ssh -L 5555:127.0.0.1:5555 chase@223.80.101.21 -p 39011

python 03_upper_machine_node.py \
  --policy-host 127.0.0.1 \
  --policy-port 5555 \
  --task "deliver the card to the table" \
  --action-hz 10 \
  --execution-horizon 8 \
  --cam-head-topic /camera/color/image_raw/compressed \
  --cam-left-topic /left_wrist_camera/color/image_raw/compressed \
  --cam-right-topic /right_wrist_camera/color/image_raw/compressed




文达通：
export MODEL_PATH=/workspace/myvla/outputs/grootn1.7_leju
DEVICE=cuda:5 bash scripts/02_start_policy_server.sh



python3 - <<'PY'
import rospy
from kuavo_msgs.msg import sensorsData

rospy.init_node("check_sensors_data_raw_mapping", anonymous=True)
msg = rospy.wait_for_message("/sensors_data_raw", sensorsData, timeout=5.0)

names = list(msg.name)
pos = list(msg.position)

print("len(name)     =", len(names))
print("len(position) =", len(pos))
print()

for i, p in enumerate(pos):
    n = names[i] if i < len(names) else "<no_name>"
    tag = ""
    if 12 <= i < 19:
        tag = "LEFT_ARM_ASSUMED_BY_CODE"
    elif 19 <= i < 26:
        tag = "RIGHT_ARM_ASSUMED_BY_CODE"
    elif 26 <= i < 28:
        tag = "HEAD_ASSUMED_BY_CODE"
    print(f"{i:02d}  {n:45s}  {p:+.6f}  {tag}")
PY