# pipeline

从遥操录制到真机评测的代码。每个子目录对应[计划书](../docs/计划书.md)里的一个或几个任务。还没有代码的模块只在下表里占位，不建空目录。

| 目录 | 作用 | 运行在哪 | 对应任务 | 状态 |
| --- | --- | --- | --- | --- |
| `record/` | 录制 rosbag 并验收图像和状态 | 下位机 `~/kuavo_vla/record/` | 1 | 新版（含电机故障码话题）已同步下位机，11-16 静止试录通过；11-12 遥操试录 3 段通过检查 |
| `operate/` | 从控制台启停 Quest、启动实机、确认站立并调用录制脚本 | 下位机 `~/kuavo_vla/operate/` | 1 | 已部署，实机完整流程待复测 |
| `convert/` | rosbag 转 LeRobot v3 标准层，再导出 GR00T 用的 v2.1 | 训练机 | 2 | 已用于训练台导出：Mac 上导出 LeRobot v3 和 GR00T v2.1，`inspect_dataset.py` 检查通过 |
| `gr00t/` | GR00T 的乐聚 modality 配置、命令行训练入口、留出子集生成 | 训练机 | 3、5、9 | `leju_config.py` 和短训启动器已接入训练台；`train_groot.sh` 在 RTX 5090 上跑完 8000 步微调，见下文 |
| `serve/` | SmolVLA 的推理服务，线协议与已有 GR00T 部署一致 | 训练机 | 6 | 未开始 |
| `deploy/groot/` | GR00T 上机部署：话题↔模型映射、推理服务、上位机推理节点、下位机安全执行节点 | 训练机、上位机、下位机 | 10 | 映射已用 bag 逐帧核对，全链路已用 bag 回放；节点未在机器人上运行过 |
| `smolvla/` | SmolVLA 短训入口，复用训练机已有的 lerobot 环境和基座权重 | 训练机 | 5 | 200 步短训在 RTX 4090 上跑通，可从 Mac 训练台网页启动，结束后自动做离线推理检查 |
| `eval/` | 开环评测和真机试验记录 | 训练机 | 5、9、10 | SmolVLA 离线推理检查已接入任务页；GR00T 开环评测（四组误差和 26 维对比图）和推理服务连通检查已在 5090 上跑通，未接入训练台 |
| `aspire/` | 纯 ASPIRE Code-as-Policies 仿真、双臂 6 点手眼标定、直腕原语与多模态 DeepSeek 真机自诊断闭环 | 本机 + 训练机 + 下位机 | ASPIRE | 已在 Kuavo 4 Pro 实机跑通双臂零侧展入盒与多模态 DeepSeek 3 轮闭环，单测 25/25 通过 |

## 约定

- [相机时序与采集验收](../docs/相机时序与采集验收.md) 说明只读测钟、腕图配对与录包时序诊断。
- 数据的维度、单位和话题见[数据与训练管线](../docs/数据与训练管线.md)。代码里不要另起一套。
- 代码在这个仓库里改，再同步到各台机器的工作目录。不要直接在机器上改了不带回来。
- `record/` 仅录制和读取。`operate/` 的实机启动、站立与手臂操作在用户当场同意后可由智能体直接执行。
- 机器地址、账号不写进代码，从命令行参数或环境变量传入。

## GR00T 命令行训练与评测（RTX 5090）

训练机工作目录记为 `$GROOT_WORKDIR`，里面约定这些子目录：`GR00T/`（代码和 `.venv`、`models/`）、`kuavo/`（本仓库的 `pipeline/` 和 `reference/kuavo-groot-deploy/` 的同步副本）、`datasets/`、`runs/`、`evals/`、`logs/`、`ffmpeg7/lib`（torchcodec 用的 FFmpeg 7.1 库）、`cache/`。

```bash
# 去掉指定示范，生成训练子集（统计量由 GR00T 训练时按子集重算）
python gr00t/make_holdout.py <GR00T v2.1 数据集> <子集目录> --holdout 4
# 训练：冻结视觉与语言骨干，训动作映射层和动作头，8 位 AdamW
DATASETS=<子集1>:<子集2> WORKERS=2 gr00t/train_groot.sh <运行名> <步数> <批量> <保存间隔>
# 训练中每出现一个检查点就在留出示范上做开环评测
eval/eval_watch.sh <运行名> <训练进程 PID> --episodes 0:4 1:4
# 单独评测一个检查点；不给 --episodes 时评两套数据集的全部示范
eval/eval_groot.sh <检查点目录（绝对路径）> <输出目录> <标签> [--episodes 0:4 1:4]
```

`eval/groot_open_loop.py` 沿用 GR00T 仓库 `open_loop_eval.py` 的取帧和推理流程，每 16 帧推理一次，输出每段示范的 26 维对比图、`summary.json` 和 `summary.md`（左臂、左手、右臂、右手四组平均绝对误差）。

