# Robot-Harness · 夸父具身训练台

让乐聚 **Kuavo 4 Pro** 人形机器人学会桌面操作的工作台。人用 Quest 3 遥操作示范，机器人录下三路相机、关节反馈和动作指令；之后在 Mac 网页里复核、导出数据、训练模型，再部署回机器人验证。

**训练台 2.0**　双击[启动训练台.command](启动训练台.command)，从侧栏进入「实验室」。可以对比离线评测、回放双臂轨迹、核对补采缺口、划分训练与评测数据，并按失败阶段复核试验。使用方法见[训练台 2.0](docs/训练台2.0.md)、[录制与批量导出](docs/录制复核与批量导出.md)和[工作流离线复盘](docs/工作流离线复盘.md)。

**Colab L4 仿真**　双击 [Colab一键训练.command](Colab一键训练.command) 从基座开始训练 200 步。中断后用 [Colab断点续训.command](Colab断点续训.command)。两项都将直接提交任务，分配实例后消耗计算单元。首次使用请看[配置与使用](web/README.md#一键训练和续训)。

**ASPIRE 3.0 离线实验**　装好 [ASPIRE 可选依赖](#aspire-可选依赖)后双击 [ASPIRE离线实验.command](ASPIRE离线实验.command)。在本机 MuJoCo 对照首帧定位和视觉闭环，回放空抓、掉落和重抓，比较技能版本，搜索抓取参数并复测独立留出场景。[使用与验收](docs/ASPIRE-3.0.md)列出了复跑命令和适用范围。独立入口不连接机器人或训练机。

当前任务是把泡棉方块放进纸盒（`put the foam block in the box`），长期目标是叠衣服。除了用示范训练 VLA 模型，也在试验让大模型直接写策略代码控制机器人（ASPIRE）。

![Kuavo 4 Pro 右手抓起橙色泡棉方块并放进纸盒，左为头部相机，右为右腕相机](docs/screenshots/grasp-teleop.gif)

*真机实拍：2026-12-07 的一条示范，由人用 Quest 遥操作完成，不是模型自主抓取。左为头部相机，右为右腕相机，约 2 倍速。*

## 现在做到哪一步（2026-12-30）

同一个任务有两条路线：**VLA** 用示范数据训练模型，由模型直接输出动作；**ASPIRE** 不训练，由大模型看图、写策略代码，再交给机器人执行。

| 部分 | 已经做到 | 还没做到 |
| --- | --- | --- |
| **采集与数据** | 遥操作录制、质检、切片、导出 LeRobot v3 / GR00T v2.1 全部走通。方块入盒有 15 条示范，约 5 分钟 | 示范太少，手臂起始姿态也不统一。[补采计划](docs/方块入盒补采计划.md)和起点检查脚本已写好，未在现场执行 |
| **VLA · GR00T N1.7** | 微调出 V0，部署到上位机 Orin，单次推理约 0.4 秒。真机做过 4 次仅手臂的短测 | 短测中没有看到手臂明显靠近方块；手指和完整抓放未测 |
| **VLA · Kuavo-VLA-1.0** | RTX 3090 上离线推理约 0.42 秒，能复现官方训练过的 4 个任务 | 没学过方块入盒，未微调，不能上真机 |
| **ASPIRE** | 12-30 用实验脚本左手合拢 9 次都夹起，3 次入盒，并测得关节滞后、手指延迟和近桌高度偏差。此前有 5 次入盒记录，其中 1 次由大模型在线决策 | 12-30 中途改过脚本，不能当作全自动成功率。实测参数还没写进仿真，抓取流程没并进项目程序 |

**下一步**：把 12-30 的实测参数写进仿真，回放真机抓取核对误差，再在仿真里训练，最后上真机对比。顺序见[计划书](docs/计划书.md#4-当前顺序)。右手示范补采暂时搁置。

每次实验的条件、数字和未验证项都在[工作记录](WORKLOG.md)，最新的在最上面。

## VLA 路线

用 Quest 示范微调现成的机器人模型。输入是三路相机画面、当前关节角和一句任务描述，输出接下来一小段动作。

下面是训练用的一条右手示范，上排为头部相机，下排为右腕相机：

![一条遥操作示范的六个阶段：对准方块、合拢手指、抬起、移到盒口、松手、落入盒中](docs/screenshots/grasp-teleop-steps.jpg)

| | GR00T N1.7（主线） | Kuavo-VLA-1.0（对照） |
| --- | --- | --- |
| 起点权重 | NVIDIA 官方 `GR00T-N1.7-3B` | 乐聚官方预训练权重 |
| 动作格式 | 26 维，每只手 6 维。手臂预测关节角的相对变化，手指预测绝对值 | 16 维，每只手压成 1 个开合量 |
| 训练情况 | 冻结视觉和语言部分，在 RTX 5090 上训练 8,000 步，约 51 分钟 | 未微调 |
| 离线结果 | 两条未参加训练的示范上，操作臂平均误差为左 0.021、右 0.033 rad | 官方任务为 0.03–0.06 rad；方块入盒 0.23–0.24 rad，比手臂不动（约 0.09 rad）还差 |
| 真机结果 | 12-14 做过 4 次仅手臂短测，没有看到明显靠近方块 | 没有上过真机 |

两列的离线误差测法不同（预测时长和数据都不一样），不能直接比大小。

- **V0 是怎么来的**：15 条示范中用 13 条训练，留 2 条检查。13 条里只有 6 条包含完整的伸手过程，这也是补采的主要原因。
- **离线误差小不代表能抓到**：离线评测每次都从录制的真实状态开始预测，误差不会累积；真机上出现过手臂朝一个方向持续偏移。现在下位机会限制累计偏移，超限就停。
- **相关文档**：[训练与评测命令](pipeline/README.md#gr00t-命令行训练与评测rtx-5090) · [上机部署顺序](pipeline/README.md#gr00t-上机部署deploygroot) · [推理优化](docs/GR00T-N1.7-推理优化计划.md) · [改进方案](docs/VLA自进化落地方案-方块入盒.md)

## ASPIRE 路线

参考 NVIDIA 的 [ASPIRE](https://research.nvidia.com/labs/gear/aspire/)，不需要示范数据。在训练台「自主任务」里输入目标后，每一轮这样运行：

1. **看**：头部相机拍彩色图和深度图，算出桌面高度和物体位置。
2. **想**：多模态大模型看图，写出一段 Python 策略。也可以切到 L1 模式，只让模型填写抓取参数。
3. **查**：策略先在本机 MuJoCo 里检查能否够到、会不会碰桌或超出关节范围。不通过就退回修改，每轮最多改 3 次。
4. **做**：「规划预演」到这里为止，不动机器人。「真机执行」需要现场逐项确认。
5. **复盘**：模型对照执行过程的照片判断成败，把教训存进本机记忆库，下一轮带上。

已有的真机成功记录：

| 日期 | 手臂 | 次数 | 由谁决策 |
| --- | --- | --- | --- |
| 12-10 | 左 | 1 | 程序定位和规划，未用大模型在线决策 |
| 12-11 | 右 | 2 | 同上，其中 1 次方块和纸盒都换了位置 |
| 12-11 | 左 | 1 | 大模型：第 1 轮右臂碰盒沿掉落，第 2 轮自己换左臂并抬高投放点后成功 |
| 12-16 | 左 | 1 | 直接运行规划好的动作，未由大模型触发 |

- **还没有证明的**：没有“大模型自己写出策略代码并在真机成功”的记录，也没有统计过成功率。
- **12-21 的更新**：重做了双臂手眼标定；加入 SAM2 分割和三维网格定位；开放双臂同步和手腕动作；新增「工作流编排」页。标定通过了验收，其余只做过离线或仿真验证。这次还放宽了动作限制，首次真机运行要低速，并手持急停。
- **录制要单独启动**：执行自主任务时不会自己录制。需要数据时先在「自动采集」页开始值守，再执行任务，见[自动录制与标注](docs/自动录制与标注.md)。
- **画面会发给模型服务**：使用云端大模型时，相机画面会传到所配置的接口，运行前确认画面里没有不该外传的内容。
- **相关文档**：[网页操作](web/README.md#自主任务aspire) · [代码模块](pipeline/README.md)

## 快速开始

在 Mac 上首次使用，先用 uv 准备 Python 环境：

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -r web/requirements.txt
./启动训练台.command
```

以后双击 [启动训练台.command](启动训练台.command) 即可，浏览器会自动打开 [本地训练台](http://127.0.0.1:8765/)；用完双击 [关闭训练台.command](关闭训练台.command)。

只查看已有录制不需要连接其他机器。导出数据另需 FFmpeg 和转换依赖，连接机器人和训练机使用 SSH 密钥，配置方法见 [训练台使用手册](web/README.md)。

### ASPIRE 可选依赖

以上安装已能启动训练台，也能查看和编辑工作流。要运行「自主任务」、手眼标定，或工作流里的感知、规划和执行节点，再装下面的依赖。上游代码和机器人模型都固定到本项目使用的提交，约占 210 MB。`.venv/` 里已有同名目录时跳过对应步骤。

```bash
uv pip install --python .venv/bin/python -r web/requirements-aspire.txt

# NVIDIA ASPIRE 上游代码
git clone https://github.com/NVlabs/ASPIRE.git .venv/aspire-upstream
git -C .venv/aspire-upstream checkout --detach fa00f0ef2bc1d91d594b9aa502c22133c9f538f7

# 乐聚 v45 本体和 v49 灵巧手模型，只下载这两个目录
git clone --filter=blob:none --no-checkout https://github.com/LejuRobotics/kuavo-ros-opensource.git .venv/kuavo-models
git -C .venv/kuavo-models sparse-checkout set --no-cone /src/kuavo_assets/models/biped_s45/ /src/kuavo_assets/models/biped_s49/
git -C .venv/kuavo-models checkout --detach d488db0d20d2bc5f1d90118245adaf4033f07da4
ln -s kuavo-models/src/kuavo_assets/models/biped_s45 .venv/kuavo-assets
ln -s kuavo-models/src/kuavo_assets/models/biped_s49 .venv/kuavo-hand-s49
```

装完重启训练台。真机运行还需要自己的机器人连接、标定文件和模型密钥，见[自主任务说明](web/README.md#自主任务aspire)。

## 从示范到模型（VLA）

| 步骤 | 在哪里做 | 得到什么 |
| --- | --- | --- |
| 1. 录制 | 机器人现场，Quest 遥操作；训练台「自动采集」可让模型判断起停，尚未真机验证；H12 遥控器采集仍在联调 | 每次示范一个 ROS1 Bag。[现场手册](docs/kuavo-basic/Quest一键启动与录制.md) · [自动录制与标注](docs/自动录制与标注.md) · [H12 采集](docs/H12集中联调.md) |
| 2. 复核 | 训练台「录制与回放」 | 同一时刻对照三路画面、关节姿态和指令曲线，标记抓取是否成功 |
| 3. 导出 | 训练台「导出数据」「数据集」 | LeRobot v3（SmolVLA）、GR00T v2.1，或手压成 1 维的 16 维版本（Kuavo-VLA）。同步到训练机时逐文件校验 |
| 4. 训练 | 训练台「新建训练」或训练机命令行 | 检查点、loss 曲线和离线推理检查。[管线模块](pipeline/README.md) |
| 5. 部署 | 上位机 Orin 和下位机 | 先只读联调，再经现场确认限速发步。[部署顺序](pipeline/README.md#gr00t-上机部署deploygroot) |

**数据格式**：三路图像来自头部、左腕、右腕，对齐到 15 Hz。状态和动作各 26 维，依次为左臂 7、左手 6、右臂 7、右手 6；手臂单位为弧度，手指归一化到 0–1（0 张开，1 握紧）。细节见 [数据与训练管线](docs/数据与训练管线.md)。

## 系统组成

| 设备 | 作用 |
| --- | --- |
| 下位机 NUC | ROS 主节点、运动控制器、录制脚本 |
| 上位机 Jetson Orin | 相机数据、GR00T 推理服务 |
| Mac | 训练台网页、数据处理、离线分析 |
| Linux 工作站 | 也可运行训练台，另在 TITAN X 上跑 SAM2 物体分割服务 |
| 共享训练机 | RTX 4090 / 5090 训练，RTX 3090 离线推理测试。占用显卡前先问用户 |

## 目录

| 目录 | 内容 |
| --- | --- |
| [`web/`](web/README.md) | 训练台网页和本地服务 |
| [`pipeline/`](pipeline/README.md) | 录制、转换、训练、评测、部署的全部代码。子目录包括 `record/`、`collect/`、`convert/`、`operate/`、`gr00t/`、`deploy/`、`kuavo_vla/`、`aspire/`、`workflow/` |
| [`docs/`](docs/README.md) | 全部文档，按用途分组 |
| `datasets/`、`runs/` | 数据集和实验输出，只存在本机，不进 git |

## 常用文档

- **开始工作前**：[计划书](docs/计划书.md) · [项目操作规则](AGENTS.md)
- **现场操作**：[机器人操作手册](docs/kuavo-basic/README.md) · [举臂到准备姿态](docs/手臂举起至抓取准备态使用说明.md) · [GR00T 只读联调](docs/GR00T-方块入盒只读联调.md)
- **采集数据**：[方块入盒补采计划](docs/方块入盒补采计划.md) · [左手环境采集](docs/左手方块入盒环境采集.md) · [相机时序与采集验收](docs/相机时序与采集验收.md)
- **全部文档**：[文档索引](docs/README.md) · [历史归档](docs/README.md#历史归档)

## 安全规则

- 未经用户当场同意，不得让机器人运动。动作前确认吊挂、净空和落点，操作者手持急停。读取数据不受此限制。
- 手臂断电后可能丢失零点，左臂第 3 关节已出现过 40° 的偏差。下位机装有开机自动复零服务，会在站稳后轻动左臂并可能重启控制器，开机时人不要靠近。采集或部署前仍要核对零点。
- 训练机多人共用，占用显卡前先确认使用情况并征得同意，只写入指定目录。
- 项目按开源维护。密码、`.env`、真实机器地址、数据集和训练输出都不提交。自己的机器地址按 [machines.example.md](machines.example.md) 填写。

完整规则见 [AGENTS.md](AGENTS.md) 和 [计划书](docs/计划书.md)。

## 许可证

本项目自己的代码和文档使用 [Apache-2.0](LICENSE)。第三方内容按各自的许可使用，其中有一处许可尚未确认，见 [第三方内容](THIRD_PARTY.md)。

## 界面截图

要体验 2.0 的新版界面，请在仓库根目录运行 `python3 web/preview_ui.py`，再打开[隔离预览](http://127.0.0.1:18761/)。无需连接设备，支持拖动三维模型、查看录制波形、切换工作流模板和对比示例检查点。快捷键和操作见[工作台说明](web/README.md#工作台)。

以下为 2026-12-24 的历史界面，布局与新版有差异。拍摄时没有连接机器人和训练机，录制画面中的人和快递标签已遮挡。

<details>
<summary>工作台 · 新建自主任务、采集与训练流程、本机数据概况</summary>

![工作台：新建自主任务、采集与训练流程、本机数据概况](docs/screenshots/overview.jpg)

</details>

<details>
<summary>设备现场 · 连接诊断、机器人三维模型、分步控制和三路相机预览</summary>

![设备现场：连接诊断、机器人三维模型、分步控制和三路相机预览](docs/screenshots/live.jpg)

</details>

<details>
<summary>录制与回放 · 复核队列、三路图像同步回放和抓取结果标记</summary>

![录制与回放：复核队列、三路图像同步回放和抓取结果标记](docs/screenshots/recordings.jpg)

</details>

<details>
<summary>数据集 · 方块入盒的 LeRobot v3 和 GR00T v2.1 数据集</summary>

![数据集：方块入盒的 LeRobot v3 和 GR00T v2.1 数据集](docs/screenshots/datasets.jpg)

</details>

<details>
<summary>导出数据 · 选择源录制和目标格式，导出前逐项预检</summary>

![导出数据：选择源录制和目标格式，导出前逐项预检](docs/screenshots/exports.jpg)

</details>

<details>
<summary>新建训练 · 选择运行位置、模型和训练参数</summary>

![新建训练：选择运行位置、模型和训练参数](docs/screenshots/train.jpg)

</details>

<details>
<summary>训练任务 · 按来源和状态查看任务</summary>

![训练任务：按来源和状态查看任务](docs/screenshots/jobs.jpg)

</details>

<details>
<summary>自主任务（ASPIRE） · 输入指令、规划预演、现场监控和执行进度</summary>

![自主任务（ASPIRE）：输入指令、规划预演、现场监控和执行进度](docs/screenshots/aspire.jpg)

</details>

<details>
<summary>工作流编排 · 用节点拼接感知、规划、人工确认和执行</summary>

![工作流编排：用节点拼接感知、规划、人工确认和执行](docs/screenshots/workflow.jpg)

</details>

<details>
<summary>SmolVLA 实测结果 · 2026-11-16 · 第 200 步的 loss、耗时和已保存的检查点</summary>

![第 200 步的 loss、耗时和已保存的检查点](docs/screenshots/smolvla-200-steps.jpg)

</details>
