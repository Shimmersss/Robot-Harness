# Kuavo ASPIRE 抓水瓶落地方案

> 已归档（2026-12-30）。只作历史参考，文中的计划、门禁和规则不再执行，现行规则见 [AGENTS.md](../../AGENTS.md)。

## Release 数据检查

从本仓库 [Release `bag`](https://github.com/Shimmersss/Robot-Harness/releases/tag/bag) 下载了 `pick_up_the_water_bottle_trial_20261112-201918-816113816.bag`，原件保存在 `datasets/aspire/`。文件大小为 234,817,496 字节，SHA-256 与 Release 登记值一致，为 `6e8cfb6cef6f2158d4f4988007ef5d19b75e9aed494e25c83b8cf79f790160a1`。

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
3. **仿真闭环。** 先验证乐聚 MuJoCo 环境能加载 v45 本体和灵巧手，再搭建固定桌面和瓶子，先测试一侧手。用小接口封装观测、目标定位、规划、仿真执行和结果核验。每次试验保存输入画面、定位结果、规划失败原因、仿真执行轨迹和结果标签。用一组瓶位调试，再用不同的留出瓶位计算抓起并保持的成功率、碰撞次数和失败原因。任务成功由仿真中的瓶子与手、桌面的关系独立判断。 [乐聚仿真手册](https://kuavo.lejurobot.com/beta_manual/basic_usage/kuavo-ros-control/docs/4%E5%BC%80%E5%8F%91%E6%8E%A5%E5%8F%A3/%E4%BB%BF%E7%9C%9F%E7%8E%AF%E5%A2%83%E4%BD%BF%E7%94%A8/)
4. **人工关卡。** 仿真通过后再评估现有下位机执行节点与适配层的接口。按[计划书](../计划书.md)的人工关卡执行，现场逐步确认。实机验收以实际夹稳、离开支撑面并保持为准，记录试验结果和对应 Bag。

本次完成 Release 下载、离线数据质量检查和三路抽帧复核。尚未运行瓶子检测、几何定位、仿真或真机试验。

## 真机头部 RGB-D 实测（2026-11-20）

在下位机只读订阅头部相机，彩色与深度均实际收到 640×480 图像，约 15 Hz。最近帧时间差中位数 13.81 毫秒，P95 13.88 毫秒。驱动启用了软件深度配准，两路共用 `head_camera_color_optical_frame`。深度标定无畸变，RGB 使用非零畸变参数。对 RGB 去畸变后，8 对场景帧的深度跳变到最近 RGB 边缘的中位距离均为 1 像素。该结果适用于当前画面，尚未核对绝对测距和全视场标定精度。

在图像时间戳能查询彩色光学 frame 到 `head_camera_link` 的 TF。当前 ROS 图只发布相机各自的 TF 子树，查不到 `zhead_2_link` 或 `base_link`。接入基座坐标需要确认实装的相机到头部外参，以及按拍摄时间获取头部关节角和机身运动学变换。当前观测只具备相机侧几何，不能输出已验证的基座坐标。

现场 ChArUco 板复核使用 7×5、DICT_5X5_50、40.3 毫米方格和 29.6 毫米标记。22 对时序匹配帧中 21 对通过位姿和深度平面解算。在约 0.9 米处，RGB 与深度的板中心光轴距离差中位数为 5.73 毫米，两路平面法向夹角中位数为 0.58°，深度回算格长中位数为 40.42 毫米。头部预览旋转 180° 只影响显示，几何计算使用原始像素、原始 CameraInfo 和光学坐标系。

现场启动机器人控制栈后重新采样，22 对 RGB-D 帧均能按彩色图拍摄时间查询 `base_link` 变换。在线 TF 将 `head_camera_link` 经 `head_camera_calibrated_mount` 接到 `zhead_2_link`。由于板局部出画，本轮仅用可见标记复核坐标换算，尚未验证持续转头时的定位稳定性和基座绝对精度。

调整标定板使全板入镜后复测，24 对 RGB-D 帧都完成板中心解算和 `base_link` 变换。按各自图像时间戳变换后，两种板中心估计的三维距离差中位数 2.22 毫米，P95 4.70 毫米。此为当前静态姿态下的交叉一致性，独立基座参考下的绝对误差仍未测量。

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

命令打印结果目录，其中包含 RGB 图、深度数组、掩膜、关节状态和投影误差。此脚本用于静态观测，动态瓶子、灵巧手和接触验证见下方单臂抓瓶闭环。

本地训练台的 [ASPIRE 工作台](http://127.0.0.1:8765/#aspire) 展示最新完整仿真的 RGB、深度、瓶子掩膜和可旋转点云，也可启动本机 CPU 仿真或生成 Release Bag 回放追踪。任务完成后可查看上游记录器的调用输入、输出和评测结果。

- Bag 复核可以切换三路相机和任意对齐帧。左腕约 0.24、45.03、57.03 秒的抽帧可见狗靠近机械手，尚未确认抓取。抽查时间与当前 Bag 的 SHA-256 绑定，原始任务描述保持为抓水瓶。
- 「对比瓶子分割规则」在两个开发场景比较两个固定 RGB 规则，并在两个留出场景复测。相对红色阈值在留出场景的平均掩膜 IoU 为 97.1%，绝对阈值为 17.7%。这是当前 MuJoCo 红瓶场景的感知评测。每个场景的结果可以在运行追踪中打开。
- 技能库可查看上游参考，并将当前运行的复核笔记保存为本地待验证技能。笔记关联原运行记录，保存在 `runs/aspire/skills.json`。

### 下位机的强脑手仿真资产

同一份乐聚资产树中的 v48、v49 均配置为 `qiangnao`。两者的 URDF 有手指碰撞和惯性，MJCF 每手有 10 个手指关节及对应的位置执行器。v49 已在本机通过 MuJoCo 3.3.0 的加载和步进检查。可取其手部子树作为 v45 抓瓶仿真的候选资产，移植时需核对腕部安装坐标，并明确实机 6 路手部指令与 10 个仿真关节的映射。后续已完成 v49 左手移植和单瓶接触测试，见下节。

## 单臂 MuJoCo 抓瓶闭环

在 v45 左腕装入 v49 手部，使用固定底座和固定桌高。头部仿真 RGB-D 通过颜色分割和圆柱侧面点云估计瓶位，逆运动学求出接近、抓取和提起的左臂关节目标。MuJoCo 用位置执行器步进，瓶子为受重力和接触力的自由物体。测试时四指与掌面对握，拇指维持预先检查过的姿态。

验收要求保持阶段 0.8 秒内瓶底始终离桌至少 7 厘米，同时掌面和至少一处手指持续接触，瓶子没有其他支撑。执行期间还检查手臂碰桌与已建模的自碰撞。判定只适用于仿真几何、摩擦和当前单臂任务。全身平衡、实机 6 路灵巧手指令映射与真实抓取仍需分别验证。

将 v49 的 `xml/` 和 `meshes/` 放在项目忽略的 `.venv/kuavo-hand-s49/` 下。安装本方案前述依赖及 SciPy 后，在工作台 ASPIRE 页选择「运行单臂仿真抓瓶」。也可用以下方式运行，解释器指向装好依赖的虚拟环境。

```bash
PYTHONPATH="$PWD/.venv/aspire-upstream/src" \
  MUJOCO_GL=egl LIBGL_ALWAYS_SOFTWARE=1 \
  __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json \
  .venv/bin/python -m pipeline.aspire.sim_grasp .venv/kuavo-assets/xml/biped_s45.xml \
  --hand .venv/kuavo-hand-s49/xml/biped_s49.xml
```

运行记录保存在 `runs/aspire/grasp/`，包含每个瓶位的定位、规划、接触统计、轨迹和抓取前后画面。加 `--target known` 可用已知瓶位独立检查执行。

## Isaac Sim 抓瓶场景

用 [导出脚本](../../pipeline/aspire/isaac_export.py) 将固定底座的 Kuavo v45、v49 左手、网格、五个瓶位的关节轨迹及上游 ASPIRE 记录器打包。桌面高 0.95 米，红色圆柱瓶重 45 克。导出会先按已知瓶位在 MuJoCo 重跑各案例，并将基线结果写入 `task.json`。下面的命令生成一个新目录。

```bash
MUJOCO_GL=disable .venv/aspire-runtime/bin/python -m pipeline.aspire.isaac_export \
  .venv/kuavo-assets/xml/biped_s45.xml --hand .venv/kuavo-hand-s49/xml/biped_s49.xml \
  --upstream .venv/aspire-upstream --output runs/aspire/isaac_export/bundle
```

在 4090-2 复用 Isaac Sim 6.0.1 的 Python 环境。从已部署目录执行以下命令，`--output` 指向该项目目录下尚未创建的路径。默认走 CPU，编译便携 MJCF，检查关节和目标角度，并生成五个含刚体碰撞的 USDA 场景。获得共享显卡使用确认后，增加 `--run --case development-1` 回放开发瓶位，使用新输出目录。运行入口会导入机器人、核对 `base_link` 和关节名，并记录五段目标、实际关节与瓶底净空。

```bash
CUDA_VISIBLE_DEVICES='' MUJOCO_GL=disable PYTHONDONTWRITEBYTECODE=1 \
  ~/LZX/x2real/.venv/manaenv/bin/python -B bundle/isaac_grasp.py bundle \
  --output preflight-next
```

启动 GPU 回放时保留 GPU 可见。加 `--record-video` 可将 Isaac Sim 侧视相机的 RGB 画面通过 FFmpeg 编码为 640×480、12 fps 的 MP4。将生成的 `kuavo/isaacsim/00-bottle-grasp/0000/run-…` 拷到本机 `runs/aspire/isaac/` 下的对应相对位置，工作台的运行追踪会读取相应结果和视频。

4090-2 已用开发瓶位跑完 1925 个 PhysX 步，保持阶段瓶底仍在桌面，未达到 7 厘米净空。部分 MCP 指关节偏离目标约 60°。录制生成 47 帧原生侧视画面，已在工作台验证播放和拖动进度。Isaac Sim 内的 RGB-D 定位、接触、碰桌及自碰撞仍待测。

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

## 小方块抓叠任务：NAS 实机 Bag 分析与本机 MuJoCo ASPIRE 闭环（2026-12-02）

### 实机小方块 Bag 分析（`demonstration_20261202-151737-190199242.bag`）

从 NAS `kuravo_bags/demonstration/` 拉取最新录制（275.23 MiB，SHA-256 `33f7383ee98e4c7af22f57e59fe8c6cd700e29ebd6b3e7cbe60684ffe90ed358`，存本地 `datasets/aspire/`）离线复核：

- **数据完整性**：时长 82.479 秒，三路相机共同覆盖 82.357 秒（1217 对齐帧，17 帧因相机瞬时抖动丢弃，连续性检查通过）；`/sensors_data_raw` 990.9 Hz、`/dexhand/state` 189.7 Hz、`/kuavo_arm_traj` 与 `/control_robot_hand_position` 均 89.2 Hz、`/sensor_data_motor/motor_error_code` 81,728 条全程 **0 故障**。仍无深度、`CameraInfo` 与 `/tf`。
- **场景与动作分段**：桌面为黑箱上放置的纸箱，从机器人视角左至右摆放**蓝、红、黄、绿**四个约 5 cm 彩色小方块。实际操作使用**物理右臂 + 右手**：
  1. `0–11 s`：右臂移至黄色方块上方；
  2. `11.6–12.8 s`（尝试 1 失败）：手闭合抓空后张开；
  3. `15.1–19.6 s`（尝试 2 失败）：接触并带偏黄色方块后滑落；
  4. `26.9–36.0 s`（尝试 3 抓起）：拇指对掌（`thumb_aux=99%`, `thumb=83%`）配合食指（`58%`）、中指（`53%`）捏住黄色方块（无名指/小指空握至 `99%`），由 `r_palm z ≈ 0.285 m` 抬升至 `0.37–0.38 m`；
  5. `40.5–67.5 s`（搬运与对准）：右臂向左平移约 10–13 cm（`r_wrist y: -0.33 m → -0.23 m`），期间人工微调下方红色方块位置辅助对准，随后下降至 `r_palm z ≈ 0.318 m`（比抓取位高约 3.5–4 cm，约一个方块高度）；
  6. `69.8–77.4 s`（松手叠放）：右手张开并撤离，黄色方块稳稳叠在红色方块上。
- **重要硬件通道发现（待现场复核并纳入后续数据映射）**：对照三路画面、28 轴手臂正运动学与手部话题确认，除已知左右腕相机互换（`swapped_wrists`）外，本机 `/dexhand/state[0:6]`（`l_thumb..l_pinky`）与 `left_hand_position` 实际驱动并反馈**物理右手**，而 `[6:12]`（`r_thumb..r_pinky`）与 `right_hand_position` 对应**物理左手**。该差异不影响本机 MuJoCo 仿真，但接入真机训练与控制前必须显式核对映射。

### 本机 MuJoCo 右臂小方块抓叠 ASPIRE 智能体闭环

新增 [kuavo_cube_env.py](../../pipeline/aspire/kuavo_cube_env.py) 与 [cube_agent_loop.py](../../pipeline/aspire/cube_agent_loop.py)，将 ASPIRE 智能体闭环从单行 RGB 阈值升级为**完整 Python 抓取/叠放控制程序的沙箱生成、诊断与迭代修订**：

- **仿真与工具适配**：固定底座 Kuavo v45 + v49 右手（7 轴右臂 + 10 轴手指 + `r_grasp_tcp` 抓取中心），桌面布置黄（待抓）、红（底座）、绿/蓝（干扰）四个 5.2 cm 自由刚体方块，划分 2 个开发场景（`dev-1`, `dev-2`）与 3 个独立留出场景（`held_out-1..3`）。通过上游 `NVlabs/ASPIRE` 的 `ToolRegistry` 和 `ProgramExecutor` 仅向生成程序暴露 `get_task_context`、`get_robot_state`、`localize_object`、`move_to_pose`、`open_gripper`、`close_gripper` 等公开工具，严禁读取仿真真值坐标或判定逻辑；头部纯 RGB-D 顶面定位误差实测 2.3–6.7 mm。
- **独立物理验收**：程序结束后额外保持 0.8 秒物理步进，独立检查黄色方块抬升净空 ≥ 5 cm、掌指持续接触、叠放高度差与水平偏移 ≤ 3.2 cm、黄红持续接触、手完全撤离且无碰桌/自碰撞。
- **实测结果（`run-20261202T161322.439995Z-d57b0e2b`）**：
  - 模拟 Bag 初期失败模式的基线程序：开发 `0/2`（平均进度 `0.132`），留出 `0/3`（平均进度 `0.115`）。
  - 调用本机密钥环模型（`workbuddy-ai/deepseek-v4.1-flash`）执行 1 轮 Fix Loop 诊断与修订后：开发 **`2/2`**（平均进度 `0.984`，XY 偏移 0.51–0.90 cm），未见过的留出场景 **`3/3`**（平均进度 `0.981`，抬升 12.45–12.65 cm，叠高 5.15–5.17 cm，XY 偏移 0.57–1.21 cm，0 碰桌、0 自碰撞、0 IK 失败）。

复现命令（本机 Python 3.12 + Mesa CPU EGL）：

```bash
PYTHONPATH="$PWD/.venv/aspire-runtime/lib/python3.12/site-packages:$PWD/.venv/aspire-upstream/src:$PWD" \
  MUJOCO_GL=egl LIBGL_ALWAYS_SOFTWARE=1 \
  __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json \
  uv run --python 3.12 --with pillow --with secretstorage \
  python3 -m pipeline.aspire.cube_agent_loop \
  .venv/kuavo-assets/xml/biped_s45.xml --hand .venv/kuavo-hand-s49/xml/biped_s49.xml \
  --mode fix_loop --max-rounds 3
```

运行记录和关键帧汇总图（`summary-grid.jpg`）已接入本地训练台 [ASPIRE 工作台](http://127.0.0.1:8765/#aspire)（模式 `cube_loop`）。

### 离线手部通道治理、6↔10 关节映射与真机安全执行桥（2026-12-03）

- **历史 Bag 一致性核对**：离线比对 2026-11-12（抓瓶）与 2026-12-02（叠方块）两份真实 Bag，结合 [capture_ik.py](../../pipeline/operate/kuavo_quest_head/capture_ik.py#L51-L52) 的左右手指令互换补丁，确认该台设备长期存在腕相机与灵巧手通道同时左右互换。
- **可追溯 `hand_profile`**：在 [bag_episode.py](../../pipeline/convert/bag_episode.py)、[episodes.py](../../web/episodes.py)、[export_dataset.py](../../pipeline/convert/export_dataset.py) 及训练台导入页新增 `hand_profile`（`standard` / `swapped_hands`），与 `camera_profile` 一并计入版本化索引键和导出元数据 `meta/kuavo_source.json`，历史无标记索引兼容默认 `standard`。
- **强脑手 6↔10 映射**：新增 [qiangnao_mapping.py](../../pipeline/aspire/qiangnao_mapping.py)，提供 6 路真机语义（`0–100`）↔ v49 仿真 10 关节（弧度）双向换算及物理/ROS 通道互转，并已接入 [kuavo_cube_env.py](../../pipeline/aspire/kuavo_cube_env.py) 复测小方块叠放 5/5 场景全部通过（`calibrated_on_hardware=False`，真机开机后再做单指低幅标定）。
- **真机安全执行桥（离线替身版）**：新增 [kuavo_real_bridge.py](../../pipeline/aspire/kuavo_real_bridge.py) 与 [test_real_bridge.py](../../pipeline/aspire/test_real_bridge.py)，默认 `allow_physical_motion=False` 只读互锁，内置单流新鲜度与 RGB-D 同步闸门、电机故障码拦截、急停检查、多步轨迹中途过期立即丢弃剩余航点、14 轴关节限幅与单步跳变限速、以及 `swapped_hands` 物理路由。当前验收范围为离线替身测试与本机 MuJoCo；实机开机后的单指标定、ROS1 实时传输接入与人工关卡空跑仍待现场验收。

### 双臂「方块入盒」仿真环境与 ASPIRE 智能体闭环（2026-12-09）

基于 2026-12-07 实机清洗数据集（`kuravo_bags/clean/20261207-put-foam-block-in-box/`，19 段 `put the foam block in the box`：左 10 段 + 右 9 段，复核通过 17 段，失败模式 B5 右臂抬升不足撞倒纸盒、C1 左臂偏高/偏心落盒后），新增 [kuavo_box_env.py](../../pipeline/aspire/kuavo_box_env.py)、[box_agent_loop.py](../../pipeline/aspire/box_agent_loop.py) 与 [test_box_env.py](../../pipeline/aspire/test_box_env.py)：

- **双臂 MuJoCo 仿真场景**：固定底座 Kuavo v45 + v49 **左右双手**（14 轴双臂 + 20 轴双灵巧手 + `l_grasp_tcp` / `r_grasp_tcp`，均接入强脑手 6↔10 映射）。桌面中央放置 5 片几何体构成的**自由刚体开放式纸盒**（`freejoint`，17.6×17.6×12.8 cm，撞壁会真实倾倒/移位以复现 B5 失败），左右摆位点放置 5.6 cm 橙色泡棉方块；划分 4 个开发场景（左 2 + 右 2）与 4 个独立留出场景（左 2 + 右 2，含不同头角与摆位偏移）。
- **公开工具与独立验收**：仅暴露头部 RGB-D 感知（`"orange foam block"` 与 `"cardboard box"`，实测定位误差约 0–3 mm）及 `arm="left"|"right"` 双臂运动/手部原语；独立物理验收在程序结束后保持 0.8 s，逐项检查同侧臂选择、夹持稳定、越过盒沿净空、方块落入盒内局部空间、纸盒直立未推偏（倾角 ≤ 15°、移位 ≤ 5.5 cm）、松手撤离及零碰撞，并给出 B5/C1 类型诊断反馈。
- **实测闭环结果（`run-20261209T102717.019740Z-b9dc7a0d`）**：
  - 模拟单臂写死 + B5 低抬升 + C1 偏心释放的基线程序：开发 `0/4`（平均进度 `0.2619`），留出 `0/4`（平均进度 `0.1758`）。
  - 调用本机密钥环模型（`workbuddy-ai/deepseek-v4.1-flash`）执行 1 轮 Fix Loop 诊断与修订后：开发 **`4/4`**（平均进度 `0.9850`），未见过的留出场景 **`4/4`**（平均进度 `0.9878`，最大离桌抬升 21.5–21.7 cm、纸盒倾角 0.00°–0.01°、0 次撞盒壁、0 自碰撞）。

复现命令：

```bash
PYTHONPATH="$PWD/.venv/aspire-runtime/lib/python3.12/site-packages:$PWD/.venv/aspire-upstream/src:$PWD" \
  MUJOCO_GL=egl LIBGL_ALWAYS_SOFTWARE=1 \
  __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json \
  uv run --python 3.12 --no-project --with numpy --with imageio --with scipy --with pillow --with secretstorage \
  python3 -m pipeline.aspire.box_agent_loop \
  .venv/kuavo-assets/xml/biped_s45.xml --hand .venv/kuavo-hand-s49/xml/biped_s49.xml \
  --mode fix_loop --max-rounds 3
```

运行证据与留出场景关键帧拼图（`summary-grid.jpg`）已接入本地训练台 [ASPIRE 工作台](http://127.0.0.1:8765/#aspire)（模式 `box_loop`）。

### 纯 ASPIRE 代码即策略深化：多代自进化、Cosmos-Reason2-2B 真实画面感知与真机 Dry-Run（2026-12-09）

沿「先跑明白纯 ASPIRE 代码即策略，再按需做数据蒸馏/混训」路线，补齐仿真压测、开放词汇真机感知与统一真机适配层：

1. **多代困难场景进化与 20 场景随机压力测试**：
   - 在 [kuavo_box_env.py](../../pipeline/aspire/kuavo_box_env.py) 新增 6 场景困难基准 `hard_eval`（旋转泡棉方块、变高/偏置纸盒、蓝绿干扰物、不同头角及浅俯角滑脱边界）、随机采样器 `sample_randomized_case()`、3 路仿真相机 15 Hz 轨迹录制与综合 `fitness_score`，并新增 20 场景压测脚本 [stress_test_box.py](../../pipeline/aspire/stress_test_box.py)。
   - **第 2 代困难进化（`run-20261209T141330.458702Z-b9214638`）**：基线 `0/4`（fitness `0.0566`）→ Gen 1 `4/4`（`1.0457` / `1.0498`）→ Gen 2 `model_r2_2` **`4/4`**（fitness **`1.0531`**），留出集 **`4/4`**（`1.0469`）；但在 20 场景随机压测中为 **`18/20`（90.0%）**，暴露了浅俯角（`seed=104`/`109`）抓握滑脱问题。
   - **第 3 代定向进化（`run-20261209T144010.258865Z-a67a0c84`）**：将浅俯角滑脱边界加入 `hard_eval` 后，大模型在 `model_r2_1` 自主演化出**抓取后视觉复检 + 滑脱重定位多偏航重试（`yaw_retry`）**策略，扩展 6 场景 `hard_eval` 从 `5/6` 升至 **`6/6（100%）`**（fitness `1.0391`），留出集 **`4/4（100%）`**，20 场景随机压测提升至 **`19/20`（95.0%，左 `9/10`、右 `10/10`，平均 fitness `1.0204`，最大盒倾角 `0.03°`，0 撞壁）**。
2. **`5090-2` 上 `Cosmos-Reason2-2B` 开放词汇真机感知实测**：
   - 新增 [vlm_perception_server.py](../../pipeline/aspire/vlm_perception_server.py) 与 [real_perception.py](../../pipeline/aspire/real_perception.py)（RealSense RGB-D 掩码反投影、Kuavo 头部 FK/手眼外参、可插拔颜色/HTTP 开放词汇分割器）。
   - 复用 `5090-2` 已有只读权重 `~/lzx/GR00T/models/Cosmos-Reason2-2B`（工作输出隔离在 `/data/ljy/kuavo_vla/`），对全部 **19 段真实 2026-12-07 Kuavo 头部相机帧（A1–A6、B1–B6、C1–C7）**做零样本定位实测：在背景红椅、与纸盒同色的瓦楞纸桌面及机械手半遮挡下，橙色泡棉方块与中央纸盒定位均达 **`19/19（100%）`**，由此推导的左右臂 **`19/19（100%）`** 与真实记录一致（平均定位耗时 3.78 s/次，模型加载 1.39 s）。同时确认 2B 模型零样本问答验收偏乐观（漏判 B5/C1 两段细微失败），后续真机验收以几何核验为主、VLM 负责开放词汇目标定位。
3. **统一真机 ASPIRE 适配层与 19 段真实画面只读 Dry-Run**：
   - 在 [kuavo_real_bridge.py](../../pipeline/aspire/kuavo_real_bridge.py) 补齐默认只读互锁（`read_only=True`）的 `ROS1KuavoTransport`；新增 [kuavo_real_aspire.py](../../pipeline/aspire/kuavo_real_aspire.py)，将与仿真完全同构的 `ToolRegistry` 接到 `RealScenePerception` + Kuavo v45 多初值有界 IK + `KuavoRealBridge`。
   - 将仿真进化出的 `selected_program.py` **不改一行代码**在全部 19 段真实画面 + `Cosmos-Reason2-2B` 检测框上执行离线 Dry-Run：**`19/19`** `program_ok=True`、**`19/19`** 选臂正确、每段规划 `92–158` 步关节限幅与单步限速航点、且 **`19/19`** 被 `safety_interlock` 拦截（`command_publish_count == 0`，零物理运动）。
4. **6 维逐指灵巧手原语开放（仿真与真机适配层对齐）**：
   - 在 [qiangnao_mapping.py](../../pipeline/aspire/qiangnao_mapping.py) 新增 `coerce_qiangnao_6()`（支持 6 维列表或按手指名传字典）及 `pinch`（拇指+食指精细捏取）、`flat_spread`（五指展平）手型预设；
   - 在 [kuavo_box_env.py](../../pipeline/aspire/kuavo_box_env.py)、[kuavo_real_aspire.py](../../pipeline/aspire/kuavo_real_aspire.py) 和 [box_agent_loop.py](../../pipeline/aspire/box_agent_loop.py) 同步注册并暴露 `set_hand_fingers(fingers_6, arm=...)`、`set_hand_preset(preset, open_level, arm=...)` 与 `get_hand_state(arm=...)`（通过 `ToolRegistry(shared_public_names=...)` 纳入白名单），并确保后续 `move_to_pose`/`go_home` 保持自定义 6 维手势不被 1D 夹爪覆盖，同时修正仿真自碰撞判定以允许同侧手内正常拇指对掌/捏合接触。
5. **仿真 GR00T v2.1 导出脚手架（预备，待纯 ASPIRE 跑明白后再混训）**：
   - 新增 [export_sim_lerobot.py](../../pipeline/aspire/export_sim_lerobot.py)（支持多进程批量 rollout 与 `validate_dataset()` 自检），已在单测中验证导出 2 回合通过校验，并校正了仿真双腕相机朝向；目前按计划暂不在 `5090-2` 启动 GR00T 混训。

### 实机上机联调第 1–3 步与 3D 桌面全连杆避碰护栏（2026-12-10）

- **第 1 步（纯只读感知核验）**：确认实机奥比中光头部深度话题为 `/head_camera/depth/image_raw`（`16UC1` mm，RGB-D 时间差 13.78 ms，有效深度 83.38%，`fx=367.10`）；发现线上 `/head_camera_calibrated_mount` 下俯角比真实相机少 `+45.74°`，新增 [real_perception.py](../../pipeline/aspire/real_perception.py) `align_camera_extrinsics_to_table_plane()` 用实时水平桌面深度法向量重力调平，在 `5090-2` `Cosmos-Reason2-2B`（抗橙色芬达易拉罐干扰）配合下准确测得实机桌面 `z = +0.183 m`、方块高 `4.9 cm`、纸盒高 `11.7 cm`。
- **第 2 步（强脑手低幅标定，只动手不动臂）**：分阶段低幅测试反馈误差 ≤ 1%、0 故障，肉眼实机确认 `hand_profile="swapped_hands"`。
- **第 3 步复盘与硬防护**：空桌试跑中暴露直接从垂臂 `start` 线性插值到低位 `ready` 会扫过桌沿的问题（现场手部无损，已关机停止试验）。已在 [kuavo_real_aspire.py](../../pipeline/aspire/kuavo_real_aspire.py) 强制增加 `TabletopSafetyZone` 四连杆（`tcp`/`wrist`/`forearm_mid`/`elbow`）逐中间步 3D 禁入区校验，并固化左右臂镜像的三段式「**先往后屈肘 (`tuck_back`) → 桌沿后方抬高越过桌面 (`lift_behind`) → 高位前伸 (`reach_high`)**」抬臂及逆序收臂过渡轨迹，单测已复现拦截原碰撞路径并验证新轨迹零违规。

当前验收限于本机 MuJoCo 仿真、实机第 1 步只读感知、第 2 步低幅手标定与离线全连杆避碰单测；新的三段式安全抬臂/收臂轨迹与第 4 步实机抓取待下次开机按人工关卡验证。
