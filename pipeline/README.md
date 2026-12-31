# pipeline

从遥操录制到真机评测的代码。每个子目录对应[计划书](../docs/计划书.md)里的一个或几个任务。还没有代码的模块只在下表里占位，不建空目录。

| 目录 | 作用 | 运行在哪 | 对应任务 | 状态 |
| --- | --- | --- | --- | --- |
| `record/` | 录制 rosbag 并验收图像和状态 | 下位机 `~/kuavo_vla/record/` | 1 | 新版（含电机故障码话题）已同步下位机，11-16 静止试录通过；11-12 遥操试录 3 段通过检查 |
| `collect/` | 自动录制与标注，由训练台「自动采集」页调用。`watch.py` 让模型判断起停并调用 `record/` 录制，`label.py` 切段打标签，`export.py` 把确认过的段导出为 LeRobot v3 和 GR00T v2.1 | 运行训练台的电脑 | 1、2 | 录包重放、切段和两种格式的导出已跑通。真机值守和真实模型的判断准确度未验证。见[使用说明](../docs/自动录制与标注.md) |
| `operate/` | 从控制台启停 Quest、启动实机、确认站立并调用录制脚本 | 下位机 `~/kuavo_vla/operate/` | 1 | 已部署，实机完整流程待复测 |
| `convert/` | rosbag 转 LeRobot v3 标准层，再导出 GR00T 用的 v2.1 | 训练机 | 2 | 已用于训练台导出：Mac 上导出 LeRobot v3 和 GR00T v2.1，`inspect_dataset.py` 检查通过。长录制先用 [`clean_session.py`](../docs/数据与训练管线.md#长录制的清洗)切段质检 |
| `gr00t/` | GR00T 的乐聚 modality 配置、命令行训练入口、留出子集生成 | 训练机 | 3、5、9 | `leju_config.py` 和短训启动器已接入训练台；`train_groot.sh` 在 RTX 5090 上跑完 8000 步微调，见下文 |
| `serve/` | SmolVLA 的推理服务，线协议与已有 GR00T 部署一致 | 本机回环、训练机 | 6 | [推理服务](eval/README.md)与 16、26 维适配已实现。本机通过协议回环，真实权重未验收 |
| `deploy/groot/` | GR00T 上机部署：话题↔模型映射、推理服务、上位机推理节点、下位机安全执行节点 | 训练机、上位机、下位机 | 10 | 映射已用 bag 逐帧核对，全链路已用 bag 回放。2026-12-14 起已在实机做只读预测和仅手臂短测，完整抓放未验证 |
| `smolvla/` | SmolVLA 短训入口，复用训练机已有的 lerobot 环境和基座权重 | 训练机 | 5 | 200 步短训在 RTX 4090 上跑通，可从 Mac 训练台网页启动，结束后自动做离线推理检查 |
| [`libero_smol/`](libero_smol/README.md) | LIBERO 奶油奶酪盒入篮，含示范采集、SmolVLA 微调、闭环评测和离线回放 | Mac mini + 训练机 | 仿真 | 单臂 Panda 夹爪实验，与真机控制独立 |
| `eval/` | 开环评测和真机试验记录 | 训练机 | 5、9、10 | [实验室](../docs/训练台2.0.md)支持 GR00T 与 Kuavo-VLA 归档、基线和分段回放，SmolVLA 快速检查已接入任务页 |
| `aspire/` | [3.0 本机离线实验](../docs/ASPIRE-3.0.md)从 `lab_v3.py` 进入，提供视觉纠偏、重抓、技能版本和参数进化。另有 Code-as-Policies 仿真、双臂手眼标定、直腕原语与多模态真机闭环。举臂准备位筛选见 `optimize_vla_pose.py` 和 `search_h.py`。[实测低桌场景和左侧动态](../docs/ASPIRE-3.0.md#实测低桌场景和左侧动态)可选用，用 `real_grasp_replay.py` 对照真机抓取，低桌抓取用 `low_table_pinch.py`，真机自主任务和仿真共用的左手抓取技能在 `left_pinch_skill.py`，批量生成仿真训练示范用 `sim_demos.py`，近桌手高误差分析用 `near_table_height.py` | 本机 + 训练机 + 下位机 | ASPIRE | 3.0 仅验证本地仿真。既有真机路径独立维护 |
| `workflow/` | 可视化工作流的后端：13 类节点、4 套模板、人工确认和单节点试跑，由训练台「工作流编排」页调用 | 运行训练台的电脑 | ASPIRE | [历史复盘和离线编译](../docs/工作流离线复盘.md)可用，工作流真机执行未接入 |
| `kuavo_vla/` | 乐聚 Kuavo-VLA-1.0 离线测试：`make_samples.py` 从 grip1 数据集抽测试样本，`bench_infer.py` 测加载、显存、耗时和开环误差，`run_bench.sh` 是它在 3090 上的运行入口，`analyze_bench.py` 与保持不动基线对比 | 本机 + 训练机 | — | 3090 上离线推理跑通，峰值显存 12.2 GB，加 `--linear-patch --compile` 后单次约 0.42 s；官方训练过的 4 个任务能复现示范，方块入盒零样本误差大于保持不动，不上真机 |

## 约定

- [相机时序与采集验收](../docs/相机时序与采集验收.md) 说明只读测钟、腕图配对与录包时序诊断。
- 数据的维度、单位和话题见[数据与训练管线](../docs/数据与训练管线.md)。代码里不要另起一套。
- 代码在这个仓库里改，再同步到各台机器的工作目录。不要直接在机器上改了不带回来。
- `record/` 仅录制和读取。`operate/` 的实机启动、站立与手臂操作在用户当场同意后可由智能体直接执行。
- 机器地址、账号不写进代码，从命令行参数或环境变量传入。

## GR00T 命令行训练与评测（RTX 5090）

训练机工作目录记为 `$GROOT_WORKDIR`，里面约定这些子目录：`GR00T/`（代码和 `.venv`、`models/`）、`kuavo/`（本仓库 `pipeline/` 的同步副本）、`datasets/`、`runs/`、`evals/`、`logs/`、`ffmpeg7/lib`（torchcodec 用的 FFmpeg 7.1 库）、`cache/`。

在本仓库根目录运行。训练和评测默认不推测数据集。先在训练台「实验室 → 实验划分」生成并下载清单，或按[评测说明](eval/README.md)生成。训练机使用前先取得共享资源许可。

```bash
# 建立留出第 5 条示范后的子集。训练统计仅来自保留示范
python -m pipeline.gr00t.make_holdout datasets/original datasets/train-subset --holdout 4
# 核对实验清单，训练并监看运行
python -m pipeline.gr00t.experiment --check "$GROOT_WORKDIR/experiment.json" --root "$GROOT_WORKDIR/datasets"
EXPERIMENT="$GROOT_WORKDIR/experiment.json" WORKERS=2 pipeline/gr00t/train_groot.sh "$RUN_NAME" 8000 16 2000
pipeline/eval/eval_watch.sh "$RUN_NAME" "$TRAIN_PID"
# 单独评测一个检查点
pipeline/eval/eval_groot.sh "$GROOT_WORKDIR/runs/$RUN_NAME/checkpoint-8000" "$GROOT_WORKDIR/evals/$RUN_NAME-final" "$RUN_NAME"
```

无清单的历史训练须显式提供 `DATASETS`，历史评测须提供 `EVAL_DATASETS`。开环输出包含片段选择记录、四组误差、有效帧和窗口、逐段预测轨迹及图表。训练集内和评测集内的示范编号各自从 0 开始。

`eval/groot_server_check.py` 不依赖 torch。它用 `deploy/groot/client.py` 连接推理服务，拿数据集里的真实帧请求动作，检查返回的四组键、形状、有没有 NaN，并判断手臂输出是绝对角还是增量。加 `--hand-events` 会在每次抓、放前取帧；结果里另有手臂误差与“原地不动”的对比。单元测试：`python -m unittest pipeline.eval.test_groot_server_check`。推理服务只监听训练机本机，从 Mac 用 SSH 端口转发访问。

## GR00T 上机部署（deploy/groot）

不要用机器人上原有的 GR00T 部署脚本（下位机 `~/kuavo-ros-opensource/GROOT/`）部署本项目训练的模型，它和本项目数据有 5 处不一致，其中最危险的是手臂会被加两次当前角（见 WORKLOG 12-09）。本目录按训练数据的规则重写了部署链路。

| 文件 | 跑在哪 | 作用 |
| --- | --- | --- |
| `mapping.py` | 都用 | 话题 ↔ 26 维状态/动作、三路图像处理、动作 → `/kuavo_arm_traj` 与灵巧手字段。只依赖 numpy，兼容 Python 3.8 |
| `profiles/*.json` | 都用 | 一套数据的映射：任务描述、三路相机话题、头部旋转、左右手通道、训练数据里手臂动作的范围。由数据集 `kuavo_source.json` 生成 |
| `policy_server.py` | 训练机 | 加载检查点，接收上位机发来的 JPEG 原图，按 profile 解码和旋转后推理。默认只监听本机 |
| `accel.py` | 上位机 | 推理加速，由 `policy_server.py` 的参数启用，默认全关。用法和实测见[推理优化计划](../docs/GR00T-N1.7-推理优化计划.md) |
| `bench.py`、`orin_bench.sh` | 上位机 | 在断网容器里比较各加速方案的耗时和精度，或连续请求推理服务，不连机器人 |
| `client.py` | 上位机 | ZMQ + pickle 客户端，只依赖 pyzmq |
| `prepare_observe.sh`、`orin_observe.sh` | 本机、上位机 | 前者在 Mac 生成带校验清单的现场包；后者在 Orin 上核对文件并启动专用推理容器。判断服务就绪要看 `docker logs`，重定向的日志文件可能收不到 stdout |
| `observe.py`、`observe_arm.py` | 上位机、下位机 | 只读联调专用：前者订阅观测、请求预测并只写文件；后者只把实测臂角转发到状态话题。都不发布控制指令 |
| `upper_node.py` | 上位机 | 订阅相机、`/groot/state/arm`、`/dexhand/state`，请求推理，按步发布 `/groot/cmd/arm`（弧度绝对角）、`/groot/cmd/dex_hand`（ROS 字段顺序 0–100）和心跳。默认同步模式每步发完等待一个完整周期，段末再取观测和推理。5 Hz 时段内至少间隔 200 ms，跨段另加推理耗时。加 `--async-inference` 边执行边推理 |
| `lower_node.py` | 下位机 | 转发 `/groot/state/arm`；检查 H12 急停锁、急停话题、心跳、数据时效、关节范围、目标与实测差距，按最大角速度限速后才下发。**默认只记日志不下发**，加 `--execute` 才控制机器人 |
| `check_against_bag.py` | 本机 | 用 bag 核对：映射算出的模型输入、换算出的指令与训练数据是否一致 |
| `replay_timing.py` | 本机 | 运行 `python -m pipeline.deploy.groot.replay_timing <D01录包路径> <E01录包路径>`。每份录包旁放对应的 `upper-01.jsonl`，按序号核对臂命令，再用记录的往返耗时和动作在内存回放同步循环（5 Hz、每轮 4 步），不连接 ROS 或推理服务 |
| `replay_bag.py` | 本机 | 用 bag 走完整链路：上位机逻辑 → 推理服务 → 指令 → 下位机闸门 |
| `make_arm_bias.py` | 本机 | 从训练示范近静止帧统计手臂“动作−状态”固定偏差，生成上位机 `--arm-bias` 用的 JSON |
| `analyze_right_drift.py`、`run_f_offline.py`、`run_g_offline.py`、`run_h_offline.py` | 本机 | 实验 F、G、H 的离线诊断：右臂漂移归因、配对推理、图像区域替换和准备位静态预测。只读本地数据和模型，不连机器人 |
| `test_deploy.py` | 本机 | 单元测试：`python -m unittest pipeline.deploy.groot.test_deploy` |

上机顺序（第 1、2 步只读，第 3 步起需用户在场并当场同意）：

1. 先按[方块入盒只读联调](../docs/GR00T-方块入盒只读联调.md)在 Mac 准备 V0 校验包，现场确认后先核对实际发布者和反馈。使用独立的 `observe_arm.py` 与 `observe.py`，不启动常规执行节点。
2. 使用 Orin 本机服务做预测，结果只写文件。常规 `upper_node.py` 会发布 `/groot/cmd/*`，即使下位机不加 `--execute` 也不可作为只读入口。只读联调不验证执行节点和下发行为。
3. 执行：用户在场、机器人挂在吊架上、急停在手，停掉遥操作，下位机加 `--execute --max-speed 0.3`，上位机 `--action-hz 5 --execution-horizon 4`，先看手臂方向。手部预测不稳定或手通道未核实时，下位机再加 `--arm-only`，只下发手臂，手保持原状。下位机默认 `--max-travel 0.3`：目标相对本次首次放行时实测角的累计偏移超过 0.3 rad 即锁定故障，防止 2026-12-14 D01 那样每步都合规的缓慢单向漂移。上位机可加 `--arm-bias profiles/foam-box-20261207-arm-bias.json`，从预测手臂目标中扣除训练数据的固定偏差（目前只校正左肩 L1 的 -0.051 rad），文件由 `make_arm_bias.py` 生成。第一次不加 `--async-inference`：同样的 `--action-hz` 下它会让机器人平均动得更快。急停：`rostopic pub /groot/estop std_msgs/Bool "data: true" -1`，锁定后须重启下位机节点。H12 长按 D 上锁后，节点同样停止下发，解锁后须重启节点；按键监听服务没运行时只暂停。这些都是软件停止，不切断电机，现场仍须有人拿实体急停。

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
