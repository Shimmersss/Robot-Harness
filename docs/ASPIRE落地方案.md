# Kuavo ASPIRE 抓水瓶落地方案

## Release 数据检查

从私有仓库 [Release `bag`](https://github.com/Shimmersss/Robot-Harness/releases/tag/bag) 下载了 `pick_up_the_water_bottle_trial_20261112-201918-816113816.bag`，原件保存在 `datasets/aspire/`。文件大小为 234,817,496 字节，SHA-256 与 Release 登记值一致，为 `6e8cfb6cef6f2158d4f4988007ef5d19b75e9aed494e25c83b8cf79f790160a1`。

| 检查项 | 结果 |
| --- | --- |
| 录制和对齐 | 72.340 秒，三路相机共同覆盖 72.208 秒。按头部时间戳得到 1082 帧，共同覆盖区间内无对齐丢帧，连续性检查通过 |
| 画面 | 头部和双腕均为 640×480 JPEG，约 15 Hz。右腕有 4 处约 132–134 毫秒的帧间隔 |
| 状态和指令 | 28 轴关节反馈约 996 Hz，灵巧手反馈约 197 Hz，两路指令约 99 Hz。现有管线可从中读取每帧 26 维操作状态和动作，手反馈为 0–0.99，手指令为 0–1 |
| 几何和故障信号 | 共 7 个话题。缺少深度、`CameraInfo`、`/tf`、`/tf_static` 和电机故障码。图像头部字段含各自的光学坐标系名称 |
| 任务结果 | 约每 3 秒抽看三路画面，并查看最后 10 秒。头部大多朝向门廊，带红标的瓶子在部分腕部画面可见，视角和遮挡随时间变化。抽帧未确认机器人夹稳并提起水瓶，暂保留待复核 |

话题清单、频率、量程和异常时间见 `runs/aspire/bag-inspection.json`。`runs/aspire/` 中另有三路抽帧图及最后 10 秒对照图。该 Bag 适合验证读帧、2D 瓶子检测、反馈与指令对齐，以及失败时的可视化。它只覆盖一次录制，无法用于估计跨场景成功率。要从图像验证机器人基座坐标系下的三维瓶位，还需要同步深度和相机标定，或另行验证有尺度的视觉定位方案。

## 实施顺序

ASPIRE 的核心循环是用程序完成任务、记录感知与动作调用、按运行证据修正程序、在留出的场景重新评测。现有 Bag 可作为离线诊断样本。NVIDIA 官方框架公开了仿真接口和 YAM 真机示例，Kuavo 需要自己的环境适配层。 [ASPIRE 项目页](https://research.nvidia.com/labs/gear/aspire/) · [CaP API 参考](https://github.com/NVlabs/ASPIRE/blob/main/docs/api-reference.md)

1. **离线回放和感知基线。** 在 `pipeline/aspire/` 增加只读入口，复用 `pipeline/convert/bag_episode.py` 的对齐和 `web/replay_diagnostics.py` 的异常索引。按帧提供三路图像、28 轴姿态和 26 维状态与动作。先人工标注腕部画面的可见瓶子，以及头部空帧、遮挡帧。用红标做一个 CPU 检测基线，每帧记录相机、时间、候选框和拒绝原因。验收时用标注计算误报、漏报和框重叠度，并确认能从结果跳回原画面。当前录制用于调试，另采的独立场景用于泛化评测。
2. **补齐只读几何观测。** 核查头部 Orbbec 的彩色与对齐深度话题、`CameraInfo`、深度单位和时间戳，并核对相机到机身基座的外参。下一次采集把瓶子放在头部视野内、固定桌面上，使用带标签的瓶子。记录静态场景中几个已知瓶位，核对反投影后在基座坐标系的误差和重复性。透明瓶身的深度空洞单独统计。
3. **仿真闭环。** 先验证乐聚 MuJoCo 环境能加载 v45 本体和灵巧手，再搭建固定桌面和瓶子，先测试一侧手。用小接口封装观测、目标定位、规划、仿真执行和结果核验。每次试验保存输入画面、定位结果、规划失败原因、仿真执行轨迹和结果标签。用一组瓶位调试，再用不同的留出瓶位计算抓起并保持的成功率、碰撞次数和失败原因。任务成功由仿真中的瓶子与手、桌面的关系独立判断。 [乐聚仿真手册](kuavo-basic/official/simulation.html)
4. **人工关卡。** 仿真通过后再评估现有下位机执行节点与适配层的接口。按[计划书](计划书.md)的人工关卡执行，现场逐步确认。实机验收以实际夹稳、离开支撑面并保持为准，记录试验结果和对应 Bag。

本次完成 Release 下载、离线数据质量检查和三路抽帧复核。尚未运行瓶子检测、几何定位、仿真或真机试验。

## NVIDIA ASPIRE v1.0 接入实测

用户确认微信文章所指的是 NVIDIA 官方 `NVlabs/ASPIRE`。GitHub `main` 核对到 `fa00f0ef2bc1d91d594b9aa502c22133c9f538f7`，提交标题为 `ASPIRE v1.0 release`，GitHub Releases 列表为空。 [上游提交](https://github.com/NVlabs/ASPIRE/commit/fa00f0ef2bc1d91d594b9aa502c22133c9f538f7)

| 上游接口 | Kuavo 接入结果 |
| --- | --- |
| `RunRecorder`、`TaskContext` | 已接入。复用原始 Bag 对齐和诊断，输出相机图像、28 轴姿态、26 维状态和录制指令，以及调用日志、文件清单 |
| `CameraObservation` | 要求 RGB、同尺寸深度、内参和相机位姿。当前 Bag 只有 RGB，因此离线记录保留原图，并明确标记几何数据不可用 |
| `RobotState` | 上游已有每臂 7 轴的表示，但本体标识表缺少 Kuavo，并要求各臂的末端位姿和单值夹爪状态。Kuavo 两只灵巧手各保留 6 维，仿真适配要验证末端坐标系和灵巧手状态接口 |
| `EnvironmentAdapter` | 上游协议同时定义仿真步进、轨迹、夹爪和重置。当前入口只从磁盘读取，执行闭环仍需 Kuavo 仿真适配器 |

接口定义见 [上游数据类型](https://github.com/NVlabs/ASPIRE/blob/fa00f0ef2bc1d91d594b9aa502c22133c9f538f7/src/cap_harness/contracts.py) 和 [环境协议](https://github.com/NVlabs/ASPIRE/blob/fa00f0ef2bc1d91d594b9aa502c22133c9f538f7/src/cap_harness/protocols.py)。

在项目根目录运行。首次准备时使用 Python 3.10 至 3.12 创建 `.venv`，在其中安装 `web/requirements.txt` 和 `imageio`。上游 checkout 放在 `.venv/aspire-upstream`，直接导入固定提交的 `src`，本次用的是 Python 3.10。以下克隆和检出命令用于首次准备，已有对应 checkout 时从回放命令开始。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r web/requirements.txt imageio
git clone https://github.com/NVlabs/ASPIRE.git .venv/aspire-upstream
git -C .venv/aspire-upstream checkout --detach fa00f0ef2bc1d91d594b9aa502c22133c9f538f7

PYTHONPATH="$PWD/.venv/aspire-upstream/src" .venv/bin/python -m pipeline.aspire.replay \
  datasets/aspire/pick_up_the_water_bottle_trial_20261112-201918-816113816.bag \
  --task 'pick up the water bottle' --frame 0 --frame 493 --frame 1022 --frame 1081
```

运行结束打印结果目录。`episode/replay.json` 记录源 Bag 校验值、对齐摘要和相机异常，`trace/calls/` 记录每个抽样帧的状态和图像路径，`manifest.json` 可校验各文件。`outcome.json` 的 `program_ok` 表示回放程序完成，`task_success` 为 `null`，`steps_executed` 为 `0`。

## Kuavo v45 仿真观测

加载乐聚固定提交的 `biped_s45/xml/scene.xml` 和相邻的 `meshes/`。官方 MJCF 有双臂各 7 个关节和手部网格，缺少独立手指关节以及可渲染相机。本项目的观测脚本在内存里添加虚拟头部相机、桌面和静态圆柱瓶。相机内参和外参来自仿真模型。 [乐聚 v45 模型](https://github.com/LejuRobotics/kuavo-ros-opensource/tree/d488db0d20d2bc5f1d90118245adaf4033f07da4/src/kuavo_assets/models/biped_s45)

复用 ASPIRE 的 `CameraObservation`、`mask_to_point_cloud` 和 `RunRecorder`。在 640×480 图像中用 MuJoCo 的几何体 ID 提取瓶子掩膜，得到 `base_link` 下 2348 个点，到圆柱表面的距离 P95 为 0.20 毫米。这个数值用于检查仿真坐标变换。掩膜来自仿真真值，尚未验证瓶子检测、实机标定或抓取。仿真只读取初始状态，记录双臂关节和图像深度。

在已经配置回放依赖的项目环境中，安装 `mujoco==3.3.0` 和 `numpy>=1.26,<2`。将命令中的场景参数指向官方模型的 `xml/scene.xml`，保留相邻的 `meshes/`。下例使用本机已验证的 Mesa CPU 渲染配置。工作台在创建渲染上下文前显式选择 Mesa 软件设备。

```bash
PYTHONPATH="$PWD/.venv/aspire-upstream/src" \
  MUJOCO_GL=egl LIBGL_ALWAYS_SOFTWARE=1 \
  __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json \
  .venv/bin/python -m pipeline.aspire.sim_observe .venv/kuavo-assets/xml/scene.xml
```

命令打印结果目录，其中包含 RGB 图、深度数组、掩膜、关节状态和投影误差。接下来需要取得或补建强脑手的关节和接触模型，把静态瓶换成可抓取的动态物体，再实现 Kuavo 专用的 ASPIRE 仿真执行接口。

本地训练台的 [ASPIRE 工作台](http://127.0.0.1:8765/#aspire) 展示最新完整仿真的 RGB、深度、瓶子掩膜和可旋转点云，也可启动本机 CPU 仿真或生成 Release Bag 回放追踪。任务完成后可查看上游记录器的调用输入、输出和评测结果。

- Bag 复核可以切换三路相机和任意对齐帧。左腕约 0.24、45.03、57.03 秒的抽帧可见狗靠近机械手，尚未确认抓取。抽查时间与当前 Bag 的 SHA-256 绑定，原始任务描述保持为抓水瓶。
- 「对比瓶子分割规则」在两个开发场景比较两个固定 RGB 规则，并在两个留出场景复测。相对红色阈值在留出场景的平均掩膜 IoU 为 97.1%，绝对阈值为 17.7%。这是当前 MuJoCo 红瓶场景的感知评测。每个场景的结果可以在运行追踪中打开。
- 技能库可查看上游参考，并将当前运行的复核笔记保存为本地待验证技能。笔记关联原运行记录，保存在 `runs/aspire/skills.json`。

## 智能体修订与进化搜索

[ASPIRE 工作台](http://127.0.0.1:8765/#aspire) 提供两个入口，当前任务是 Kuavo MuJoCo 场景里的红瓶分割。两种入口都在两个开发场景比较候选，再在两个留出场景评估选中的规则和初始规则。每次运行保存选中的 Python 表达式为 `source/selected_mask.py`，候选评分与留出结果可在「运行追踪」查看。上游 [Fix Loop 与 Evolutionary Search](https://github.com/NVlabs/ASPIRE/blob/fa00f0ef2bc1d91d594b9aa502c22133c9f538f7/.claude/skills/evosearch/SKILL.md) 提供迭代评测流程参考。

- 「智能体自动改代码」向模型提交当前表达式和开发场景 IoU、误报及漏报。模型连续提出两轮修订，系统验证表达式、评分并保留开发分数最高的版本。
- 「进化搜索」默认在本机变异阈值并保留得分最高的两个候选，运行两代。勾选「让模型为进化搜索提出候选」后，每代由模型提供四个候选。

模型端点采用 Chat Completions 兼容协议。当前 Linux 工作台从 GNOME 登录密钥环的「Robot-Harness ASPIRE · 模型 API」条目读取 Magpie 地址、DeepSeek 模型 ID 和密钥。正常登录并解锁密钥环后，使用原启动命令即可加载。Python 环境需要能导入 `secretstorage`。

也可以在启动终端配置下面的环境变量。只要设置了其中一项，工作台就从环境变量读取整组配置。客户端会在基础地址后加 `/chat/completions`。本机 HTTP 端点允许空密钥。

```bash
export KUAVO_ASPIRE_API_BASE_URL='https://你的模型服务地址/v1'
export KUAVO_ASPIRE_MODEL='你的模型名'
# 在服务进程环境中注入 KUAVO_ASPIRE_API_KEY
.venv/bin/python web/server.py
```

模型收到的数据仅包括红瓶分割任务说明、候选代码和合成场景评分。模型响应通过表达式解释器计算，只接受 RGB 通道的数值运算、比较和布尔组合。当前验收范围为感知代码，抓取策略与真机控制尚未接入。