`eval/groot_server_check.py` 不依赖 torch。它用 `reference/kuavo-groot-deploy/policy_client_lite.py` 连接 `policy_server_lite.py`，拿数据集里的真实帧请求动作，检查返回的四组键、形状、有没有 NaN，并判断手臂输出是绝对角还是增量。加 `--hand-events` 会在每次抓、放前取帧；结果里另有手臂误差与“原地不动”的对比。单元测试：`python -m unittest pipeline.eval.test_groot_server_check`。推理服务只监听训练机本机，从 Mac 用 SSH 端口转发访问。

## GR00T 上机部署（deploy/groot）

不要用 `reference/kuavo-groot-deploy/` 部署本项目训练的模型，它和本项目数据有 5 处不一致，其中最危险的是手臂会被加两次当前角（见 WORKLOG 12-09）。本目录按训练数据的规则重写了部署链路。

| 文件 | 跑在哪 | 作用 |
| --- | --- | --- |
| `mapping.py` | 都用 | 话题 ↔ 26 维状态/动作、三路图像处理、动作 → `/kuavo_arm_traj` 与灵巧手字段。只依赖 numpy，兼容 Python 3.8 |
| `profiles/*.json` | 都用 | 一套数据的映射：任务描述、三路相机话题、头部旋转、左右手通道、训练数据里手臂动作的范围。由数据集 `kuavo_source.json` 生成 |
| `policy_server.py` | 训练机 | 加载检查点，接收上位机发来的 JPEG 原图，按 profile 解码和旋转后推理。默认只监听本机 |
| `accel.py` | 上位机 | 推理加速，由 `policy_server.py` 的参数启用，默认全关。用法和实测见[推理优化计划](../docs/GR00T-N1.7-推理优化计划.md) |
| `bench.py`、`orin_bench.sh` | 上位机 | 在断网容器里比较各加速方案的耗时和精度，或连续请求推理服务，不连机器人 |
| `client.py` | 上位机 | ZMQ + pickle 客户端，只依赖 pyzmq |
| `upper_node.py` | 上位机 | 订阅相机、`/groot/state/arm`、`/dexhand/state`，请求推理，按步发布 `/groot/cmd/arm`（弧度绝对角）、`/groot/cmd/dex_hand`（ROS 字段顺序 0–100）和心跳。默认停下等推理，加 `--async-inference` 边执行边推理 |
| `lower_node.py` | 下位机 | 转发 `/groot/state/arm`；检查 H12 急停锁、急停话题、心跳、数据时效、关节范围、目标与实测差距，按最大角速度限速后才下发。**默认只记日志不下发**，加 `--execute` 才控制机器人 |
| `check_against_bag.py` | 本机 | 用 bag 核对：映射算出的模型输入、换算出的指令与训练数据是否一致 |
| `replay_bag.py` | 本机 | 用 bag 走完整链路：上位机逻辑 → 推理服务 → 指令 → 下位机闸门 |
| `test_deploy.py` | 本机 | 单元测试：`python -m unittest pipeline.deploy.groot.test_deploy` |

上机顺序（每一步都等用户确认）：

1. 训练机启动 `policy_server.py`，确认上位机或下位机能访问（不通就用 SSH 端口转发，不要把端口开放到外网）。
2. 只读联调：下位机起 `lower_node.py`（不加 `--execute`），上位机起 `upper_node.py`。机器人站立不动，检查日志里的观测时效、推理往返、`decision` 和 `lag_rad`。
3. 人工关卡：用户在场、机器人挂在吊架上、急停在手，停掉遥操作，下位机加 `--execute --max-speed 0.3`，上位机 `--action-hz 5 --execution-horizon 4`，先看手臂方向。第一次不加 `--async-inference`：同样的 `--action-hz` 下它会让机器人平均动得更快。急停：`rostopic pub /groot/estop std_msgs/Bool "data: true" -1`，锁定后须重启下位机节点。H12 长按 D 上锁后，节点同样停止下发，解锁后须重启节点；按键监听服务没运行时只暂停。这些都是软件停止，不切断电机，现场仍须有人拿实体急停。机器人上了 H12 急停锁时做只读联调，下位机加 `--ignore-h12-lock`。

## record

```bash
./record_episode.sh <任务名> [最长录制秒数]
```

录到 `~/kuavo_vla/bags/<任务名>/`。同一时间只允许一个录制进程。

```bash
python3 check_bag.py <bag 文件>
```

输出各话题的消息数、频率和时间范围；缺话题或时长不足时报错退出。

## operate

以 `lab` 用户运行 `~/kuavo_vla/operate/quest_session.sh --help` 查看命令。开机、启动、Quest 按键、录制和停止步骤见[一键启动与录制](../docs/kuavo-basic/Quest一键启动与录制.md)。

专用安全举臂脚本位于 `pipeline/operate/raise_arms_to_grasp.py`，只做零侧展举臂至抓取准备态与逆序安全放回，详见[手臂举起至抓取准备态使用说明](../docs/手臂举起至抓取准备态使用说明.md)。
