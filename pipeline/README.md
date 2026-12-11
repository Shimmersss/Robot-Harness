# pipeline

从遥操录制到真机评测的代码。每个子目录对应[计划书](../docs/计划书.md)里的一个或几个任务。还没有代码的模块只在下表里占位，不建空目录。

| 目录 | 作用 | 运行在哪 | 对应任务 | 状态 |
| --- | --- | --- | --- | --- |
| `record/` | 录制 rosbag 并验收图像和状态 | 下位机 `~/kuavo_vla/record/` | 1 | 新版（含电机故障码话题）已同步下位机，11-16 静止试录通过；11-12 遥操试录 3 段通过检查 |
| `operate/` | 从控制台启停 Quest、启动实机、确认站立并调用录制脚本 | 下位机 `~/kuavo_vla/operate/` | 1 | 已部署，实机完整流程待复测 |
| `convert/` | rosbag 转 LeRobot v3 标准层，再导出 GR00T 用的 v2.1 | 训练机 | 2 | 已用于训练台导出：Mac 上导出 LeRobot v3 和 GR00T v2.1，`inspect_dataset.py` 检查通过 |
| `gr00t/` | GR00T 的乐聚 modality 配置 | 训练机 | 3 | `leju_config.py` 和短训启动器已接入训练台；GR00T 短训因显存不足从未跑完 |
| `serve/` | SmolVLA 的推理服务，线协议与已有 GR00T 部署一致 | 训练机 | 6 | 未开始 |
| `smolvla/` | SmolVLA 短训入口，复用训练机已有的 lerobot 环境和基座权重 | 训练机 | 5 | 200 步短训在 RTX 4090 上跑通，可从 Mac 训练台网页启动，结束后自动做离线推理检查 |
| `eval/` | 开环评测和真机试验记录 | 训练机 | 5、9、10 | SmolVLA 离线推理检查已接入任务页（四组平均绝对误差），开环评测图未做 |
| `aspire/` | 纯 ASPIRE Code-as-Policies 仿真、双臂 6 点手眼标定、直腕原语与多模态 DeepSeek 真机自诊断闭环 | 本机 + 训练机 + 下位机 | ASPIRE | 已在 Kuavo 4 Pro 实机跑通双臂零侧展入盒与多模态 DeepSeek 3 轮闭环，单测 25/25 通过 |

## 约定

- 数据的维度、单位和话题见[数据与训练管线](../docs/数据与训练管线.md)。代码里不要另起一套。
- 代码在这个仓库里改，再同步到各台机器的工作目录。不要直接在机器上改了不带回来。
- `record/` 仅录制和读取。`operate/` 的实机启动和站立由现场操作员分别确认。
- 机器地址、账号不写进代码，从命令行参数或环境变量传入。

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
