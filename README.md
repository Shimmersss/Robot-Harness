# Robot-Harness · 夸父具身训练台

面向乐聚 **Kuavo 4 Pro** 的操作学习工作台。操作者用 Quest 示范，机器人录下三路相机、关节反馈和动作指令，之后可以在 Mac 网页里复核演示、导出数据集、同步到训练机，并查看模型训练结果。当前任务是双手抓取水瓶，后续目标是叠衣服。

**已经走通的流程**：一段 44.8 秒的真实录制经检查和裁剪生成了 640 帧训练数据。在 RTX 4090（24 GB）上，SmolVLA 完成 200 步短训并保存检查点，网页显示的 loss 从第 10 步的 1.357 降至第 200 步的 0.277。数据只有一条训练演示，抓取成功率仍待实测。GR00T N1.7 已接入数据导出和训练配置，短训此前遇到显存不足。[验收记录](WORKLOG.md)

![训练台概览全页，包含机器人模型、九步流程进度和本机环境](docs/screenshots/overview.jpg)

## 在 Mac 上启动

首次使用，在项目根目录用 uv 准备 Python 环境。

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -r web/requirements.txt
./启动训练台.command
```

之后可在 Finder 双击 [启动训练台.command](启动训练台.command)，服务就绪后自动打开 [本地训练台](http://127.0.0.1:8765/)。用完双击 [关闭训练台.command](关闭训练台.command)。查看已有录制只需本机服务；数据导出还需要 FFmpeg 和转换依赖，远程监看与训练使用 SSH 密钥。[安装与配置](web/README.md)

## 从一次演示到一个检查点

| 步骤 | 在哪里做 | 得到什么 |
| --- | --- | --- |
| 1. 示范与录制 | 实时机器人、Quest 和下位机录制脚本 | 在现场确认后依次启动控制器、站立、进入 VR。按任务单独录制，保存 ROS1 Bag。[现场与录制手册](docs/kuavo-basic/Quest一键启动与录制.md) |
| 2. 下载与复核 | 录制与回放 | 从选定下位机下载 Bag 或导入本机文件。同一帧联看三路图像、28 轴姿态、反馈和指令曲线。检查掉帧后人工标记抓取结果。 |
| 3. 导出与同步 | 导出、数据集 | 生成 LeRobot v3 供 SmolVLA 使用，再按需导出含 modality 配置的 GR00T v2.1。同步到训练机时逐文件校验 SHA-256。 |
| 4. 训练与检查 | 新建训练、任务 | 选择运行位置、模型和数据集，确认显卡占用后训练。通过日志、loss、步数和检查点核实结果。SmolVLA 另用训练集三帧做离线推理自检。 |

三路图像分别来自头部、左腕和右腕，训练数据按头部时间戳对齐到 **15 Hz**。状态和动作各 **26 维**，依次为左臂 7、左手 6、右臂 7、右手 6。手臂目标用弧度，手指值归一化到 0–1。网页中头部画面旋转 180° 便于查看，Bag 和训练数据保留采集方向。[数据约定](docs/数据与训练管线.md)

## 界面截图

概览见页首。下列各项可展开查看完整页面；最后一张是实际短训的历史验收截图。实时连接和仿真产物按截图时的本机状态展示。

<details>
<summary>实时机器人 · SSH 与 ROS 诊断、三维姿态、分步控制和独立相机预览</summary>

![SSH 与 ROS 诊断、三维姿态、分步控制和独立相机预览](docs/screenshots/live.jpg)

</details>

<details>
<summary>录制与回放 · 真实 Bag 的三路图像、三维关节姿态和状态／动作曲线</summary>

![真实 Bag 的三路图像、三维关节姿态和状态／动作曲线](docs/screenshots/recordings.jpg)

</details>

<details>
<summary>数据集 · 标准层与 GR00T 导出层的数据集清单及训练机同步入口</summary>

![标准层与 GR00T 导出层的数据集清单及训练机同步入口](docs/screenshots/datasets.jpg)

</details>

<details>
<summary>导出 · 选择源录制、目标格式和数据集名称</summary>

![选择源录制、目标格式和数据集名称](docs/screenshots/exports.jpg)

</details>

<details>
<summary>新建训练 · 选择运行位置、模型模板和训练参数</summary>

![选择运行位置、模型模板和训练参数](docs/screenshots/train.jpg)

</details>

<details>
<summary>任务 · 按运行位置查看任务状态和历史记录</summary>

![按运行位置查看任务状态和历史记录](docs/screenshots/jobs.jpg)

</details>

<details>
<summary>ASPIRE · Bag 复核、MuJoCo 仿真、分割规则搜索与技能记录</summary>

![Bag 复核、MuJoCo 仿真、分割规则搜索与技能记录](docs/screenshots/aspire.jpg)

</details>

<details>
<summary>SmolVLA 实测结果 · 2026-11-16 · 第 200 步的 loss、耗时和已保存的检查点</summary>

![第 200 步的 loss、耗时和已保存的检查点](docs/screenshots/smolvla-200-steps.jpg)

</details>

## 系统与文档

下位机 NUC 运行 ROS 主节点、运动控制器和录制脚本；上位机 Jetson Orin 提供相机数据；Mac 负责网页操作和回放；共享训练机提供 RTX 4090。ASPIRE 另有一条离线实验路线，使用真实 Bag 复核观测，并在 Linux Mesa 环境下用 MuJoCo 合成 RGB-D、深度和瓶子掩膜，比较感知规则。现阶段的仿真结果衡量瓶子定位与分割，真机抓取仍需单独验收。[ASPIRE 落地方案](docs/ASPIRE落地方案.md)

| 入口 | 用途 |
| --- | --- |
| [计划书](docs/计划书.md) · [工作记录](WORKLOG.md) | 查任务顺序、人工关卡、实测结果和尚待验证的项目 |
| [训练台使用手册](web/README.md) · [管线模块](pipeline/README.md) | 配置存储和训练机，使用导出、训练及离线评测工具 |
| [机器人操作手册](docs/kuavo-basic/README.md) · [实测记录](docs/实测记录.md) | 核对设备、控制方式与现场操作条件 |
| [平台设计](docs/数据与训练平台设计.md) · [技术路线](docs/方案.md) | 了解数据分层、模型选择和部署设计 |
| [项目操作规则](AGENTS.md) | 了解共享设备、凭据和实机操作约束 |

**现场与仓库约定。** 启动控制器、站立或下发动作前，操作者须在机器人旁确认吊挂和落点，手持急停。占用共享 GPU 前需确认当前使用情况并取得同意。仓库仅供指定成员使用，部署参考和离线手册含设备资料。连接示例见 [机器配置示例](machines.example.md)；凭据保留在各自环境，原始数据集和训练输出分别存放于本地的 `datasets/`、`runs/`。
