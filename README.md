# Robot-Harness · 夸父具身训练台

让乐聚 **Kuavo 4 Pro** 人形机器人学会桌面操作的工作台。人用 Quest 3 遥操作示范，机器人录下三路相机、关节反馈和动作指令；之后在 Mac 网页里复核、导出数据、训练模型，再部署回机器人验证。

当前任务是把泡棉方块放进纸盒（`put the foam block in the box`），长期目标是叠衣服。

![训练台概览，包含机器人模型、流程进度和本机环境](docs/screenshots/overview.jpg)

## 现在做到哪一步（2026-12-23）

| 路线 | 已经做到 | 还没做到 |
| --- | --- | --- |
| **采集与数据** | 遥操作录制、质检、切片、导出 LeRobot v3 / GR00T v2.1 全部走通。方块入盒有 15 条示范，约 5 分钟 | 示范太少，手臂起始姿态也不统一。[补采计划](docs/方块入盒补采计划.md)已写好，未执行 |
| **GR00T N1.7** | 用 13 条示范微调出 V0，已部署到上位机 Orin，单次推理约 0.4 秒。真机做过几轮仅手臂的短测 | 手臂没有明显靠近方块；手指和完整抓放未测 |
| **Kuavo-VLA-1.0** | RTX 3090 上离线推理约 0.42 秒。在官方训练过的 4 个任务上能复现示范 | 没学过方块入盒，误差比手臂不动还大，不能直接上真机；微调未做 |
| **ASPIRE**（大模型写策略代码） | 12-10 至 12-16 真机完成方块入盒，有记录的 4 次：左右臂各 2 次。其中 12-16 的左臂那次没有经网页由大模型触发 | 12-21 重新做完手眼标定并通过验收，但之后还没有重新验证抓取；12-21 放宽的动作限制只做过仿真；没有连续多次的成功率 |

每次实验的条件、数字和未验证项都在 [工作记录](WORKLOG.md)，最新的在最上面。

## 快速开始

在 Mac 上首次使用，先用 uv 准备 Python 环境：

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -r web/requirements.txt
./启动训练台.command
```

以后双击 [启动训练台.command](启动训练台.command) 即可，浏览器会自动打开 [本地训练台](http://127.0.0.1:8765/)；用完双击 [关闭训练台.command](关闭训练台.command)。

只查看已有录制不需要连接其他机器。导出数据另需 FFmpeg 和转换依赖，连接机器人和训练机使用 SSH 密钥，配置方法见 [训练台使用手册](web/README.md)。

## 从示范到模型

| 步骤 | 在哪里做 | 得到什么 |
| --- | --- | --- |
| 1. 录制 | 机器人现场，Quest 遥操作；H12 遥控器采集仍在联调 | 每次示范一个 ROS1 Bag。[现场手册](docs/kuavo-basic/Quest一键启动与录制.md) · [H12 采集](docs/H12集中联调.md) |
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
| [`pipeline/`](pipeline/README.md) | 录制、转换、训练、评测、部署的全部代码。子目录包括 `record/`、`convert/`、`operate/`、`gr00t/`、`deploy/`、`kuavo_vla/`、`aspire/`、`workflow/` |
| [`docs/`](docs/README.md) | 全部文档，按用途分组 |
| `datasets/`、`runs/` | 数据集和实验输出，只存在本机，不进 git |

## 常用文档

- **开始工作前**：[计划书](docs/计划书.md) · [项目操作规则](AGENTS.md)
- **现场操作**：[机器人操作手册](docs/kuavo-basic/README.md) · [举臂到准备姿态](docs/手臂举起至抓取准备态使用说明.md) · [GR00T 只读联调](docs/GR00T-方块入盒只读联调.md)
- **采集数据**：[方块入盒补采计划](docs/方块入盒补采计划.md) · [方块采集清单](docs/泡棉方块下一轮采集清单.md) · [相机时序与采集验收](docs/相机时序与采集验收.md)
- **各条路线**：[ASPIRE 落地方案](docs/ASPIRE落地方案.md) · [GR00T 推理优化](docs/GR00T-N1.7-推理优化计划.md) · [技术路线（历史）](docs/方案.md)

## 安全规则

- 未经用户当场同意，不得让机器人运动。动作前确认吊挂、净空和落点，操作者手持急停。读取数据不受此限制。
- 手臂断电后可能丢失零点，左臂第 3 关节已出现过 40° 的偏差。下位机装有开机自动复零服务，会在站稳后轻动左臂并可能重启控制器，开机时人不要靠近。采集或部署前仍要核对零点。
- 训练机多人共用，占用显卡前先确认使用情况并征得同意，只写入指定目录。
- 项目按开源维护。密码、`.env`、真实机器地址、数据集和训练输出都不提交。自己的机器地址按 [machines.example.md](machines.example.md) 填写。

完整规则见 [AGENTS.md](AGENTS.md) 和 [计划书](docs/计划书.md)。

## 许可证

本项目自己的代码和文档使用 [Apache-2.0](LICENSE)。第三方内容按各自的许可使用，其中有一处许可尚未确认，见 [第三方内容](THIRD_PARTY.md)。

## 界面截图

以下截图和页首的概览图拍摄于旧版界面。12-21 起训练台换了新导航，并新增「工作流编排」页，页面名称以实际为准。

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
