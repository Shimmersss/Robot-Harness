# WORKLOG

## 2026-12-28 · 合并训练台 2.0 与 ASPIRE 3.0（Linux 工作站）

- 本地改动先备份并分两批提交，再合并 `main`（`a2c88e8`）。7 个文件有冲突，网页、存储和预览按 2.0 的新结构接入「自动采集」。
- 「自动采集」的导出改用 2.0 的选帧、来源记录和每段独立视频。原来多段共用一个视频文件，转 GR00T v2.1 时没有 2.0 的时间轴核对。模型标签、多任务句和不确定的结果照旧保留。
- **验证**：在独立副本里分组跑 pytest，自动采集 46 项、网页 60 项、数据 59 项、工作流 16 项、ASPIRE 124 项全部通过；部署与遥操组 121 项通过、1 项跳过、1 项失败。CI 基础组 125 项通过、1 项跳过。Node 单测 3 项通过。
  - 失败的是 `test_smolvla_server.py` 的 `test_local_protocol`，未合并的 `main` 在本机同样失败。用例只等 2 秒，本机首次加载更慢，在临时副本放宽后通过，仓库未改。
  - 12-07 的真实录制包导入后取 3 段、两种任务句，导出 v3 和 GR00T v2.1。9 个视频各 60 帧，首帧都从 0 秒开始，部署端能读取映射。中间缺帧的段会跳过并写明原因。
  - 浏览器核对 11 个页面能切换，「自动采集」列表和切段编辑正常。
- **未验证**：没有连接机器人。`real_code_policy.py` 同时含本地的桌高放宽和 2.0 的改动，只过了离线测试，首次上真机要低速并手持急停。H12 专项、自动采集的真机值守和真实模型判断都没有跑。

## 2026-12-27 · 修复 Linux 仿真检查的 EGL 依赖

- PR #13 与 #14 的基础、数据检查均通过，仿真组在收集测试时因 PyOpenGL 无法加载 EGL 退出。为 Ubuntu 仿真作业显式安装 `libegl1` 和 `libgl1`，保留 Mesa 软件驱动和原有测试范围，补充[本地复现步骤](docs/离线测试.md#按依赖分组)。
- 本地核对工作流解析、运行库安装命令、测试范围与差异格式。Linux 实际渲染和测试以 GitHub Actions 复跑结果为准。未修改机器人控制或门禁，未连接机器人或训练机。

## 2026-12-27 · ASPIRE 3.0 提交前检查

- 训练台 2.0 的 PR #13 尚未合并，按其分支头 `be6b089` 核对 ASPIRE 3.0 的 37 个文件。检查新增文本、文件类型和启动脚本执行权限。实验数据、技能数据库、模拟相机帧、截图及本机连接配置均未纳入提交。
- 提交前在独立临时目录重跑视觉闭环与策略进化 12 项测试，另跑 3 项 Node 单测，均通过。脚本语法、离线模块 Ruff 与暂存差异检查通过。完整回归结果见下方记录。Mac 渲染器仍提示深度精度限制。本次未连接机器人或训练机，未新增机器人门禁。

## 2026-12-27 · ASPIRE 3.0 方块入盒离线实验

- **入口与范围**　新增 [ASPIRE离线实验.command](ASPIRE离线实验.command) 与[实验手册](docs/ASPIRE-3.0.md)。训练台「自主任务」可打开相同页面。独立入口只使用本机环回服务。验证了从其他目录启动、网页地址传递、桌面与窄屏操作、明暗主题、同组切换、失败定位和报告读回。启动脚本的浏览器打开请求在测试中捕获地址，页面用本机 Chrome 验收。
- **视觉与恢复**　从头部 RGB-D 估计方块与盒口，预抓纠偏，空抓、搬运掉落或落盒外后撤离重抓。原环境在回合末做物理验收。固定 14 场景 × 四种条件共 56 对，单次首帧策略通过 13 对，闭环最多两次通过 54 对。两遍 112 回合的成败、尝试次数、诊断事件和分数一致。两条未恢复的右侧场景单独开放第三次尝试后通过，未计入 54 对。另有一条成功但擦碰盒壁。详见[固定场景说明](docs/ASPIRE-视觉闭环.md#固定场景结果)。
- **随机对照**　种子 42、43 左右摆位与四种条件，首帧 4/16，闭环 14/16。仅取首帧偏移并限制双方都只试一次，0/4 → 3/4，允许重试时闭环为 4/4。本机保留的 88 个对照回合共 726 帧重算一致，含重复实验，不作为独立样本累加。
- **技能与进化**　SQLite 版本检索、去重、固定、回退及参数复用已串联。未发现可直接导入的既有本地 ASPIRE 旧记录，旧结构导入用临时样例验证。两代十参数搜索在首次留出评测前冻结候选。默认起点留出 26/26 → 26/26，均分 1.05367 → 1.05574，总尝试 29 → 30。人为偏移起点 0/26 → 26/26。两组分别用两个训练场景，扩大后的留出组各包含小试两个场景。独立目录复跑合计 120 回合，逐条核对轨迹、动作、事件、验收与选优结果一致。没有训练模型权重或自动部署。
- **回归与审查**　首轮全量回归发现作业刚完成时进程锁尚未释放，已修复终态交接并验证停止、续跑、跨回合错配和损坏处理。最终隔离项目副本 360 项 pytest、187 个子测试通过，无跳过。3 项 Node 单测和 5 组 Chrome 回归通过，含从空库发起真实 MuJoCo 实验、损坏技能库与回合后的网页恢复。检查新增文件、脚本语法、静态资源、链接与改动范围。实验、原始帧及本机验收证据保留在已忽略的 `runs/aspire/v3/`。
- **未验证项**　145 条 NumPy 矩阵运算与 torchvision 弃用警告仍在。Mac 图形后端提示缺少 `ARB_clip_control`，深度精度可能受限。窄屏由 Chrome 视口验证。未连接真机、共享训练机、在线模型或训练 GPU，未增加机器人门禁，未验证现场效果、真实衣物、实体手机或 Linux 渲染器。独立 ROS 与 H12 环境未重跑。

## 2026-12-27 · 训练台 2.0 提交前检查

- 对照主分支 `05bbc30` 核对 97 个文件的改动，范围为训练管线、网页训练台、自动化测试与文档。检查新增内容和文件类型，未纳入本机连接配置、私密凭据、录制、数据集、训练输出或截图。
- 重跑 7 项隔离预览测试和 3 项 Node 单元测试，检查 18 个网页脚本及 2 个测试脚本语法，暂存差异检查通过。完整离线和浏览器测试结果见下方记录。提交前未连接机器人或训练机，托管测试以 PR 检查结果为准。

## 2026-12-27 · 训练台 2.0 前端重构

- **工作台**　10 个页面统一导航、控件、浅色和深色主题。首页把 Kuavo 三维视图与任务草稿并排展示，提供近景、全身、重置和单路相机入口。工程模型的展示面罩和深色饰件只用于首页。区分实时、参考与示例姿态。补上五组流程选点、复核统计、最近活动和跨页查找，查找只提供导航。操作见[工作台说明](web/README.md#工作台)。
- **设备、任务与工作流**　整理连接状态、相机放大、关节通道、任务工作区和节点画布。支持搜索和定位节点、收起两侧面板、触摸操作及自适应排版。对照检查动作入口、确认和审批，未新增机器人门禁。首页长按任务检查快捷键时，键盘重复事件不会连带触发预演。
- **录制、训练与实验室**　录制可从手臂和手指变化波形定位帧，导出页展示转换过程。数据集增加规模统计、格式筛选和排序，训练页显示显存及样本量估算，任务页可交互读取损失曲线。实验室支持对照保持基线、切换检查点、联动逐帧图与双臂叠影。隔离预览提供 4 个内置工作流、3 份合成评测和示例显存。
- **离线验收**　在独立项目副本复用既有 Python 环境，附带一条离线姿态测试记录。pytest 318 项及 164 个子测试通过，无跳过。Node 3 项单测与 4 组 [Chrome 隔离回归](docs/离线测试.md#浏览器交互回归)通过，覆盖示例、离线、空库、10 个页面和 320、390、768、1160、1440 像素宽度。验证了主题与草稿保留、键盘查找、跳转、相机映射与放大、波形、显存、损失和实验逐帧图。检查正式服务静态资源与源码一致。脚本语法和 `git diff --check` 通过。示例截图与测试摘要仅留在本机 `runs/frontend-v2-20261227/`。
- **边界**　保留 145 条 NumPy 矩阵运算和 torchvision 弃用警告，MuJoCo 另提示 Mac 图形后端深度精度限制。移动端用 Chrome 视口检查，未在实体手机上验收。未连接机器人、共享训练机或在线模型，未启动实际训练、采集或运动。未重跑独立 ROS 1 的 H12 专项。示例关节、显存和合成评测不代表真机或模型实测。

## 2026-12-27 · 训练台 2.0 离线升级

- [使用与验收](docs/训练台2.0.md)覆盖侧栏「实验室」的模型对比、双臂轨迹、补采地图、实验划分和试验复核。保留 Mac 双击入口和历史路径。后端拆出存储、模板与任务、进程监督、文件摘要和实验接口。前端拆分控制台、数据集、训练、任务与 ASPIRE 记录展示，正式服务与隔离预览共用静态资源表。
- [录制与导出](docs/录制复核与批量导出.md)共用 15 Hz 选帧。新增起点、缺口、复用、三路关键帧质量和抓放阶段候选，支持人工修正、切片单独复核、多段预检、断点续传、原包溯源及映射核对。补采进度按 H-train 54 条、H-eval 10 条、A-set 18 次分别统计。未执行补采。
- [实验清单与评测](pipeline/eval/README.md)支持网页生成留出训练子集、按保留帧重算统计、关联来源与训练和评测参数。修复同名目标清理、缺号、跨示范切窗和无效误差问题。旧训练可显式提供数据集。增加 SmolVLA 本机服务及 16、26 维适配，手臂返回绝对目标角。
- [工作流离线复盘](docs/工作流离线复盘.md)从历史输入新建预演，对比策略、指标与图像。统一策略解析和编译，修复重试耗尽、单步上下文、按运行编号停止、模型配置并发保存及毫秒编号碰撞。未接入工作流真机执行和自动重标定。
- 训练任务在同一输出目录串行排队，独立进程记录退出结果和数据集内容，停止请求交给原执行者。同步使用远端实际配置的目录，先核对内容并展示同名差异。人工试验记录保留修改前版本，区分回放、局部、开跑前检查与完整尝试，按场景和标定核对配对，按首次失败阶段给出复核建议。没有自动晋升模型。
- **本地历史数据**　31 条录制索引中，12 月 7 日清单的 19 段全部对应。人工成功 17 段，B5、C1 失败，B4、C6 取样有缺口，最终 15 段。旧索引手部默认值与当时的物理映射不同，提示复核，未改写历史数据。12 份报告、257 条轨迹都已回读，180 个窗口有预测，77 条没有逐帧预测。V0 留出 B2、C5 与训练片段同源。两组仅手臂日志未计作完整尝试。
- **验证**　隔离副本中 Mac Python 测试 316 项通过，另 164 个子测试通过，无跳过。Node 3 项通过。140 帧合成录包完成导入、三路视频编码、转换、状态和动作映射与清单联检。真实历史数据的两段共 52 帧经 v3 和 GR00T v2.1 回读，核对视频时标。左右训练子集分别为 8 条 2,317 帧、5 条 1,566 帧。Chrome 桌面、390 像素窄屏验证评测回放、地图、清单、复核、自检和停止，另测工作流、批量导出及 ASPIRE 历史。独立进程实测网页服务两次重启、排队、单项取消与退出码。同步测试用同机进程替代 SSH 通道。通过 Python 编译、脚本语法、改动文件 Ruff、文档链接和差异检查。
- **限制**　pytest 保留 145 条警告，包括 NumPy 矩阵运算和 torchvision 接口弃用。Mac 上单位矩阵乘法也能复现矩阵警告，不能据此认定所有输入都正确。MuJoCo 在 Mac 上报告深度精度限制。纯仓库副本缺可选官方产品图时首页沿用原缺图处理。H12 代码未改动，沿用本日升级前独立 ROS 1 的 15 项通过记录，未重跑。未运行托管 CI、Linux EGL、真实 SSH 同步、共享 GPU 训练或在线模型。本机没有 SmolVLA 权重，验证了真实历史帧输入映射和固定预测器 ZMQ 回环，未验证权重推理。未连接机器人或训练机，未新增机器人门禁。保留本机脱敏验证记录和实验室界面截图，不对外发布。

## 2026-12-27 · 大版本升级前的离线审查

- 基于 `05bbc30` 并行审查采集与导出、训练与部署、网页作业和 ASPIRE 工作流。新增[审查报告](docs/重构与升级审查-2026-12-27.md)和文档索引，列出 9 组问题、建议改法及验收条件。本次未修改运行代码、机器人门禁或项目入口。
- 读取两套历史 GR00T 数据的元数据与状态、动作列。15 条示范来自 3 个原包，留出 B2、C5 后 13 条训练示范中 6 条含完整伸臂。两条留出均与训练片段同源。用临时目录实际生成两个子集，均被网页校验器以缺少 `meta/stats.json` 拒绝。
- 核对四份历史评测摘要，各含 15 条。单取 B2、C5 两行，第 8,000 步操作臂误差分别为 0.02116、0.03338 rad。本次按 16 帧窗口重新计算保持首帧姿态基线，分别为 0.03604、0.04478 rad。模型结果来自旧记录，未重跑推理。
- 隔离样本复现留出脚本清除同名临时目录、缺腕图仍通过导入、导出映射缺字段、无效误差按零汇总、工作流丢失有效回复并在重试耗尽后报完成、停止状态和试跑编号异常。真实数据未改动。
- Mac 非 H12 测试 247 通过、1 失败，失败项为已有的模型配置毫秒编号碰撞。测试出现 135 条矩阵运算警告，未逐项归因。临时 Linux 容器补齐 ROS 1 和 H12 消息后断网运行，H12 测试 15 项通过。总计 262 通过、1 失败，无跳过。CI 所选 71 项包含在内。148 个 Python 文件、9 个网页顶层 JS 文件语法检查通过。
- **未验证**：未连接机器人或共享训练机，未运行在线模型、远端同步、GPU 训练、真机采集和动作。合成样本未用于推断现场效果。保留脱敏验证记录，清理本次临时容器、依赖和测试副本。

## 2026-12-25 · 18:05 训练台新增「自动采集」：模型判断起停，录完选模型切段打标签，生成 VLA 训练数据

- **原有录制脚本的评估**：`pipeline/record/record_episode.sh` 话题齐全，有互斥、磁盘保护和落盘校验，不控制机器人，继续作为底层录制器，本次没有改动。它缺三样：起停靠人工或固定时长；网页和控制台入口要求先连 Quest，录不了自主任务；后续导出只支持一包一条演示、一句任务。
- **新增** [`pipeline/collect/`](pipeline/README.md) 和训练台「自动采集」页，用法见[自动录制与标注](docs/自动录制与标注.md)：
  - 自动录制：下位机一直录一小段缓冲。手臂一动就把三路画面和关节动作交给所选模型，由它判断开始和结束。判断慢时往前补到手臂动起来的时刻。模型连续出错或没有回音时，改按动作和静止起停。一个 bag 里可以有多次尝试，失败的同样保留。
  - 截取和标签：选模型后自动切段，先看全程，再逐段放大复核，最后贴到关节实际动起来和停下来的时刻。结果是草稿，人工核对确认后才能导出。
  - 生成数据：每段一条演示，导出 LeRobot v3，可同时生成 GR00T v2.1。可选成功或失败的段。来源、起止和标注模型写进 `meta/kuavo_source.json`。
- **改动的已有文件**：`export_dataset.py` 抽出重采样函数，原导出结果不变；`agent_api.py` 可按编号取模型配置，不改当前生效的配置；`web/server.py`、`index.html`、离线预览和 CI 清单加入新页面。相机时序文档里指向已删除命令行入口和文档的内容改为历史说明。README 里“自动录制后端没有接回”一条已更新。
- **验证（未连接机器人）**：
  - 新增 46 项离线测试，在最少依赖和导出依赖两种环境都通过。CI 清单里原有的测试 71 项通过、1 项跳过。
  - 12-07 的真实录制包（177 秒，6 次尝试）走后台导入，17 秒完成，原包没有改动。按 4 倍速重放真实关节数据，由**假模型**按人工标注回答，6 次尝试全部切出。这只证明起停流程正确，不代表真实模型判断得准。
  - 6 段（5 成功、1 失败）导出为 6 条演示、1650 帧，LeRobot v3 和 GR00T v2.1 的检查都通过，部署端能读取映射。中途停止不留半成品。
  - 页面在 1440 和 390 宽度下走通值守、切段、核对、确认、导出、停止。下位机连不上时会显示原因，30 秒后停止并提示检查「设备现场」。
  - 重启 8765 前确认没有实机、自主或训练任务，重启后新页面、接口和原有页面正常。
- **右腕相机时序（只读排查，17:20–17:26）**：现场报告右腕时间戳超前，当时没有复现。两腕图像时间戳比驱动到达早 4–8 ms，两腕互差约 2 ms，没有丢帧；四路配对 60 次成功 58 次。已知的旧故障是 12-19 物理右腕时间戳间歇快约 993 ms，重启后消失。没有改动机器人。新录制导入时，某一路快 50 ms 以上会在记录里提示；训练数据按收图时刻配对，不受影响。
- **未验证**：
  - 没有在真机上值守录制过，两个 bag 之间的空档时长没有实测。
  - 没有用真实模型判断过起停或切过段，准确度未知。只确认当前生效的模型在低思考档能看懂一张自绘测试图，用时约 3 秒。没有把任何现场画面发给外部模型。
  - 写这条记录时下位机连不上，没能核对它上面的 `record_episode.sh` 与仓库版本是否一致。

## 2026-12-25 · 16:25 新增开机/站立后默认低头 22° 守护服务并部署至下位机

- **改动（零侵入原厂代码与零点文件）**：
  - 新增 [kuavo_head_default_pose_daemon.py](pipeline/operate/kuavo_head_default_pose_daemon.py) 与一键安装脚本 [install_head_default_pose.sh](pipeline/operate/install_head_default_pose.sh)，在下位机注册开机自启 systemd 服务 `kuavo-head-default-pose.service`（`KillMode=control-group`、`Restart=always`），配置文件位于 `/etc/default/kuavo-head-default-pose`（默认 `DEFAULT_HEAD_YAW_DEG=0.0`、`DEFAULT_HEAD_PITCH_DEG=22.0`、`HEAD_SETTLE_SEC=2.0`、`HEAD_RAMP_SPEED_DPS=15.0`、`HEAD_MAX_TORQUE_NM=2.0`）。
  - 机制：外层按 `humanoid_sqp_mpc` PID 轻量守候，每检测到新控制器实例（冷开机、遥控器起立、智能体启动或左臂自动复零后重启），拉起短生命周期子进程订阅 `/sensors_data_raw`，确认机器人稳定站立（双膝 `35°~65°` 持续 2 秒）后以余弦缓入缓出平滑发布 `/robot_head_motion_data` 至 `(0°, +22°)`（全程监控 `joint_torque`，超 `2.0 N·m` 立即中止保护）。每个控制器生命周期仅触发一次，绝不干扰后续 ASPIRE 或 VR 控头；保持 `arms_zero.yaml` 为真实机械零点 `0°` 不变。
- **验证**：
  - 离线：新增 [test_head_default_pose.py](pipeline/operate/test_head_default_pose.py) 4 项单测通过（限幅、环境变量覆盖、余弦插值单调性、站立膝角判据）。
  - 下位机实测部署：`kuavo-head-default-pose.service` 为 `enabled` 且 `active (running)`（1 个常驻守候进程）；实机实时接入当前运行控制器（`/sensors_data_raw` 读取 `joint_q`/`joint_torque`），识别当前头姿 `[0.34°, 22.46°]` 已在目标 `[0.0°, 22.0°]` 容差 `±1.5°` 内，写入 `/run/kuavo_head_default_pose.json`（`state=already_at_target`, `moved=false`）后转入静默待命（零多余动作）。
- **未验证项**：本次未重启机器人或控制器，因此从 `0°` 冷启动自动平滑低头到 `+22°` 的动作路径将在下次冷开机/重站时首次实机触发验证。

## 2026-12-25 · 16:15 新白桌环境 6 点双臂手眼标定与 4-DoF 任意桌高求解升级

- **背景与实测**：经用户当场同意，启动下位机控制器并完成机器人站立（`stance`，`mpc_mode=15`，28 电机无故障）；左臂开机自动标零服务（`kuavo-left-arm-auto-zero.service`）自动核验通过（`L3/L5` 零漂为 `0` 圈，双臂自然垂臂对称误差 `< 1°`）。经 ROS `/robot_head_motion_data` 平滑低头至 `(yaw=0°, pitch=+22°)`（实测 `[0.29°, 22.39°]`，保持力矩 `[-0.050, -0.553] N·m`，无顶限位），使新纯白实验桌完整居中入镜后，完成 6 姿态双臂手眼采图（`cal_20261225_160241/round_01/bimanual_cal`）。
- **代码升级（解除旧纸箱高度硬编码）**：原 3-DoF 标定求解器与桌高保护强绑定旧纸箱参考桌高 `~0.135 m`（区间 `0.02 ~ 0.25 m`），导致面对更低白桌（实测约 `-0.056 m`）时被错误拉高相机 Z 并触发 3 项质检失败。本次修改 5 处代码，统一放宽合法桌高包络至 `[-0.25, +0.35] m`，并在未手动指定 `table_z_ref_m` 时自动启用 **4-DoF `(yaw, tx, ty, tz)` 联合求解**直接从双臂 2D 轮廓 + 前臂深度联合定出真实相机高度与桌高：
  - [handeye_calibration.py](pipeline/aspire/handeye_calibration.py)：新增自动 4-DoF 求解路径，`_resolve_reference_table_z` 不再强拉旧标定桌高；
  - [table_height.py](pipeline/aspire/table_height.py)、[real_code_policy.py](pipeline/aspire/real_code_policy.py)、[nodes.py](pipeline/workflow/nodes.py)、[aspire_real.py](web/aspire_real.py)：同步放宽桌高有效区间至 `[-0.25, +0.35] m`。
- **实机标定与只读桌高核验（已通过并启用）**：
  - 9/9 项质检全部通过（`passed=true`, `failures=[]`）：`camera_pos=[0.0846, -0.0277, 0.6900] m`，`yaw=+0.005°`、`roll=+0.002°`、`pitch_down=44.413°`，`table_z_base_m=-0.05576 m`（`34,429` 内点，`std=2.39 mm`，法向倾角 `0.00°`），手臂轮廓贴合 `0.11 px`，前臂深度一致性 `6.0 mm (n=48)`，留一稳定性 LOO 中位 `12.0 mm`，左右臂一致性 `34.7 mm`。
  - 目视核验 `candidate_proof.jpg` 与 `candidate_compare.jpg`：6 张标定图左右臂 FK 骨架线均贴合真实肘/腕/掌心位置。已自动备份旧外参并应用新标定至 `runs/aspire/calibration/head_camera_to_base_calibrated.json`。
  - 只读实拍复测（`capture_readonly_snapshot`）：`ok=true`、`motor_faults=[]`、`head_q=[0.0055, 0.392] rad`（与标定头姿偏差 `0.02°`）、实测白桌 `live_table_z_m=-0.04864 m`（`std=1.1 mm`，`6,121` 内点，与标定桌高差 `+7.1 mm`）。
- **离线验证与服务重载**：5 份修改文件 `py_compile` 通过；`pytest` 回归 4 组测试套件 **54 passed**（`test_real_agent_loop.py`、`test_calibration_stability.py`、`test_workflow_engine.py`、`test_aspire_snapshot.py`）。确认无运行任务后重启本地 8765 训练台，`GET /api/aspire/real/overview` 返回 200 且显示最新标定与桌高。
- **未验证项**：尚未在新白桌环境下执行一轮实际的 ASPIRE 抓取/放置闭环任务；本轮新标定对应头姿 `head=[0°, +22°]`，若下次重启控制器默认抬头 `0°`，需先低头至 `+22°` 再执行桌面任务。

## 2026-12-25 · 15:53 机器人头部双轴（Yaw `0x0D` / Pitch `0x0E`）硬限位标零并摆正

- **背景与实测诊断**：更换纯白背景板/白桌实验环境后，只读查看头部画面发现机器人头部明显歪斜且俯仰顶死；经用户当场授权，在控制器未启动状态下直接通过 RuiWo CAN（`SimpleSDK.RUIWOTools`）仅使能头部两电机（双臂与双腿全程未动）完成双侧机械硬限位探测：
  - **偏航 Yaw (`0x0D`，`negtive_address`)**：左/右机械硬限位实测 `[+3.36595, +4.88231] rad`（`[192.85°, 279.74°]`，总行程 `86.88°`，触发力矩 `-2.77 / +2.53 N·m`），机械正中 `4.12413 rad`，对应 `arms_zero[12]` 由 `-4.040779` 修正为 **`-4.12413 rad`**（修正 `-4.78°`）；
  - **俯仰 Pitch (`0x0E`)**：上/下机械硬限位实测 `[-0.31491, +0.77497] rad`（`[-18.04°, +44.40°]`，总行程 `62.45°`，与 URDF `±30°` 一致，触发力矩 `-2.31 / +2.38 N·m`），印证 12-19 实测低头 `+2.03°` 即顶死的原因系俯仰零点整体下漂约 **+3 圈（`+30°`）**；机械正中 `0.230031 rad`，对应 `arms_zero[13]` 由 `+0.739109` 修正为 **`+0.230031 rad`**（上调 `-29.17°`）。
- **验证与回中**：已自动备份原文件至下位机 `arms_zero.yaml.bak_20261225_pre_head_zero`（双臂 12 项零点 `0..11` 原样未动），并将头部摆正至机械正中 `(4.120, 0.230) rad` 后拍图核验：白板顶边与走廊门框完全水平居中；结束后已安全下使能并关闭 CAN 总线。
- **未验证项**：尚未启动站立控制器测试 ROS `/robot_head_motion_data` 指令下的站立头姿；头部零点更新后，原有 `head_camera_to_base_calibrated.json` 手眼外参需在站立后重新标定或核对桌高再用于 ASPIRE 抓取。

## 2026-12-25 · 采集状态页增加「佩戴方式」按钮，下位机已更新

- 「Kuavo 采集状态」页新增「戴头显」「不戴头显，只用手柄」两个按钮，[preview.py](pipeline/operate/h12/preview.py) 只保存选择。进入 VR 仍由 H12 `E中 F左 + B` 触发，[listener.py](pipeline/operate/h12/listener.py) 按选择传 `--headless` 或 `--usb`，原有站立、急停和路由检查不变，网页不能让机器人动。
- VR 运行中、正在进入 VR 或状态过期时不能切换。未校准时状态显示「等待 X+A 校准」，教程补充了不戴头显的步骤。[install.sh](pipeline/operate/h12/install.sh) 补上该模式需要的三个文件。
- 只读比对：下位机的 VR 脚本与手柄改动前的仓库版本一致，没有现场私改。`vendor_state.py` 和两个服务文件是 11-23 旧版，本次不涉及。
- **验证**：在下位机暂存目录 `~/kuavo_vla/stage-headless-20261225/` 用真实 ROS 环境运行，H12 测试 17 项（含新增 2 项）和手柄坐标系测试 17 项全部通过。本机用假状态在浏览器核对了未进入、等待校准、已校准、状态过期四种显示。
- **部署**：经用户同意，在 `initial`、无控制器和 VR 运行时更新了下位机 11 个文件，含不戴头显模式的全部脚本，SHA-256 与仓库一致。旧文件备份在 `~/kuavo_vla/headless-backup-20261225/`。重启 `kuavo-h12-capture` 和 `kuavo-h12-preview` 后均正常，现场页面已有按钮，两种方式来回切换成功，最后停在「戴头显」。原厂代码和服务未动。
- **未验证**：未用实体 H12 按键进入该模式，未连接头显，未核对手柄位置，更新后也未重新走一遍戴头显流程。机器人没有动作。

## 2026-12-25 · 重启 8765 训练台

- 确认没有实机、自主任务、训练或工作流任务在执行后，用原命令重启，下一条记录里的旧后端问题已消除。日志改写到 `runs/.platform/server.log`。
- 验证：首页、概览、工作流目录、自主任务概览、演示列表均返回 200，SAM2 服务在线。只生成命令文本核对：选「不戴头显」得到 `start-vr --headless`，默认仍为 `start-vr --usb`，没有执行。
- **未验证**：没有连接机器人。当时下位机脚本尚未部署 `--headless`，后续见上一条。

## 2026-12-25 · 手柄遥操模式与开源版主分支合并（Linux 工作站）

- 将不戴头显、只用手柄的遥操改动提交到 `feat/aspire-l2-cal-stream-20261218`，再合并 `origin/main` 的 13 个提交。冲突只有本文件，两边条目全部保留；逐行核对，手柄改动在合并后完整。未推送。
- 远端已停止跟踪 `machines.md`、官方手册副本和 `reference/kuavo-groot-deploy/`，合并会删除本机文件。合并前备份到 `runs/backup-premerge-20261225/`（不进 git），合并后放回原处，SHA-256 一致，均已被 `.gitignore` 忽略。
- **验证（离线）**：本机全部测试文件跑过一遍，除 H12 外均通过，`test_box_env.py` 有 1 项、起点检查与举臂脚本一组有 1 项跳过。H12 仍是 7 项失败、8 项通过，原因是本机缺 ROS 模块，与合并前相同。
- **注意**：8765 训练台自 12-21 起一直运行旧后端，但网页文件从磁盘读取，已显示「佩戴方式」。旧后端不识别该选项，选「不戴头显」仍会按戴头显模式进入 VR。重启训练台前不要使用。
- **未验证**：没有重启 8765，没有连接机器人，没有部署到下位机。手柄遥操的现场待确认项见下一条。

## 2026-12-24 · 13:13 新增不戴头显、只用手柄的遥操模式（离线完成，未部署）

- **原因**：摘下头显后接近传感器让它休眠，手柄数据中断。另外，对照原厂公开仓库 1.4.2 的源码（`monitor_quest3.py`、`ik_ros_uni.py` 的 SHA-256 与项目锁定值一致），IK 把手腕换算到 `Chest` 骨骼下，肩肘也取自头显推算的身体。头显放在支架上时这些骨骼不代表操作者，朝向可能相反，只保持唤醒不够。
- **改动**：
  - 新增 [headless_frame.py](pipeline/operate/kuavo_quest_head/headless_frame.py)：按住 X+A 时用双手位置定出正前方和胸口，之后只采信两只手掌，肩肘按臂长合成。未校准时不发布骨骼，不放行 X+A 和双扳机启动。数据中断 1 秒或突跳 30 厘米时校准作废。
  - [head_gesture.py](pipeline/operate/kuavo_quest_head/head_gesture.py) 接入上述处理，源码替换位置不唯一时报错退出。[session.sh](pipeline/operate/quest_usb_video/session.sh) 在该模式下保持头显唤醒，退出时恢复接近传感器。
  - [quest_session.sh](pipeline/operate/quest_session.sh) 增加 `start-vr --headless` 和只读的 `check-headless`；网页「现场操作」增加「佩戴方式」。戴头显的流程保持默认。
- **已验证（离线）**：新增测试 17 项通过，覆盖不同头显朝向和位置下的方向一致性、校准前不输出、跟随中退出、断流与突跳、替身 ROS 下的接管顺序、替身 adb 下的唤醒与恢复。补丁能套入同版本原厂接收器并通过编译，真实 protobuf 消息改写正常，Python 3.8 语法通过。用替身命令走通两个新命令和佩戴方式冲突的拦截。手柄震动和画面拼接 24 项、网页 17 项测试通过；H12 测试 15 项中 7 项因本机缺 ROS 和 cv2 模块报错。离线预览页核对了新选项、确认文字和提交参数。
- **未验证**：当时连不上下位机，没有部署，也没有接触头显和机器人。以下须现场确认：
  1. 头显在支架上时，乐聚 App 给出的手掌位置是否准确。它经过人体姿态推算，可能被拉偏，先用 `check-headless` 核对，不合格不得进入 VR。
  2. 唤醒命令在这台 Quest 3 的系统版本上是否有效，未佩戴时 App 是否持续发数据和收视频。
  3. 实机跟随的方向、幅度和手感。首次须吊挂、手持急停、慢速小幅动作。
- H12 遥控器的「进入 VR」仍为戴头显模式。运行中的 8765 训练台需重启后才显示新选项。

## 2026-12-24 · 修复新克隆仓库无法启动训练台

- 复现：全新克隆后只按 README 装 `web/requirements.txt`，`web/server.py` 因缺 Pillow 退出，后面还缺 SciPy、MuJoCo 和 `cap_harness`。原因是工作流模块在顶层导入了 ASPIRE 真机代码。
- 修复：这些导入改到用到的节点里。缺依赖时，工作流节点报出包名并指向 README；自主任务和标定缺上游代码或机器人模型时也给出同样提示。
- 新增 [requirements-aspire.txt](web/requirements-aspire.txt) 和 README「ASPIRE 可选依赖」，上游代码和乐聚模型固定到提交。
- 新增启动测试并加入 CI：屏蔽可选依赖后启动服务，读取首页、健康检查、工作流目录和 ASPIRE 概览。CI 改为只装 `web/requirements.txt` 和 pytest。
- 验证：全新克隆加轻量依赖能启动，CI 的测试 70 项通过、1 项跳过。可选安装命令在同一副本里完整跑通，约 40 秒；装完后 ASPIRE、工作流和启动测试共 46 项通过、1 项失败。
- 失败的是 `test_save_model_profile_copies_key_from_source`，改动前的代码同样失败：同一毫秒内新建两个模型配置会得到相同编号。本次未修。
- 公开的 v45、v49 模型与本机在用的各差一行，都是躯干质量，关节和连杆相同。
- **未验证**：没有连接机器人，没有用新装环境跑真机或大模型任务，没有在 Linux 上试安装。正在运行的 8765 服务没有动，重启后才用上新代码。

## 2026-12-24 · README 加入真机抓取图，重拍训练台截图

- 新增抓取动图和六阶段分步图，取自 12-07 右手示范 A4（遥操作，已复核为成功），图注写明不是自主抓取。画面裁剪后逐段抽查，没有人入镜。
- 用当前代码的临时副本重拍 9 个页面，新增工作流编排页。副本不带机器人和训练机连接配置，没有连接任何设备；没有动正在运行的 8765 服务。
- 录制页遮挡了人和快递标签，数据集页的本机路径换成占位说明。
- 本机没有 ASPIRE 真机运行的照片（在 Linux 工作站的 `runs/aspire/real_loop/`），README 暂缺 ASPIRE 抓取图。
- 发现：新克隆的仓库只装 `web/requirements.txt` 时训练台无法启动，缺 MuJoCo、SciPy 和 `.venv/aspire-upstream`（`cap_harness`）。本次未修。

## 2026-12-24 · README 补充 VLA 与 ASPIRE 两条路线

- README 新增「VLA 路线」和「ASPIRE 路线」两节，写明起点权重、动作格式、训练和真机结果、运行流程及未验证项；进展表更新到 12-24，并补上下一步。
- 更正 ASPIRE 成功次数：逐条核对本文件，有记录的成功是 5 次，左臂 3 次（12-10、12-11、12-16），右臂 2 次（12-11）。此前 README 和 12-23 补采计划条目写的 4 次漏了 1 次左臂。
- 5 次中只有 12-11 的左臂那次由大模型在线决策；没有找到大模型自写策略代码（L2）后真机成功的记录。
- 只改文档，未连接机器人，未重跑实验。

## 2026-12-23 · 合并并清理本机旧分支

- 逐行比对 `codex/quest-usb-teleop-console`、`feat/groot-n17-foam-box-20261211` 和开源清理前的备份分支：代码都已进入 `main`，部分后来被新版本替换。
- 补回 Quest 分支里唯一缺的工作记录（11-21 截图与上位机相机驱动重启）。旧截图未合入，原因写在该条里。
- 后两个分支与 `main` 的对应提交只差本机专用的 `machines.md`，其历史含机器登录信息，因此没有用 git 合并，避免随历史公开。
- 只改了工作记录，没有改代码，也没有连接机器人。

## 2026-12-23 · 补采前的三项程序准备（离线）

- 新增只读起点检查 [check_start_pose.py](pipeline/operate/check_start_pose.py)：在 Mac 上经 SSH 订阅关节、手指和故障码，与 `h02` 或 `vla-ready` 比较，合格并停稳才提示可以开录。缺数据、数据过期、故障码非零或没有头部基准时都不会通过。远端代码只订阅，不发布、不调用服务。
- ASPIRE 的 L1、L2 下位机执行器改为每拍同时发手臂和手指目标。用假 ROS 环境运行新旧两版：手臂指令和执行报告逐项相同，原有时刻的手指指令相同，手指指令最长间断 L2 由 13.10 秒降到 0.05 秒，L1 由 10.10 秒降到 0.05 秒。双臂标定执行器不用于录数据，未改。
- 网页不再显示「自动录制并验证入盒」，启动接口收到该选项会拒绝，不启动任务。自动录制没有接回，录制仍需单独启动。
- 新增 GitHub Actions 离线测试，只跑不需要机器人、ROS 和模型文件的部分。
- **未验证**：没有连接机器人。起点检查没读过真实反馈；持续重发手指目标对灵巧手夹持和发热的影响、真实录包的导出结果都要现场确认。当前运行的训练台需重启后才生效。

## 2026-12-23 · 方块入盒数据集补采计划

- 新增[补采计划](docs/方块入盒补采计划.md)：右手 54 条训练、10 条评测由人遥操作，ASPIRE 负责采前检查，另录 18 次自主抓取单独存放。计划只写了文档，**没有执行任何一步**，未连接机器人。
- 读代码时发现两处会影响采集的问题，均未修改：
  - 网页「自动录制并验证入盒」开关仍显示可用，但后端在 12-20 瘦身时已删除。启动接口不读取该选项，勾选后会按普通 L2 执行真机动作，不录制。
  - ASPIRE L2 执行器移动手臂时不发手指指令，导入程序会丢掉前后 0.1 秒内没有手指指令的帧。按 1 秒有指令、5 秒无指令的合成时间戳计算，90 帧只剩 16 帧。与 12-16 调研的合成结果一致，真实录包未核实。
- README 的 ASPIRE 成功记录补上 12-16 的左臂入盒，共 4 次。

## 2026-12-23 · 原有 GR00T 部署脚本移出仓库

- `reference/kuavo-groot-deploy/`（9 个文件，2026-11-10 从下位机复制，作者和许可未注明）停止跟踪并加入 `.gitignore`，本机副本保留，机器人上的原件未动。文档引用改为说明文字或本项目的对应代码。提交历史里仍有旧副本。
- `pipeline/deploy/groot/bench.py` 的长时间请求测试和 `pipeline/eval/groot_server_check.py` 原来导入其中的 `policy_client_lite.py`，改用协议相同的 `pipeline/deploy/groot/client.py`，请求超时仍为 15 秒和 30 秒。
- 验证：在没有 `reference/` 的干净目录里，两个工具用左手数据集的真实帧请求本机假推理服务，正常返回和服务端报错都按原方式处理；部署测试 40 项、服务检查测试 7 项通过。未连接训练机、Orin 或机器人。训练机上的同步副本需要更新后才会用到新代码。

## 2026-12-23 · 加入 Apache-2.0 许可证

- 按用户要求，根目录加入 Apache-2.0 官方原文（取自 apache.org，与 GitHub 提供的版本除首尾空行外一致），新增 [THIRD_PARTY.md](THIRD_PARTY.md) 登记不适用的第三方内容，README 增加许可证一节，`kuavo_quest_head/package.xml` 的许可由 Proprietary 改为 Apache-2.0。
- 许可未确认，已单独列出：`reference/kuavo-groot-deploy/`（从下位机复制，未注明作者）和 Quest 的 proto 定义（`hand_pose.proto` 按乐聚 App 还原）。
- 用户于 2026-12-23 确认其他贡献者都同意以 Apache-2.0 发布。

## 2026-12-23 · 合并 12-21 的 ASPIRE、工作流与新版训练台

- 合并 `feat/aspire-l2-cal-stream-20261218` 剩余 13 个提交：新版训练台界面、工作流编排、SAM2 与网格定位、7 自由度逆解和双臂同步、左臂自动复零服务误杀控制器的修复。冲突只有 WORKLOG、`web/README.md`、`web/index.html`，两边工作记录共 357 条全部保留。
- README 改正手眼标定状态：12-21 已重做并通过验收，之后未重测抓取。补充工作流目录、Linux 工作站和开机自动复零提示。`/kuavo/`（App 逆向材料）加入 `.gitignore`，该目录从未提交过。
- `codex/quest-usb-teleop-console` 的 3 个提交逐行核对过，代码、工作记录和按键文档均已在 main，不再合并。
- 验证：在只含跟踪文件的干净目录中，ASPIRE 真机逻辑、工作流、界面预览、举臂脚本和 GR00T 部署等 8 组测试通过。H12 测试 7 项仍因本机缺 ROS 失败。用离线预览打开了工作台、工作流、自主任务和录制页；正式服务的工作流目录接口可用。
- 未验证：未连接机器人。12-21 放宽的动作限制（腕部离桌下限 2 mm、速度上限 0.35 rad/s、取消跨中线限制）只有仿真结果，首次真机运行需低速并手持急停。

## 2026-12-23 · 项目规则改为开源

- 按用户要求，AGENTS.md 和计划书中的"私有仓库"规则改为按开源维护，写明密码、真实机器地址、数据、截图和第三方材料的处理要求。同步修改 README、`machines.example.md`、`.gitignore` 等处的说法。
- 只读清点：按常见密钥格式检索提交历史，未命中；历史文件名中没有 `.env`、私钥或录制包。检索不能证明完全没有敏感内容。
- 清点时未符合新规则的内容：`machines.md` 被跟踪，十余个文件含机器地址，根目录没有 LICENSE，官方手册副本未找到再分发许可且 `debugging.html` 疑似写有登录密码，Release `bag` 的录制包未检查画面。前两类和手册副本的处理见下一段。
- 清理：`machines.md` 和 `docs/kuavo-basic/official/`（20 个文件）停止跟踪并加入 `.gitignore`，本机文件保留。文档和工作记录中的现场地址、公网入口、端口、主机名和设备序列号换成占位说明，原值补记到本机 `machines.md`。58 处手册链接改为官方在线页面，15 页均返回 200，引用的锚点都存在。
- 代码：H12 示例配置的预览地址改为 `127.0.0.1`，新装后需手动填写才能在 H12 上打开；下位机现有配置不受影响。概览页在没有官方产品图时返回 404 并移除图片。测试数据改用保留地址和虚构端口。
- 保留：机器人内部网段 `192.168.26.x`、Quest USB 隧道地址 `10.0.0.2`，以及代码中含 `/home/c518`、`/home/chase` 的默认路径，改动会影响运行。
- 验证：按清理后的跟踪文件建立干净目录，网页首页和接口返回 200。ASPIRE 真机逻辑测试 30 项通过，`test_save_model_profile_copies_key_from_source` 单独重跑 5 次失败 2 次，原因是 `agent_api.py` 用毫秒时间戳生成配置 ID，同一毫秒会重复，与本次改动无关，未修；H12 测试 7 项仍因本机缺 ROS 失败，与清理前相同。未连接机器人，未在 H12 上验证。
- 未处理：提交历史仍含旧地址和手册副本，LICENSE 和 Release 录制包待用户决定。

## 2026-12-23 · 方块入盒分支合并到本地 main

- 合并 `feat/groot-n17-foam-box-20261211` 与远端 main（含 12-14 至 12-21 的 ASPIRE、H12 和左臂复零改动）。WORKLOG 按条目归并，两边新增 77 条和 40 条全部保留。`machines.md` 保留双方说明。
- `raise_arms_to_grasp.py` 同时保留 main 的任意位置回位、放回规划和本分支的 `vla-ready`、`h02` 姿态。`return-ready`、`return-and-lower` 没有这两个姿态的回位规划，改为在参数检查时拒绝。从这两个姿态执行 `lower` 改走 main 的规划，可能先经过 `clear_above` 中继点，该路径未做真机验证。
- 本机离线测试（以失败的假 ssh 隔离设备）：举臂脚本 14 项、GR00T 部署、ASPIRE 真机逻辑、相机时间和网页快照均通过，143 个 Python 文件语法检查通过。`test_box_env.py` 3 项因 macOS 无 EGL 失败；`test_camera_mapping.py` 2 项、`h12/test_capture.py` 7 项失败，合并前两个分支同样失败，原因为缺少录包或 ROS 模块。未连接机器人。

## 2026-12-23 · Kuavo-VLA-1.0 推理提速：单次 4.8 s 降到约 0.42 s

- 用户要求试编译加速，在 3090 上离线运行。测试期间他人任务同时占用显卡，利用率抽样 36–99%，以下提速后的耗时均为共用条件下的结果，原版 4.81 s 取自显卡空闲时的 bench-06。
- 瓶颈：剖析未编译的单次推理，约 5 s 中 4.1 s 是图像切块的一次 `torch.conv3d`（torch 2.9.0、bf16），10 步去噪合计约 0.75 s。权重和配置本来就用官方 fused 专家路径，与专家模块无关。
- 单次推理中位数（同一批官方 020 样本）：原版 4.81 s；`--compile` 0.405 s，首次 159 s；`--linear-patch` 0.857 s，首次 2.6 s；两者叠加 0.421 s，首次 40.5 s。叠加并未比单独编译更快，首次变短可能部分来自已有编译缓存，未区分。叠加时连续跑 020、023、左手、右手四组共 124 帧，换任务没有重新编译，首次之后最长 0.65 s。峰值显存 12.22 GB。
- `--linear-patch` 为 [bench_infer.py](pipeline/kuavo_vla/bench_infer.py) 新增选项，把核与步长相同的 Conv3d 换成等价线性层，上游代码未改；本机随机输入下最大差 3e-6。编译时设 `fallback_random`，与原版用同一串噪声，便于逐帧比较。
- 输出核对（叠加版对原版，同一噪声）：官方 020、023 臂平均差不到 0.001 rad，最大 0.032，手差超过 0.05 的不到 0.1%，个别单步最大 0.23。方块入盒臂平均差 0.003（左）、0.006（右）rad，最大 0.58，手最大约 1.0，少数帧对微小数值差异很敏感。各组平均误差变化不超过 0.007，结论不变。Ruff 通过。
- 结果 bench-08 至 10 和剖析日志在本机 `runs/kuavo-vla-3090/`，不进 git。测试进程已退出，显存已释放。
- 未验证：显卡空闲时的耗时、减少去噪步数、含图像传输的端到端延迟、在 Orin 上能否运行、闭环表现。

## 2026-12-23 · Kuavo-VLA-1.0 官方场景对照：官方任务能复现示范，方块入盒不能

- 目的：确认上一条的零样本结果是模型没学过本任务，还是测试流程有误。用户申请并获得 `LejuRobotics/LET-KUAVO-VLA-1.0-Dataset` 访问权限，要求用官方训练过的场景推理。全程离线，未连接机器人。
- 训练范围：该数据集 100 个任务的统计按帧数合并后，臂动作均值、标准差与权重自带归一化统计最大相差 0.007、0.003，总帧数 2,429 万对 2,447 万，判断权重用全部任务训练。其中 97 个任务末端名为 claw（两指夹爪），078、083、087 三个为 `qiangnao` 灵巧手，每手同为 1 维 0–1。手的具体型号是否与本机相同未核对。
- 样本：夹爪任务 020、023 和灵巧手任务 083、087，每任务只下第一个视频文件，8 条示范各取 4 帧，共 128 帧，10 Hz、16 维，关节顺序与本项目相同。
- 结果（5 秒手臂误差，模型 / 保持不动，rad；方向余弦中位）：020 为 0.034 / 0.132，+0.98；023 为 0.031 / 0.164，+0.99；083 为 0.039 / 0.257，+1.00；087 为 0.064 / 0.416，+0.99。优于不动的帧依次 31、32、28、31（各 32 帧）。同一程序重跑方块入盒：左手 0.240 / 0.095，+0.07，3/36 帧；右手 0.230 / 0.090，+0.26，0/24 帧，与 bench-05 接近；两次噪声不同时预测平均相差 0.08 rad。
- 结论：测试流程有效；灵巧手本身不是原因，差距来自本任务的场景、物体或姿态不在训练范围内，具体哪一项未区分。官方样本是训练数据，成绩不代表对新场景的泛化。
- 更正上一条：显卡空闲时单次推理仍为 4.81 s，利用率抽样 0–38%，进程单核占满，不是他人占用所致。原写的“专家模块逐个运行是瓶颈”有误，剖析结果见上一条记录。他人同时占用时为 5.3–5.6 s。
- 脚本：[make_samples.py](pipeline/kuavo_vla/make_samples.py) 支持每条示范落在不同视频文件和指定示范编号，用原左右手数据重新生成的样本与旧样本逐项相同；[analyze_bench.py](pipeline/kuavo_vla/analyze_bench.py) 改为按示范动作自动判断手臂，bench-05 数值不变。Ruff 通过。结果 bench-06、bench-07 和样本在本机 `runs/kuavo-vla-3090/`，不进 git。测试进程已退出，显存已释放。
- 未验证：`--compile` 加速、微调效果、24 GB 能否微调、官方未训练场景的表现、闭环表现。

## 2026-12-23 · Kuavo-VLA-1.0 在 3090 上跑通离线推理，零样本误差大于保持不动

- 用户同意占用 3090 后运行 `run_bench.sh`，全程离线，未连接机器人。bench-01 至 04 失败，bench-05 完成左手 36 帧、右手 24 帧，随机种子 0。结束后推理进程已退出，显存回到 2.25 GB，均为 `zxc` 的任务。
- 失败原因与处理，上游代码未改：01、02 为上游把语言模型和动作专家写死成 flash_attention_2，构造时检查安装；阅读代码确认推理的联合注意力走自带 eager 实现、视觉编码器用 sdpa，因此在 `bench_infer.py` 中跳过该检查。03 为发布 yaml 的 `joints`、`norm_type` 是字典，加载代码要求字符串，已在 3090 的 `lingbotvla_cli.yaml` 中转换，除此和 sdpa 外与发布 yaml 一致。04 为本项目脚本取错输出字段，改用 `action`（16 维，顺序同数据集）。
- 资源：权重加载 3.5 s（文件可能已在系统缓存），加载后显存 11.97 GB，推理峰值 12.16 GB，保留 12.51 GB。单次推理中位 4.91 s（左）、4.89 s（右），最大 5.49 s，10 步去噪、未编译。测试期间 `zxc` 的任务同时占用显卡，开始前利用率已达 90%，此耗时不代表 3090 空闲时的速度。
- 开环误差（5 秒 50 步，只算该组动作的手臂，基线为保持当前状态不动）：左臂 0.233 rad，基线 0.095；右臂 0.236 rad，基线 0.090。首步即有 0.148 rad，基线 0.029 和 0.024。整段臂误差优于基线的只有左 1/36 帧、右 0/24 帧。5 秒位移方向余弦中位 +0.17、+0.36，幅度约为示范的 2 倍。手开合左 0.281（基线 0.346）、右 0.414（基线 0.394）。
- 接线核对：14 个关节中 13 个的首步输出最接近对应关节的状态，首步对状态误差 0.135 rad，若只输出训练均值则为 0.419，未见关节错位。输入图像方向为正。状态有 16–18% 的关节值偏离发布统计均值 2 个标准差以上，最大 4.4，姿态与其训练数据差别较大，可能是误差来源之一，未证实。
- 结论：发布权重不经微调不适合本任务，不上真机。新增 [analyze_bench.py](pipeline/kuavo_vla/analyze_bench.py) 做基线对比，Ruff 通过。结果和样本在本机 `runs/kuavo-vla-3090/`，不进 git。
- 未验证：显卡空闲时的耗时、`--compile` 加速、其他随机种子、微调效果及 24 GB 能否微调、闭环表现。

## 2026-12-23 · Kuavo-VLA-1.0 改用 3090 测试，环境和权重就绪，未加载模型

- 选机：上午只读检查，4090（.167）空闲显存 7.2 GB、5090 空闲 9.4 GB，不够；另一台 4090（.220）空闲 21.4 GB，但他人任务利用率 99%。用户提供 3090（登录见 [machines.md](machines.md)），检查时空闲 24.2 GB、无任务，内存可用 88 GB。主机指纹由用户在 3090 上核对一致，公钥由用户自行安装。
- 环境：用户同意后在 3090 新建 `~/LZX/kuavo_vla/`，uv 0.11.17、Python 3.12.13、138 个依赖和缓存都在该目录内，未用 sudo。版本照搬 5090 上已通过导入检查的环境（torch 2.9.0+cu128、transformers 4.57.3 等）。从中科大镜像下载，安装时用 `--require-hashes` 按 PyPI 官方 SHA-256 校验，清单为该目录的 `requirements.lock`。
- 检查：驱动 535.230.02 下 torch 能识别 3090 并报告支持 bf16。屏蔽显卡并在测试进程内模拟显卡型号后，`bench_infer` 及推理代码全部导入成功，分词器可加载，左手 36 帧、右手 24 帧样本可读。
- 权重：固态两个分区均为 NTFS，macOS 只读挂载，未使用也未改动。改为从 Mac 直传，单连接约 1.3 MB/s，8 路分块并行约 5.8 MB/s，12.75 GB 约 37 分钟，无重试。三个分片在 Mac 上与 HuggingFace 记录的官方 SHA-256 一致，在 3090 上复核一致；代码、配置、样本等 351 个小文件同样一致。
- 新增 [run_bench.sh](pipeline/kuavo_vla/run_bench.sh)，放在 3090 项目目录根部运行，缓存和结果只写该目录。只做过语法检查，未运行。
- 未验证：模型加载、显存占用、推理耗时、开环误差、24 GB 显存能否微调。12:04 复查时 `zxc` 有 3 个任务共占约 1.6 GB、利用率 91%，空闲显存 22.1 GB。

## 2026-12-21 · 21:11 解除 Harness 人为任务限制：开放全 7-DoF 末端姿态、双臂同步运动与关节空间控制

- **核心升级（仅保留真实物理防撞护栏，移除全部任务特定硬限制）**：
  - [real_code_policy.py](pipeline/aspire/real_code_policy.py)：
    1. **升级为完整 7 自由度位姿逆解**：解除 `j6=j7=0` 锁死、`j5` 单侧区间限制与强制横掌朝下（`curl_nz=-0.98`）；`robot.move_to` 新增 `palm_mode`（`down` / `inward` 竖掌相对 / `up` 掌心朝上 / `outward` / `forward` / `free`）、任意 3D `palm_normal`、`finger_dir` 与 `use_wrist=True`；
    2. **新增双臂同步控制与直接关节控制**：`robot.move_both(...)`、`robot.set_hands(...)`、`robot.move_joints(arm, q7_rad)`、`robot.get_arm_q(arm)`、`robot.get_ee_pose(arm)`；
    3. **移除人为门限**：删除跨中线 `y=±0.06` 禁令、低位 Z 压实硬拦截、低空横向平推 `horiz_sweep > 8 cm` 拦截；工作区包络放宽至物理可达范围 `x∈[0.10, 0.80], y∈[-0.55, 0.55]`，步数上限提升至 `240`，速度范围放宽至 `0.06..0.35 rad/s`；仅保留真实 URDF 机械限位、右臂靠墙 `max|y|<=0.368 m` 与防穿桌底 `wrist_z >= guard_table_z + 2 mm`；
    4. 同步精简并更新 `CODE_AS_POLICIES_SYSTEM_PROMPT` API 说明（移除“下降必须全张”等单任务教条）。
  - [real_robot_runner.py](pipeline/aspire/real_robot_runner.py)：在 `REMOTE_EXECUTE_PROGRAM_SCRIPT` 与 `_estimate_exec_timeout_s` 中接入双臂同步插值 `move_both` 与双手同步 `hand_both`，速度上限同步放宽至 `0.35 rad/s`。
- **验证结果（离线 MuJoCo 验证，未中断用户正在运行的 8765 服务，零动机器人）**：
  - MuJoCo 实测验证双手竖掌抱盒（`left palm_n=[0,-1,0]`、`right palm_n=[0,+1,0]`）、同步抬起（`move_both`）、掌心朝上托举（`palm_n=[0,0,+1]`）、45° 自定义法向、直接手腕 `j6` 旋转（`move_joints`）及 16 cm 低空平推全部一次通过编译，**`max_ik_err = 0.00 mm`**；
  - 新增单测 `test_l2_full_7dof_bimanual_hug_and_wrist_control`，全量回归 `pytest` 验证通过；
  - **未验证项**：按用户要求暂未重启正在执行任务的 8765 工作台（待当前任务结束后重启即可生效），尚未上真机实跑 `move_both` / `palm_mode="inward"` 双手抱盒动作。

## 2026-12-21 · 20:54 修复开机左臂自动复零服务退出时 systemd 误杀控制器问题 + 清理僵尸 ROS 节点

- **根因定位（20:46–20:47 真机冷开机实录）**：
  - 本次冷开机自动复零本身精准工作：站稳后自动测得 `L3` 跳偏 `+3` 圈（实测 `-61.29°` vs `-90.0°`）、`L5` 正常（`0` 圈），自动将 `arms_zero[1]` 更新为 `+0.07602558 rad`（残差 `-1.29°`）并平滑重启控制器站立成功（`20:47:41` 进入 `stance`）；
  - 但由于 `kuavo-left-arm-auto-zero.service` 未声明 `KillMode=process`（默认 `KillMode=control-group`），脚本 `20:47:44` 正常退出时 systemd 顺手杀掉了同 cgroup 下新拉起的 `tmux` / `load_kuavo_real.launch`，在 `rosmaster` 留下 8 个僵尸节点导致遥控器无法再次拉起。
- **修复与清理（全程零动机器人）**：
  - 在 [install_left_arm_auto_zero.sh](pipeline/operate/install_left_arm_auto_zero.sh) 为服务增加 `KillMode=process`，并在 [kuavo_left_arm_auto_zero_daemon.py](pipeline/operate/kuavo_left_arm_auto_zero_daemon.py) 改用 `systemd-run --property=KillMode=process` 在独立 transient unit 中拉起重启后的控制器，已重新部署至下位机（`systemctl show` 核实 `KillMode=process`，保留 `/run/kuavo_left_arm_auto_zero.done` 本次不重复触发）；
  - 下位机执行 `rosnode cleanup` 清空全部 8 个僵尸节点，核实 `/joy_node/capture_state` 返回 `initial`；
  - 顺手修复 [web/workflow_api.py](web/workflow_api.py) 中 `robot_ssh.ssh_args` 调用名并完成 `py_compile`；
  - **未验证项**：尚未再做一次完整断电冷开机以实测修复后的 `KillMode=process` 自动重启保活效果。

## 2026-12-21 · 18:06 落地 Dify 风格具身工作流编排器（Embodied Workflow Studio Phase 1 + 2）

- **Phase 1：后端工作流引擎、13 类原子节点库与 4 套内置模板（[pipeline/workflow/](pipeline/workflow/)）**：
  - [schema.py](pipeline/workflow/schema.py)：实现 `workflow_v1` IR 静态校验、保留类型的 `{{node_id.field}}` / `{{sys.*}}` 变量插值解析，以及无 `eval` 的安全条件求值器；
  - [nodes.py](pipeline/workflow/nodes.py)：封装 13 类具身原子节点（`start`、`capture_rgbd`、`sam2_segment`、`mesh_icp`、`vlm_plan`、`vlm_judge`、`code_compile`、`human_gate`、`robot_execute`、`recalibrate`、`memory_reflect`、`if_else`、`loop_control`），支持大模型节点独立选择 API Profile / 模型 ID / Thinking Effort，以及任意真机执行节点共享 `dry_run` 与物理安全不变量；
  - [engine.py](pipeline/workflow/engine.py) & [store.py](pipeline/workflow/store.py)：实现 DAG + 受控回边调度、全局步数熔断器、`human_gate` 异步暂停/审批唤醒、单节点试跑（复用历史上下文）与每步实时落盘 `trace.json`；
  - [templates.py](pipeline/workflow/templates.py)：内置 4 套开箱模板（`标准 L2 自主抓放闭环`、`SAM2 + Mesh 精定位 → 人工确认 → 真机执行`、`双模型异构协作`、`纯离线感知调试流`）；
  - [web/workflow_api.py](web/workflow_api.py) & [web/server.py](web/server.py)：挂载 `/api/workflow/{catalog,get,save,delete,validate,run,test_node,run_status,resume_gate,stop,image}` REST 路由，并在 [web/preview_ui.py](web/preview_ui.py) 注册新前端静态资源。
- **Phase 2：零构建 Dify 风格可视化画布前端（[web/workflow.js](web/workflow.js)、[web/workflow-panel.css](web/workflow-panel.css)、[web/index.html](web/index.html)）**：
  - 在侧边栏新增独立「工作流编排」Tab，实现三栏 Studio 布局（左栏节点库与历史运行回放、中栏支持平移/缩放/拖放/SVG 贝塞尔连线/自动排版/实时节点状态高亮与人工审批浮窗的无限画布、右栏节点表单 + Dify 风格上游变量插入器 + 图文输出预览 +「仅试跑此节点」按钮）。
- **验证结果（零真机动作，全部实测通过）**：
  - **语法与全量回归单测**：`node --check web/workflow.js web/aspire.js`、`py_compile`、`pytest pipeline/workflow/test_workflow_engine.py web/test_preview_ui.py web/test_aspire_snapshot.py pipeline/aspire/test_real_agent_loop.py` 共 **`54 passed in 12.88s`**（涵盖 4 套模板校验、变量解析、回环重写、人工闸门暂停唤醒、无守卫死循环熔断、单节点试跑与预览页 HTML/SVG 完整性检查）；
  - **真实 RGB-D + 本机 TITAN X SAM2 端到端联调（8765 + 9102 在线）**：通过 `POST /api/workflow/run` 完整跑通内置模板 `tpl_offline_perception_debug`（读取今日 `web_20261221_172732_live/round_02` 真实 RGB-D）：
    - 5 个节点全部 `ok`：`start_1` → `cap_1`（`table_z=0.1364 m`）→ `sam_1`（本机 `sam2.1-hiera-base-plus`，`score=0.9509`，`1446 px`）→ `mesh_1`（`foam_cube_55mm`，`yaw=-84.3°`，`rmse=4.09 mm`，`inlier=0.995`，`360.5 ms`）→ `check_rmse`（`4.09 < 6.0 → true`）；
    - 验证 `POST /api/workflow/test_node` 复用 `seed_run_id` 单节点试跑通过，`/api/workflow/image` 返回 SAM2 掩码叠加图（`49985 bytes`）与 Mesh ICP 预览图（`54619 bytes`）均 `HTTP 200`；
  - **未验证项**：Phase 3 尚未在真机上以 `dry_run=false` 跑通「SAM2 + Mesh → 人工确认闸门 → 真机执行」闭环，也尚未在真实浏览器人工拖拽连线交互体验。

## 2026-12-21 · 17:52 升级 3D Mesh ICP（SE(2)+z + 多起点防局部极小）、修复中文网格乱码与补齐前端面板

- **1. 升级 [mesh_objects.py](pipeline/aspire/mesh_objects.py) ICP 与 [real_code_policy.py](pipeline/aspire/real_code_policy.py) 日志**：
  - 将支撑面高度由写死 `table_z_m` 升级为自适应 **`SE(2)+z`**：当观测顶面反推支撑高度与 `table_z_m` 偏差 `≤ 18 mm` 时贴合桌面 `table_z_m`，若物体放置在垫高盒/托盘上方（`> table_z_m + 18 mm`）则自动取实测支撑高度 `est_support_z = obs_top_z - mesh_h`，并在配准结果与 `locate_mesh` 日志中显式输出 `support_z_m`、`top_z_m`、`above_table_m`；
  - 将偏航粗搜由每 `30°` 单起点升级为 **`0..360°` 每 `15°`（24 候补）+ Top-4 多起点 Trimmed SE(2) ICP 精修**，消除对称立方体在 `45°` 附近的局部极小跳变。
- **2. 修复执行网格图中文方块乱码（`□□□□`）**：
  - 在 [real_robot_runner.py](pipeline/aspire/real_robot_runner.py) 新增 `_load_grid_font(size)`，优先加载系统已安装中文字体（`NotoSansCJK-Bold.ttc` / `NotoSansCJK-Regular.ttc` / `DroidSansFallbackFull.ttf` / `MiSans-Medium.ttf`），并加宽标签底条至 `440 px`。
- **3. 补齐新版前端 3D Mesh 资产库 & SAM2 状态面板**：
  - 在 [web/index.html](web/index.html) 的 `.task-advanced` 中新增折叠卡片「3D Mesh 资产库与 SAM2 分割服务」（`#aspire-mesh-sam-panel`），并在 [web/aspire.js](web/aspire.js) 接入 `renderMeshesAndSam` / `renderSamHealth`、`.obj/.stl/.ply` 导入/删除及本机/远端 SAM2 URL 配置与 `/healthz` 测活。
- **验证结果（全部实测通过，零动机器人）**：
  - **真机实图 `web_20261221_172732_live` 复测（本机 TITAN X `sam2.1-hiera-base-plus` + `foam_cube_55mm`）**：
    - Round 1：`yaw = -84.5°`，`rmse = 3.49 mm`，`inlier = 99.5%`，`grasp = [0.50695, 0.20748, 0.1567]`；
    - Round 2：`yaw = -84.2°`，`rmse = 3.41 mm`（原 `4.13 mm`），`inlier = 99.3%`，`grasp = [0.50611, 0.20679, 0.1567]`；Round 1/2 偏航跳变由 **`44.7°`** 降至 **`0.3°`**，抓取 XY 重复性 `< 0.9 mm`；
    - Round 3：`yaw = 8.3°`，`rmse = 4.49 mm`（原 `5.99 mm`），`inlier = 100.0%`（原 `97.8%`）；
  - **抬高托盘 `SE(2)+z` 仿真测试（`+102 mm` 垫高、`yaw = 127°`）**：解算 `support_z = 0.2367 m`（误差 `0.0 mm`）、`above_table_m = 0.102 m`、`yaw = 127.0°`（`mod 90°` 误差 `0.00°`）、`rmse = 0.02 mm`；
  - **中文网格渲染**：`_load_grid_font(14)` 命中 `NotoSansCJK-Bold.ttc`，合成测试图确认中文标签清晰无 `□□□□`；
  - **语法、单测与服务**：`node --check web/aspire.js`、`py_compile`、`pytest pipeline/aspire/test_real_agent_loop.py web/test_aspire_snapshot.py web/test_preview_ui.py` 共 **`48 passed in 14.62s`**；已重启 8765 训练台，`/`、`aspire.js` 返回 `HTTP 200`，`/api/aspire/real/overview` 返回 `meshes=['foam_cube_55mm']` 且 `sam.health.ok=True`（`354.2 MiB` VRAM）；
  - **未验证项**：尚未在真实浏览器人工点击上传新 Mesh 文件，也尚未在真机垫高托盘场景下实跑一轮抓放。

## 2026-12-21 · 17:12 本机 TITAN X 部署 SAM2.1-base-plus + 移植 3D Mesh ICP 感知与修复 top_z 日志歧义

- **本机 GPU 环境与 SAM2.1 部署**：
  - 新建独立环境 `.venv-sam2`（已加入 `.gitignore`），安装兼容 NVIDIA TITAN X（Pascal `sm_61`）的 `torch==2.5.1+cu124` + `transformers==4.57.6`，在 [sam_perception_service.py](pipeline/aspire/sam_perception_service.py) 中按显卡计算能力自动选最优精度（`sm_61` 自动用全速 FP32，Volta/Turing 用 FP16，Ampere+ 用 BF16），默认地址切为本机 `http://127.0.0.1:9102`，默认模型为 `facebook/sam2.1-hiera-base-plus`；
  - 已在本机 TITAN X 启动后台常驻服务 `http://127.0.0.1:9102`（`/healthz` 返回 `ok: true, vram_mb: 354.2`，整卡仍空闲 `9.47 GB` 显存，系统可用内存 `3.5 GiB`）。
- **移植 3D Mesh ICP 与 L2/Web 接入（零多余门限）**：
  - 从 `feat/aspire-mesh-sam-5090-2` 干净移植 [mesh_objects.py](pipeline/aspire/mesh_objects.py) 与 [sam_perception_service.py](pipeline/aspire/sam_perception_service.py)，并在 [real_code_policy.py](pipeline/aspire/real_code_policy.py) 新增 `robot.locate_mesh(mesh_id, u_1000, v_1000)` 与 `robot.segment_3d(u_1000, v_1000)` API；
  - 同时修复刚才 `web_20261221_164305_live` 暴露的大模型误读 `top_z` 问题：`snap_object` 日志改写为同时明确标注 `top_z_base`、`高于桌面 table_z +Δz` 与 `bottom_z_base`，并在 L2 系统提示词中明确说明画面中大纸箱顶面本身即为 `scene["table_z"]`；
  - 在 [web/aspire_real.py](web/aspire_real.py) 与 [web/server.py](web/server.py) 接入 Mesh 上传/删除与 SAM2 配置/测活接口，已重启本地 8765 工作台加载新后端。
- **真机实图实测与单测验证**：
  - 用今日 `web_20261221_164305_live/round_01/head_rgb.jpg` + `head_depth.npy`（左侧橙色泡棉方块）端到端实测本机 `sam2.1-hiera-base-plus` + `foam_cube_55mm` Mesh ICP：
    - SAM2 掩码置信度 **`0.9465`**，面积 **`1405 px`**，热推理耗时 **`220.9 ms`**；
    - 3D Mesh ICP 配准 **`fit_rmse = 3.42 mm`**、**`inlier_ratio = 1.0`（400/400 点贴合）**，输出抓取中心 **`[0.5268, 0.2346, 0.1567]`**（`table_z + 22 mm`）及精确偏航 **`yaw = 172.2°`**；
  - `pytest pipeline/aspire/test_real_agent_loop.py web/test_aspire_snapshot.py web/test_preview_ui.py` 共 **`48 passed in 13.44s`**；
  - **未验证项**：尚未基于新接入的本机 SAM2 + Mesh ICP 与修复后的 `top_z` 日志重新上真机跑完一轮左手抓取接力。

## 2026-12-21 · 16:30 合并 Codex 前端重构（`feat/workbench-ui-review-20261219`）并重启工作台

- 将独立前端分支 `feat/workbench-ui-review-20261219`（`b126867`，20 个纯 `web/` 文件：重构训练台导航、SVG 图标、`workbench.css` / `data-panel.css` / `live-panel.css` / `task-panel.css`、静态快照时序与桌高来源区分展示、采集复核队列）干净合并进当前主分支 `feat/aspire-l2-cal-stream-20261218`；代码文件零冲突，完全不引入旧的 `foam_collection` 或多余运动门限（界面已自动按 `capabilities.foam_collection` 降级隐藏）。
- **验证项**：全部 7 个前端 JS 文件 `node --check` 通过，`web/` Python 文件 `py_compile` 通过，`web.test_preview_ui` 与 `web.test_aspire_snapshot` 回归通过；重启本地 8765 工作台后验证 `/`、`/workbench.css`、`/workbench.js`、`/icons.svg`、`/api/aspire/real/overview` 均返回 `HTTP 200`。
- **未验证项**：尚未在真实浏览器人工点遍全部新版页面交互。

## 2026-12-21 · 16:23 修复 L2 沙盒互相矛盾的腕部离桌硬门限（解决抓方块 3 连退回）

- **问题根因（复盘 `runs/aspire/real_loop/web_20261221_160744_live`）**：
  - 本轮大模型编写的抓取策略本身完全合理（`GRASP_ABOVE=0.015~0.025`、纯垂直两段慢速下探、高空横移投放），却被 [real_code_policy.py](pipeline/aspire/real_code_policy.py) 内两处过死且自相矛盾的腕部离桌门限连续退回 3 次：
    1. `move_to` 硬拦 `wrist_z < guard_table_z + 18 mm`；
    2. `_validate_segment` 对包括纯垂直下探终点在内的整段轨迹都硬拦 `clearance < 30 mm`。
  - MuJoCo 实算显示：水平侧抓姿态下拇指在上、腕底在下，抓取 `z_abv=15 mm` 时 `wrist_z - table_z = +8.2 mm`，抓 5 cm 方块中心 `z_abv=25 mm` 时 `wrist_z - table_z = +13.0 mm`（甚至到方块顶面 `50 mm` 时也仅 `+25.5 mm`），原 `18 mm / 30 mm` 门限从几何上彻底封死了抓取 5 cm 方块的可能。
- **修复落点**：
  - 将 [real_code_policy.py](pipeline/aspire/real_code_policy.py) 中 `move_to` 腕部硬底线改为 `guard_table_z + 2 mm`（防止压穿桌面，同时放行 `15~25 mm` 正常抓取）；
  - 将 `_validate_segment` 拆分为「任意轨迹点腕部硬底线 `≥ 2 mm`」+「横向大跨度扫移（`horiz_sweep > 8 cm`）才要求腕部离桌 `≥ 22 mm`」，不再误杀纯垂直下探与垂直抬升。
- **验证结果**：
  - 离线复放 `web_20261221_160744_live/round_01` 原失败策略（`GRASP_ABOVE=0.025`）与 `GRASP_ABOVE=0.015` 均一次通过沙盒编译；
  - `pytest pipeline/aspire/test_real_agent_loop.py` 全部 `31 passed`；已重启本地 8765 工作台加载新代码。尚未再次上真机跑完抓放。

## 2026-12-21 · 16:06 双臂 6 点 3+3 手眼标定验收并启用（精度大幅提升）

- 经用户现场同意，通过本地工作台（`uv run` 完整 `mujoco/scipy/cv2` 运行时，`http://127.0.0.1:8765/#aspire`）完成新一轮双臂 6 点直腕高空手眼标定采图（`cal_20261221_160115/round_01`），左/右臂共 6 姿态全程零跟踪滞后、零故障一次通过。
- **3+3 解耦双臂联合解算质量报告（9/9 项全部 PASS，0 warning，0 failure）**：
  - 头部外参：`pos_in_base = [0.1286, -0.0211, 0.6787] m`，`pitch_down = 52.087°`，`yaw = 5.419°`，`roll = 0.631°`，`depth_scale = 1.0000`；
  - 手臂 2D 轮廓贴合度：**`0.04 px`**（较 12-18 的 `0.55 px` 提升 13×）；
  - 前臂深度一致性：**`5.4 mm`（`n=47`）**（较 12-18 的 `19.3 mm` 提升 3.6×）；
  - 留一姿态稳定性 (LOO)：**中位 `3.2 mm`（max `17.1 mm`）**（较 12-18 的 `22.6 mm` 提升 7×）；
  - 左/右臂独立解算一致性：**`25.9 mm`**（其中 `y` 向差仅 `1.1 mm`）；
  - 目视核验 `runs/aspire/calibration/candidate_proof.jpg` 与 `candidate_compare.jpg`：全部 6 帧的绿色前臂线、红腕点与青色掌心线均精准贴合实体双臂中心线。
- **启用后只读实测桌高复核**：`table_z_base_m = 0.1347 m`，实时实测 `live_table_z_m = 0.13508 m`，**桌高差由 `+14.4 mm` 收敛至 `+0.38 mm`（`inliers=41957`, `std=2.71 mm`）**。
- **未验证项**：尚未基于本次新外参启动新一轮 ASPIRE L2 真机抓取入盒实测。

## 2026-12-21 · 15:52 升级 H12 原厂状态机自动同步（解决站立后仍显示 initial）

- **问题根因**：当通过命令行/智能体直接启动 `load_kuavo_real.launch` 并调用 `/humanoid_controller/real_initial_start` 站立（绕过物理 H12 遥控器按键）时，`ocs2_h12pro_node` 内存中的 `robot_state_machine.state` 停留在 `initial`，导致 `/joy_node/capture_state`、`kuavo-h12-capture` 与预览界面在机器人站稳后仍显示 `H12 原厂=initial`。
- **修复落点（不改动 `~/kuavo-ros-opensource/` 原厂文件）**：
  - 升级 [vendor_state.py](pipeline/operate/h12/vendor_state.py)（通过原有只读绑定挂载 `/usr/local/lib/kuavo-h12/vendor_state.py` 生效）：
    1. 新增 `/joy_node/sync_state`（`std_srvs/Trigger`）按需同步接口与 **2 秒自动对账定时器**；
    2. 仅在无进行中遥控切换时（`not node._state_transition_executing`），根据实时 `nodelet_manager` 进程、`cali:=true` 参数、`/humanoid_mpc_observation` 活跃状态与 `/humanoid_get_current_gait_name` 步态结果，无副作用地通过 `machine.set_state(...)` 将原厂状态机自动同步至 `initial / calibrate / ready_stance / stance / walk / trot`（保留 `vr_remote_control` / `vmp_controller` 等特殊子状态不被覆盖）；
  - 在 [left_arm_zero_restore.py](pipeline/operate/left_arm_zero_restore.py) 与 [kuavo_left_arm_auto_zero_daemon.py](pipeline/operate/kuavo_left_arm_auto_zero_daemon.py) 的重启站立末尾同步调用 `/joy_node/sync_state` 并已重新部署至下位机。
- **实机验证结果（当前站立态零干扰）**：
  - 原地更新 `/usr/local/lib/kuavo-h12/vendor_state.py`（保持 bind-mount inode）并仅重载 `/joy_node`（不动 `rosmaster` 与站立控制器，双膝 `50.9° / 52.7°` 纹丝不动）；
  - 重载后 2 秒内自动完成状态同步：`15:51:40 H12 原厂=initial` → `15:51:42 H12 原厂=stance`；`/joy_node/capture_state` 与 `/joy_node/sync_state` 均返回 `success: True, message: "stance"`。
- **未验证项**：尚未实测在 `stance` 状态同步后用实体 H12 遥控器按键直接触发 `walk` / `stop`（但内部 `robot_state_machine.state` 已为 `stance`，与原厂遥控按键入口一致）。

## 2026-12-21 · 15:38 配置下位机「每次开机自动左臂硬限位复零」systemd 服务

- 应用户要求新增开机自动左臂复零守护脚本 [kuavo_left_arm_auto_zero_daemon.py](pipeline/operate/kuavo_left_arm_auto_zero_daemon.py) 与部署脚本 [install_left_arm_auto_zero.sh](pipeline/operate/install_left_arm_auto_zero.sh)，并已部署启用至下位机 `/etc/systemd/system/kuavo-left-arm-auto-zero.service`（不改动 `~/kuavo-ros-opensource/` 任何原厂代码）。
- **核心安全与触发机制**：
  - 每次冷开机仅自动执行 1 次（依赖内存盘标志 `/run/kuavo_left_arm_auto_zero.done`，断电自动清空、同次开机不重复、绝不死循环）；
  - 刚开机 `initial` 与准备态 `ready_stance` 下全程静默不动；严格等待 `/humanoid_mpc_observation` 活跃（已进入 `stance`）且双膝 `35°~65°`、双臂垂臂静止持续 `5 秒` 后才执行；
  - 仅对左臂 `L3, L5` 做原地慢速轻触机械硬限位检测（右臂静止不动）；若 0 圈误差则零重启直接完成；若检测到跳圈则自动备份并更新 `arms_zero.yaml` 中跳圈左臂项，先写 `.done` 标记，再按 `/etc/default/kuavo-left-arm-auto-zero` 的 `AUTO_RESTART_STAND=1` 自动重启控制器并重新站立生效。
- **已验证项**：`py_compile`、`bash -n`、下位机 `systemctl is-enabled`（`enabled`）与 `systemctl start` 触发保护标记安全退出（`code=exited, status=0/SUCCESS`，日志写入 `/tmp/kuavo_left_arm_auto_zero.log`）。
- **未验证项**：尚未实际断电冷重启整机走完一轮「断电开机 → 站立 → 守护自动触发复零」全链路（本次开机已预先写入 `/run/kuavo_left_arm_auto_zero.done` 避免重复动作，下次冷开机自动生效）。

## 2026-12-21 · 15:30 左臂单侧硬限位精准复零验收 & 封装一键复零脚本

- **问题根因（跨 2 天断电实测定位）**：
  - 经现场用户同意，以 `cali:=true cali_arm:=false` 核查并在站立态下对左臂 `L3 / L5 / L6 / L7` 执行仅左臂原地轻触机械硬限位探测（右臂全程静止不动、不碰右臂零点），比对原厂 `kuavo_v45/kuavo.json` 的 `arm_calibration_limits`（`L3: +90°`、`L5: ±90°`、`L6: +40°`、`L7: ±40°`）：
  - 实测确认**整台机器人跨 2 天断电唯一发生多圈编码器跳圈的只有 `L3`（`0x02`，36:1 减速比，`10.0°/圈`），精确跳变 `-4 圈（-40.0°）`**；
  - `L5`、`L6`、`L7`、右臂 `R2..R7` 与头部 `H1..H2` 全部 **0 圈漂移**，100% 保持 12-19 原厂标定值。
- **已验证结果**：
  - 备份原零点至 `/home/lab/.config/lejuconfig/arms_zero.yaml.bak_20261221_pre_left_v`，仅更新 `arms_zero.yaml` 第 2 项 `L3`（`0.2505585 → -0.4475732 rad`，精确 `-4` 电机整圈），其余 13 项与 12-19 原厂值一字未改；
  - 重启 `humanoid_robot` 控制器并调用 `/humanoid_controller/real_initial_start` 重新站立后，对左臂重新执行轻触硬限位复测验证：
    - `L3` 正向硬限位实测 **`+89.43°`**（原厂 `+90.0°`，误差 `-0.57°`，0 圈）；
    - `L5` 正/负向硬限位实测 **`+89.58° / -89.12°`**（原厂 `±90.0°`，中心 `+0.23°`，0 圈）；
    - `L6` 正向硬限位实测 **`+38.58°`**（原厂 `+40.0°`，误差 `-1.42°`，0 圈）；
    - `L7` 正向硬限位实测 **`+39.34°`**（原厂 `+40.0°`，误差 `-0.66°`，0 圈）；
  - 同时核实接口特性：`/hardware/adjust_zero_point` 在 `cali:=true` 模式下支持在线热调（且 `motor_index` 中 `14=L3, 16=L5`），在正常 `stance` 站立态下会被拒绝，站立态写盘后需重启控制器使新 `arms_zero.yaml` 生效。
- **新增一键复零工具**：
  - 新增 [left_arm_zero_restore.py](pipeline/operate/left_arm_zero_restore.py)（已通过 `py_compile` 与 `--help` 离线检查；尚未单独端到端跑脚本本身，其核心探测与写盘逻辑已在本次真机实测中直接验证通过），以后每次断电开机若左臂再次跳圈，可在站立后一键运行 `python3 pipeline/operate/left_arm_zero_restore.py --apply --restart-stand`，无需双臂扫限位、不动右臂零点即可在原地自动按原厂硬限位恢复 0.5° 级精准零点。
- **未验证项**：尚未将 `left_arm_zero_restore.py` 接入网页工作台按钮，尚未执行新一轮双臂 6 点手眼标定与真机抓取。

## 2026-12-21 · 14:42 智能体自主启动控制器与站立验收 + 重启工作台

- 经用户当场同意，检查下位机无冲突控制器后，在 `sudo tmux` 会话 `humanoid_robot` 中启动 `roslaunch humanoid_controllers load_kuavo_real.launch joystick_type:=h12 start_way:=auto`（`ROBOT_VERSION=45`）；等待准备姿态就绪且 28 轴全部使能零故障后，调用 `/humanoid_controller/real_initial_start`（`success: True`）完成自主站立。
- **站立后只读复核（117 帧关节 / 131 帧故障码）**：
  - 28 轴故障码全为 `0`（`faults: []`）；
  - 双腿站姿对称：左腿 `[0.24°, -0.70°, -26.92°, 52.50°, -29.26°, -0.80°]`，右腿 `[-0.50°, 0.13°, -26.98°, 52.99°, -24.50°, 0.48°]`；
  - 双臂与 12-19 原厂标零后完全一致（跨断电重启未漂移）：左臂 `[+7.60°, -0.46°, -0.68°, -21.92°, +0.10°, -0.02°, +0.07°]`，右臂 `[+8.03°, -0.33°, -0.23°, -21.66°, -0.01°, +0.09°, -0.04°]`，双肘静站力矩 `[-1.722, -1.329] N·m`，头部 `[-0.17°, -0.22°]`。
- 同步重启本机训练台服务加载 `0c1e4bd` 最新精简代码（`pid=4190981`，`http://127.0.0.1:8765/` 返回 `HTTP 200`）。尚未执行新一轮双臂 6 点手眼重标定与真机抓取。

## 2026-12-21 · 放宽真机启停与站立授权规则（文档更新）

- 按用户要求修改 [AGENTS.md](AGENTS.md)、[docs/计划书.md](docs/计划书.md)、[pipeline/README.md](pipeline/README.md) 与 [docs/kuavo-basic/Quest一键启动与录制.md](docs/kuavo-basic/Quest一键启动与录制.md)：保留「未经用户当场同意不得让机器人运动」的安全底线，取消「必须优先由用户手动用 H12 遥控器或原厂流程站立」的硬约束，明确**只要用户在场并当场同意/授权，智能体可直接通过下位机命令或 ROS 服务自主完成控制器启动、准备、站立、退控及手臂/手部/头部操作**（启动前仍需先检查是否已有运行中的控制器以避免冲突）。本次仅更新文档，未对机器人下发任何动作。

## 2026-12-20 · 21:34 深度清理 Codex 冗余模块与过死门限（纯离线）

- 在完整保留本地存档分支 `archive/codex-snapshot-20261220`（`63e48ee`，133 个文件全量留档）的前提下，对主工作区 `feat/aspire-l2-cal-stream-20261218` 实施第二轮彻底瘦身，清掉全部不必要门限与冗余代码：
  - **两轮累计精简**：新增业务代码由 58 个文件（14,257 行）精简至 **6 个通用基础模块（1,146 行，缩减 92%）**；新增单测由 47 个（8,980 行）精简至 **7 个核心测试文件**；新增文档由 9 篇精简至 2 篇（[相机时序与采集验收.md](docs/相机时序与采集验收.md)、[项目全景图.html](docs/项目全景图.html)）。
  - **彻底移除的过死门限与冗余链**：
    1. 移除卡死真机抓放和双臂 6 点标定的 `HandGuard` / `table_support` / `wrist_mount` 静态网格门禁与 `check_calibration_path()` 预检硬拦截；
    2. 移除无实测标尺的悬停腕图对齐（`hover_alignment` / `hover_paths` / `wrist_alignment` / `fit_wrist_alignment` / `foam_residuals`）、纯离线棋盘/漂移审计链（`charuco_audit` / `board_reference` / `head_eye` / `stance_drift` / `table_registration`）、以及单泡棉硬编码官僚采集链（`foam_collection` / `foam_audit` / `foam_batch` / `foam_resume` / `foam_skill` / `foam_vision` / `scene_mesh` / `task_space` / `work_surface` / `geometry_capture` / `agent_recorder` 等）。
  - **保留的高价值核心能力**：
    1. 通用基础模块：`table_height.py`（体检与 L2 统一实时桌高）、`grasp_feedback.py`（手指抓取反馈诊断）、`capture_checks.py`（只读体检校验）、`camera_clock.py` / `camera_timing.py`（只读测钟与相机配对）、`collection_time.py`（`bag_episode.py` 源时标换算）；
    2. [real_code_policy.py](pipeline/aspire/real_code_policy.py)：回归干净 L2 通用闭环（保留自由策略、即时 `calibration_patch`、`run_bimanual_calibration` 与 MuJoCo 物理安全护栏），并将 `move_to` 腕部最低桌距从 `32 mm` 放宽至更贴合水平侧抓 50 mm 方块的 **`18 mm`**；
    3. [real_robot_runner.py](pipeline/aspire/real_robot_runner.py)：保留 `grasp_wrist_locked`（防 `right_close` 覆盖 `left_close` 特写）及 `tuck_back` 标定滞后分关节力矩诊断 + 自动瞬时卸力平滑退回；
    4. [raise_arms_to_grasp.py](pipeline/operate/raise_arms_to_grasp.py)：完整保留回程返起点、28 轴新鲜度校验、到位误差中止与模式恢复检查；
    5. `web/`：保留体检时序徽章、统一实时桌高、`recordings.js` 相机时序表与 `replay_diagnostics.py` 读包修复，清理 `collect_foam` / `scene_mesh` 等冗余分支。
- **离线验证结果**：`node --check web/aspire.js web/recordings.js` 通过；`pipeline/` 与 `web/` 全部 111 个 `.py` 文件 `py_compile` 与核心模块导入通过；全量保留 pytest（`pipeline/aspire` 排除 `test_box_env.py` + `test_raise_arms_to_grasp.py` + `test_bag_camera_timing.py` + `test_collection_time.py` + `web/test_aspire_snapshot.py`）**121 passed, 22 subtests passed in 43.40s（零失败零告警）**。
- **尚未验证项**：本次全程机器人关机，未连接下位机或发任何动作，未重启本机工作台服务，未清理其他独立 git worktree（`~/.codex/worktrees/foam-box-vla`、`Robot-Harness-ui-review`、`Robot-Harness-mesh-sam` 等保留原样待用户决定）。

## 2026-12-20 · 21:25 备份存档、代码瘦身与普通 L2 泡棉自锁解耦（纯离线）

- **无损本地备份**：在当前主工作区 `feat/aspire-l2-cal-stream-20261218` 瘦身前，将全部 133 个改动及新增代码/测试/文档（不含 `.env`、`*.local.json`、`runs/`、`datasets/`、`.codex-attachments/` 与大压缩包）完整提交到本地存档分支 `archive/codex-snapshot-20261220`（`63e48ee`），随时可用 `git checkout archive/codex-snapshot-20261220 -- <path>` 恢复任意文件。
- **基于 AST 依赖图的精准瘦身**：
  - 移除 36 个未被生产主链引用的离线审计/仿真试算/旧排障文件，包括 `air_clearance.py`、`static_depth.py`、`board_height.py`、`table_drift.py`、`fixed_head_tcp.py`、`foam_drop_trial.py`、`foam_preflight.py`、`foam_rehearsal.py`、`foam_tcp_audit.py`、`pivot_tcp.py`、`precision_audit.py`、`ray_offset_audit.py`、`table_target.py`、`transit_trial.py` 及其配套单测、`pipeline/operate/left_arm_zero/`（已被昨晚原厂双臂自动限位标定替代）、`AGENT_HANDOFF.md` 与 3 篇纯离线猜想文档；将 `.codex-attachments/` 加入 `.gitignore`。
  - 保留全部生产有效模块（无棋盘桌面定位、统一桌高、源时标对齐与 LeRobot v3 / GR00T v2.1 导出、举臂脚本回程与故障加固、腕部特写防覆盖与整手护栏）。
- **解耦普通 ASPIRE L2 泡棉自锁门限**：修改 [real_code_policy.py](pipeline/aspire/real_code_policy.py)，将「提供 `work_surface` / `scene_mesh` 场景观测（`foam_obs`）」与「锁定自标定并强制四段式采集门禁（`foam_visual_gate`）」分离。普通 ASPIRE L2（`collection is None`）不再因为提示词含“泡棉/方块”而锁死 `calibration_patch`、`run_bimanual_calibration` 或退回自定义策略；显式开启 VLA 自动采集（`collection is not None`）时仍保持完整严格门禁。同步更新 [test_real_agent_loop.py](pipeline/aspire/test_real_agent_loop.py) 对应断言。
- **离线验证结果**：
  - `node --check web/aspire.js web/recordings.js` 通过；
  - `pipeline/` 与 `web/` 全部 171 个 `.py` 文件 `py_compile` 通过；`web.server` 与 `web.aspire_real` 离线导入通过；
  - 保留全量离线 pytest（`pipeline/aspire` 排除 `test_box_env.py` + `test_raise_arms_to_grasp.py` + `test_bag_camera_timing.py` + `test_collection_time.py` + `web/test_aspire_*.py`）：此前整批 414/415 通过 + 22 子测试通过，修正 `test_real_agent_loop.py` 断言后单跑该文件 31/31 通过（合计 415 项 + 22 子测试全绿）。
- **尚未验证项**：本次全程机器人关机，未连接下位机、未发运动指令、未做真机双臂 6 点手眼重标定、未做右手实抓中心标定与真实入盒录包，本地工作台服务尚未重启加载最新代码。

## 2026-12-20 · 12:41 停止真机工作并重写交接文档

- [AGENT_HANDOFF.md](AGENT_HANDOFF.md) 已按最后状态重写。最后一条[录制前只读查询](runs/aspire/real_loop/right_check_20261220_1228/before_rec.json)约 12:38 完成，当时为 stance，此后状态未知。未启动本轮录制，未发运动指令，未测得右手 TCP，未执行入盒，未产出新真机示范。收到停止要求后只核对已有结果、整理文档和日志。交接页 69 个本地链接均存在，代码块仅做 bash 语法检查。UI 未合并，未提交。
- 停止前已在主工作区修改桌沿检查。原全张手固定屈肘抬放段在保护面下 5 mm 内另做 15 mm 半径桌前可见净空检查，详见交接页第 4 节。新[六姿态预检](runs/aspire/real_loop/right_check_20261220_1228/review_1231/preflight.json)通过 3,006 个计算采样点。[分区点云](runs/aspire/real_loop/right_check_20261220_1228/expanded.json)和旧高位回放早于回程末点修订。独立抬放脚本同次 raise 改回实测起点，增加反馈完整性、故障码新鲜度、到位超时和模式恢复错误处理。回程修改前 67 项通过，修改后筛选 35 项通过，30 项未选，未对最后版本做全路径重验、全量回归、部署或实机动作。

## 2026-12-20 · 12:20 午间真机复核、抓取模型与录后数据验收

- [现场记录与源文件](runs/aspire/real_loop/acceptance_20261220_1205/现场记录.md)已同步至 [交接页](AGENT_HANDOFF.md)。12:15 读到 stance，28 组彩深与关节有配对，双手全张，末次 28 路电机故障码均为零。现场确认手和腕架悬空、线缆无牵扯。橙块与盒口距离 285.38 mm，仅右手可选。12 月 16 日工作日志为左手成功，右侧镜像抓取未验，未找到当次原始目录。
- 项目现有抬手预检于 lift_behind 被拦。同帧分臂复核右小指 −0.9 mm、左 −0.1 mm，原要求 5 mm。新增 first_block 只记录原因。预计低点在可见桌面外且有更远回波，低于保护平面仍受拦。相邻 28 帧均有更远回波。右手下探腕高约 23 mm 未达到 32 mm。新增 foam_tcp_audit 以原始掌面网格核对，50 mm 刚性方块、零定位误差及 0.6113 mm 逆解误差假设下右掌重叠下界 4.52 mm。未改标定、运动门限、原厂服务，未下发运动，未验证真实接触。
- [录后核验](docs/自主录制与验收.md)补快照与独立测钟、源图唯一性、关节和手反馈、组间分离及松手区间。手反馈离线时差上限 250 ms，其余时间窗和舍入值已在文档列明。旧图补偿、原图复用、两组重叠均拒绝。隔离合成包单次十图模型判定五项通过，两种格式同一条 1,357 帧，4,071 张解码图一致。腕图诊断偏移、释放采样晚 50 ms、夹垫局部重叠 1.17 mm，未计为真实样本。开发期间分组回归去重 571 项及 186 个子测试通过。未合并 UI。

## 2026-12-20 · 11:59 独立交接文档

- 新建 [AGENT_HANDOFF.md](AGENT_HANDOFF.md)，汇总主工作区、Zero2Skill 和 UI 独立分支、真机诊断、离线验收、门限、复查命令与后续优先级。核对了分支和文档内 26 个本地链接，提取的数值来自已有实测和测试记录。本次仅整理文档，未重跑硬件、训练或回归，未合并分支。

## 2026-12-20 · 11:56 本次联调收尾和接续入口

- [现场验收报告](runs/aspire/real_loop/restart_check_20261220_1123/现场验收.html) · [关机后复查命令](runs/aspire/real_loop/restart_check_20261220_1123/复查说明.md) · [汇总数据](runs/aspire/real_loop/restart_check_20261220_1123/summary.json)。无棋盘预演 3 次均选右手，实机停在下探腕高检查，未下发动作。真机数据仅有静止传感器检查，不含抓放示范。下一步优先独立核对手型、腕架、关节和真实抓取中心，不能把仿真几何写成实机标定。另取 11:39 保存的同一帧，完全不读机身外参时和完整回放都算出块心到盒口的平面距离 285.31 mm。完整回放两个候选均逐项重现原始拦截诊断。
- 第一次全量回归收到终止信号，按项目清单分四组重跑。其中一组起初未指定离线零位测试程序，13 项跳过。补上本机既有离线程序后使用合成临时配置单跑并重跑整组。[按测试名称逐项核对](runs/aspire/real_loop/restart_check_20261220_1123/regression/verified.json)共 542 项及 186 个子测试均通过，无跳过、重复或遗漏，覆盖的源码摘要一致。视频依赖有弃用提示。公开只读批量命令[复核两条记录](runs/aspire/real_loop/restart_check_20261220_1123/rehearsal/checked_batch.json)返回 2,559 帧、合成标记为真，发布数为 0。
- 本轮本地修改在 `feat/aspire-l2-cal-stream-20261218` 工作区内，未暂存、未提交、未推送，保留既有修改。UI 仍独立在 `feat/workbench-ui-review-20261219` 的 `b126867`，未合并。预览进程曾终止，重新在本机回环启动后读取 200、写入 403。

## 2026-12-20 · 11:52 无棋盘真机预演、整手拒绝诊断和模拟数据读回

- [本次现场报告](runs/aspire/real_loop/restart_check_20261220_1123/现场验收.html)和[可复算数据](runs/aspire/real_loop/restart_check_20261220_1123/summary.json)只在本机。操作员按原厂流程站立、退出控制、移走棋盘并摆好实物，再次站立。助手只查原厂状态、文件摘要和订阅传感器，三个完整 L2 预演后端只有取景接口。没有启动、停止运动控制器或发送头、臂、手、底盘指令。未改下位机代码、服务、关节零位、活动相机外参或手部 TCP。L2 按既有行为刷新本机 `live_table_z.json`，末次临时桌高 163.79 mm，标定参考仍是 134.69 mm。登录用本机已登记公钥和工作台已选地址，Linux 工作站接口说明见 [machines.md](machines.md)。未访问训练机、启动训练、合并或发布分支。
- **开机复测**　核对上次原厂标零后两文件摘要无变化。站立后 2.3 秒读到 2,256 条 28 轴关节、455 条 12 通道手指、2,302 条 28 路错误码消息，错误码均为零，双肘中位 −22.40°、−22.12°。停稳后原厂返回 initial，控制和硬件节点已不在，主节点仍列出管理器和就绪值 1，但该管理器的只读查询被拒绝且未再收到关节值，不能凭残留注册判定运行状态或失能。按用户现场确认的支撑和防误启动条件安排摆放。
- **桌面与重启**　普通 9×9 棋盘按实测 163–165 mm 取公称总宽高 164 mm，内角点 8×8。起身前 28、站立三组 28+24+28、停稳后 27 帧全部识别。以起身前为参考，两处板外黑 X 在站姿三组的 [三维差值中位](runs/aspire/real_loop/restart_check_20261220_1123/reference.json)从固定坐标的 21.54 mm 降到本次棋盘坐标的 1.30 mm。只说明相对重复性。第一组 initial 投影漂移约 36.3 mm，超原有 35 mm，保留拒绝。最初地板框混入侧墙，结果已标作无效。改用昨晚相同的三处地板框，只比较实测成立的[跨夜站姿组](runs/aspire/real_loop/restart_check_20261220_1123/drift_standing.json)，相机到箱面垂距中位 537.89 → 538.00–538.10 mm，旧外参整桌投影 153.07 → 151.24–151.76 mm。没有复现之前约 14 mm 的整桌差，未统一加减偏移。当前三组空台六姿态整手检查分别 3008、3006、3006 个样本未触发。[独立凸包回放](runs/aspire/real_loop/restart_check_20261220_1123/path/stance_03_mesh.json)使用手工框选的箱顶并向下延伸 1 m，不能验证线缆、室内盲区、夹持或实机跟踪。
- **现场入盒**　去掉棋盘后，initial 下 26 帧与站立后三次相机采样 24+24+27 帧均检出方块、盒口且判在盒外，候选为右手。站姿方块高 49.19 mm，块心到盒心水平距离 285.09 mm，可见沿 180.5 × 135.0 × 130.3 mm，长边不等于尺量的 200 mm 外长。预演脚本第一次传了拒绝外发的模型回调，该参数会选择模型分支，未外发即报错。去掉参数、只把模型调用替换为拒绝函数后，原 L2 本地专用策略独立跑了 [第 1 次](runs/aspire/real_loop/restart_check_20261220_1123/real_02/run_summary.json)、[第 2 次](runs/aspire/real_loop/restart_check_20261220_1123/real_03/run_summary.json)和[补充诊断后第 3 次](runs/aspire/real_loop/restart_check_20261220_1123/real_04/run_summary.json)。各次 −6°、−18° 两个候选均在抓取逆解阶段被拒。用同一复拍差分函数[离线比较](runs/aspire/real_loop/restart_check_20261220_1123/repeat.json)新鲜度和位移，正式启录前的复拍重编译在真机流程中尚未触发。
- **控制检查与诊断**　保留腕高 32 mm、路径腕高 30 mm、整手桌距 5 mm、障碍净空大于 10 mm、同一侧界和测钟要求。早期腕高拦截也能报告未执行的模型接触，拒绝的关节值不加入步骤，不写进报告。右腕 22.81–23.77 mm，张手掌面相对保护面 −8.84 至 −7.86 mm，对掌时拇指末节 −63.84 至 −63.45 mm。第一条完整预演的 −6° 候选在[本地把抓点抬高 24 mm](runs/aspire/real_loop/restart_check_20261220_1123/real_02_height_probe.json)后腕高达到 34.85 mm，拇指仍低 39.11 mm。首两次用存档回放补算，第三次已由工作区直接返回。没有改变原手型、目标偏移和执行路径。
- **仿真边界**　[同帧起臂对照](runs/aspire/real_loop/restart_check_20261220_1123/transit.json)的保护高度为 165.421 mm。原过渡的保守桌体检查被挡，之前单独屈肘再抬高的离线假设通过。换用不同定义的仿真双指参考点并改变模型过渡后搬运几何可以通过，但全闭拇指距方块仍约 3.3 mm。固定实拍中心，仅在接触模型中改变朝向，以当帧桌面、原深度和局部盒口检查，模拟额外屈肘、调整离线逆解与退手，按持物刚性无滑移和假设质量摩擦计算落盒。绕自身竖轴转 −35° 的三个窗口仅 [中间一组](runs/aspire/real_loop/restart_check_20261220_1123/real_03_range_full_100_-35_2.json)出现能完成的样例，整手最小桌距 6 mm。再试 0° 和 −30° 至 −45° 内共八个角度，没有三个窗口都成功的角度。不构成现场转块建议或新标定。探索脚本初次漏导入常量及试验初值越界已更正。所有搜索仅在本机忽略目录，不向真机写入候选。
- **只读采图**　当次一只腕相机内参缺失，独立 12 秒的[回调时序](runs/aspire/real_loop/restart_check_20261220_1123/wrist_timing_01.json)两侧各 180 帧，有一帧内参晚 54.77 ms，不能证明首次缺失同源。新增只读采图选定图像后最多等原同步窗口 100 ms 补同帧内参，不是配对容差，重复或缺失仍置空。实测补采两腕各唯一匹配，未触发等待，迟到由单元测试复现。另将 4.10 秒真机原始消息在本地封装成 [静止 Bag](runs/aspire/real_loop/restart_check_20261220_1123/sensors_only/stationary.bag)。[静态时序审计](runs/aspire/real_loop/restart_check_20261220_1123/sensors_only/audit.json)中 9,382 条消息，三路相机各 61 帧，共同区间校正后配出 59 组无丢组，最大头腕差 16.906 ms、关节差 0.530 ms、手指差 2.517 ms。独立测钟半宽最大 4.47 ms。仅临时内存运行普通导入和源时标对照，不采指令、不把状态当示范、不导出。
- **隔离采集验证**　两个中文指令分别经过内存 ROS、固定终验、模拟手参数和真实的数据处理代码，合成 1,357 + 1,202 帧，重建 [v3 与 GR00T v2.1](runs/aspire/real_loop/restart_check_20261220_1123/rehearsal/vla_only_2/paired.json)。第一版复核脚本引用了旧目录，改成对照当次原视频。合并后 [12 个窗口](runs/aspire/real_loop/restart_check_20261220_1123/rehearsal/batch_test_2/reader.json)均未串段，项目固定的 GR00T 读取器在 CPU 下复核[单条](runs/aspire/real_loop/restart_check_20261220_1123/rehearsal/nvidia_reader/episodes_cpu210.json)与[合并](runs/aspire/real_loop/restart_check_20261220_1123/rehearsal/nvidia_reader/episodes_merged.json)，每次 2,559 行、26 维状态与动作及三路 7,677 张图逐项相符。左右手各一组纠偏成功、五种反例均未计入成功。仅给工作台配置的模型接口提交三组纯合成十帧图，独立入盒正例通过、落在盒外不通过。实际把左侧内存录包十张原图另交模型[复核](runs/aspire/real_loop/restart_check_20261220_1123/model_check/profile/insufficient.json)时抓起和松手均不确定。无正式训练样本，真机运动、持续闭环、接触中心与绝对外参仍待验。

## 2026-12-20 · 01:40 单条与多条 VLA 导出、真实读取器及最终回归

- 本阶段只用本机 CPU，没有连接机器人、训练机、相机或模型服务。读取项目已固定版本的公开源文件及安装到临时目录的 CPU 视频解码依赖。未改工作台 API 设置、活动外参、零位、两手 TCP、已有数据集或设备服务。未执行真实抓放、训练、同步或部署。最终结论见[离线验收报告](runs/aspire/real_loop/table_servo_20261219/离线验收报告.md)和[入口、门限、下次开机顺序](docs/自主录制与验收.md)。
- 早期两次合跑被终止，具体原因未明。最终固定代码[合跑 527 项和 186 个子测试](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/final.log)用时 516.65 秒，退出码 0。[核对全部节点与运行前后 214 份源码摘要](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/full_verified.json)一致。另有[H12 离线 15 项](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/h12.log)，Python 3.8 仅厂商消息使用导入替身。[四项 MuJoCo 环境测试](runs/aspire/real_loop/table_servo_20261219/box_env.txt)来自较早独立完整运行。视频库有弃用提示，当前实际视频核验通过。
- [左右手最新原包重建](runs/aspire/real_loop/table_servo_20261219/acceptance/current_data.json)搬运期间去重后各有 125 和 78 条手指反馈，均为合成数据。两侧各用整条录制生成 [LeRobot v3 和 GR00T v2.1](runs/aspire/real_loop/table_servo_20261219/acceptance/vla_only_2/paired.json)。另以[项目固定提交的读取器](runs/aspire/real_loop/table_servo_20261219/acceptance/nvidia_reader/sources.json)和 `pipeline/gr00t/leju_config.py` 实际读取[单条数据](runs/aspire/real_loop/table_servo_20261219/acceptance/nvidia_reader/episodes_cpu210.json)与[合并数据](runs/aspire/real_loop/table_servo_20261219/acceptance/nvidia_reader/episodes_merged_2.json)。本机 PyTorch 2.10.0 CPU、测试目录 TorchCodec 0.10.0。测试脚本初次对照误用单种目录层级和语言字段名，已切换到每种格式自身的路径和模态字段重跑。每次完整检查 2,559 行的语言、26 维状态和动作。三相机 7,677 张图与独立 v3 解码逐像素一致。这是读取兼容性检查，没有用训练服务器的运行环境。
- 新增[可选批量整理工具](pipeline/aspire/foam_batch.py)。[默认复核](runs/aspire/real_loop/table_servo_20261219/acceptance/batch_test_2/check_only.json)只检查显式指定的一条或多条输入，发布另需 `--publish`。新批次只采用第二版松手时序和搬运反馈符合要求的入盒记录，检查来源、物理侧映射和每条原始帧表，不收测试样例、不混用、不重复相同编号或 Bag。后缀计入工作台 64 字符目录规则，不能覆盖既有目标。合并保留独立视频和局部片段索引，沿用 0.1 ms 的时长误差要求。直接转换的六段视频均晚 66.016 ms，复用已核对的完整原视频后起点均为零。[12 个读取位置](runs/aspire/real_loop/table_servo_20261219/acceptance/batch_test_2/reader.json)的 16 步窗口与末尾填充均无串段。[13 项批量回归](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/batch_final.log)通过。两份新 Python 文件单独记录摘要，与前述主回归[合计去重 540 项](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/with_batch.json)，没有遗漏。正式目录从未写入这些样例。
- 单独的 UI 验收分支 `feat/workbench-ui-review-20261219` 到 `b126867`，未合并或推送。[代码临时合并检查](runs/aspire/real_loop/table_servo_20261219/acceptance/preview_integration.json)三个重叠的 JS/Python 文件无冲突，工作日志两处顶部追加需要整理。预览只在本机回环地址提供，拒绝写入和执行。本工作区仍为 `feat/aspire-l2-cal-stream-20261218`，保留原有未提交工作，没有暂存。

## 2026-12-20 · 01:22 从 33 次历史闭手检查腕部可见性，修正松手前取帧和手指汇总

- 用户已说明关机休息。本批只读工作站历史录包，运行本机 CPU 回放和替身。没有连接机器人、训练机、外部模型或使用显卡。未向设备发指令、改配置或部署，未发出任何历史图片。原包、原有清洗结论、在用零位、相机外参和左右手 TCP 不变。所有新旧条件及用途见[自动采集验收](docs/自主录制与验收.md)。
- [握持静态扫描](runs/aspire/real_loop/table_servo_20261219/acceptance/angle/isolate.json)沿用右手的场景实测中心和仿真代理腕位，在内存以 1° 为步长从 −45° 至 +44° 取样。在全闭合插值中有 5 个方位出现两指先后靠近相向侧面。[重放先后次序](runs/aspire/real_loop/table_servo_20261219/acceptance/angle/order.json)，拇指首次间隙非正时中指仍差 54.14–56.65 mm，不能据此推定两指同时夹持。实测方位的 25 帧结果为 35.20–40.88 mm。只取插值的 101 点，按 0.001 mm 舍入的方块坐标区别单面和棱角，窗口不作为动作条件。新旧[七组实拍预检](runs/aspire/real_loop/table_servo_20261219/acceptance/angle/replayed.json)除指形诊断外结果一致。
- 复核三份 12 月 7 日原包摘要。35 段手指弯曲指令按同侧重开间隔至多 0.25 s 分成 33 组，按闭合时间与清单相差小于 0.5 s 配对，共留存 19 组，其中 B5、C1 投递失败。另 14 组抓空或掉落。仅在本机取[240 张腕图](runs/aspire/real_loop/table_servo_20261219/legacy_hold/frozen_results.json)。旧包用到达时间近似，不能当作校准过的时钟。A、B 用于选参数，C 整包留出。C 批临近松手时 7 个保留片段都能看见指间色块。其余 12 组中原规则 10 组两帧均有橙色，新窗口没有一组两帧均见指间色块。全体保留片段中漏掉 B4。试提时新窗口找回 A3、C3，也漏掉 B4、C1。只说明该布置下的可见性。
- [本地腕图诊断](pipeline/aspire/wrist_hold.py)限 640×480、未翻转原腕图。暖色 H 0–13 或 174–179、S ≥ 80、V ≥ 75、R−B ≥ 35、R−G ≥ 30。连通块覆盖像素窗 u [160,281)、v [180,300) 至少 25%，占整图 0.5%–20%，整数质心 u 96–320、v 120–336。保留单帧和同侧双帧状态。不进入终验提示、训练数据或放行逻辑。掉落场景有一次在试提后四指最大读数仍至少 72，直到临近松手腕图才明显失去指间证据。
- 手指四个长指全开不再按有阻滞汇总，显式尝试编号冲突、布尔或缺失反馈也不能记成持物。带泡棉分段检查时，沿用四指最大值至少 35 的要求到搬运事件。新版收录还核对试提结束后到首次张手之前每个对齐的手反馈，去重后至少一条且每条达到 35，否则隔离。无新增运动。[12 月 18 日三轮](runs/aspire/real_loop/table_servo_20261219/legacy_hold/old_three.json)左手均判疑似空捏或滑脱，第二轮右手记录不再覆盖。旧腕图每轮仅一张，无法证明对应手和试提时刻。
- [终验取帧第二版](runs/aspire/real_loop/table_servo_20261219/legacy_hold/versions.json)。旧方法选的最后一张弯曲量达到 60 的头图已在张手插值内，左手晚 283.33 ms，右手晚 233.33 ms。新方法按闭合、试提、松手各自的源时标，分别早于首个张手目标 50.00、33.33 ms。缺少真正的松手前图、时序倒置、同侧腕图落在对应步骤外则不发布。旧版仍可复核已封存的材料，已确认松手前图实际过晚的旧记录不得重新送审。仍只有十张证据图。两版的[2,559 行七列以及三路 7,677 张解码图和显示时间](runs/aspire/real_loop/table_servo_20261219/legacy_hold/matching_training.json)完全一致，均为隔离测试。
- 新增数字分隔符歧义检查，不把 5,0 mm 自动合为 50 mm。[双侧传输与终验 76 项](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/release.log)、[动作与补验 73 项](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/pending.log)和[手反馈等 104 项](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/feedback.log)分别通过，覆盖范围有重复，不累加。上述真实性仅指使用了历史原包，新增有效真机自主抓放示范数仍为 0。

## 2026-12-20 · 01:03 终验断流、关机补验、任务解析与交叉复核

- 全程在本地进行。未连接机器人或训练机、发动作、修改设备服务、零位、在用外参或 TCP，未使用显卡或训练。自动采集的控制和数据链路仍以替身验证。真实模型只接收纯合成图像和验收标准，未改用户配置。UI 在独立本地分支 `feat/workbench-ui-review-20261219` 的 `b126867`，没有合并、推送或部署。
- [指令解析](pipeline/aspire/foam_instruction.py)统一训练台、命令行和回放。覆盖[六种工作台文案](runs/aspire/real_loop/table_servo_20261219/acceptance/instructions.json)，包括「泡棉入盒」和「确认松手后方块留在盒内」。指令上限 1,500 字符，显式指定手臂不能与界面冲突。拒绝否定、颜色冲突和多动作后才准备连接。兼容旧预设但不自动重试。[入口 14 项](runs/aspire/real_loop/table_servo_20261219/acceptance/instruction.log)通过。
- [补验](pipeline/aspire/foam_resume.py)与[复核](pipeline/aspire/foam_audit.py)共用原包重建逻辑。保留原始 attempt，默认只读。仅对所有非模型检查已过、接口未返回可用正文且未留判定的记录，显式 `--send-and-export` 才送十张重建的证据图。独占的 `collection/completion` 防止并发重复投票，仍无返回可释放空目录。结果明确为失败、未知、用户停止、已收录或仿真均不能重新送审。训练台只展示原记录摘要匹配的补充结果。删除测试 SQLite 缓存后从原包重建通过，断网与补验使用替身，未送现场图。
- 终验原先可能在流中断或后续空段时把拼接的部分正文误当成完整判定。[7 个新测试中复现 5 项问题](runs/aspire/real_loop/table_servo_20261219/acceptance/stream_before.log)，修复后[终验 17 项](runs/aspire/real_loop/table_servo_20261219/acceptance/stream_after.log)及[共用接口和补验 67 项](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/stream.log)通过。仅流式终验要求有效结束信号，损坏或截断保留原包。收到长度截断继续，后续空段不能把截断提升为通过。每新增至少 4,096 个响应字符才更新一次接收进度。此数只控制显示，不限制时长或输出。网络沿用原 240 秒读写等待。两次接口测试都只临时把首段压到 512，分别看到[第二段续思](runs/aspire/real_loop/table_servo_20261219/model_check/profile/limited_first.json)和[第二段续写正文](runs/aspire/real_loop/table_servo_20261219/model_check/profile/limited_full_stream.json)，下一段均回到 32,768，并得到完整判定。
- [实拍姿态对照](runs/aspire/real_loop/table_servo_20261219/mount/transfer.json)只在内存替换参考点。方块顶面取原 3° 间隔的朝向估计，保留到相机系，按原腕姿在张开至对掌、对掌至闭合各取 101 点。接触前在距表面 0.25 mm 和上次正间隙一半中的较小值取法向。只写离线预检的 `trace[].finger_geometry`，不生成手指命令或下调任何碰撞门限。[右侧 25 帧](runs/aspire/real_loop/table_servo_20261219/mount/stability.json)固定首帧假设腕姿，块心相对首帧位移中位约 0.93 mm，最大约 1.46 mm。仿真点配全闭时拇指与食、中指先接近相邻面，换用仿真整数指形后拇指距块还差 1.82–3.32 mm。尚未测到实物夹持力或验证真实抓持。
- 两次合跑进程提前结束，原因未确定。分组后将每一项 JUnit 报告与最终收集清单对照，[509 项去重后全部通过及 186 个子测试](runs/aspire/real_loop/table_servo_20261219/acceptance/tests/509_verified.json)，重复 60 项只计一次。另有[4 项仿真](runs/aspire/real_loop/table_servo_20261219/box_env.txt)取自较早独立完整运行，[H12 离线 15 项](runs/aspire/real_loop/table_servo_20261219/acceptance/h12-final.log)沿用只供导入的厂商消息替身。两条传输测试有视频库弃用提示。[预演合并](runs/aspire/real_loop/table_servo_20261219/acceptance/merge-check.log)的三个代码文件无冲突，工作记录的两个顶部段落需保留。[预览与接口 30 项](runs/aspire/real_loop/table_servo_20261219/acceptance/preview_contract.log)及[只读预览 GET 200、POST 403](runs/aspire/real_loop/table_servo_20261219/acceptance/preview_readonly.json)通过。详细范围、指标和下一次现场顺序见[关机后验收](runs/aspire/real_loop/table_servo_20261219/离线验收报告.md)。

## 2026-12-20 · 00:36 腕部附件、搬运中方块、深度内参及视频时间轴

- 继续关机离线工作。没有连接设备、发动作、启停服务、改零位、更新活动外参或 TCP，也未使用训练机和显卡。诊断与数据检查分别见[自动录制与验收](docs/自主录制与验收.md)、[时序说明](docs/相机时序与采集验收.md)。
- [54 组历史取景](runs/aspire/real_loop/table_servo_20261219/shared_board/coverage.json)有 43 组头图检出完整棋盘，腕图均未检出且无腕内参。补入两腕各自同纳秒、同光学系且唯一的内参，单独按腕图时刻匹配 28 轴与手指反馈，不用头图代替，缺失仍可做原头图检查。[21 项模拟采图测试](runs/aspire/real_loop/table_servo_20261219/shared_board/geometry3.log)通过。静态图像和现场配对仍待下次只读核对。
- 桌高与障碍反投影复用深度 K、D。非零畸变的桌外视线用 3×3 局部近回波，不插值补空洞。[主点差异等 6 项](runs/aspire/real_loop/table_servo_20261219/mount/depth_info.log)及[体检与规划 64 项](runs/aspire/real_loop/table_servo_20261219/mount/optics1.log)通过。人工主点差 20 像素的合成倾斜相机，用旧 K 把 160 mm 估为 144.77 或 144.50 mm，改后恢复 160 mm。现场记录的 K 一致。[Python 3.8 复跑 277 对](runs/aspire/real_loop/table_servo_20261219/new_snapshot38.json)与旧回放字节相同，不能将重启前后的差异归因此例。
- L2 常规检查覆盖腕架和相机外壳，沿用桌面至少 5 mm、障碍大于 10 mm。接触豁免仅限五指指节，支架、相机和掌面均需检查。两侧、两姿态对照独立整机 FK，所有附件凸包顶点到新增几何的距离均小于 1 微米，这只是模型一致性。[8 项附件](runs/aspire/real_loop/table_servo_20261219/mount/probes.log)和[57 项轨迹回归](runs/aspire/real_loop/table_servo_20261219/mount/tests1.log)通过。按两条合成采集轨迹，支架水平桌距最低约 70.0、26.7 mm。线缆、装配和实物轨迹未验收。
- [七组实拍重放](runs/aspire/real_loop/table_servo_20261219/mount/replayed_with_hardware.json)的原有拒绝均保留。另算未执行的终点，右手 −6° 的 7.55 mm 是下探中首次拦截，继续计算到终点时模型掌面相对深度障碍为 −19.26 mm。左侧 −6°、−18° 的预测分别为 −30.27、−26.83 mm。没有改变掌姿或限值。预测依据名义模型，不代表实机碰撞测量。
- 两次规划新增[携物复核](pipeline/aspire/carried_foam.py)。每轴步长不超过 0.012 rad，假设闭合后刚性持物。方块不得低于起抓支撑面，43.30 mm 外接球不得触碰纸盒外包络、距可见深度障碍须大于 10 mm、松手时投影完整落入内沿且球底高于盒口。两条合成轨迹分别复核 110、70 个点，松手内沿余量约 17.86、13.65 mm。[6 项反例与几何](runs/aspire/real_loop/table_servo_20261219/carry/probes2.log)和 [34 项相关回归](runs/aspire/real_loop/table_servo_20261219/carry/accepted1.log)通过。不能证明无滑动、动态无碰撞或真实入盒。
- 原 v2.1 切片中三路各 116 帧 RGB 相同，[显示时间晚 66.016 ms](runs/aspire/real_loop/table_servo_20261219/video/initial.json)。仅对单条自主采集，在转换器写完后复用同一路完整的已验 v3 视频，[三路时间偏差归零](runs/aspire/real_loop/table_servo_20261219/video/fixed1.json)。新增相机身份、任务文字、关节顺序、0.1 ms 时间误差、32×24 缩略图平均绝对差最多 8/255 的发布检查。157 帧历史静止图内存压缩最大约 2.13，合成数据最大约 2.67。近似画面仍需时标和文件摘要。[两侧传输与错误副本测试](runs/aspire/real_loop/table_servo_20261219/transport/v8.log)及[本机 LeRobot 16 步读取](runs/aspire/real_loop/table_servo_20261219/video/load_lerobot.json)通过，未启动训练。以上指标不构成真机通过率。

## 2026-12-20 · 00:15 终验沿用工作台续思、逐帧复核和左右手离线对照

- 机器人关机期间只在本机 CPU 开发。按用户授权，工作台已配置的模型接口只接收合成图片和验收要求，没有发送真机照片、录包、关节或其他原始材料，没有修改模型配置。UI 验收分支 `feat/workbench-ui-review-20261219` 到本地 `b126867`，未合并或推送。
- 用户指出原本已有长推理续段逻辑。查出新终验函数自行传入 `max_continuations=0`，之前 4096 及临时 8192 在缺抓持证据的样例出现无正文。改为沿用公共接口的档位、默认每段 32768 和最多续 4 段，共至多 5 段。续思和正文续写只显示段号，终验要求唯一 JSON，拒绝重复键、矛盾正文或最终截断。当前配置下[五组合成画面](runs/aspire/real_loop/table_servo_20261219/model_check/profile/)分别得到成功、落外失败、末段遮挡未知、空抓失败、缺少手物接触证据未知。实测耗时 7.09–68.21 秒。仅在单独的合成测试进程把第一个请求设为 512，触发[第二段按 32768 续思](runs/aspire/real_loop/table_servo_20261219/model_check/profile/limited_first.json)，得到完整判定。无正文不作成功，不重新动作。
- 新增十张送审 JPEG 和索引摘要，模型请求前后以及关机复核时检查。机身、录制、数据和末段几何均通过后才取模型结果。授权接口测试和固定终验替身导出属于不同试验。前者只测判定，后者才会在临时目录生成带测试标识的 v3 与 v2.1。终验、取消、错误隔离和公共接口等[87 项](runs/aspire/real_loop/table_servo_20261219/model_check/tests1.log)通过。
- [两臂程序传输与来源](runs/aspire/real_loop/table_servo_20261219/transport/v7.log)的内存 ROS 试验生成左 1357、右 1202 帧，两臂分别 1820、1614 个 20 Hz 目标，各 114 次手指发布。关机复核从原包重建索引并核对全量动作列和三路视频。几何快照改存足精度的原始数值，避免显示舍入影响正解复现。无新增真机 VLA 样本。软件 CPU 整体回归[454 项与 186 个子测试](runs/aspire/real_loop/table_servo_20261219/suite_final.log)通过，执行期间仍在修改终验等代码，因此另做整合复跑。[隔离 H12 15 项](runs/aspire/real_loop/table_servo_20261219/ros-offline/h12_verified.log)再次通过，厂商遥控消息仍为仅导入替身。
- [离线悬停与接触几何](docs/悬停候选路径.md)。只在有同侧模板的仿真里，首解超出标尺时在原关节限制与 ±1.5° 交集内再求一次，单次最多 40 次函数评估。先判原位和水平 6 mm 八方向，全无解才加试同方向 4 mm，不叠加。保留两帧残差 4 mm 及全路径检查。[开发集两侧 28 项](runs/aspire/real_loop/table_servo_20261219/servo/current/sweep.log)有 2 项原位、21 项通过新图复核、5 项无可用路径，成功样例的模型残差最大 2.92 mm。无实物标尺，未将腕图微调、仿真 TCP 或临时起臂候选用于真机。真实相机到机身外参、两手捏合中心与有载抓放仍待现场独立验证。

## 2026-12-19 · 本机 GR00T N1.7 冗余文件移入废纸篓

- 经用户确认，把 4 个拷回本机的真机录包移入废纸篓：D01、E01（`FB-OBS-20261214-02-175958/D-exec`、`E-exec`），J01、J03（`runs/foam-box/I-20261214/`），共约 690 MB。移走前只读核对了下位机 `~/kuavo_vla/bags/groot-exec/` 下的原件，SHA-256 前缀 ff62d5b7、854b8519、c94b4a07、7fb33e80，与本机副本一致；J01、J03 原件名分别为 `groot-exec_20261214-213250-081337523.bag`、`groot-exec_20261214-214541-246197937.bag`。下文指向这些本机录包的链接已失效，`replay_timing.py` 和 `E-exec/review.py` 再次运行前需要先拷回。
- 同时移走 `E-exec/frames/`、`E-exec/aligned/`（review.py 从 E01 录包导出的中间结果，约 1.2 MB）、仓库内 10 个 `__pycache__` 目录，以及根目录的 0 字节空文件 `x`。数据集、训练与部署脚本、实验 jsonl 日志、分析结果均保留。`runs/foam-box` 由 723 MB 降到 32 MB。用户决定不撤销 E01 诊断测试写下的本机文件。

## 2026-12-19 · 23:35 统一桌高判据、斜视落盒复核和源时间对齐

- 用户已说明关机休息。所有工作在本机 CPU 和历史资料上进行，没有连接机器人、训练机、模型接口或修改零位、活动外参、TCP、控制器。原任务工作树继续用 `feat/aspire-l2-cal-stream-20261218`，界面验收在另一 worktree 的 `feat/workbench-ui-review-20261219`，最新本地提交 `bd93438`，未合并、未推送。
- 发现只读体检自带一份独立估高代码，可能把偏离参考 35 mm 以上的值写入缓存。现与 L2 共用 `table_height.py`，拒绝结果单独报告，保留上次有效值。补验小端、无行填充、字节数正确的 16 位毫米深度、有效反馈和采集双手 12 通道。首轮独立测钟失败后在原 4 秒窗口内允许后台重测。桌高、体检、时序、实际编译器及错误反馈 [83 项回归](runs/aspire/real_loop/table_servo_20261219/photo_recheck.txt)通过。
- [277 对 RGB-D 回放](runs/aspire/real_loop/table_servo_20261219/task_space_replay.json)有 109 对清晰同框、可确认方块在盒外。重新按其中四个相机视角，以射线和盒壁、盒底、方块逐一求交，未使用无墙无遮挡的平面图作为落盒真值。原近处支撑环在斜视入盒后被盒壁截断。新增只用于末段几何复核的 `box_contents.py`，当帧盒外重新拟合支撑面并扣除顶面截断余量。三种噪声和姿态设定共 60 项由未知恢复为盒内，12 项盒外，36 项不确定，无反例误收。详见[108 项合成对照](runs/aspire/real_loop/table_servo_20261219/oblique/sweep.json)。未证明真实泡棉落点、盒底厚度、手指遮挡或实机通过率。
- 同一 Bag 核对悬停、下降、闭合、试提对应 8 组原始头图和腕图的时间、物理侧及原字节摘要，另核末段 2 张头图。阶段深度独立保留，原包只有三路彩色，不能据此声明深度也在包内。旧整合版[58 项回归](runs/aspire/real_loop/table_servo_20261219/transport/v3.log)含错时、串图和反序，均通过。
- 修正自动采集数据原先按录包时间选动作的问题。保存三路同机的独立跨秒测量，按相机原时标减钟差与控制机原始状态时标及最近已发目标配对。普通遥操导入保持原行为。[19:00 静止片段及 93 ms 合成对照](runs/aspire/real_loop/table_servo_20261219/clock_comparison.json)中，真机头图原时标领先入包时间中位约 65.96 ms，不能用它代替钟差。合成示范按 20 Hz 发目标、15 Hz 取图，原程序经内存 ROS 替身给出 1820 个目标与 114 次手指发布，1,357 帧使用源时间，全部匹配该时刻已发指令。若按同一帧的到达时间取指令，851 帧目标会不同。这个比值只对应上述合成采样。[传输试验](runs/aspire/real_loop/table_servo_20261219/transport/v4.log)与[100 项回归](runs/aspire/real_loop/table_servo_20261219/clock_log_1.txt)均通过。
- [起臂离线比较](docs/悬停候选路径.md)的分段屈肘候选在七组画面中分别通过双侧静态几何检查。六组有关节，一组假设零起点，部分参与选参。代价为肘限位余量由 12.03° 降为 7.73°。等高面一直延伸到机身的反例仍失败，没有写入实际起臂或归位路径，不能解决旧抓点的掌面冲突。
- 本机独立环境用 Mesa 软件渲染完成[双臂仿真和录制测试](runs/aspire/real_loop/table_servo_20261219/box_env.txt)，4 项全部通过。第一次其余全量回归因缺少 ROS 出现 7 项失败，13 项 C++ 测试缺少路径而跳过。已另在隔离 Python 3.8 和签名校验过的 Ubuntu ROS Python 包上重跑 [H12 测试](runs/aspire/real_loop/table_servo_20261219/ros-offline/h12_2.txt)，15 项通过，只有厂商遥控器消息类型用不可实例化的导入替身，未连接 ROS 主站。离线 C++ 测试 13 项通过。逐帧来源表和最终组合回归另行记录。

## 2026-12-19 · 22:52 单块入盒的当帧几何、采集证据和模拟验收

- 用户已离场准备关机。此轮只在本机使用已有图像、关节记录、内存替身和 CPU 模拟。未向机器人、模型服务或训练机发送数据或指令。主任务继续在原工作树，前端验收另开本地分支，未合并。
- [桌面局部定位](docs/桌面局部定位.md)和 [工作区回放](runs/aspire/real_loop/table_servo_20261219/task_space_replay.json)。不需机身外参即可估计相机局部台面、橙块几何中心和盒口。277 对历史 RGB-D 加 7 张单目，盒口 109/137 帧检出，垫高棋盘组 28 帧拒绝，无盒 140 帧未误报。另对含方块的组复算，109 对同框中 56 对按现有跨中线约束没有共同手臂，另 28 对可试左臂、25 对可试右臂。可选侧只表示粗略覆盖，不代表满足运动学或抓取条件。
- [腕部相对定位](docs/腕部相对定位.md)和 [悬停路径及几何对照](docs/悬停候选路径.md)。两腕无独立实测标尺，保留逐阶段原始图、深度、关联的手指和关节样本。旧 TCP 与代理接触中心语义不同。仿真 153.34 mm 桌面有左臂同侧抓放几何候选，假设刚性、握持无滑动。164.76 mm 桌面原起臂段不通过。未改活动标定、真实关节零位或保护值。放手后的刚体试验与控制器实物接触都需分开判断。
- [自动录制与验收](docs/自主录制与验收.md)沿用已有录制脚本的互斥和磁盘保护。逐拍标签由真实发布点记录，按物理手排序，校验模式恢复、时钟、手指、场景与三路时间轴。独立 Python 3.12 CPU 环境已核对本地依赖及原项目固定摘要的转换器。左、右合成 ROS1 示例均完成 LeRobot v3 回读，另一路通过可选 GR00T v2.1。录像、执行器、相机和终验均为替身，未产生训练用实机样本。
- [旧 L2 及相机回归](runs/aspire/real_loop/table_servo_20261219/l2_integration_1.txt)当时 53 项通过。[发布指令及对时](runs/aspire/real_loop/table_servo_20261219/clock_after.txt)23 项通过。[Web 入口](runs/aspire/real_loop/table_servo_20261219/web_collection.txt)10 项通过。本次新增复拍和纠偏仍在联调，首次联调发现腕图支持域不足和准备阶段被误报为正在录制，已调整，待组合复测。

## 2026-12-19 · 22:15 L2 外参依赖审查与桌面参考离线对照

- 核对当前工作树的抓取主流程。L2 在每轮载入固定相机到机身变换，深度测桌高、目标坐标、整手检查和泡棉视觉复核共用这一变换。实测头角主要用于偏移检查。预模型能给出局部台面信息，但执行链仍使用标量桌高。泡棉的预抓、下探、闭合与试提能根据新观察中止，尚不能从腕图估计有方向的手物偏差并自动修正轨迹。
- [桌面坐标对照](runs/aspire/real_loop/head_test_20261219_2203/offline/桌面坐标对照.md)使用 22:03 的七张图。两个黑叉不参与棋盘位姿估计。相对首帧的 12 个位移中，按反馈头角与旧安装关系换算到机身，中位 12.06 mm、最大 22.96 mm。按当帧棋盘换算到桌面，中位 1.29 mm、最大 1.97 mm。两者坐标系和假设不同。后者仅反映同平面重复性，未验证物体离桌高度、桌面到机身的绝对定位、双手 TCP 或真实抓放。复核脚本通过 Ruff，格式化后重跑结果哈希一致。
- 本轮只做本地审查及历史回放。未连接设备、改变生产控制代码或标定值，未新增运行门限。

## 2026-12-19 · 22:12 复核转头报告并用七张图离线求解手眼外参

- 仅核对两份测试 JSON 和第一轮的七张 JPEG、只读订阅及离线拟合，未发送任何动作、调整参数或修改报告原件。第一轮带图共 7 步，含起始与最终回中。两次偏航极位间头角变化 27.32°，棋盘解算的相机转角约 28.97°，说明先前的小幅响应不能代表整个活动范围。两轮偏航目标与反馈静差幅值为 5.28–6.81°。回中后的反馈仍与转动历史有关。
- 结合现场触限观察，低头方向存在明确风险。第一轮 +15° 目标时实测 +2.03°，保持力矩 +10.651 N·m。第二轮 +6° 目标时实测 +1.53°，保持力矩 +3.346 N·m。第二轮记录的 4.5 N·m 保护没有触发，不能靠未报故障认定有净空。上条工作记录中的“零点偏低约 20°”仅为假设。未测得可溯源的机械零位，未区分装配、零位、传动阻力等因素。报告中的 +1° 也未获安全边界验收。
- [离线比较](runs/aspire/real_loop/head_test_20261219_2203/offline/comparison.json)与[求解明细](runs/aspire/real_loop/head_test_20261219_2203/offline/board_fit.json)。7 张图每张均检出 64 个内角点，重投影 RMS 0.155–0.211 px。使用同机 22:00 彩色内参与原始畸变，按 164 mm 全宽。起始、左右偏航及抬头共四姿拟合，两次回中留出，低头受阻帧只作诊断。取各自拟合组板心均值为参考，旧外参加实测角的两张留出板心误差 8.54、10.32 mm，新候选加实测角 10.57、11.53 mm，若仅按目标角求解并推算为 35.32、4.13 mm。分别少用起始、正偏航、负偏航时，候选对首帧板心预测改变约 23–44 mm。没有独立机身真值或另一个大幅抬头留出，未写回候选。原外参也没有通过绝对精度验收。
- [画面复核](runs/aspire/real_loop/head_test_20261219_2203/offline/cross/summary.json)从偏航回中到受阻低头，头反馈合转角约 2.50°，棋盘约 0.82°。仅以[背景纹理](runs/aspire/real_loop/head_test_20261219_2203/offline/cross/motion.json)作纯旋转近似约 0.67°。七张 JPEG 近同时写盘，原记录缺曝光和反馈配对时戳。不可仅凭偏差归因电机或外参。
- 22:12 原厂仍在 stance。只读约 2.6 秒获得 1678 条反馈，头部目标为零，实测约 −0.24°、0°，两轴力矩约 +0.25、−0.15 N·m，电机错误码全零。重新采到 26 对已测钟头图与关节，棋盘全部识别。按原外参及头角投影的板心与 22:00 的位置差约 0.43 mm，仅说明近中位重复性。未实测抓取中心，左右手 TCP 尚未验收。本轮未新增运行门限。

## 2026-12-19 · 22:03 & 22:06 头部双轴（偏航 ±20° / 俯仰 ±15°）实测与报告

- 经用户当场确认，在站立态下通过 `/robot_head_motion_data`（单位：度）完成两轮实测（22:03 第一轮 `18°/s` 带 5 张头图，22:06 第二轮 `12°/s` 慢速复测并由操作员现场目视确认），完整报告与原始数据留档于 [头部转头测试报告.md](runs/aspire/real_loop/head_test_20261219_2203/头部转头测试报告.md)、[head_test.json](runs/aspire/real_loop/head_test_20261219_2203/head_test.json) 与 [head_test_watch_2206.json](runs/aspire/real_loop/head_test_20261219_2203/head_test_watch_2206.json)。全程两轴电机故障码均为 `0`，测试结束已平稳回到 `[-0.22°, +0.22°]`。
- **已验证发现两项明显异常**：
  1. **俯仰轴 `head_2`（ID `0x0E`）低头方向在 `+1.53° ~ +2.03°` 即顶死机械限位**：第一轮给 `+15°` 卡在 `+2.03°`（误差 `-12.97°`，力矩 `+10.65 N·m`），第二轮给 `+6°` 卡在 `+1.53°`（力矩 `+3.35 N·m`），操作员目视确认已顶到机械限位；抬头方向 `-15° / -18°` 则顺畅到达 `-13.20° / -16.86°`（力矩 `-0.86 / -0.76 N·m`），说明 `head_2` 零点偏低约 `20°`。
  2. **偏航轴 `head_1`（ID `0x0D`）无外部刮蹭但内部阻力偏大/滞后**：操作员目视确认转头未碰到任何吊带或遮挡，但两轮给 `+20° / -20°` 仅到达 `+13.19°~+14.33°`（`+4.43~+4.58 N·m`，峰 `5.41 N·m`）与 `-14.13°~-14.72°`（`-3.77 N·m`），回中滞留 `-3.21°~-4.38°`（`1.66~1.76 N·m`），与 22:00 `±1°` 指令几乎不动一致。
- **尚未验证项**：操作员决定暂不做头部标定；偏航轴内部高阻力的具体机械成因尚未拆检；若后续单标头部已核实需用 `cali:=true cali_arm:=false` 走 `a → 2 → 3 → s` 以免影响已标好的 14 轴手臂零点。

## 2026-12-19 · 22:00 反方向偏航取景（人工关卡）

- 用户现场要求继续调头。只读复核原厂 stance、目标为零、摇杆及速度输入为零、原厂 TCPROS 接收端和故障码，沿用上次现场确认及相同临时检查，未新增门限。预告后仅偏航目标 0° → +1°，随后预告并退回 0°，俯仰目标保持 0°，两段各 10 条。未调整增益、启停控制器、动臂手或底盘，未改设备或标定文件。
- 本机 [复核记录](runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/post_oem_2144/yaw_check_B.json) 的三组共 77 帧都识别到 64 个内角点，四路快照配对通过，三组末帧错误码全零。实测偏航中位 −0.41527° → −0.39341° → −0.41527°，相对起始的角点位移中位约 0.031 和 0.007 px。同目录 yawB_go.json、yawB_back.json 中偏航力矩反馈约 +0.45 → +1.16 → +0.45 N·m。与先前负方向相似，仅约一个编码刻度的变化，无法提供有效多视角标定。未验证大幅动态跟踪，未查明小角度响应弱的具体原因。

## 2026-12-19 · 双臂重标后复核、静态测钟重试与头部取景（人工关卡）

- 证据在本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/post_oem_2144/`。用户确认已经重新标零并站立，提供 21:40 左右侧照片，授权助手单独调整头部并确认安全位置监护、净空、吊架急停、线缆及无其他人控制。此次只发布两段小角度头部偏航目标，各自提前告知。未启停控制器，未发布俯仰变化、双臂、手指或底盘动作，未改总线、驱动、设备文件、外参或 TCP。21:58 只读复查仍为原厂 stance。
- `zeros.json`、`review.json` 核实标定前备份哈希与此前记录一致，当前 14 项与 21:37 快照相同。纠正上条记录中“头部 2 轴未动”的文件含义。头部两项相对备份有 −0.459°、−0.044° 的数值变化，不证明原厂做了头部寻限。双肘文件差值为 +8.09°、+16.59°，与校准过程中报告的修正量不是同一对照。CSV 仅第 13、14 项改变。不能由一次复测推断以后所有上电均能保持。
- `phone/results.json` 按两张近正侧原照分别拟合上臂纵缝、前臂中缝及外盖几何。左屈曲约 22°，右约 19–21°。右侧肩轴有裁切，照片未与控制器硬同步。补查原厂包 21:40:13–40，双肘中位约 −22.62°、−22.01°。挪回后 21:44 第一窗 1695 条反馈，双肘 −22.23°、−21.73°，力矩反馈 −1.43、−1.62 N·m，错误码全零。之前约 35° 的外观与反馈差异已不再出现。五个原厂标定包每 2–3 秒抽样，最大屈曲约 32°，不代表实际峰值。原厂肘部参考是伸直端，不能据此确认约 137.5° 深屈过程的实机负载。
- `preflight1/preflight.json` 完成只读六姿态路径检查，3008 个采样通过。当前沿旧外参投影的桌高约 153.88 mm，比旧参考 134.69 mm 高 19.2 mm。覆盖区最小标量桌距 117.02 mm。旧外推范围最低余量 9.0 mm，未复现重标前的 7.82 mm 近场触发。另做[离线路径回放](runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/post_oem_2144/path/说明.md)。最初两组 `stance1/2` 无可靠跨机钟差，限于静态图和模型对照。用后续测钟成功的 `sync1/2` 各选投影桌高最高帧复核，均通过 3008 个采样。未验证遮挡区、腕线、实际抬臂或深屈肘跟踪。
- [静态测钟](docs/相机时序与采集验收.md) 首次订阅 2 秒仍为 raw 时，继续测钟并多等 2 秒重取一次快照，保留首次原因。未改变配对门限。两次现场复测均取得四路图像，第二次确实从首次失败恢复，钟差 +91.5 和 +86.1 ms，半宽 7.0 和 4.7 ms。共 53 对头彩深图，每帧均检出 64 个棋盘角，关节配对名义残差最大约 0.52 ms，不含估钟不确定度。板外两黑叉相距约 527.8、527.5 mm。地板拟合到棋盘中心约 949.8、949.9 mm，不能代替机身绝对外参。
- 头部取景沿用先前临时限制。单轴绝对目标与单段变化均不超过 4°，步长不超过 0.1°、间隔 60 ms。仅原厂站立、硬件就绪、无标定、反馈来源及执行端正确且无其他控制输入时取景。关节、力矩、指令、故障及遥控反馈新鲜度 100 ms，头部跟踪差 1.6°、其余 26 轴相对起始 1.5°，目标回读起止容差 0.05° 和分步容差 0.35°。此次临时检查同时观察遥控来源、摇杆非零或按键变化。异常只会停止后续发布，不能替代急停。第一次只读检查把自身的观察订阅也算入，未发布，排除自身后重新核实 TCPROS 对端为原厂管理节点。未将这些临时检查加入生产运动流程。
- [偏航曲线](runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/post_oem_2144/yaw.svg)与 `head_review.json`。21:53–21:54 偏航目标 0° → −2° → 0°，俯仰目标维持 0°。两段各发布 20 条，原厂包头部话题各录到 16、20 条，电机位置目标和关节指令均达到对应终值。偏航反馈 −0.415° → −0.437° → −0.415°，电流 +0.110 → −0.232 → +0.110 A，力矩 +0.453 → −0.956 → +0.453 N·m。稳态跟踪差一度为 1.56°。去程棋盘 64 个角点位移中位数 0.048 px，恢复后约 0.017 px。未扩大行程，未在负向目标持续加载。未确定静摩擦、控制响应、布线或其他机械原因。
- `recordings.json` 中 11 月 12 日本地 bag 的偏航和俯仰反馈跨度分别为 36.48° 和 48.28°，12 月 2 日样本则近似静止。两份均无头部指令，不能验算当时的跟踪误差。项目 VR 跟随与本次取景均使用绝对角度话题，但目标时间序列不同。当前观测没有形成不同转轴的有效头姿，不能据此重算完整相机到机身外参。左右手也未产生独立捏合中心样本。
- 测钟与几何单测 32 项通过。ASPIRE 回归排除 `test_box_env.py`，184 项及 22 个子测试通过，见 `suite.txt`。变更的静态采集模块和测试通过 Ruff、格式检查。

## 2026-12-19 · Kuavo 4 Pro 原厂双臂自动限位校准与站立只读复核

- **驱动只读核查（`Multi-turn_Encoder_mode`）**：反汇编下位机实装 C++ 驱动 `libruiwo_actuatorCXXLib.so` 的 `parse_config_file()` 与 `initialize()` 证实，当前 C++ 驱动不解析 `config.yaml` 中的 `Multi-turn_Encoder_mode` 字段；而在 `load_kuavo_real.launch cali:=true cali_arm:=true` 启动时无论该字段真假，均会向 `0x01..0x0C` 12 个锐沃手臂电机发送多圈清零 CAN 帧（`ID=0x600+id`，`67 06 FE 00 00 00 00 76`）。
- **原厂双臂自动限位校准执行（21:24–21:35）**：操作员确认悬空、净空充足并放松双腕线后，先在下位机留存 `arms_zero.yaml.bak_20261219_pre_auto` 与 `offset.csv.bak_20261219_pre_auto` 备份；随后执行 `load_kuavo_real.launch cali:=true cali_arm:=true` → `a` → `2`（逐组确认）→ `1`（仅校准手臂，不动腿和头）。7 组共 14 个手臂轴（2 个 EC 肩电机 + 12 个锐沃电机）全部以「检测到位置基本不变」触达机械硬限位，无超时与故障，并平滑回到 0° 零位。主要零偏修正为左肘 J4 `+14.21°`、右肘 J4 `+19.41°`、左大臂旋转 J3 `+9.56°`。
- **急停与保存处理**：14 轴回到 0° 零位停在 `按 's' 保存校准结果` 时操作员误拍急停；校准进程仍在保存提示处且新零点已完整算好在内存中，经操作员确认后发送 `s` 写入 `arms_zero.yaml`（12 轴更新，头部 2 轴未动）与 `offset.csv`（第 13/14 项由 `51.5896 / 85.2396` 更新为 `49.3132 / 80.8039`，腿部 12 轴未动），随后正常退出校准程序。
- **站立只读验收（21:37，零运动）**：操作员旋开急停并正常站立后只读采样 314 帧 `/sensors_data_raw`、315 帧 `/sensor_data_motor/motor_pos`、316 帧 `/sensor_data_motor/motor_cur` 与 1 帧头部图（留档于 [post_cali_standing_snapshot.json](runs/aspire/real_loop/oem_cali_20261219_2135/post_cali_standing_snapshot.json) 与 [head_post_cali.jpg](runs/aspire/real_loop/oem_cali_20261219_2135/head_post_cali.jpg)）：
  - 28 轴电机错误码全为 `0`。
  - 双臂静站反馈对称：左臂 `[+7.97°, +0.17°, -0.66°, -22.40°, +0.15°, +0.11°, -0.02°]`，右臂 `[+8.29°, -0.55°, -0.23°, -21.86°, +0.03°, +0.09°, -0.02°]`。
  - 静站力矩较 20:57 明显改善：双肩 J1 由 `-0.31 / -0.05 N·m` 转为正值 **`+1.12 / +0.51 N·m`**（落回 v45 `20°` 静力学预期区间）；双肘 J4 由 `-3.30 / -2.61 N·m` 显著下降至 **`-1.62 / -1.82 N·m`**；头部画面左右下角已不再伸出双小臂。
- **21:40 双侧正侧面实拍目视复核**：用户上传左右双侧站姿照片，目视确认双大臂均微后倾（与反馈 `+8°` 一致）、双肘均仅自然微屈约 `20°`（此前 55° 深屈偏差完全消除）、左右小臂与手腕及灵巧手完全共线平直对称（此前左腕后翘已消除），同时证实急停掉电重启后本次原厂零点完整保持。
- **尚未验证项**：尚未基于新零点重做双臂 6 点手眼标定、独立留出几何误差核验以及真机抓取测试。

## 2026-12-19 · 双肘实物、反馈与昨晚标定记录复核

- 20:54、20:57 在站姿只读采集，随后用户确认可靠支撑、退出控制并防误启动。21:04 复查原厂为 initial，控制与硬件节点离线，管理节点有过期注册，就绪标志仍为 1。未发运动、总线复位或标零指令，未改设备、外参、TCP、桌高或运行门限。工作树仍为现场的 `feat/aspire-l2-cal-stream-20261218`。
- [本机详细记录](runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/elbow_2053/双肘复核.md)与[四照片投影对照](runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/elbow_2053/双肘对照.html)仅存于本机。两窗共 3677 条关节反馈。20:57 左右 J4 中位约 −20.11°、−20.41°。电机位置与关节反馈的臂轴中位差小于 0.00008°，没有独立圈号。手机同侧两视角仅拟合前臂环缝、腕前盖，左、右屈曲约 54.9°、55.2°。头图地面和左腕板朝向独立于生效外参，条件估计左肘 54.6–55.7°。静站电流换算的力矩也偏向较深屈曲。手机与反馈未硬同步，焦距、外壳、其余轴及摩擦均有不确定性，不能按此写零位。
- 用户回忆昨晚做过双臂自动限位。用户提供的历史会话能核实进入标定菜单、左 J3 单轴调整和之后左 J4 文件变化，未见两肘自动寻限完成的逐轴结果。历史第 37510 行左 J4 为 −1.9787 rad、−35.35 N·m。原七轴最大跟踪误差没有轴号，右臂深屈段晚间阶跃约 19.49°，三姿腕盖差分也支持右肘的角度对应关系发生变化。历史 41221、41227 行停控后按方向及零位换算双肘约 +26.88°、+27.15°，超过长臂模型 0° 伸直端。旧脚本调用了会发帧的复位接口，本次只核查文本，未复跑。静止角度对称或 `Multi-turn_Encoder_mode: False` 均不能证明跨上电掉圈。缺少同一机械基准下的成对记录。
- 54 对图像全部检出 64 角点。12 月 18 日 20:52 六姿腕盖留一验证，单独拟合外参误差中位 34.6 mm，联合肘角估计后为 7.3 mm，但与地面和 IMU 的上方向差约 7.1°。加入地面约束后用今天另外三组左腕架外端复核，假定肘屈曲 55° 或 60° 仍差约 28–32 mm。未用腕架代替抓取中心。相机到机身、双手固定抓取手型 TCP 和真机动作均未验收。当前应先核实两肘机械基准，避免用深屈路径试探。
- 本次离线光学、外参对照、地面约束复核及对照页脚本在格式化后复跑，三份 JSON 与对照页哈希一致。已检查本机页面首屏与原照投影。未改变生产程序，未部署。

## 2026-12-19 · 有限桌沿复核、抬臂指南回放及修复后腕架定位

- 最终 ASPIRE 回归排除 `test_box_env.py`，182 项和 22 个子测试通过，见 `table_fix_2039/all_final.txt`。新增 15 项覆盖桌内、真实远景、遮挡、孔洞、近场、抬臂关键帧一致性及预检失败不进入远程脚本。首次补测发现同一端点会被下一段覆盖，修正等距时保留首次段名后全量复跑通过。整手、支撑面、回放及新增测试的 Ruff 和格式检查通过，真机后端语法与 git 空白检查通过。20:51 最后只读查询仍为 stance。
- 在现场使用的 `feat/aspire-l2-cal-stream-20261218` 工作树上修改。只读订阅和预检，未执行举臂、试抬、切换控制、调零、部署、写入设备或覆盖相机与双手标定。以下本地目录相对 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/`。
- 20:39 `postrepair_photo_2039` 28/28 对均检出 64 个棋盘角，配对深度和实际关节时差绝对值最大 7.02 ms，最后一帧故障全零。20:38 四张手机照片与这组关节为相邻时间的静态对照，没有硬同步。棋盘中心相对 20:32 变化约 0.27 mm。
- 修正 `HandGuard` 按 X ≥ 270 mm 无限外推桌面的问题。以当帧桌高附近深度构造有界凸包，只有在保护高度以上、膨胀后桌沿之外、10 mm 三维邻域投影框内每个像素都可确认更远时，才排除该点的桌面误判。缺测、被遮挡、低于保护面或没有足够桌面点，继续按旧规则保护。保留原桌距 5 mm、障碍 10 mm 和掌指接触限定。覆盖区最小桌距和近场点单独报告。
- 新增近场检查，标定始终使用。普通 L2 如有手部点依靠桌沿修正才通过，则也检查本条路径更早的收臂阶段。原 X < 270 mm 或比保护面低超过 12 mm 的有效点到整手采样点距离 ≤10 mm 时拦截，包含疑似机身附件。六点标定插值从 0.012 rad 加密至 0.008 rad。相机视线判别、范围、计数和新增门限详见[有限桌面与近场复核](docs/场景预建模与标定门限.md#有限桌面与近场复核)。独立举臂脚本本身不包含此传感器检查，已明确其适用范围。
- 20:32 旧预检首次触发点重放解除桌面误报。原实测起点的两种插值合计 674 个触发点次，在 57 张旧帧及新帧上复查，均有桌沿外远景证据。不是 38418 个独立观测位置。20:44 再走真实只读 `check_calibration_path`，3024 个模型采样、434 个原桌距低点判为桌外，覆盖区最小标量桌距约 109.94 mm。结果仍为未通过，左手食指到未分类近场点约 7.82 mm。该点很可能属于随手移动的腕架，不能据此声称发生了真实接触。见 `table_fix_2039/preflight_new_2044/preflight.json`、`old_hits_in_new_frames.json`。
- [抬臂指南](docs/手臂举起至抓取准备态使用说明.md) 和六姿态程序的左右前三个关键帧逐项一致。后摆肩和屈肘同步插值，第二段保持深屈肘贴身抬高，随后前伸。新 `calibration_replay --raise-pose` 按指南默认 0.15 rad/s、20 Hz 逐臂离线检查往返。高位与准备位的左臂第一段均在 7.81 mm 处遇到上述近场点，右侧没有该项触发。高位腕心名义机身 Z 为左 373.83、右 373.69 mm，不能当作实测。详见 `table_fix_2039/high_checked.json`、`ready_checked.json`。12 月 18 日 20:52 旧六点反馈用同一模型反算，腕心比目标低 1.4–10.4 mm。该批右臂 tuck_back 结束最大轴误差 0.3965 rad，没有确认是哪个关节。
- `air_feature_2002/repair_cause/` 中 `invariant.json` 和 `phone_compare.json` 比较三次站姿。左腕 J7 修复前后，相机光学系板外端中点位移约 84 mm、面法线转约 28°，和名义反馈预测的约 3.4 mm 不同。修后两次观测外端位移约 1.7 mm，反馈模型预测约 2.1 mm。修后腕盖与前臂在两张手机侧照中的方向差约 2.5°。20:39 腕架平面相对棋盘约 6.6°，模型相对 IMU 水平面约 38.8°。二者还依赖台面水平程度、支架几何、光学深度及惯性测量，不推导具体零位值。
- 设备普通 URDF 与 Drake 整机 URDF 的 J4 均无固定旋转，绕 +Y，范围约 −150° 至 0°。核查本地姿态、坐标和角度单位后，`table_fix_2039/arm_chain.json` 仅用左前臂与腕前盖外观作单轴假设比较。不同焦距下，屈肘差异比只调整肩俯仰、上臂旋转或腕角更能同时解释左右架投影和头图板面方向，但不足以确定机械原因。若偏差在运动范围内恒定，指南深屈肘段可能越过模型限位，不能用独立脚本绕开。需独立核验两侧实物肘角与反馈的对应关系。
- `mobile_summary.json` 以三张手机图 97 个黑格中心及躯干锚点试算光学系到机身外参，按整张图留出时中位重投影误差约 30、59、24 px，焦距假设变化时平移解不稳定。未写入候选。没有取得相同手型下双腕与抓取中心的独立多姿态数据，未验收双手 TCP，未抓取或导出训练数据。

## 2026-12-19 · 用户修正左腕 J7 后的站姿复核

- 20:32 用户报告修复并已站立。只读回查为 stance。用户观察左右腕基本对称，未碰触或拉紧。上传的剪贴板文件实际为 BMP，内容为先前诊断截图，没有把截图里的操作说明当作现场命令。助手未启停控制器、发送运动、标零或改变真机配置。证据路径相对本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/`。
- 对比 `zero_compare_2011.json` 和 `repair_zero_2032.json`，14 项中仅左 J7 改变 −28.8°，EC 文件校验值与本地留档一致。配置该轴减速比 25，多圈模式标志为 False。差值等价于电机轴两圈，不能据此认定编码器曾丢圈或预测重启后状态。1.5 秒只读窗口中收关节 922 帧，故障 1466 帧，故障码与摇杆轴值为零，收到 1 条零速度。左、右腕 J7 反馈中位约 +0.058°、+0.087°。
- `repair_stance_2032` 的 28 对均检出棋盘 64 点。深度至配对关节的绝对时间差最大 0.496 ms，重投影中位 0.182 px，黑叉间距中位 528.28 mm。沿用相同取样区域，20:09 → 20:32 旧外参投影高度 148.79 → 160.88 mm，棋盘离地估计 949.34 → 949.36 mm。此处只说明相对变化，不代表绝对精度。
- `repair_stance_2032/preflight_readonly/preflight.json` 实测既有只读预检未通过。首个触发为左无名指抬升段模型桌距 4.69 mm，原门限 5 mm。`point_check.json` 复算该点位于机身前方约 270 mm，同一横向位置的可见箱沿还远约 182 mm。旧标量平面过度外推，不能把 4.69 mm 当作实测净空，也未因此绕过检查。
- 上沿左侧近场深度中位变化约 −49 mm，右侧约 +1 mm。若将近场区域视为静止障碍，修复后离线左食指最小模型距离为 7.2 mm，按头角换算约 5.3 mm。若视作腕架本身，左右两簇与名义腕架位置仍不符。上轮手机照片推得的额外前臂折曲假设能解释部分偏差，不能据此确认机械角度或写入。证据见 `air_check_2002/summary_2032.json`、`air_replay/checked2032_*.json`、`air_feature_2002/repair_hypothesis_check.json`。没有执行六点轨迹或重标机身外参、两手 TCP。
- 发现含零中位数产生半深度伪点，新增离线 `static_depth.observed_median`，只取非零回波的下中位，全缺测保留未知。应用于空中路径复核和地板参照，报告稀疏观测数量，不新增任何动作、启动、录制或导出门限。三套姿态回放各 3026 个样本。13 个聚焦测试及最终 ASPIRE 回归（排除 `test_box_env.py`）167 项和 22 个子测试通过，计数有重叠。四个相关文件 Ruff 及格式检查通过。未验证断电后的重复性或实际抓取。

## 2026-12-19 · 区分左手相对前臂的后斜与左腕相对模型的位置偏差

- 用户提供 20:20 的左腕近照。20:22 及 20:23 只读核对原厂为 initial，运动节点离线。一次 1.5 秒抽样没有关节和电机故障反馈，不能把之前站立时的反馈当作近照对应角度。未发任何动作、启停或标定指令，未改配置及门限。
- 以图像向下为基准，图中右侧为机器人后方。近照用原始图像的前臂中缝及叉架直边与下段银色腕盖两侧比较，投影折角约 25.6°，选取边组合约 25.1–26.3°。掌指边缘同向倾斜。v45 原网格对应腕盖外形本身沿前臂方向接近直线。此前 20:10 的站立侧照可见近似方向，手选短边组合约 17–31°，透视与遮挡影响较大。两个数都不是编码器零位或可写入的补偿量。
- 20:09 同步静态 27 对中，左右肘角中位均约 −20.11°，左、右末级腕关节分别约 0.00°、+0.04°。20:13 的反馈也接近该腕角。近照中后斜主要出现在左腕以下。按 v45 关节轴方向，优先核对左 J7 的实物中位和反馈、末端安装及腕架线束受力。无同一时刻同视角的双腕测量，不能由单侧照片断定两手相差多少，不能判定某轴故障。前次左腕相对模型偏前与本次手掌相对前臂后斜的参照不同，二者不矛盾。
- 本地复核位于 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/air_feature_2002/` 的 `wrist_compare.py`、`wrist_compare.json` 和 `wrist_side/`。图像投影对照复跑结果一致。停稳后腕部重力负载只做假设性分析，未确认实际负载、制动、被动姿态或机械零位。未改真机运动代码、零位、相机外参或两手 TCP。

## 2026-12-19 · 双臂空中标定前的姿态偏差与近场干涉复核

- 继续在现场工作树 `feat/aspire-l2-cal-stream-20261218` 上操作。用户现场完成清场、起身和退出控制。助手仅查询、订阅和做本地离线计算，未发布动作、试按遥控器、切模式、启停控制器、安装配置、重标关节或运行双臂标定。以下证据目录相对本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/`。
- 20:03 `clear_air_2003` 在 initial 下 28 对均见棋盘，未收到关节。20:09 `air_stance_2009` 站立态 27/27 对均有 64 个角点，重投影中位 0.179 px，校时后深度到关节最大时间差 0.491 ms，末帧故障全零。两叉间距中位 529.03 mm。相对 19:26 旧投影高度 156.16 → 148.79 mm，同一地板选区的棋盘离地变化约 +0.75 mm，见 `air_replay/table.json`。再次重站不能复用旧路径净空。
- 20:11–20:13 仍读到 stance 和运动反馈，已提醒现场。20:14 控制节点退出时，状态机两次返回 climb_stair，日志显示楼梯检测服务超时。原厂配置中切入该状态和真正的 stair_climb 为不同事件，未据此认定执行爬楼。20:15 再查为 initial，管理端点拒绝连接，运动节点不存在，1.5 秒未收到关节、故障和速度指令，525 帧摇杆轴为零。硬件就绪参数仍是 1，不用软件状态代替物理失能确认。见 `confirmed_air_2015.json`、`confirmed_air_signal_2015.json`、`h12_events_2014.json`。
- 新增 [空中标定路径离线复核](docs/场景预建模与标定门限.md#双臂空中标定前的离线几何复核) 和测试。20:09 三种组合各 3026 个采样，含实际起始角与回程。按原外参，前臂第 5 轴外壳至假设箱体最近左 83.1、右 75.3 mm。同侧第 5 与第 3 轴最小模型间距 32.7、32.8 mm。原检查在机身前方 270 mm 处截断，会漏掉低处物体。两处近场点若当作静止凸包，初始收臂左食指最近约 13.3 mm，按头角换算约 11.2 mm。右中指分别约 25.0、27.0 mm。独立距离算法结果一致。见 `air_replay/fresh_*.json`、`air_check_2002/说明.md`。该几何诊断未接入动作放行。无新增运行门限。
- `air_check_2002/attached.json` 复核 20 组 539 帧。空地上也能见到画面上沿黑色结构，左臂异常时和恢复后的可见性不同，支持腕部附件假设。20:09 名义支架投影在画面外，现用外参下与两点簇的凸包最近差约 121、162 mm，不能直接删除这些点。其余可见散点的独立粗筛见 `air_check_2002/other_visible_air_stance_2009.json`，只用于对照，未覆盖完整环境。
- 对照设备发布的 22 个模型关节和本机 v45 对应字段，父子关系、坐标与可比轴相符。当前 `arms_zero.yaml` 与设备上的 `.bak_20261218` 校验值相同。20:13 约 2 秒反馈中位数，左、右肘 −20.59°、−20.44°，目标与反馈最大差约 0.76°，TF 与实际反馈角中位差小于 0.001°。这些量可以同源，无法证明物理零位。见 `air_replay/feedback.json`。
- 三张手机照片不使用头相机外参定位，基于肩、颈和肘的近端特征拟合相机位置，独立留出的左腕特征像素误差约 113、123、79，侧视和正斜视中只调整前臂折曲假设后约 10、20、7。手机焦距与点选扰动下左腕架向前偏的方向稳定，右侧证据较弱。前臂假设再与未参与拟合的头图近场点对照，20:09 左腕区域至模型表面的中位距离从约 158 降至 44 mm，仍有较大残差。手机未同步且无精确内参，不能唯一归因。用箱角和黑叉做独立手机交叉检查，解受焦距影响明显，不写回外参。
- 旧轨迹肘角最小约 −137.5°，距模型限位约 12.5°。若照片中差异由固定肘部角度差引起，现有路径可能越过限位。未执行此路径。见 `air_feature_2002/{phone,phone_sensitivity,world_check,independent_test,limit_sensitivity}.json`。历史六姿态的腕架孔中心比较也不一致。下一步需要现场用实物基准核对两侧肘部及腕架与反馈的对应关系，方可评估动作。现用外参、零位、视线补偿和双手 TCP 均未改，未做实抓验收。
- 五项新增离线测试通过。ASPIRE 回归排除 `test_box_env.py` 后 165 项及 22 个子测试通过，见 `air_replay/regression.txt`。新增模块和测试 Ruff 与格式检查通过。三份新站姿报告均核对每段最小距离不大于终点距离。

## 2026-12-19 · 不用夹具的相机局部标定、泡棉选点和双手 TCP 复核

- 仍在现场使用的 `feat/aspire-l2-cal-stream-20261218`。19:47 至 19:57 在原厂 initial 下只读采图。现场确认支撑、防误启动、电源未通电且没有连机器人。未启停控制、切模式、移动机器人或抓电源。站立关节反馈缺失，不把其他站姿的关节用于本次静态图。下列目录均在本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/`。
- `supply_1947`、`supply_1949` 各 28 对，用户量得小电源 122 × 49 × 32 mm。人工选择顶面四角、不以尺量约束拟合，左右两次测得 123.6 × 48.0 × 30.8、123.5 × 45.7 × 30.1 mm。线缆遮挡第一组棋盘，该组仅作电源尺寸对照。取走电源后 `bare_x_1950` 和 `check_scene_1952` 各 28 对。两次 X 间距中位约 528.17、528.09 mm，量尺约 530 mm。首组深度棋盘变换固定时，第二组两个 X 位移分别约 0.11、0.08 mm。只是同机位短时重复性。结果存于 `check_scene_1952/repeat_markers.json`。
- `foam_x_1954`、`foam_swap_1955`、`foam_mid_1957` 各 28 对。首摆和换边各检出全部 64 个内角点，橙块高 49.16、49.06 mm，蓝块 48.00、48.10 mm。两次底面中心相对黑叉水平偏差分别为橙 0.9、3.5 mm，蓝 1.1、2.5 mm，含人工摆放和选点误差。中央组橙块高 48.94 mm，遮挡棋盘，沿用空场局部解，按两侧 X 核对变化约 0.12、0.06 mm。现场共 196 对静态头部彩深图，无机器人动作。
- 新增 `table_target` 和 `ray_offset_audit`，使用说明与全部离线筛选见[无夹具复核](docs/场景预建模与标定门限.md#无夹具时核对相机和泡棉选点)。`foam_local_check.py` 只用首次摆放的两个位置拟合 L2 视线补偿，约 16.2 mm。26 mm 原值与该候选相比，交换后橙块的视觉 XY 距离中位数为 4.32 → 3.52 mm，蓝块 11.13 → 3.77 mm，中央橙块 3.96 → 3.47 mm。`standing_replay.py` 使用早先 17:46 站立姿态 25 帧和彩深数据，原整桌估计下橙、蓝分别 4.75 → 3.15、10.31 → 4.07 mm。均为人工粗选及同源深度的静态回放。顶角整体偏移 1 像素，拟合值可变至 13.28–19.22 mm。未验证实际抓取或不同机位的泛化。
- `markerless_camera/report.json` 用 12 月 18 日六姿态前臂和腕部刚性网格拟合，整姿留出后沿可见面视线检查每姿中位绝对深度差 10.0–41.2 mm。分臂解平移相差约 132.6 mm，旋转相差 43.68°。另用 `markerless_camera/caps.json` 对照外壳腕盖代理点，逐姿留出三维误差约 23–47 mm。历史姿态无逐帧时序真值，左臂零位又曾变动。两种机身外参候选均不采用。
- `empirical_grasp/report.json` 复核 19 个历史包，17 个成功片段只有彩色图和关节等反馈，无深度。低运动子集用不同日期的相机外参推算，左右腕局部点分别变化 51.1、27.2 mm。可见部分的颜色质心会受遮挡。该实验筛选条件只用于历史回放，详见报告 filters。`hand_geometry_check/report.json` 用 v45 臂和 v49 手的名义模型估计理想 50 mm 方块的两指接触中心和夹持轴。旧配置是瞄准离桌 15 mm 点的经验偏移，手型也不一致。旧三轮试提时手指反馈映射到模型出现指节重叠，不能把几何接触中心直接写成实机 TCP。
- 离线结果汇总为 `no_jig_summary.json`，未覆盖现用机身外参、深度比例、双手 TCP 或视线补偿。对比前一轮两个标定文件的 SHA-256 一致。没有新增运动、启动、录制、导出门限。未测新手姿或进行抓放验收。ASPIRE 回归不含 `test_box_env.py`，160 项和 22 项子测试通过，见 `no_jig_regression.txt`。新增四份 Python 文件 Ruff 及格式检查通过。视线补偿 CLI 重算和已存报告一致。

## 2026-12-19 · 重启桌高差、意外行走后复核及局部棋盘标定

- 继续使用现场原工作树 `feat/aspire-l2-cal-stream-20261218`。下列相对路径在本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/` 下。本轮仅查询状态、订阅图像、姿态、故障与静态 TF，未发送任何机器人动作、切换模式、启停控制器、覆盖设备文件、改零位或复用走动前的路径。
- 现场人员报告误碰遥控器后机器人走动，已急停并重新站立，无伤害、碰撞或持续异常。19:25 原厂状态为 stance，控制进程已换。事后约 3.2 秒内收到 1116 帧摇杆轴值和 3191 帧电机故障码，均为零。只收到一条零速度指令，不能反推起步时的指令来源。见 `after_walk_monitor_1926.json`。人员随后确认可靠支撑、退出控制并防误启动。复查为 initial，管理节点端点拒绝连接，硬件与控制节点已查不到，硬件就绪参数仍为 1，不能据此独立认定全部失能。
- 新增离线 `pipeline.aspire.table_drift`，复用 `board_height` 的平面，按相同外参分解投影高度，并提供按实测头角换算的平面及地板参考。四组分别为 17:52、18:54、19:21、19:26，共 110 对，结果见 `restart_diagnosis.json`。固定外参高度为 139.24、153.34、153.45、156.16 mm。重启前后 +14.10 mm 分为垂距缩短贡献 +6.60 mm 及倾角、取样和拟合余项 +7.50 mm。前方 350、500、700 mm 位置的旧外参平面变化为 +10.84、+14.16、+18.59 mm，不作全局补偿。复现命令与诊断取样参数见[标定说明](docs/场景预建模与标定门限.md#重启前后桌高复核)。无新增运动、启动、录制或导出门限。
- `background_restart/report.json` 仅从图像估计相机到地板的垂距缩短 5.60 mm，到背景白板缩短约 67 mm。五种地板区域、三种测点方法下的箱面离地变化为 −0.51 至 +2.28 mm。背景纹理少，光流只作辅助。`background_after_walk/report.json` 因部分组无法跟踪白板，仅报告平面。用户不记得关机时哪些设备曾移动。现有证据更支持重站相对位姿变化，不能确定吊架、双脚、机身、支架有无各自移动。
- `base_restart/report.json`、`base_after_walk/report.json` 独立从深度大范围拟合及 v45 模型测算，17:52 到 18:54 机身俯仰反馈变化约 +1.58°、头俯仰 −0.52°。两脚分别推算的位姿相差 5.30 mm、0.63°，每组 IMU 仅一个不同四元数。`gravity_check.json` 由姿态及旧安装预期相机下俯增加 1.08°，两块裸箱面取样约 1.16°，地板约 1.55°。离线工具较大范围台面取样约 1.27°。符合站姿变化的方向，不提供绝对外参真值。行走前后不可再假定双脚固定。
- 19:33 查询 `/tf_static`，`head_chain_readonly_1933.json` 的头末端到彩色光学系合成变换与 11 月 20 日已有记录一致。与本机生效文件用记录头角逆推的安装相差 42.67°、122.19 mm。用 19:26 的头角和 IMU 分别推算光轴俯角为 10.14°、52.42°，当时地板约 54.23°。见 `compare_mount.json`。两份参数不能互换，亦不能据此判断相机实际移动了上述数值。四组投影始终读取同一本地文件。
- 现场量得面向机器人时近机器人长边左端离地 965 ± 10 mm。按原图约 (15,120) 去畸变后对应深度 (11.54,118.56)，27 帧附近 11×11 均无深度。用可见裸箱面外推该端，结合附近可见地板估高约 957 mm，六个近地窗口约 953–958 mm。地板主平面外推约 953 mm。只作粗查，不把棋盘中心约 949 mm 和角点直接比较，不调整深度比例。见 `floor_crosscheck/corner.json`。
- `board_after_walk/report.json` 各组按图像时戳排序，前 13 或 14 帧拟合，后 14 帧检查。19:21 至 19:26 沿用同一相机到棋盘矩阵时，转正图左叉、右叉和深度板心分别偏移 10.40、27.57、16.73 mm。分别拟合后偏移 0.48、4.16、0.09 mm。四组两叉间距中位数 526.43–528.13 mm，量尺约 530 mm。棋盘取 164 ± 1 mm，最新纯彩色解的平移尺度影响约 ±4.14 mm。仅在 `board_after_walk/temporary_camera_to_board.json` 保存 19:26 当时相机相对棋盘的局部解，同姿态分帧验证不等于独立空间验收。
- 手边只有泡棉、纸盒、棋盘和尺子。无独立机身基准、固定捏合中心的刚性标记及左右手分姿态留出记录。未验收相机到机身或两手 TCP，未覆盖生效文件，未试抓或导出训练数据。建议先具备相对 50 mm 抓取中心有已知偏移、可重复定位的刚性标记，再按已有固定头姿方案分别取得两手拟合位与独立验证位。

- 本轮最终 ASPIRE 离线回归排除 `test_box_env.py`，155 项及 22 个子测试通过，详见 `restart_regression_final.txt`。覆盖同一台面相机下降、局部斜面、头轴旋转、反馈缺失和错误输入。复核四组已有高度一致、三次差分闭合、棋盘解旋转矩阵正交和拟合帧编号。桌高相关三份 Python 文件 Ruff 检查与格式、git 差异空白检查通过。

## 2026-12-19 · Harness 相机时序修复与只读验收

- 在当前 `feat/aspire-l2-cal-stream-20261218` 工作树继续。暂停后现场已重启，18:50 只读核对原厂为 stance、三路彩色元数据及关节话题可用。全程只订阅传感器、查状态和时钟，不发布动作、切模式、启停控制器，不改系统时钟、相机驱动、常驻服务、零位、外参或 TCP。下列采样目录均相对本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/`。
- 两类时差分别排查。关机前 `cleared_initial_1750` 腕间末帧约差 2 ms，`cleared_repeat_1750` 物理右腕原始帧间隔增长到 83–85 ms，末帧差约 522 ms。17:52 右腕时间戳中位超前接收 931 ms。17:55 两腕各 33 组 `global_time` 元数据，物理右腕的帧时刻比驱动到达时间中位快 993.30 ms，左腕晚 6.74 ms。不能固定减一秒。关机后这项单路异常暂未复现，不能断言已修好驱动。
- 重启后 `postboot_clock_1851.json` 头和腕各 48 帧均匹配同戳元数据，三路原始时间均超前下位机接收时刻约 58–59 ms。上位机只读 ROS 节点和相机发布者同主机，`upper_lower_clock_1852.json` 跨秒测得上位机快 88.64–97.40 ms。这是当时的一次区间。实际测量会变化，不以工作站时间或下位机图像接收时刻替代采集时间。
- 新增 `camera_clock.py` 和 `camera_timing.py`，头图、深度、物理双腕并行订阅及小队列配对，优先降低最老帧年龄加组内跨度。体检、几何采图、L2 泡棉阶段复核和六点采图使用共同时间。训练台显示钟差、关节相对头图的时间差、单腕代理来源及异常。未配对深度不更新实时桌高。CLI `--check-camera-timing` 只读，不调用策略。六点停靠沿用原停留动作，缺同步帧时整批无效。具体数值和失败行为见[相机时序与采集验收](docs/相机时序与采集验收.md)。
- 新增或扩展的检查包括跨秒区间宽度最多 20 ms，与最近 1 秒到达线索差最多 50 ms，测量有效 5 秒，墙钟相对单调钟变化最多 10 ms。只读腕图代理要求连续 5 帧同路同戳、计数连续，JSON 时间容差 1 微秒、窗口偏移变幅最多 50 ms。动作复核不采用到达代理。沿用提前 50 ms、过期 250 ms 和跨度 100 ms，改为逐路检查，计入测钟半宽。最近关节与头图相差加半宽最多 100 ms。体检手指、故障回调最长 1 秒。阶段沿用两组及 1.5 秒，复查预发布、切模式前和解码后，拒绝旧、重复、倒退、跨阶段复用。静态头深跨度也限 100 ms。
- 旧样本 `metadata_1755.json` 的二进制头曾被转成有损文本，离线用唯一匹配 RGB 的时间及原始光学系和 JSON 重建消息前缀。`replay_1755_timing.json` 按回调间隙分为 35 个检查时刻，24 次有稳定代理可配对，另 11 次预热或元数据未及时到达。已配对的右腕减头图中位从 +1014.23 ms 变为 +20.60 ms。没有深度，未测曝光同步。禁用代理时 0/35 通过。原始 ROS1 解包另有实测。
- 多轮 6 秒只读采样保留全部结果。早期出现 59/60、57/60、52/60，分别观察到头图停顿和钟差测量过期。调整订阅、测量重试和帧组选择后 `timing_refresh_1857`、`final_timing_1902` 各 59/60，分别拒绝一次头图和深度过期。最终配对评分下 `timing_pairscore_1903` 60/60 次有完整匹配，头图、深度、左腕各 60 个独立时戳，右腕 59 个。四路最大跨度 44.198 ms，三次钟差估计 +97.57 至 +98.10 ms。检查次数不等于独立帧数。不能据此保证连续无丢帧。
- `paired_windows_1903.json` 按 12 个独立时间窗，每窗等待两套严格晚于边界的头图、深度、左右腕和关节，12/12 均在 1.5 秒内完成，最慢 1.053 秒。各路 24 帧互不重复，最大跨度 61.56 ms，关节匹配时间差最大 15.63 ms，不含测钟误差。无运动、手指操作或真实视觉抓取试验。Web 只读脚本 `web_sync_1901.json` 实测四路跨度 28.28 ms，钟差约 +90.66 ± 4.88 ms，头图对关节约 0.2 ms。仅执行只读脚本及本地界面模拟，未重启工作台。
- 本地录制脚本附加三路彩色 metadata。转换、导入和回放记录时序诊断，保留原 bag 时间配对和已有 50/100 ms 容差，不改变帧筛选或动作来源。两份无元数据旧包分别读出 1082、1217 帧。另用 3.5 秒真机只读消息在本机封装 `passive_timing_1900/stationary_check.bag`，按本机交换映射，头/左/右 52/52/53 帧。两腕 105 帧均匹配驱动元数据，转换 50 帧、丢弃 1 帧，右腕复用 2 次。关闭诊断后写出的帧和质量结果一致。原地静止无臂手指令，动作来自下一帧反馈，禁作抓取演示。未向设备部署新版录制脚本，未实跑下位机新脚本或用此片段训练。
- 用临时 SQLite 目录实测训练台导入和回放，读回 50 帧配对与 50 组姿态，3.441 秒处有一次对齐缺帧。150 张图像均可解码。导出前的原有静止段检查拒绝本片段，未写入训练台正式索引。新导出来源文件的 `bag_camera_timing` 保留原包及导入时序，未把导入统计当作裁剪后的指标。录制详情新增相机时序表，实包显示左右腕配对差绝对值 P95 为 20.2、28.5 ms，超差计数均为零，右腕复用两次，无诊断的旧条目不渲染表格。
- 本轮聚焦相机、整手、标定、抓取、转换和 Web 的回归 133 项通过。随后补测导出来源，最终 ASPIRE（不含仿真 test_box_env）、转换及 Web 体检 162 项和 22 个子测试通过。新增时序模块、几何采图、转换模块及相关测试 Ruff 通过，录制脚本 bash 语法、训练台 JS 语法、界面模拟及 git 差异空白检查通过。完整旧执行器和 Web 后端仍有既有静态检查告警。
- 包含三路仿真录制和双回合 GR00T v2.1 导出的整组长测 164 项及 22 个子测试通过，耗时 716 秒。测试运行期间另补了两项配对选择和导出来源测试，已在上述 162 项末轮回归覆盖，两次计数有重叠。独立读取本轮模拟输出，两个回合 111 和 113 帧，三路视频逐帧解码时间与 15 Hz 表格一致，26 维状态及动作均有限。见 `sim_timing_audit.json`。模拟数据由测试框架在临时目录生成并清理，不是实机演示。

## 2026-12-19 · 清场及跨重启工作台复测

- 17:50 的两组仍有纸盒和方块，17:51 移动过程中快照不用于验收。`table_only_1751` 净场 initial，27 对可见棋盘，无关节。现场人员按原厂流程恢复站立，`clear_stance_1752` 的 27/27 对均检出 64 个角点，关节匹配时间差最大 8.15 ms（当时按原始时钟）。重投影误差中位 0.169 px，棋盘 PnP 与深度中心差中位 1.69 mm，两个黑叉间距约 528.1 mm。纸盒移开后右手原路径的可见障碍触发由 25/25 降到 0/27。17:53 只读预检 2028 个模型采样，最小手桌距 24.1 mm。
- 重启后 `crossclock_geometry_1854` 28/28 对检测 64 点，彩深中位差 13.87 ms，钟差约 +112.23 ± 4.95 ms，校时后关节配对时间差最大 8.78 ms。按 164 mm 棋盘重投影中位 0.163 px，PnP 与深度中心差中位 0.34 mm。左右黑叉用转正图框 [238,213,289,256] 及 [527,252,580,306] 做离线交点复核，间距 526.50 mm，尺量约 530 mm。两叉相对棋盘位移约 1.1 和 2.6 mm，在相机坐标中却分别变化约 54 和 66 mm。两次板面相对旋转约 1.9°。两次站姿、相机和台面未经独立固定，无法分离各自变化。
- 用旧外参对比，棋盘相对周围箱顶约 0.75 → 0.98 mm，投影台高 139.24 → 153.34 mm，拟合倾角 0.69° → 1.96°。`crossclock_preflight_1858` 实时投影台高 153.4 mm，较标定文件高 18.7 mm，2026 个模型采样下手桌最小间距 10.1 mm。28 帧可见障碍回放未触发现有检查，不是实际间隙真值。不能把时序修正当作几何标定。本次没有固定在手上的刚性标记或独立支点多姿态数据，尚不能重新验收外参及两手 TCP。

## 2026-12-19 · 控制器退出后状态复核

- 现场确认已可靠支撑并防止误启动。取回中断前的只读结果时该快照仍为 stance，17:49 重新查询原厂状态为 initial，节点管理器端点拒绝连接，硬件和控制节点已从主节点消失。另作被动订阅未收到关节、故障、控制命令帧。硬件就绪参数仍为 1，仅凭软件读数不能判定电机是否失能。记录在本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/after_stop_1749.json`。未发送运动、启停、修改配置或新增门限。

## 2026-12-19 · 纸盒实测尺寸、盒沿识别与右手路径复核

- 按用户报数将纸盒外长宽高 200 × 130 × 130 mm、壁厚 3 mm 录入本机 `runs/aspire/calibration/foam_geometry.json`，保留 50 mm 泡棉。假定两侧各一层，内口估计 194 × 124 mm。原配置保存在 `independent_1619/box_ruler_check/prior_foam_geometry.json`。未把推算值当作实测净宽。
- 17:46 只读核对原厂 stance、采集 25 对彩深，保存于 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/box_size_view_1746/`。纸盒挡住棋盘，未解出整板。黑叉交点距离中位 529.01 mm。左右顶面内区相对周边台面的高度中位分别为橙 49.14、蓝 48.21 mm，自动橙色模型取高分位得到 50.54 mm。蓝块只作本组离线分析。
- 双窄边分别保留最高 15% 的点再拟合，修复远侧边被筛掉。新图检出从 0/25 到 25/25，历史两组 53/53。当前视觉外尺寸中位 205.4 × 119.7 × 137.6 mm，最大维度偏差 10.3 mm，仍需区分估计和测量。详见 `box_ruler_check/paired_rims/results.json`。整手防碰撞继续用原始深度，无新增动作门限。标定、场景和整手测试 61 项通过。
- 离线回放右臂 cal_r2_near_lo 及离开该位置的下一段，各 25/25 触发现有 10 mm 检查。最差 −3.4 mm，位于盒沿膨胀区域。该间距不是实机接触量。没有发运动、启停控制器或修改相机、手部 TCP。

## 2026-12-19 · 仅用现有泡棉、纸盒、棋盘和尺子的静态对照

- 不输入泡棉或纸盒尺寸，重跑早先静态的 28 对和站立的 25 对图。两组泡棉相对局部台面的高度中位数为 49.895、50.58 mm，现场边长约 50 mm。纸盒外长、外宽、盒高的中位数分别为 204.3 × 126.9 × 131.7 mm 和 196.7 × 132.6 × 130.0 mm。外轮廓随视角和可见边变化，不用外宽代替开口净宽。
- 两组图的摆放不同，分别统计。结果保存在本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/box_ruler_check/unconstrained_summary.json`。只验证历史数据，不涉及现场动作、设备连接、标定写回或新增门限。尚未从这两组得到相机相对机身的真值或任一只手的实测捏合中心。

## 2026-12-19 · 固定头姿方案，黑叉独立尺量与左右手联合求解

- 同目录的 `fixed_head_manifest.template.json` 是待采的空清单，不含实测点。另用 `fixed_head_sensitivity.py` 对每臂 6 个拟合位、3 个留出位的合成数据作 50 次重复。当相机点的三个坐标各加入 1 mm 标准差的独立高斯噪声时，相机平移及左、右腕局部偏移误差的 P95 分别为 4.24、1.76、1.84 mm。该算例的手腕角、相机模型与标记装夹均视为准确，不能作为现场精度保证。
- 本轮只使用本机数据。没有登录设备、发运动或回位、启动或关闭控制器，未修改手臂零位、相机外参、深度比例或手部 TCP。上轮最后一次由助手发出的头部目标为偏航 0°、俯仰 +2°。现场之后是否停稳或复位不能从尺量结果得出。
- 复核前一轮六组共 161 对棋盘数据，目录为 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/`。沿用固定的旧外参，调整俯仰前 3 组台面标量高度中位数为 132.08–132.13 mm，后 3 组为 132.85–132.89 mm。棋盘相对周边纸箱顶面约 0.73–0.77 mm。高度依赖参考系，不能据此将标定桌高改为 132 mm。复跑 17:21、17:26 两组各 27 帧的双臂采图路径，可见膨胀障碍检查未触发。无重叠的栅格保留未知，此结果不验收完整路径净空。
- 新增 `board_reference`。用棋盘解算局部坐标，以两个板外黑叉核验，尺量只作对照。黑叉内凹角法间距 529.00–529.28 mm，中位 529.19 mm，现场约 530 mm。面积质心法中位 525.51 mm。以彩色板位姿对齐，各组相对首组的最大位移按交叉处为 0.91 mm 以内、按面积质心为 0.24 mm 以内。定义差异大于组间波动，不据此宣称亚毫米绝对精度。详见 `board_scale_check.json`、`board_reference_color_cross.json` 和 `fixed_table_summary.json`。
- 对 50 mm 泡棉做 14 组 MuJoCo 静态对照。采用早先 round_01 的左侧方块和右侧镜像，沿用当前真机 TCP 并设目标离局部桌面 15 mm，模型张手时左右掌与块的有符号距离分别为 −24.08、−17.73 mm，改成 20、25 mm 仍重叠。v49 仿真手关节映射未经现场校准，右侧场景为镜像假设，不能当作实测碰撞深度或偏移修正。脚本和输出在 `tcp_proxy/`。静站数据没有随腕移动的刚性标记或固定接触点。
- 新增 `fixed_head_tcp`，按手读取标记点和七轴实际角，支持从随腕标记的静态采图目录按时间戳汇总，两个手腕偏移独立、共用相机外参。每手至少 6 个拟合位、3 个留出位，数据有效性与可观测性检查及 5 mm 诊断项仅用于离线分析。标记分割与求解规则见[标定说明](docs/场景预建模与标定门限.md)。未新增真机动作门限。v45 运动学合成双手、注入左手 18 mm 验收误差及相关标定、整手与场景回归合计 60 项通过，四个新增模块和测试文件 Ruff 通过。尚未取得现场左、右腕刚性点的多姿态数据，未产生真机联合解。

## 2026-12-19 · 站立后头部小角度取景与固定棋盘复核（人工关卡）

- 现场操作员自行恢复站立，确认双臂正常、棋盘未动，授权头部取景并确认人员净空、吊架、急停、线缆、没有其他人控制头部。按 11 月 20 日头部取景范围，先核对实装回调、正常站立、目标角、实际反馈和话题，执行两次只读预检。预告后仅调头部俯仰，偏航目标保持 0°，俯仰目标 0° 到 +2°，共 20 条。后续只读反馈仍为 stance，故障码全零。画面变化和反馈不符，且后续画面白板旁再次有人，已通知现场停止此次取景。没有发回位、偏航变化、臂手腿控制、启停或标零。最后一次观察不代表当前现场状态。
- 本次临时脚本只在本轮运行，未安装或更改机器人程序。限制单轴、目标及单段变化不超过 4°，步幅最多 0.1°，步间等待 60 ms。要求正常站立、硬件就绪、无标定标志、原厂反馈来源和头部接收端正确。关节、命令、故障三路最近接收距检查时刻均小于 100 ms，28 轴数据和故障码有效，跟踪差不超过 1.6°，其余 26 轴相对段首变化不超过 1.5°。头目标起止核对容差 0.05°、分步期间 0.35°。发现其他头臂手输入、非零速度请求、故障或连接异常时不再发送后续步。此保护仅停止本次发布，不能代替急停或保证卸力。
- 本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/` 保存 17:19 至 17:26 六组。原姿态 80 对，调俯仰后 81 对，全部检出 64 角点并配到关节。彩色及深度到各自关节样本的最大绝对时间差分别为 8.49、8.42 ms 以内。六组彩色配对的 IMU 四元数仅一个唯一值，不能用来独立证明机身静止。测得俯仰从 +0.022° 到 +0.743°，稍后到 +0.765°。同一目标复拍不计为新头姿。
- 对照 17:19 和 17:24，头部相对转角 0.722°，彩色整板 0.062°，深度板 0.176°。排除棋盘、椅子和行人区域，以 17:21 为参照，背景刚体拟合的光学 x 轴转角幅值约 0.087°，17:25 复拍约 0.085°。按旧外参和实测头角前推，棋盘原图纵向预计变化 4.89 px，实际约 0.68 px。三次复拍同板中心相对初始漂移 7.82–8.08 mm，Z 差约 −6.04 至 −6.26 mm。仅反映上述模型的跨姿态不一致，不能直接修正桌高。历史 11 月 20 日另一组俯仰变化约 2.142°，彩色板面法向变化约 2.143°，不能从今天单段推定固定减速比错误。
- `replay_fixed_board.py` 和 `background_check.py` 生成 `fixed_board_replay.json`、`two_pose_{color,depth}.json`、`background_report.json`。背景检查的手工区域、特征和深度过滤参数均在报告 filters 中，只供离线对照。两个实测姿态的平移约束秩为 2，未求解或覆盖外参，未采左右手固定支点或更改 TCP。新增 `head_eye.rotation_consistency` 离线逐对比较转角，无新放行门限。头部、静站、棋盘、几何采集、支点、标定稳定性和抬高对照共 26 项测试通过，头部模块及测试 Ruff 通过。

## 2026-12-19 · 回到工作台后的静止棋盘检查

- 现场反馈已移回，可靠支撑、防误启动且棋盘与箱体稳定。日志显示 17:17:03 从 stance 进入 initial，17:17:05 运动节点管理器退出。两次只读查询中硬件就绪参数仍为 1，节点端点拒绝连接，无关节、故障反馈发布者。不能以就绪参数或 initial 单独推断电机实际使能状态。两份零位文件摘要与恢复后的基线一致。
- 本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/back_at_table_1717/` 保存 28 对彩深，28 对均检出 64 个角点。以普通棋盘全宽、全高各 164 mm 的中值计算，重投影 RMS 中位 0.177 px，深度反推宽高为 164.39、164.80 mm。按实测 163–165 mm 范围估算，PnP 板心光轴距离跨度约 7.74 mm。无实测关节配对，未计入手眼求解。未由助手启动控制器、发运动或写标定，未新增门限。

## 2026-12-19 · 左臂恢复后的站立基线

- 17:11 只读核对原厂状态 stance、硬件就绪 1，未进入标定模式。保存 27 对头部彩深，27 帧彩色图均配到姿态，最大时间差约 0.45 ms。末帧电机故障码全零，画面中未见可用于标定的完整棋盘。留档于本地 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/restored_baseline_1711/`。
- 仅作恢复后基线，未验证相机外参、双手 TCP 或运动净空。没有发动作、启停控制器、改配置或添加门限。

## 2026-12-19 · 恢复左臂后的独立只读复核，区分文件补偿与断电圈数

- 用户报告左臂已恢复正常。下位机系统启动时间 15:44:10，17:02:47 更新的 arms_zero.yaml 与 11 月 28 日备份摘要一致，昨晚最终版仍有备份。配置和 offset.csv 与恢复前一致。上条记录中“电机回归原厂零位”的解释保留为现场推断，系统启动时间和 Multi-turn_Encoder_mode=False 不能单独证明上电瞬间的编码器圈数。没有取得同一机械姿态下跨断电的原始编码器值。
- 昨晚最终版减去已恢复版本，仅左 J3 为 −31.551875°、J4 为 +20.000001°。本机两轴减速比均为 36，名义电机每圈对应关节 10°。J3 三次调圈有历史记录，但文件总差还包含约 −1.55°，不据此认定曾精确丢失三圈。J4 差值与两圈相符。
- 17:10 只读抽样 1.5 秒，原厂状态 stance，1,389 条关节反馈，1,494 条电机故障消息全零。左右 J3 中位数 −0.6120°、+0.6339°，双肘 −20.2832°、−19.9554°，双肘力矩 −3.2968、−3.1984 Nm。结果在本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/restored_stance_1710.json`。本轮没有发送任何运动或写入指令，未执行双臂自动标零，未验证跨断电重复性、相机外参或 TCP。

## 2026-12-19 · 断电重启后恢复原厂 `arms_zero.yaml` 并只读复核双臂站立状态

- **现象与根因**：12-19 15:44 整机断电重启后，左臂出现向内偏转数十度；原因为 12-18 晚在 `arms_zero.yaml` 中写入的 `-0.4605`（内补 3 圈）与 `+0.3580`（左肘补 2 圈）是在非多圈模式掉圈状态下做的补偿，整机断电重启且手臂端正上电后电机回归原厂零位，旧补偿反过来把左臂向内拉偏。
- **已处理与验证**：
  - 在 `initial` 停机状态下备份昨日配置为 `arms_zero.yaml.bak_20261218_final`，并将 `/home/lab/.config/lejuconfig/arms_zero.yaml` 恢复为 `2026-11-28` 原厂备份（`bak_20261218`：`zarm_l3 = 0.0902195`, `zarm_l4 = 0.008964539`）；
  - 17:05 正常站立后只读 ROS 遥测验收：0 电机故障（`error_vec` 全 0），双肘力矩对称（`l4 = -3.592 Nm` / `-0.940 A` vs `r4 = -3.395 Nm` / `-0.867 A`），双肩与腕部正常（左 `zarm_l3` 静持 `+0.707 Nm` / `+0.159 A`）。
- **尚未验证**：
  - 恢复原厂零点后的 6 姿双臂外参复采验证，以及 12-18 晚定位的 4 项抓取根因修复（抓取高度与防压桌地板、3D 臂深交叉校验桌高、`q_trim` 防压桌推偏、双臂首抓腕部特写防覆盖、`pinch_local` 偏心校正）。

## 2026-12-19 · 复核手臂转到头后停止的原因

- 只读核对实装硬件库。单轴编码器偏移调整与自动限位标定是两个入口。自动标定的提示文本包含速度持续偏低、位置基本不变、超时和逐轴停止原因。不能据此判断每种情况是否卸力、是否被接受为有效限位、是否能区分外物阻挡。普通启动的 URDF 碰撞几何报错也不能证明限位检测失效。
- 12 月 18 日该次记录是左 J3 分三次调整编码器偏移。对应 rosout 和 roslaunch 日志未检出逐轴停止原因，无法确认现场所见停转由哪一项触发。20:26 左肘高力矩记录属于另一次采图动作，不能直接归因于标零。本次未启停程序、发动作、写入机器人或增加门限。

## 2026-12-19 · 双臂重新标零授权后的只读核查，未执行标零

- 用户确认现场启停由本人操作，移位后已停稳并满足所述吊装、急停和净空条件，允许重标双臂，含右臂、左肘。未将范围扩大至头部或双腿。16:53 只读复查原厂状态 initial，硬件就绪参数 0，标定参数为假，残留节点地址连接被拒绝。未独立确认电机使能状态。
- 16:49 普通启动的报错来自 urdfdom 解析器。实机 biped_s45.urdf 的双臂 J1、J3、J4 使用 capsule。硬件标定库的自动限位过程可直接调用关节移动和电机位置接口。未能证明其有完整的几何防碰撞保护，也未证明上述报错会导致整个标定功能失效。左臂实际内旋原因仍未确定。计划书第 1、4 节现列人工关卡未包含远程驱动双臂自动找限位。未运行控制器或标定程序，未写回或修改机器人、工程和服务。
- 现场原厂 tools/get_joint_data/generate_cali_data.py 第 176–197 行将 offset.csv 第 13、14 行分别映射到左右 J1（度），将 arms_zero.yaml 前 12 项映射到双臂 J2–J7，后 2 项映射到头部（弧度）。WebSocket 保存代码按 28−14−2 只取 12 个 EC 值再补零，不能用作本机双臂文件恢复依据。未调用该接口。
- 本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/arm_zero_review/bimanual_1655/` 留存双臂核查。三份配置与 16:52 副本相同。对两文件 44 项逐一注入单项变化，区分了双臂 14 项与保护项。保持 CSV 不变回放昨日 20:08 瑞沃零位表，除双臂外检出头部 J1 变化约 −0.7213°，当前生效版无此变化。仅核对文件，不代表机械验收。未增加运动门限。

## 2026-12-19 · 机器人移位后只读核对，区分 ROS 注册残留与实际进程

- 操作员反馈双臂有活动空间。现场日志记录 16:49:26 以普通模式启动，16:49:31 进入 ready_stance，16:50:16 返回 initial，16:50:17 启动进程监控结束。未见该次启用标定参数。记录中再次出现左右臂 J1、J3、J4 连杆的 capsule 碰撞几何解析错误。无法据此确定所有防碰撞功能是否生效。
- 16:51 初查 ROS 图仍列出 nodelet_manager，最初误判节点在线，已向现场更正。复查原厂状态 initial，硬件就绪参数为 0，节点进程未见，节点连接被拒绝。1.5 秒只读订阅未收到关节或故障帧。硬件服务名仍有残留，未调用调整服务。16:52 移位后采到 28 对头部彩深，没有关节配对。前方图像边缘有人和椅子，画面不能验收整机周围净空。
- 本地留存 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/arm_zero_review/precheck_1652/`。实读的电机配置、手臂零位、offset.csv 与移位前留档逐字节一致。未由助手启停控制器、发动作、标零或写机器人配置。没有独立验证电机失能或机械零位。

## 2026-12-19 · 改写原厂单臂示例，在本地计算左侧软件零位候选并核对历史越界

- 按右臂靠墙、不能使能或改右侧零位的约束，在项目 [left_arm_zero](pipeline/operate/left_arm_zero/README.md) 改写原厂 C++ 单臂示例副本，保留下位机原工程。去掉执行器初始化、总线收发、控制和 ROS 接口。按本机实读地址和方向表核对左 J2–J7，减速比分别 36、36、36、25、25、25。左 J1 属 PA100，排除在外。仅接受明确点名的左轴并输出差异，不保存整机零位。
- 真实配置及 14 项零位快照读取成功。用 12 月 18 日原备份对照 20:08 留存版，声明只改左 J3 时发现 13 项变化、12 项越界，退出码 3。用原备份对照当前版本，仅下标 1、2 有变化，允许左 J3、J4 时未越界。此核对只比较数值，不推断电机实际使能或运动情况。
- 本机 C++14 严格编译及 13 项合成黑盒测试通过。四次系统调用跟踪涵盖真实快照、合成六轴计算、两次历史变更检查，未见访问电机设备、套接字通信或打开配置写入。复读设备上的 config.yaml、arms_zero.yaml、offset.csv，SHA-256 与适配前一致。离线证据存于本机 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/arm_zero_review/left_adapter/results/`。
- 新增限制仅用于离线数据，包含普通文件、结构、地址、方向、减速比、量程、快照摘要与选轴核对，原始帧长度、双 ID、故障码、饱和及时间检查，零位和独立非零复核各至少 2 帧、角度范围、方向及两组区间不重叠。差异核对不允许未选项有任何数值变化。未加运动门限。未获得带机械真值的原始接收帧，未确认在本机可失能采样或独立隔离右臂，未估算真实零位，未部署、未发电机指令、未改现机标定或验收精度。

## 2026-12-19 · 左臂标零前复核，右臂靠墙，未启动标定

- 操作员已移开桌子，确认桌距超过 1 米，明确要求右臂保持原位。16:36 和 16:39 只读查询原厂状态为 `initial`，关节与电机故障话题没有发布者，后一次未见硬件零点调整服务。16:36:28–29（下位机时间）取到 28 对头部彩深，无关节配对。画面中纸箱面到相机光心的水平前向投影约 0.60 米，侧墙至相机的平面距离约 0.52 米。相机投影与机身到桌边的距离基准不同，不能用来验收运动净空。
- 核对下位机 v45 启动文件、硬件插件依赖及瑞沃 C++ 驱动。标定模式初始化包含多圈归零、电机使能及当前零位保存路径，后选左侧不能隔离初始化。手臂自动限位模式有双臂准备姿态。另查原厂电机示例，选左侧只设置关节名，驱动初始化未传入侧别，示例腕部减速比也与本机不符。未发现已验证且保证右臂不动作、不改零位的独立入口。
- 复算 12 月 18 日 20:08 留存版与当天原备份，14 项中 13 项不同，包含右臂，不能推断全部发生物理运动。当前生效版与原备份仅左 J3、J4 两项不同。复读 `arms_zero.yaml` 和 `offset.csv` 的 SHA-256 与本轮开始前一致。具体证据在本地 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/arm_zero_review/左臂独立标零核查.md`。
- 未启动控制器或任何标定程序，未发运动指令、改配置或添加门限。未验证机械零位、编码器圈数和实际轴偏差。保留已验收的左肘，等待核实整机单侧隔离与机械参考，再做左侧标零和外参、TCP 验收。

## 2026-12-19 · 清场后站立观测，左臂内旋异常，暂停运动标定

- 现场用户按原厂流程再次站立。准备阶段有一组棋盘板心变化超过 50 mm，未当作固定板静态样本。站立后分别 24、26 对彩深均检出全部 64 个角点并配到 28 轴与 IMU，颜色帧与关节最大时间差分别 11.34、8.20 ms。两组重投影 RMS 中位数约 0.158、0.159 px。只有同一头姿，不能求完整安装外参。按旧轨迹离线检查清场后 24 帧未再触发纸盒障碍检查，机械零位未确认，该结果不能证明可通行。
- 用户报告左臂向内旋转、手腕姿态异常，提供两张斜拍图，确认偏转固定且未见接触、线缆拉紧或异响。暂停头部及双臂计划。只读观测 1.5 秒，左 J3 目标与反馈中位数为 0.774°、1.018°，J5–7 反馈分别 0.066°、0.109°、0.087°，1500 条电机故障反馈均为零。指令与反馈一致无法排除机械偏差。现场操作员已停稳、防止意外启动，复核原厂状态 initial，停机后无关节反馈。
- 本地只读留存配置与设备已有备份，复读校验一致。与 20261218 备份相比仅左 J3、J4 两条分别差 −31.55187°、+20°，不作补偿量。按 v45 名义模型离线分析，优先检查上臂与肘部，再查前臂、腕轴和支架。用户未看到可辨认的机械对齐标记。原厂自动标定有运动，尚缺确认的机械基准、净空与只改左侧的版本核实。详见本地 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619/arm_zero_review/现场复核.md`。
- 机器人启停和站立均由用户现场操作。助手未发任何运动或控制模式指令，未改设备文件或服务，未运行标零、外参或手部 TCP 写入。未验证左臂偏差的具体故障轴、机械状态或实际校正量。待现场原厂核查后再做多姿态验收。

## 2026-12-19 · 清场前后复测及固定棋盘、固定点 TCP 求解

- 原工作区只读检查，用户现场按原厂流程从 stance 停到 initial。停稳前 28 对图均找到 64 内角点，垫高复算 65.495 mm。停稳后仍能取头图，1.5 秒观测未收到关节帧，后续空场采图也没有实际关节反馈，不能用于手眼求解。用户取走小盒、泡棉、垫块和卷尺，横纵各 9 格实测均为 163–165 mm。清场组 28/28 识别成功，按深度平面上 7 格跨度外推宽 164.036、高 163.586 mm。取中值 164 mm 时重投影 RMS 中位数 0.1534 px，彩色板心和深度板心的三维距离中位数 0.161 mm。把格距按全宽 163、165 mm 分别代入，板心光轴距离约相差 7.46 mm。不能用中值下的吻合证明外参或量尺的绝对精度。
- 在 `runs/aspire/real_loop/mesh_check_20261219_1551/independent_1619` 保留本机复算、采图和不同棋盘尺寸的结果。旧姿态按名义 v45 几何检查，固定头姿或单转轴不能唯一确定相机安装平移。静态采集支持逐帧匹配实测 28 轴及 IMU，原始末反馈不会代替缺失的逐帧反馈。新增横纵独立格距、head_eye、stance_drift、pivot_tcp 离线求解与诊断，详见[场景预建模与标定门限](docs/场景预建模与标定门限.md)。满秩和样本分组仅约束离线求解，未新增真机动作门限。
- 本次离线运行 ASPIRE 和转换模块（不含 test_box_env）103 项及 22 个子测试通过。新模块 Ruff 通过，合成手眼和腕部固定点均能恢复已知值，独立验收组注入 12 mm 偏移未影响拟合。到清场图采完为止无运动、未改机器人文件或服务，未改生效外参、TCP。尚缺当前安装的多头姿数据、左右手固定手型支点及独立的机身坐标验收。

## 2026-12-19 · 站立前后只读采集、场景预模型与双臂标定路径复核

- 当前原工作区分支为 `feat/aspire-l2-cal-stream-20261218`。按计划书只读采集，站立由现场操作。用户确认左肘零位变化是有意调整并已验收，本次未动零位。未发布运动、手指或控制模式指令，未改下位机的代码与服务，未使用训练服务器，未重启训练台。未更新生效相机外参或手部 TCP。
- 静态采集新增 `--capture-geometry`，独立于策略、运动与标定写入。相机实拍为普通 9×9 棋盘，实测总宽约 163 mm。四组 28、28、25、28 对彩深都能检出 64 个角点。后两组同为站姿，板中心相对周边台面高度中位数 0.430 和 66.068 mm，抬高差 65.637 mm，和用户估计 65 ± 4 mm 相符。仅验证此处的相对深度。重算旧六姿态左右单臂外参，偏航差 15.302°，平移差 26.2 mm，左侧块顶探针位置差 120.1 mm，反映解对样本的敏感度，不能据此作补偿。
- 复用项目 CPU 网格配准，按现场边长 50 mm 建泡棉模型，另拟合开口纸盒和可见台面。边长保存在本机 `runs/aspire/calibration/foam_geometry.json`。壁厚未知，未推算内宽。L2 额外读取模型和叠图，保留原始深度检查。静态平放组按局部桌面测块高中位数 50.61 mm，站立两组排除棋盘后的桌面投影倾角均约 2.03°。历史三轮也已离线导出预模型。训练台只读记录、6 张图片读取和本地报告页面显示已复核。
- 修复标定加载遗漏头角与可信桌高。双臂标定采图前复用整手检查，执行入口再核对实际起点。右掌进入 `cal_r2_near_lo` 的全轨迹回放，平放组 25/25 帧触发 10 mm 障碍余量，最小 0.7 mm。垫高组盒位有变，0/28 帧触发，最小 11.4 mm。两张代表帧重放分别触发和通过。考虑到独立外参未验收与盒沿净空不确定，本次没有跑真机标定、抓取或采集动作示范。未验收实际跟踪、真实净空、左右手 TCP、分阶段视觉时序和入盒成功率。
- 本地数据及图文报告位于 `runs/aspire/real_loop/mesh_check_20261219_1551/report.html`。新增、复用的门限与后续实测要求见[场景预建模与标定门限](docs/场景预建模与标定门限.md)。新模块 Ruff、网页 JavaScript 语法、嵌入式采图和执行脚本 Python 3.8 语法、git diff --check 通过。离线测试借用另一工作区的 Python 3.12 依赖，加载本工作区代码和本地资产。
- 本次分组回归共 95 项、22 个子测试通过。ASPIRE 与转换模块除 test_box_env 外 92 项通过，test_box_env 另有 3 项通过。剩下的三路仿真录制与双回合 GR00T 导出长测两次收到终止信号，退出码 143。复核已生成的左侧仿真回合，3 路视频各可解码 111 帧，Parquet 状态与动作均为 111×26、有限且时间戳对应 15 Hz。未完成右侧回合与整套数据集验收，未将仿真产物当作实机样本。

## 2026-12-18 · 原工作区 L2 泡棉抓取分阶段核验和独立标定复核

- 在当前使用的 `feat/aspire-l2-cal-stream-20261218` 工作区改动。抽出左右手、逐次开合的反馈汇总，保留每次试提和后续搬运样本。训练台加载有原始事件的旧摘要时在内存重算。对 L2 动作的掌、五指及开合路径做桌距和深度障碍采样检查，使用有效参考与本帧桌高的较高值。有采图臂角时按实测起点预检，执行前复核起点。
- 泡棉关键词启用橙色目标的预抓、下探、闭合、试提检查，锁定模型自动改标定。按物理手保存头图、腕图、手指和阶段结论，试提不通过中止并提示人工接管。仅做分段放行与中止，未实现连续视觉伺服。说明见 [泡棉抓取闭环与外参、TCP 复核](docs/泡棉抓取闭环与外参TCP复核.md)。
- 回放 21:06 三轮保存的原计划，未保存的起始角用名义垂臂。前两轮左掌在 left_grasp_pose、第三轮在 left_pre_grasp 与初始深度障碍检查冲突。三轮初始头图均识别到块顶，离桌约 50.5、50.0、50.6 mm。历史数据缺少各阶段同步图，无法据此复现完整视觉闭环。工作台读取三轮均显示左手疑似空抓，第二轮单列右手阻滞，未覆盖原始报告。
- 固定深度比例为 1、参考桌高为 134.5 mm，离线复算 20:52 六姿态，左右单臂平移解差 26.2 mm，留一姿态变化中位 22.6 mm、最大 37.2 mm。新增 precision_audit 离线求相机与双手 TCP 候选，合成点恢复已知变换。左手独立验收点注入 18 mm 偏差后该组未通过，命令返回 2。未取得独立真值，未改生效标定。
- 离线验证包括 L2 编译、整手路径、模拟 ROS 执行脚本、失效中止与图像落盘、旧记录读取、标定求解。本轮 71 项测试与 22 个子测试通过，另两项需本地回环端口的模拟服务测试已单独通过。新增模块 Ruff、嵌入脚本 Python 3.8 语法、网页 JavaScript 语法和 git diff --check 通过。当前工作区精简环境缺少部分依赖，借用已有 Python 3.12 环境加载本工作区代码和模型。未连接或驱动机器人，未重启训练台，未验证下位机依赖、真机时序、控制模式恢复、实际净空、抓取成功率和标定精度。

## 2026-12-18 · 原工作区 21:06 泡棉方块三轮失败的离线复盘

- 检查 `runs/aspire/real_loop/web_20261218_210600_live` 三轮头图、深度、策略、计划、执行片段反馈和中转画面。三轮左手到中转处时，方块均仍在左侧，第二轮另有人工复位记录。各轮左手抬起后均出现 `[99,99,55,99,99,99]`。第二轮摘要的 `HOLDING_OBJECT` 对应右手末段，不能作为左手抓稳证据。L2 反馈汇总会被后续事件覆盖，抓取腕图也只保留一份。
- 用该次生效外参重放 `estimate_live_table_z`，三轮桌高 131.98、132.04、131.21 mm，相对标定 134.69 mm 低 2.7、2.6、3.5 mm。方块旁 45–100 mm 环带内桌面中位值约 131.9、132.3、131.0 mm。把三组选点分别交叉送入每帧 `refine_pick_object_3d`，同一帧得到相同抓点。外参高度用 134.5 mm 卷尺参考约束，不能用拟合结果独立证明绝对高度。左右单臂外参平移解差 26.2 mm，留一姿态平移变化中位 22.6 mm、最大 37.2 mm，仍需独立验证。
- 用 v45 臂、v49 手、保存的手部参数及左臂 `left_grasp_pose.q_actual` 做正运动学。模型捏合点相对每轮桌面高约 12.8、16.4、11.3 mm。按全张手网格，最低点距桌约 −2.0、+2.4、−3.7 mm。以抓点水平半径 58 mm 内、高于当帧桌面 43–63 mm 的初始物体点云为参考，筛选水平最近邻距离小于 3 mm 的掌部网格顶点，顶点相对匹配表面的高度差中位值约 −15.9、−13.0、−19.3 mm。第 3 轮预抓末端已接近块顶，随后规划再下降 35 mm 才对掌。该几何冲突提示应先验证整手间隙、捏合点与接触时序。
- **验证边界**。上面是静态模型重建，负值只表示模型相交，不代表实际压入量。缺少闭合期间连续关节、力和同步左腕证据，不能确定碰桌、滑落时刻或外参绝对误差。未连接机器人，未改动控制程序、标定、记忆与分支设置。

## 2026-12-18 · GitHub 脱敏检查

- 核实 GitHub 仓库当前为公开。只读扫描本地引用历史（65 个提交）和 GitHub 镜像的分支、标签及可取回的 PR 引用（57 个提交）。公开主分支含实际机器连接信息。开发分支及 PR #11 的代码含一处疑似 API Key 测试值，真实性未验证。记录中省略敏感值。
- 扫描范围内未发现已提交的 `.env`、明确的硬编码密码或私钥。核对 GitHub 发布和讨论元数据，发现一项公开 ROS bag 发布附件。附件内容、截图、Actions 日志和已删除引用的历史未核实。未读取本地 `.env`，未修改 GitHub。

## 2026-12-18 · 完成左臂 `zarm_l3_joint` 单关节原厂零点校准（`v → l → 3` 调 3 圈保存）

- **执行内容（经用户确认吊装离地、腕线有余量并选择方案 A：右臂全程不动）**：
  1. 先在下位机备份零点文件至 `/home/lab/.config/lejuconfig/arms_zero.yaml.bak_20261218` 与 `offset.csv.bak_20261218`；
  2. 在独立 `tmux` 会话 `kuavo_cali` 中启动 `load_kuavo_real.launch joystick_type:=h12 start_way:=auto cali:=true cali_arm:=true`，进入单关节校准 `v → l → 3`（选中左臂 3 号电机 `zarm_l3` / CAN `0x02`）；
  3. 执行 3 次 `s`（每圈约 `10°` 编码器整圈，累计往内旋转 `9.69° + 10.60° + 12.91° = 33.2°`，`zero_position[1]` 从 `+0.0902195 rad` 更新为 **`-0.4604646 rad`**），经用户现场肉眼确认左右对称后发送 `c` 保存至 `/home/lab/.config/lejuconfig/arms_zero.yaml`（`2026-12-18 20:08:01`），随后按 `q` + `Ctrl+C` 安全退出校准会话并确认机器人恢复 `initial` 状态。
- **保存 diff 核查提示**：
  - 核对 `arms_zero.yaml` 相对 `bak_20261218` 的差异：除 `index 1`（`zarm_l3`：`+0.0902 → -0.4605 rad`）按预期变化外，`index 2`（左肘 `zarm_l4`：`+0.0090 → -0.3195 rad`，差 `-18.8°`）因 `cali_arm:=true` 启动时执行 `multi_turn_zeroing` + `set_as_zero` 同步发生变化，其余关节变化均 `≤ 0.06 rad`（右臂 `≤ 0.03 rad`、头部 `≤ 0.013 rad`）。站立后需一并核对左肘弯角是否与右肘对称。
- **二次精修与最终验收（20:23–20:26）**：
  - 经用户目视确认左肘 `zarm_l4` 略高，在 `initial` 停机状态下基于原厂备份 `arms_zero.yaml.bak_20261218` 做单行精准恢复（保留全部 13 个原厂零点不变，仅 `index 1` `zarm_l3` 保留 `-0.4604646`，同时留存 `arms_zero.yaml.bak_20261218_2008`）；
  - 20:26 重新站立后只读 ROS 遥测**全部对称通过**（0 故障，`error_vec` 全 0）：
    - 左/右肩前摆 `l1/r1` 电流 **`-0.3394 A` vs `-0.3394 A`**（力矩 `-0.407` vs `-0.356 Nm`）；
    - 左/右肩外展 `l2/r2` 电流 **`+0.0855 A` vs `+0.0611 A`**（力矩 `+0.049` vs `+0.344 Nm`，标零前为 `+0.837 Nm`）；
    - **左/右大臂旋转 `l3/r3` 电流 `+0.0122 A` vs `-0.0122 A`**（完美镜像对称！力矩 **`+0.236` vs `+0.236 Nm`**，标零前为 `+0.801 Nm`）；
    - 左/右肘 `l4/r4` 电流 **`-0.9158 A` vs `-0.8425 A`**（恢复原厂 `zarm_l4` 后由 `-4.212 Nm` 回落至 `-3.690 Nm`）。
- **采图保护加固（20:43）**：
  - 针对 20:26 首次采图在 `left:tuck_back` 触发 `0.402 > 0.4` 滞后中断时未自动卸力（左肘停留在 `-1.978 rad` / `-35.35 Nm`），已先经用户确认平滑退回自然垂臂并恢复 `arm_ctrl_mode = 1`（力矩降至 `-2.51 Nm`，0 故障）；
  - 修改 `pipeline/aspire/real_robot_runner.py` 中 `REMOTE_BIMANUAL_CAL_SCRIPT`：新增 `tau_14` 监控与单关节报错明细（`j1..j7` 的 `act/cmd/err/tau`），异常中断时立即以实际关节角覆盖指令瞬时卸力，在 `tuck_back` 段中断时自动平滑退回起点并恢复 `arm_ctrl_mode = 1`；
  - 已验证 `REMOTE_BIMANUAL_CAL_SCRIPT` AST 语法、`test_real_bridge.py` + `test_real_agent_loop.py` **44/44 通过**，并重启本机 8765 工作台（`pid=26333`，HTTP 200）。
- **尚未验证**：
  - 标零后的居中 6 姿双臂联合相机外参重采与 7/7 门禁验证（`< 35 mm` 左右臂一致性）。

## 2026-12-19 · 参数化入盒预演与导出证据

- 仅当后端声明支持、使用 L2 且勾选单块泡棉自动采集时，预演不要求模型。仍要求设备配置、非空指令且没有进行中的操作。真机采集保留终验模型与三项现场确认，普通 L1、L2 条件不变。提交前再次核对按钮条件。未新增运动门限。
- 验收卡按后端实际返回的非负整数字段显示阶段图、末段头图匹配数和导出帧数，不填充缺失值。仅在采集完成且四项验收布尔值均通过时显示合规数据集名称，过滤路径。
- 使用本机隔离预览和浏览器内存替身复测模型缺失、设备缺失、空指令、能力缺失、任务忙碌、模式切换、确认后模型失效、取消和单次请求参数。复测 16 与 2 张、部分结果及异常类型，复核运行和终态显示。无实际 POST，未接入真实服务或机器人，未实际采图、录制或导出。

## 2026-12-19 · 只读体检中的桌高来源

- 「现场监控」和「关节与传感器」区分本次实测、上次有效、标定参考及暂无测量。仅当本次体检明确返回已测得、未拒绝、数值有效且未声明缺少头部彩深时才标为本次实测。拒绝时只在警告中列出本次未采用的测量、偏差、原因和传感器错误，保留可用图像。缺少判定的旧接口不再把缓存显示为本次结果。
- 仅修改显示。旧缓存和参考值使用警示色，不改变后端判定、数值门限、预演或执行条件。标准库 5 项、JS 语法和基于 `185a4dd` 的三方文件兼容检查通过。隔离浏览器用模拟响应复核有效测量、零值、漂移拒绝、缓存、参考、缺测、传感器错误、旧字段缺失及恢复，另复测时钟证据、缺图清除、只读记录。桌面及手机模拟视口无实际 POST，未连接设备或验证真实桌高。

## 2026-12-19 · 独立界面分支的快照与主树兼容性复核

- 静态快照的上位机钟差、原始帧龄、替代时间源和关节配对信息与实时状态分开显示。缺少快照或图像字段时清除对应旧图，证据不齐时不显示体检通过。工作面静态复核显示为只读，保留腕图标注切换与单次采集阶段。
- 以 `185a4dd` 为共同基线，用 `git merge-file -p` 仅在内存中检查当前主树与本分支的 `web/aspire.js`，无冲突、无同名顶层函数，两个版本均通过 `node --check`。隔离浏览器以模拟帧复测两个版本的时间源、缺图清除、腕部标注与只读记录。合成脚本另验主树的分手阶段证据与采集停止条件。无实际 POST，未连接设备，未执行分支合并。

## 2026-12-19 · 独立训练台界面及离线验收

- 工作仅在 `feat/workbench-ui-review-20261219` 的独立工作树内进行。生产服务只增加新界面静态资源的白名单路由。未合并主分支，未连接设备、调用真机、提交训练或访问真实凭据。
- 工作台可从一句任务描述进入自主任务页，默认自动选臂，进入时不发动作。任务草稿在当前标签页保留，覆盖自主任务中的原稿时可恢复。流程入口用现有 `/api/pipeline` 九步状态生成五组摘要，优先展示首个未完成环节。支持浏览器前进后退、键盘切换、手机菜单、深色模式和减少动画。
- 设备现场保留 SSH、相机按需加载、模型视角、控制顺序、日志与原有确认条件。反馈按原通道编号展示。工作台、设备现场和自主任务的实时腕图按此机已核实的左右互换布线标注，左腕对应 ROS 右路。切换目标或端口时退回话题名，显示偏好仅在当前标签页保存。历史回放沿用导入配置，动作映射未改。网页停止请求无法替代现场急停。
- 自主任务分工作台、相机标定和系统提示词。保留运行中断、停止、采图与人工确认。泡棉录制选项只在后端报告能力时出现，默认不选，L1 取消并禁用。规划预演不录制。此分支沿用现有后端能力，模拟显示不证明真机采集已验收。
- 录制与回放支持筛选队列、切换主画面、调速、连续复核和带入导出。导出页增加预检与回看入口。数据集可按格式配置训练或转换，训练按位置和模板保存参数草稿。数据同步和正式训练增加操作前的确认，停止任务核对来源与编号。新增确认不涉及运动参数或标定门限。
- 隔离预览见 `web/preview_ui.py` 与 `web/README.md`。只监听本机，使用虚构数据并标识预览，拒绝 POST。标准库回归 `python3 -m unittest web.test_preview_ui` 5 项通过。脚本语法、两个预览文件的 Ruff 检查与 `git diff --check` 通过。
- 用 agent-browser 和 Playwright 在隔离 Chrome 测试首页任务带入、原稿恢复、刷新保焦点、菜单和键盘、设备确认弹窗取消、相机加载与清除、左右腕物理侧和仅 ROS 显示切换。检查了无数据、离线、缺失反馈和故障码。8 个页面在 1440、390、1280、320 像素宽组合中未见页面级横向溢出，浅色桌面与手机、深色桌面共 24 个默认视图的 axe 指定 WCAG 规则扫描未报告违规。自动扫描不覆盖完整无障碍体验。
- 对齐自动采集状态约定。勾选后单次参数化执行，录制前复拍与重算关节，失败不重抓，模型用于终验。采集期间禁用模型引导和强制中断，仅保留普通停止请求。浏览器内存替身验证 13 种运行阶段和 6 种收尾状态，核对预演与确认后的单次请求参数、停止请求及普通任务引导恢复，无实际 POST。
- 其他页面使用同一隔离预览和浏览器内存替身核对 L2/L1 参数、真机确认条件、任务停止可见性、复核队列、导出回跳、同步和训练取消确认、参数保留及任务筛选。未验证真实模型调用、现场布线、相机时序、控制器、真实录制写盘、导出数据正确性、服务器同步和训练。未在真实手机或 Safari 上测试。

## 2026-12-18 · 只读排查左臂 `zarm_l3_joint` 零点偏移根因（确认非软件配置改动，定位至瑞沃 `0x02` 硬件/编码器零位）

- **只读现场排查与验证（零运动、未修改下位机任何文件）**：
  1. **定位对应硬件与通道**：查核下位机 `kuavo_v45/kuavo.json` 与 `~/.config/lejuconfig/config.yaml`，确认 `zarm_l3_joint`（`/sensors_data_raw.joint_q[14]`）对应瑞沃电机 **`Left_joint_arm_2`（CAN ID `0x02`，型号 `ruiwoPA60`，减速比 `36`，位于 `negtive_address`）**，其软件零点位于 `~/.config/lejuconfig/arms_zero.yaml` 第 2 项（索引 1）；`zarm_l1` 为 EtherCAT `PA100`（归 `offset.csv`），与 `zarm_l3` 无关。
  2. **排除软件配置、URDF 与控制器跟踪问题**：
     - `~/.config/lejuconfig/` 与 `kuavo_assets/` 在 2026-12 月**零文件变动**：`arms_zero.yaml`（`2026-11-28 20:26:10`，`Left_joint_arm_2 = 0.0902195 rad` / `+5.17°`，`Right_joint_arm_2 = 0.004768 rad` / `+0.27°`）、`offset.csv`（`2026-10-20 09:50:35`）、`config.yaml`（`2025-04-25 11:33:57`，`Multi-turn_Encoder_mode: False`）；
     - 机器人端 `biped_s45.urdf` 的 `zarm_l3_joint` / `zarm_r3_joint` 定义完全对称且与本机 `biped_s45.xml` 一致；
     - 今日 19:07 重启站立后的只读 ROS 遥测：`/sensor_data/joint_data/error_vec` 全为 `0.0`，`/motor_cmd/motor_pos` 与 `/sensors_data_raw.joint_q` 吻合至 `≤ 0.003 rad`（无指令滞后）。
  3. **静态力学实证 + 精测偏移量与发生时间窗**：
     - 即使在对称自然下垂态（`qL ≈ [0.144, -0.011, -0.011, -0.377, ...]`, `qR ≈ [0.140, -0.004, +0.009, -0.375, ...]`），左臂静持力矩与电流显著不对称：左 `zarm_l3` **`tau = +0.801 Nm`（`cur = +0.110 A`）** vs 右 `zarm_r3` **`-0.047 Nm`（`-0.061 A`）**（相差 17 倍），左 `zarm_l2` **`+0.837 Nm`（`+0.208 A`）** vs 右 `zarm_r2` **`-0.148 Nm`（`+0.012 A`）**，印证左前臂在下垂态下即已物理外撇；
     - 今日 `cal_20261218_180010` 细扫叠图确认：左臂上臂与肘关节中心（`zarm_l1`, `zarm_l2`）完全准确，偏移精确始于 `zarm_l3_joint`，实测 **`+0.60 ~ +0.65 rad`（`+34° ~ +37°`）**；
     - 历史回溯 + 下位机 `last reboot` 锁定时间窗：`2026-12-14 22:33`（`web_20261214_223325_live`）与 `2026-12-16` 上午（`live_verify_fix_03`）均为 `0.00 rad` 正常；`2026-12-17 14:29` 开机后的首轮动作（`web_20261217_145708_live`）已偏 `+0.60 rad`，并跨越 `12-18 17:37`、`19:07` 两次完整重启保持不变。
  4. **根因结论**：因 `config.yaml` 中 `Multi-turn_Encoder_mode: False` 且减速比 `36`（单圈电机转子周期 = `360°/36 = 10.0°`），根因为下位机 `0x02`（`ruiwoPA60`）侧的**硬件/电机内部零位偏移**（最大概率为 12-16 关机至 12-17 14:29 开机之间断电移位/掉圈约 3–4 圈或电机内部零位错置，因 36:1 减速器静摩擦在关机下垂时不会自回位，导致跨重启持续存在；次可能为 `zarm_l3` 机械输出法兰/联轴器打滑 ~35°）。
- **尚未验证**：
  - 现场断电/失能下的机械接缝与限位对称性检查，以及按乐聚原厂流程（先备份 `arms_zero.yaml`，再执行 `cali_arm` / `Hardware_tool.py` 手臂标零）恢复零点后的双臂 6 姿一致性复测。

## 2026-12-18 · 修正 6 姿态标定目标至相机正中并确认今日重启后左臂 `zarm_l3` 仍偏 `+0.60 rad`

- **问题排查（核对用户今日 18:03 现场采集 `cal_20261218_180010/round_01`）**：
  1. 旧 `build_bimanual_calibration_plan()` 目标 `x=0.32–0.44, y=±0.26, z=0.33–0.39` 过靠画框左右边沿，导致 `cal_r1` 贴边、`cal_l1/l2` 切出画面无法点选；
  2. 对比 `2026-12-14 215221_live`（`j3=0` 绿线与左臂完全重合）与 `2026-12-17`、今日重启后的 `cal_20261218_180010`（均需 `j3 + 0.60 rad` 红线才与左臂重合），**确认左臂第 3 关节（`zarm_l3_joint`）的编码器/机械零点在 12-16 至 12-17 间发生了约 `+0.60 rad`（+34.4°）持久偏移，重启未恢复**。
- **已落地修复与验证**：
  - `pipeline/aspire/handeye_calibration.py`：将 `build_bimanual_calibration_plan()` 6 个姿态调整为相机视野正中（`[0.48, ±0.17, 0.35]`、`[0.39, ±0.16, 0.28]`、`[0.44, ±0.09, 0.36]`），MuJoCo 核验全部 IK 误差 `≤ 0.1 mm`、`max|y| = 0.293 m`、`tcp_z ≥ 0.285 m`，腕部与指尖全部居中入镜；
  - 用今日 `cal_20261218_180010/round_01` 以 `arm_mode="right"`、`shoulder_to_table_cm=29.0`、`depth_scale=1.0` 离线解算今日候选外参并 7/7 通过门禁（`pos=[0.097, +0.001, 0.678] m`、`pitch=51.37°`、`yaw=5.25°`、`table_z=0.1344 m`、桌面残差 `1.67 mm`、轮廓贴合 `2.61 px`、前臂深度残差 `12.1 mm`），已生成对比图至 `runs/aspire/calibration/candidate_compare.jpg`（未自动覆盖生效外参）；
  - 标定相关单元测试 3/3 通过，8765 工作台已重启就绪（HTTP 200）。
- **尚未验证**：
  - 居中 6 姿态的真机重采，以及下位机左臂 `zarm_l3_joint` 零点排查与校准。

## 2026-12-18 · 合回前端重构、查明昨日左臂 `zarm_l3` +0.60 rad 零点偏移并落地 3+3 解耦标定 + 6 图点选工具 + 外参安全护栏

- **核心根因发现（离线复核昨日 `web_20261217_155412_live` / `153218_live` 与 6 姿态标定图）**：
  - 昨日 16:04 自动重标定把 `table_z` 算到 `0.320 m`、`depth_scale` 压到 `0.818`，除了旧 6-DoF 轮廓算法缺乏深度/桌高约束外，**直接触发源是昨日左臂 `zarm_l3_joint`（左大臂轴向旋转）相对零点存在约 `+0.60 rad`（+34.4°）物理偏移**：同批画面中右臂 `cal_r1..r3` 与 `right_observe` 用 12-11 旧外参吻合至 `< 3 mm`，而全部 5 帧左臂画面（`cal_l1..l3`、`155412 r1 left_pick`、`153218 r1 left_grasp`）只有在 `q_left[2] + 0.60 rad` 时骨架才与真实左臂中心完全重合。旧双臂求解器强行拟合偏移的左臂与正常的右臂，导致相机沿光轴后移 11 cm 并被 `depth_scale=0.818` 吸收。
- **已落地改动**：
  1. **合回前端重构并停掉 8766 预览**：将 `.claude/worktrees/aspire-ui`（分支 `feat/aspire-ui-stream`）中的 11 项文件（完整流式思考面板、`Harness 系统提示词` 独立编辑页、指令发送历史、`live_stream.py`、`prompt_store.py`、`test_live_stream_prompts.py` 等）完整合回主目录，关闭临时 8766 预览服务；
  2. **3+3 解耦无标定板外参求解器与验收门禁**（`pipeline/aspire/handeye_calibration.py`）：
     - 重写 `solve_bimanual_calibration_from_dir()`：固定 `depth_scale`（默认 `1.0`，经 ChArUco 与 A4 纸验证），先用桌面深度 RANSAC + 卷尺参考桌高（默认 `0.4245 - 0.29 = 0.1345 m`）锁定俯仰/横滚/相机高度 `tz`；再用人工点选关键点或「手臂 2D 轮廓 + 固定 scale 前臂深度」联合求解 `yaw/tx/ty`；
     - 新增 `evaluate_calibration_quality()`、`CalibrationRejectedError`、留一姿态交叉验证（LOO）、**左/右臂独立解算一致性检测（差 > 35 mm 即拦截并提示单臂机械零点偏移）**、三份外参叠加对比图 `render_calibration_comparison_grid()` 以及自动备份与一键回滚 `rollback_calibration_backup()`；
  3. **修复外参驱动的安全护栏漏洞**（`pipeline/aspire/real_agent_loop.py`、`pipeline/aspire/real_code_policy.py`、`web/aspire_real.py`）：
     - `estimate_live_table_z()` 与只读快照脚本移除写死的 `0.22 m` 上限，改为围绕标定桌高对称搜索；新增 `±35 mm` 漂移上限与 `[0.02, 0.25] m` 物理范围校验，超限时拒采纳并保留标定值；
     - 新增 `check_head_pose_drift()`：每轮比对 `head_q` 与标定时 `head_rad`，偏移 `> 1.5°` 告警、`> 2.5°` 拦截真机运动；
     - `GuardedPolicyCompiler` 新增独立于当帧深度噪声的机身坐标系绝对桌面底线 `table_floor_z_m`（防止相机把桌算低导致撞桌）；L1/L2 触发 `run_bimanual_calibration` 未过质量门禁时保留原有外参不覆盖；
  4. **新增 Web「相机外参标定」独立视图**（`web/aspire_real.py`、`web/server.py`、`web/index.html`、`web/aspire.js`）：
     - 新增 `/api/aspire/real/calibration/{tool,capture,image,solve,apply,rollback,capture_live}` 接口；
     - 支持选择 6 姿态数据集、填写卷尺实测「肩到桌面竖直距离 (cm)」、切换双臂/单臂模式、在 6 张转正图上点击标定 `wrist`/`tcp`/`pinch` 关键点、离线生成候选外参 + 门禁逐项报告 + 三份外参 6 格叠加对比图、人工确认后启用或一键回滚历史备份，以及带 3 项安全确认弹窗的「现场采集新 6 姿态数据」（仅采图不覆盖）。
- **已验证**：
  - `node --check web/aspire.js` 通过；全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py` + `test_live_stream_prompts.py`）**59/59 通过**（15.89 s）；
  - 本机 8765 工作台已以独立会话重启（`runs/.platform/server.pid`），验证 `GET /`、`GET /api/aspire/prompts`、`GET /api/aspire/real/calibration/tool` 均返回 HTTP 200；
  - 离线调用 `POST /api/aspire/real/calibration/solve` 验证昨日 6 姿态数据（未覆盖当前生效外参）：`arm_mode="both"` 成功拦截并报出左/右臂差异 `102.8 mm > 35 mm`；`arm_mode="right"`（卷尺 `29.0 cm`、`scale=1.0`）7/7 门禁全过（`table_z=0.1343 m`、`std=1.92 mm`、法向倾角 `0.00°`、轮廓贴合 `2.43 px`、前臂深度残差 `29.7 mm`），已生成候选文件 `runs/aspire/calibration/candidate_camera_to_base.json` 与对比图 `runs/aspire/calibration/candidate_compare.jpg`；
  - 对今日重新站立的机器人做了一次纯只读快照：`ok=True`、`0` 故障、`head_q = [-0.0099, -0.0008]`（与昨日相差 `< 0.1°`），未下发任何运动指令。
- **尚未验证**：
  - 今日重新站立后，左臂 `zarm_l3_joint` 是否已恢复机械零点（或仍存在偏移），以及今天新站姿下采集一套新的 6 姿态数据并人工点选启用后的实机抓取验证；
  - 当前生效的 `runs/aspire/calibration/head_camera_to_base_calibrated.json` 尚未被自动修改（仍在等待用户在「相机外参标定」页查看对比图后选择「确认启用候选」/「回滚 12-11 备份」/「现场采集今日新 6 姿态」）。

## 2026-12-17 · ASPIRE 前端重构：完整思考流、系统提示词编辑页与指令历史

- **改动**（在独立工作副本 `.claude/worktrees/aspire-ui`、分支 `feat/aspire-ui-stream` 中完成，期间 8765 上的真机任务 `web_20261217_155412_live` 一直在跑，未重启、未改动主目录文件）：
  - 新增 `pipeline/aspire/live_stream.py`：每轮把模型流式返回的思考与正文原样追加到 `live_stream/round_NN_{reasoning,content}.txt`，增量读取时只返回完整 UTF-8 字符。
  - `pipeline/aspire/real_agent_loop.py`：SSE 读取的进度回调从每 1.5 s 只带最后 1200 字，改为每 0.12 s 携带新增片段，流结束时补发剩余片段；L1 / L2 闭环把片段写入全文流，每次模型调用前写分隔标题（首次思考 / 沙盒或护栏打回第 N 次），`run_summary.json` 改为每秒最多写一次。
  - 新增 `pipeline/aspire/prompt_store.py`：系统提示词自定义覆盖存 `runs/aspire/system_prompts.json`，默认文本用 AST 从模块常量只读解析；保存或恢复默认时旧版本归档（最多 30 条）。L1 / L2 每次调用模型前重新读取，并在轮次记录里写 `system_prompt_info`（来源与 sha）。
  - `web/server.py`、`web/aspire_real.py`：新增 `GET /api/aspire/real/stream`、`GET /api/aspire/prompts`、`POST /api/aspire/prompts/save`、`POST /api/aspire/prompts/reset`。
  - `web/aspire.js`、`web/index.html`：思考面板改为增量拉取 + 逐帧匀速显示，可回看全部、跟随最新、展开、复制，结束的轮次折叠保存全文；页面在后台时直接追平。新增「Harness 系统提示词」视图（编辑、对比默认、撤销、恢复默认、历史版本、Ctrl+S）。发射台新增指令历史（浏览器本地保存，并入历史运行记录的指令，可搜索、置顶、删除、填入；Alt+↑/↓、Ctrl/⌘+Enter）和现场引导补全。运行事件日志内容不变时不再重绘。旧服务没有新接口时，思考面板退回显示最后 1200 字片段。
  - 新增 `pipeline/aspire/test_live_stream_prompts.py`（8 项），并在 L2 自修复用例中断言全文流文件与分隔标题。
- **已验证**：
  - `node --check web/aspire.js` 通过；ASPIRE 单元测试（新文件 + `test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**58/58 通过**。
  - 在 8766 端口起预览服务（不连机器人，`runs/` 为隔离目录，真实运行记录只读链接），用模拟的「正在思考」任务在浏览器里检查：思考文字随文件增长匀速出现、结束轮次可展开加载全文、文件被重写时面板自动重置；历史指令能搜索并恢复引擎 / 手臂 / 轮次；提示词保存后徽标变为自定义、对比显示新增行、恢复默认后旧版本进入历史且可载入。预览里保存的提示词只写在工作副本的隔离目录，真实 `runs/aspire/system_prompts.json` 不存在。
- **尚未验证**：
  - 真实模型流式调用下的显示效果与磁盘写入频率（只用模拟数据和单元测试验证过）。
  - 自定义系统提示词在真机任务中的效果。
  - 改动尚未合回主目录，8765 仍运行旧代码；合并并重启服务后才生效。

## 2026-12-17 · L2 同轮生效手部标定补丁、模型触发双臂自动重标定与实测桌高同步显示（收尾）

- **改动**（12-17 下午的会话中完成，本次收尾补跑测试并补记录）：
  - `pipeline/aspire/real_code_policy.py`：新增 `_apply_l2_calibration_patch()`，模型输出的 `calibration_patch` 在本轮副本上带硬限幅应用，于本轮沙盒编译 `policy_code` 之前生效，编译通过后再提交（真机模式落盘，Dry-Run 只在本轮生效、不落盘），不会重复叠加；新增 `"action": "run_bimanual_calibration"`：真机模式下执行 6 点直腕双臂手眼标定并刷新头部外参，单次运行最多 1 次，Dry-Run 只记录建议、不动机器人；每轮用 `estimate_live_table_z()` 实测桌高并写入 `live_table_z.json`。
  - `pipeline/aspire/real_robot_runner.py`：新增 `REMOTE_BIMANUAL_CAL_SCRIPT` 与 `SSHRealRobotBackend.run_bimanual_calibration()`，经 SSH 采 6 组 RGB-D 并解包；脚本结束时恢复 `arm_ctrl_mode`，并 `rospy.signal_shutdown` + `os._exit(0)` 退出。
  - `pipeline/aspire/handeye_calibration.py`：新增 `save_live_table_z()`、`HandCalibrationParams.clone()`；`grasp_z_above_table_m` 的代码默认值保持 `0.020`（与已提交版本一致；上一会话曾改成 `0.015`，因一项单元测试失败又改回），实机生效值来自 `hand_tcp_calibrated.json` 中的 `0.015`。**本次收尾补充**：`solve_bimanual_calibration_from_dir()` 覆盖 `head_camera_to_base_calibrated.json` 前先把旧外参复制到同目录 `backups/`，并在新文件里记录 `previous_calibration_backup`，避免模型误触发重标定时丢掉已验证的外参（`runs/` 不进 git）。
  - `web/aspire_real.py`、`web/aspire.js`：只读快照写入实测桌高；标定卡片的 `table_z` 优先显示最新实测值，并显示与标定值的差、标准差和测量时间。
  - `pipeline/aspire/test_real_agent_loop.py`：新增 `test_l2_calibration_patch_applies_before_same_round_compile_without_double_apply` 与 `test_l2_bimanual_calibration_action_remote_script_and_live_table_card`。
- **已验证**：
  - `node --check web/aspire.js` 通过；ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**50/50 通过**（加备份逻辑后重跑，16.75 s）。
  - 上一会话在 15:42 通过本机工作台做过一次只读快照：返回 `ok`、0 故障码，标定卡片数据带上了实测桌高 `live_table_z = 0.0654 m`（std 4.93 mm），比外参里的 `table_z_base_m = 0.0884 m` **低 23 mm**。
- **尚未验证**：
  - 真机上由模型触发 `run_bimanual_calibration` 的完整流程（6 点标定动作、外参求解质量、下一轮用新外参抓取）一次都没跑过。单元测试里外参求解是替身，新加的备份逻辑也没有被测试覆盖到。
  - 新外参写入前没有质量门限（如桌面 std、深度尺度样本数），求解结果差也会直接生效，只能靠 `backups/` 手工回滚。
  - 实测桌高与标定桌高差 23 mm 的原因（桌子被挪、头部俯仰变化或深度尺度偏差）未查明。
  - 代码默认抓取离桌高度 `0.020` 与实机标定文件、`web/aspire_real.py` 复位默认的 `0.015` 不一致；标定文件缺失时会退回 `0.020`。
- **服务重启**：确认任务空闲后重启了本机工作台（独立进程，不随对话退出，日志在 `runs/.platform/server.log`）。`GET /` 返回 200，`/api/aspire/real/overview` 显示任务空闲，标定卡片数据带实测桌高。

## 2026-12-17 · 查明双臂实机执行卡在「正在执行」根因并修复后端超时、ROS 退出挂起与前端轮询卡死

- **根因查明（对照 `web_20261217_145442_live` / `145708_live` / `150207_live` 与服务日志）**：
  1. **直接触发原因（`web_20261217_150207_live`）**：该任务于 `15:02:43` 下发 26 步双臂试举计划（全程约 150 s），但在 `15:04:13` 时 Antigravity 宿主服务重启，导致其托管的本机 `web/server.py` 后台任务被中止、SSH 管道断开；下位机无 PTY 进程继续安全走完 26 步并恢复 `arm_ctrl_mode = 1` 归位，但最终 `__ASPIRE_JSON__` 结果无处回传，`run_summary.json` 永久停在 `status = "running"`；
  2. **前端轮询永久卡死（`web/aspire.js`）**：`pollRealJob()` 在 `catch (err)` 捕获到服务重启瞬间的网络异常后未重新调度下一次轮询，导致页面永远停留在「真机执行中」与按钮禁用态；
  3. **后端孤儿 `running` 记录未识别 & 异常未回写 `run_summary.json`**：`web/aspire_real.py` 的 `load_run_detail()` 直接把磁盘上滞留的 `status = "running"` 返回前端（即使 `JOB_STATE` 已为空闲），且 `real_code_policy.py` / `real_agent_loop.py` 在执行抛错时未把 `failed` 写回 `run_summary.json`（导致 `145442_live` 同样永久滞留 `running`）；
  4. **长程双臂执行隐患（`pipeline/aspire/real_robot_runner.py`）**：`execute_grasp_plan()` 硬编码 `timeout_s = 260`（仅举起试看已需 156 s，完整左手抓→递右手→放置双臂交接易超 260 s），且下位机 ROS 脚本退出前未显式 `flush()` + `rospy.signal_shutdown("done")` + `os._exit(0)`，存在 `rospy` 相机订阅线程拖慢/挂起退出的风险。
- **已落地修复**：
  - `pipeline/aspire/real_robot_runner.py`：新增 `_estimate_exec_timeout_s()` 按动作程序步数与关节速度动态计算 SSH 超时（`300–900 s`），捕获 `TimeoutExpired` 返回可读中文报错；`REMOTE_CAPTURE_SCRIPT` / `REMOTE_EXECUTE_SCRIPT` / `REMOTE_EXECUTE_PROGRAM_SCRIPT` 统一在打印 `__ASPIRE_JSON__` 后立即 `flush`、`rospy.signal_shutdown("done")` 并 `os._exit(0)`，异常时亦尽量保留已采集的 `step_frames` 与 `final_head`；
  - `pipeline/aspire/real_code_policy.py` & `pipeline/aspire/real_agent_loop.py`：在采图、模型调用、标定和真机执行边界新增 `_fail_and_save()`，抛错时立即清除 `in_progress`/`live_*` 并落盘 `status = "failed"` 与 `error`；
  - `web/aspire_real.py`：`load_run_detail()` 检测无匹配活跃 `JOB_STATE` 的孤儿 `running` 记录并自动修正为 `status = "interrupted"` 与清晰中文原因；`_worker` 异常兜底同步更新 `run_summary.json`；移除重复定义的 `enqueue_live_guidance` 并将标定复位默认 `grasp_z_above_table_m` 对齐至实机验证值 `0.015`；
  - `web/aspire.js`：`pollRealJob()` 遇到短暂断连自动重连（最多 30 次、每 2 s 一次），服务恢复后自动刷新状态解锁界面；新增 `interrupted` / `failed` 状态徽章并在轮次卡片显式展示 `r.error`；
  - `pipeline/aspire/test_real_agent_loop.py`：新增 3 项单元测试覆盖远端脚本语法/退出、动态双臂超时、孤儿 `running` 转 `interrupted` 与执行异常落盘 `failed`。
- **已验证**：
  - 下位机（`<下位机无线地址>`）只读状态核查确认：双臂处于安全自然垂臂、`0` 故障码、无残留执行脚本；
  - `node --check web/aspire.js` 通过；全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**48/48 通过**（13.49 s）；
  - 本机训练台已重启并在 `http://127.0.0.1:8765/#aspire` 验证就绪，`/api/aspire/real/run?id=web_20261217_150207_live` 已正确显示为 `interrupted`。
- **尚未验证**：
  - 修复后的完整多轮双臂真机交接（左手抓取 → 递给右手 → 放到右侧黑叉）端到端实机运行。

## 2026-12-16 · 彻底根治 Harness 高空抓空与左远角偏心问题，真机实抓入盒一次验收通过！

- **根因查明（实机 2 点高空运动学探针 + 2 组 RGB-D 深度点云对表 + 3 轮真机抓放定位）**：
  1. **旧 `pinch_local = [+0.015, ∓0.040, -0.138]` 与真实三指捏合点存在三维系统偏差**：12-11 中区（`x≈0.46, y≈±0.20`）侧向接近时方块会勉强卡进虎口；但在桌面远角（`x≈0.55–0.58, y≈0.33–0.38`）正面下探时，旧 `y_local = -0.040` 把掌心捏合点估低 2 cm 导致真机腕部多抬高 **2 cm**，旧 `z_local = -0.138` 偏短 3 cm + `x_local = +0.015` 偏小指侧 2 cm 导致手掌冲过方块 3 cm 并被拇指根顶跑；
  2. **大前臂旋角 `|j5| > 1.05 rad` 硬件偏摆 + IK 水平惩罚虚高**：L2 旧 IK 将 `j5` 拧到 `-1.45 rad` 极限，真机 2 点探针实测 `-0.74 rad` 时 L4–L5–L7–指尖与 MuJoCo 吻合至 `< 3 mm`，而 `-1.44 rad` 时实拍手掌偏离 FK 约 55 px（~8 cm）；同时旧 `steep_down_pen` 惩罚迫使 IK 在远角放弃压低 Z（误差达 17–20 mm 且被 38 mm 容差静默放行）；
  3. **重力/静摩擦跟踪滞后 + 拇指对掌响应不足**：旧执行器在下降到位时 `j4` 静态滞后约 `0.04–0.09 rad` 再抬高约 1 cm，且单独对掌 `[0, 100, 0, 0, 0, 0]` 仅等待 0.3 s 时拇指 CMC 仅转到 22% 就被四指提前合死。
- **已落地修复**：
  - `pipeline/aspire/kuavo_real_aspire.py`、`web/aspire_real.py`、`runs/aspire/calibration/hand_tcp_calibrated.json`：将左右手 `pinch_local` 标定更新为实机验证值 `left=[+0.035, -0.020, -0.168]` / `right=[+0.035, +0.020, -0.168]`，`grasp_z_above_table_m = 0.015`；
  - `pipeline/aspire/real_code_policy.py`、`pipeline/aspire/kuavo_real_aspire.py`、`pipeline/aspire/real_agent_loop.py`：L1/L2 全部 IK 统一将 `|j5|` 限制在实测零偏摆区间 `[0.25, 1.00] rad`，放宽左肩外展 `j2 <= 0.72` 与伸肘 `j4 <= -0.05`，移除阻碍远端压低的 `steep_down_pen` 并将位置权重提升至 `220.0`，新增低位抓取 `z` 误差 `> 12 mm` 硬拦截；
  - `pipeline/aspire/real_robot_runner.py`：工作段到位阶段新增 `±0.08 rad` 有界积分微调（仅 `j1..j5`，锁死手腕 `j6/j7`）并保持微调指令直至合指完成，将抓取到位误差稳定压到 `≤ 0.025 rad`；对拇指对掌/满程闭合自动增加 0.7 s 保持，确保拇指充分对掌后再捏紧；
  - `runs/aspire/reflection_memory.json`：清理修复前产生、诱导模型在 `y≈0.36` 放弃抓取的陈旧候选记忆，保留并更新已实机验证的 3 条核心记忆。
- **已验证（全流程真机实抓入盒验收通过！）**：
  - 经用户现场授权直接真机测试，使用与 Web Harness 完全一致的 L2 `GuardedPolicyCompiler` + `SSHRealRobotBackend.execute_grasp_plan` 实抓桌面最外侧 `y = 0.3735 m` 橙色方块：全路径 7 航点 IK 误差 **0.00–0.04 mm**（`carry_in` 2.94 mm），抓取到位 `end_err = 0.0248 rad`，腕部特写确认拇指贴紧桌面、三指全深度正中夹紧方块（`fb = [72, 51, 49, 68, 99, 99]` 全程稳定持物），顺利抬起越盒并精准投入纸盒中央，0 故障安全归位；
  - 全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**45/45 通过**（11.93 s）；
  - 本机训练台守护进程已重启（`http://127.0.0.1:8765/#aspire`，`GET /` 返回 HTTP 200，`/api/aspire/real/overview` 已生效新标定）。
- **尚未验证**：
  - 右臂靠墙侧使用镜像新 `right_pinch_local = [+0.035, +0.020, -0.168]` 的实机抓放复测，以及从 Web 页面直接触发大模型全自主跑一轮端到端验证。

## 2026-12-16 · ASPIRE 与真机 VLA 示范采集调研

- 核对了 ASPIRE v1.0、主工作树 L2 执行与录制转换链路、仿真导出清单，以及 12 月 14 日的 15 份执行报告。对照 MOKA、Manipulate-Anything、Zero2Skill、RoboClaw 等工作，建议独立保存每次尝试的连续指令、反馈和三视角，分开判定程序结束、任务成功与数据可用。
- 使用合成消息和内存数据库调用原有 `read_episode` 和 `read_aligned_rows`。10 秒 150 帧，连续发手指令时 150 帧通过重采样，分时段发布时仅对齐 43 帧、最长断档 3.4 秒，导入标记通过但导出预检拒绝。整路缺手指令时 149 帧采用下一帧手反馈。该结果只描述合成样例，实际 Agent Bag 的覆盖率待核实。
- 仅完成本地审查、文献调研与离线预检。未改变执行器、转换器或设备配置，未连接机器人、启动训练、做完整导出或实机验证。

## 2026-12-15 · 5090 清理与 Kuavo-VLA-1.0 测试准备，权重上传中，未加载

- 经用户确认，删除 5090 `~/lzx/` 下的 `runs/foam-box-lr-8000-b16/`（15 条全量训练检查点，8.9 GB，无其他副本，部署与实验 F/G/H 未使用）和 `cache/uv`（240 MB）。删前确认无进程使用、`.venv` 无指向缓存的链接。V0 `foam-box-hold2-8000-b16`、GR00T 底座权重和环境保留。系统盘可用由 13 GB 增至 22 GB。
- 当时 5090 显存约 20 GB 被他人进程占用，利用率 95–99%；内存 60 GB 中可用约 3–4 GB。权重 bf16 需 12.75 GB 显存，当时无法加载。
- Mac 克隆乐聚 `LeTools-Learning`（提交 `8647bc58`）到 `.venv/letools-learning`，其中 `kuavo_model/external_models/lingbot-vla-v2` 已传到 5090 `~/lzx/kuavo-vla/`。复用 GR00T `.venv`（Python 3.12.14、torch 2.9.0+cu128、transformers 4.57.3），只把缺的 torchdata 0.11.0、qwen-vl-utils 0.0.11、websockets 15.0.1、av 15.0.0、lerobot 0.4.2 以 `--no-deps` 装到 `kuavo-vla/pydeps`（约 120 MB），未建 conda 环境。屏蔽显卡后导入部署模块，依赖全部解析，停在需要 CUDA 处。推理代码对 flash-attn 为可选；视觉编码器默认 flash_attention_2，测试用 `weights/lingbotvla_cli.yaml`（复制发布 yaml，仅改 `vit_attn_implementation: sdpa`）。Qwen3-VL-4B-Instruct 只下 9 个配置和分词器文件到 `kuavo-vla/qwen3-vl-4b-config`，分词内容与权重包一致。
- 发布权重自带的归一化统计 `LET-KUAVO-VLA-1.0.json` 与代码仓库 `assets/norm_stats/kuavo.json` 不同，测试以前者为准。夹爪统计范围 0–1，与 `-grip1` 一致。
- 新增 [make_samples.py](pipeline/kuavo_vla/make_samples.py)：从 grip1 数据集每条示范取 4 帧，存三路原图、16 维状态和按 10 Hz 重采样的未来 50 步动作。左手集 36 帧、右手集 24 帧已生成在会话草稿目录。新增 [bench_infer.py](pipeline/kuavo_vla/bench_infer.py)：显卡上按 bf16 建模、逐分片加载（避开官方先在内存建 fp32 整模、整读权重），空闲显存低于 18 GB 时拒绝加载；记录加载耗时、显存、推理耗时和零样本开环误差。两脚本通过 py_compile 与 Ruff，bench 未运行。
- 权重上传：Mac 当前不在实验室网络，经 easytier 到 5090 实测约 0.21 MB/s，12.75 GB 估计十几小时，rsync `--partial` 后台上传，按用户要求暂停，5090 上只留下第一个分片的部分内容，可续传。5090 可访问 ModelScope、不能访问 HuggingFace；ModelScope `lejurobot/LET-KUAVO-VLA-1.0-models` 存在但未公开，文件取不到。
- 读权重文件头统计参数：共 6.376B，其中 Qwen3-VL-4B 视觉语言部分 4.438B，动作专家 1.787B（含 32 选 4 路由专家 1.359B），其余对齐头和投影约 0.15B。按 32 选 4 估算，每次前向实际参与计算约 5.2B，未实测。
- 未验证：模型加载、显存占用、推理耗时、只训动作专家的显存、开环误差。

## 2026-12-14 · J03 仅臂实机 6 秒，未明显接近方块

- 现场确认退开、线缆避让和单次短测。复查头图、腕图、深度、站立、故障、反馈、H12、话题和录包后从 J01 末态开始。21:46:03 暂停 J02 只读客户端，复用 V0 服务及 J01 参数。5 轮推理，前 4 轮共 16 步与录包一致，最短接收间隔 200.337 ms，262 条臂轨迹跨度 5.183 s。无手指下发，未触发位移闸门。限时退出时心跳线程向已关闭的话题发布报错，末轮返回未发步。未改节点。
- [回放](runs/foam-box/I-20261214/J03/J03.mp4) · [核对](runs/foam-box/I-20261214/J03/review.txt)。R1 −0.04737 rad，R3 末态变化小于 0.001 rad。按臂反馈和 ASPIRE 正运动学估计，右腕向前约 8 mm、上移 14 mm，左腕位移不足 1 mm。按方块像素 (161,245)、高度 0.11/0.13 m 估计，两侧腕到方块的距离变化均在 1 mm 内，无明显靠近。非深度标定测量，未验证长时趋势或抓取。
- 21:46:30 状态模式 0 保持，站立正常，故障码全零，手反馈为零，未放回。执行节点和录包已退出。J02 只读客户端已恢复，专用服务与观测中继继续运行。上下位机日志及录包 SHA-256 与本机一致，Ruff、视频时长检查通过。

## 2026-12-14 · J02 持续只读推理，未发步

- 现场确认后启动服务、录包与仅臂保持，未启动上位机发步。用户取消限时运动方案后结束保持节点与录包，下位机日志无 forward。位移闸门未修改，双臂未放回。
- 只读脚本独立副本改为持续采样，每 2000 轮轮换日志，保留上一份。21:43:41 已完成至少 228 轮，[前 100 轮](runs/foam-box/I-20261214/J02/first100.jsonl) 均为有限的 16×26 预测。[状态](runs/foam-box/I-20261214/J02/current.txt) 模式 0，站立正常、故障码零，GR00T 仅有观测转发。按要求保留本次 Orin 服务、专用 Docker 和只读链路运行。未验证运动方向和抓取。

## 2026-12-14 · J01，H02 起点 V0 真机仅臂短测

- 用户分两次确认准备与单次发步。独立目录校验节点和配置，录制脚本副本增加中间指令、心跳、急停、臂反馈和站立话题。首次检查录包文件名时 cut 无法解析全角分隔符，保持未切换，改用 sed 核对原录包持续增长，重新预检后进入模式 0。21:33:42 启动 6 秒限时进程，同步 5 Hz、每轮 4 步、扣 L1 偏差，双臂限速 0.15 rad/s，实测差和起点差上限均为 0.12 rad。
- [录包复核](runs/foam-box/I-20261214/J01/review.txt) 5 轮完整推理，实际发布 4+4+4+4+1 步，与日志逐条一致。消息头最短间隔 200.374 ms，录包最短 200.413 ms，跨轮 615–642 ms。273 条臂轨迹跨度 5.405 s。实测末段相对发步前 L1 −0.02132、L2 −0.03586、R1 −0.04613、R3 +0.00038 rad。无闸门故障，站立均为 1，电机故障码全零。短测未验证长时漂移。
- [手指复核](runs/foam-box/I-20261214/J01/hands.txt) 17 步均匹配下位机抽样。模型左手第一维第 4 到 5 步从 90.2 降至 2.0，静止时 10 组首步也在 0.6–94.9 之间变化。反馈全零，未向手执行器发指令。按上机说明继续禁止本轮抓取，未验证当前实机手通道和抓放，不计完整任务成功率。
- 发步结束后模式 0 保持。上下位机任务节点、录包、容器与独立 Docker 已退出，5555 释放，未放回。两端日志及 录包（本机副本已于 12-19 移除） 哈希一致。49 项单测、相关 Ruff 和复核重跑通过。

## 2026-12-14 · 实验 I，H02 真机举臂与只读预测完成

- 现场确认后按 0.10 rad/s、双臂、保持手指执行[原脚本 H02](runs/foam-box/I-20261214/raise.txt)。21:28 与 21:29 读回均为模式 2、站立、无故障，双手全零。未放回。
- [V0 原始预测](runs/foam-box/I-20261214/predict-I02.jsonl) 两端 SHA-256 一致，10 组五路时间戳各更新 10 次，160 步均有限且臂角在范围内，前四步最大原始偏移 0.0953 rad。[与 C 对比](runs/foam-box/I-20261214/metrics.txt) R3 第四步平均绝对偏移 0.02122 降至 0.01213 rad，正向 10/10 降至 6/10。H02 第四步有符号均值 +0.00362，L1 按 +0.0509 估算校正后仍为 -0.02844。场景不完全相同，未证明闭环漂移改善。
- 本阶段未下发模型动作。只读中继、V0 容器与专用 Docker 已退出，5555 已释放。核查[末次状态](runs/foam-box/I-20261214/after.txt)和预测序号完整性。

## 2026-12-14 · 实验 I，H02 上机准备

- 用户已现场确认吊挂、急停、净空、H02 低速举双臂保持与后续只读预测。21:23 实测模式 1，已自然垂臂，无需预先放回。2 秒站立反馈 963 帧均为 1，2002 帧电机故障码全零，双手为零。H12 未上锁，无 VR，监听未见臂手指令。
- 原举臂脚本增加独立 h02 选项，只改终点，默认不变。5 项测试通过。下位机新批次副本与本机哈希相同，未覆盖既有文件。按实际起点复查双侧插值段和桌沿四点，脚本 dry-run 通过。Orin 套件、镜像和 15 个模型文件校验通过，单独观测 10 组五路时间戳均更新。[预检](runs/foam-box/I-20261214/dry.txt) · [路径](runs/foam-box/I-20261214/route.txt)。本条仅记准备阶段，尚未执行举臂。

## 2026-12-14 · 实验 H 离线准备位筛选，未部署

- [ASPIRE 搜索](pipeline/aspire/search_h.py) 固定左臂、直腕和原过渡点，抽样 18,000 组右臂姿态，882 组通过终点初检。选出 15 组与原位一道核查往返 801 点、改变末段 101 点网格、视野及部署范围。初次矩阵运算有数值警告，另以显式分量收缩复算，投影和网格核对通过。
- 按用户授权在 5090 上运行[原 V0](pipeline/deploy/groot/run_h_offline.py)，检查点 15 个文件通过校验。160 次初筛、130 次复测、80 次扰动和参考检查，另 23 次预跑结果与正式推理一致。复测 R3 第四步平均绝对偏移 H00 0.02449、H10 0.01452、H02 0.01754、H07 0.01780 rad。H10 降幅最大，左肩 L1、L2 有变差。H02 总体均值略低，几何余量较大但关节改动更大。两者都未消除正偏移。
- [实验报告](runs/foam-box/H-offline-20261214/实验H.md) · [候选](runs/foam-box/H-offline-20261214/poses.json) · [配对结果](runs/foam-box/H-offline-20261214/comparison.json)。使用局部头图投影和原腕图，B 区域参考检查显示有符号均值差 0.00814 rad。不能推断实际闭环改善。59 项测试和 Ruff 通过，回传哈希一致，任务结束并清理训练机临时缓存和可再生的 H 输入副本。未连接机器人、未启动服务、未改变真机控制或部署参数。

## 2026-12-14 · 实验 G 完成，离线定位右上方手指区域

- 用户授权后在 5090 项目目录运行 V0 四步去噪，15 个检查点文件校验通过。中断恢复后确认主实验已完成，未重复运行。共享显存不足时一次启动未进入推理，待资源释放后完成。32 个区域组合、右侧分段、纸盒及训练头图、指尖局部共 740 次正式预测，另 3 次预跑未纳入。未连接机器人，未下发动作或更改控制参数。
- 固定其余输入，把右侧从 B 换为 C，R3 第四步平均增加 0.02902 rad，159/160 对从负转正。只换右上角 x 550–639、y 120–223 的高位手指区，B 从 −0.01210 变为 +0.01188，10/10 转正。反向替换后 C 均值接近零，5/10 仍为正。邻近空白未复现。只支持这些画面的区域敏感性，未验证具体几何特征或真机闭环改善。
- [交互对照](runs/foam-box/G-offline-20261214/G.html) · [实验报告](runs/foam-box/G-offline-20261214/实验G.md) · [逐项结果](runs/foam-box/G-offline-20261214/cases.csv) · [推理脚本](pipeline/deploy/groot/run_g_offline.py)。54 项测试、Ruff、11 个页面切换逻辑及结果哈希检查通过。B/C 端点与 F 一致。训练机任务结束，清理远端临时缓存与可重建首帧副本，保留预测及验证证据。

## 2026-12-14 · 实验 F 完成，V0 离线输入对照

- 用户授权训练机 GPU 后，在 5090 项目目录 `evals/foam-F-20261214-paired` 运行[离线推理](pipeline/deploy/groot/run_f_offline.py)。原 checkpoint-8000 的 15 个文件通过 SHA-256，BF16、四步去噪。先用 CPU 分层加载 DiT 验证 8 例，显存释放后全 GPU 运行，重复 8 例输出逐元素一致。原 48 组 × 5 种子共 240 次，另做图像与状态交叉 80 次、换头图复核 60 次。训练机任务结束，已清临时缓存，本机回传的四份预测哈希一致。
- 主指标为预测第四步 R3 目标减观测。240/240 为正，三轴同换后均值 +0.01876 降至 +0.01758 rad。固定 D/E 腕图和状态换 B 头图，均值 −0.01029，30/30 为负。换 C 头图 +0.02234，30/30 为正。整组状态替换的交叉平均影响仅 −0.00024。两张头图有多处差异，不能确定具体视觉线索，不能推断已消除实际漂移。
- [报告](runs/foam-box/F-offline-20261214/实验F.md) · [配对统计](runs/foam-box/F-offline-20261214/effects.json)。已核对记录数量、状态匹配、预测维度、有限性与重复性，52 项单元测试、相关 Ruff 通过。未连接机器人或启动推理服务，未改控制脚本、偏差和闸门，未验证修复后的真机闭环。

## 2026-12-14 · 实验 F 离线准备，R3 正偏移与起点偏差

- [分析脚本](pipeline/deploy/groot/analyze_right_drift.py) 对齐 B、C 只读推理与 D01、E01 放行记录，训练集排除 B2、C5。D/E 右臂首轮最大差仅 0.0054 rad，无法据此隔离起点影响。共同前 31 轮 R3 第四步减观测均值 +0.0222/+0.0217 rad。C 静止时 10/10 为正，B 旧姿态仅 2/10。E 第 20–31 轮 R5 已回到训练全帧范围，仍高于完整起点范围，R3 仍 12/12 为正。没有证据支持直接扣除 R3 固定偏差。
- [实验设计与结果](runs/foam-box/F-offline-20261214/实验F.md) · [逐轮明细](runs/foam-box/F-offline-20261214/rounds.csv)。D/E 各 3 组静止图像，R2/R5/R7 用最近完整训练起点 B6 单轴及组合替换，准备 48 组仅离线的状态输入。18 张 JPEG 解码通过，三路与臂状态的最大时间跨度约 48 ms，首轮臂角最大差 0.000382 rad。52 项测试和相关 Ruff 通过。未连接机器人、未占用训练机，未跑新推理、未验证因果或时序修复后的实际漂移。

## 2026-12-14 · 修复 GR00T 同步发步时序，D01/E01 离线回放通过

- [上位机同步循环](pipeline/deploy/groot/upper_node.py) 改为每步发完等待一个完整周期，慢推理不再导致补发。段末同样等待再取观测，过期余步丢弃，退出时不发新动作。未改异步调度、偏差值或下位机闸门。只改本机，未部署，未启动 ROS 或推理服务，未操作机器人。
- 只读取回 D01（本机副本已于 12-19 移除），两端 SHA-256 同为 ff62d5b7e8e7ed13458e911107182bdf48de8c746e1a4b4a71725b531f836dd3。复用已核验的 E01（本机副本已于 12-19 移除）。录包分别有 102、113 条臂命令，按序号与上位机日志逐条一致。仅连续序号统计原间隔，最短 0.216、0.185 ms。未把缺号算作实际丢包。
- [离线回放工具](pipeline/deploy/groot/replay_timing.py) 从对应日志还原每轮前 4 步，按 37 轮记录的往返耗时实际等待，运行修复后的同步循环，内存记录发布时刻。两份均 148 步且内容顺序一致，最短间隔 200.068、200.094 ms，跨轮中位 621.9、619.9 ms，首末跨度 45.05、44.95 s。[结果](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/timing-replay.json)。5 Hz 约束段内发步，整体约 3.3 步/秒。未验证 ROS 传输、下位机接收、闭环轨迹或漂移改善。
- 新增 4 项[时序回归](pipeline/deploy/groot/test_sync_timing.py)，覆盖慢请求、过期观测、请求超时、挂起后余步和退出。与部署及观测测试合计 49 项通过。改动 Python 文件 Ruff 及差异空白检查通过。

## 2026-12-14 · E01 离线回放与 D01 对照，发现同步推理发步间隔异常

- 本机已存在 E01 录包（本机副本已于 12-19 移除），与下位机原件 SHA-256 一致（854b851937d0…）。按首次放行对齐 三路关键帧（本机副本已于 12-19 移除）；起始头图（本机副本已于 12-19 移除） 和 结束头图（本机副本已于 12-19 移除） 显示右手内收上抬，方块与盒子未见移动。ASPIRE 右腕 FK 从首次到末次放行向前 20.5 mm、向左 63.7 mm、向上 61.0 mm。按历史标定和估计高度投影，右腕到盒口中心约缩短 8–10 cm，到方块约缩短 5 cm；对捏点在两种 R6 符号下也靠近两者。腕图抽帧受遮挡，不能判定目标意图或精确距离。
- 修正上一条对 R3 的推断。不能排除小偏差累积。37 次推理中 R3 第 1 至 4 步目标相对观测均值分别 +0.0166、+0.0172、+0.0194、+0.0209 rad。224 条放行抽样中 218 条对应第 3、4 步。113 条录包臂命令中，按连续序号统计 1→2、2→3、3→4、4→下一段 1 的消息头间隔中位分别 0.44、0.24、182.56、616.34 ms。同步循环请求耗时超过两个动作周期，随后连续发布，与该现象吻合。序号 2–147 中缺 33 条，仅凭录包无法定位丢失环节。
- 下位机实际臂轨迹序号 1–1239 连续，R3 目标减插值反馈均值 +0.0118 rad，90.6% 为正。24.78 s 锁定后录包无新臂轨迹，124 条为故障日志抽样。前 24.7 s 的 L1 位移 D01/E01 分别 -0.886/-0.151 rad。E01 起点 R2、R5、R7 超出 6 条完整训练首帧逐轴范围，R5 为 0.261，超过 13 条训练 3883 帧的最大值 0.209 rad。R3 起点在范围内，分布差异与漂移因果未验证。
- [复核脚本](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/E-exec/review.py) · [输出](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/E-exec/review.txt)。仓库根目录用 PYTHONPATH 指向根目录和项目虚拟环境运行，Ruff 通过，二次运行输出逐字节一致。仅做离线诊断和远端文件校验，未改控制、偏差或闸门，未启动服务、操作双臂或复核当前体态。下一步优先离线验证同步发步间隔与超时处理，再评估起点影响。

## 2026-12-14 · 20:15 诊断测试 E01：扣偏差后左肩漂移基本消除，右臂仍漂，累计闸门在 24.8 s 锁定

- 推理服务启动时误判为卡死：Orin 上 `docker run` 输出到 `serviceE.txt` 的 stdout 一路停住，只写入了 stderr 的警告，脚本一直等不到“就绪”。20:11 停掉第一个容器重启一次（这一次其实已经就绪），第二次用 `docker logs` 确认：模型加载 13.0 s，首次热身 36.4 s，稳态约 0.40 s，就绪。以后判断就绪应读 `docker logs`，不读重定向的日志文件。前后多等了约 10 分钟，其间双臂保持在 vla-ready（模式 2）。
- 用户确认“开始执行”后，20:15:37 复查：硬件就绪，H12 启用未上锁、无 VR，无 GR00T 话题，模式 2，与 vla_ready 最大偏差 0.038。启动录包和 lower_node（`--execute --arm-only --max-speed 0.3 --max-travel 0.3`），进入保持模式 0。20:15:56 上位机 upper_node 加 `--arm-bias` 运行 30 s（5 Hz，每次执行 4 步），37 次推理，往返约 0.41 s。
- 结果：
  - **左肩 L1**：推理首步偏移均值从原始的 -0.064 扣成 -0.013（范围 -0.029 至 +0.005）。实测 L1 在 24.7 s 只移动了 -0.151，D01 同期约 -0.9、30 s 共 -1.000。偏差扣除有效，但仍有约 -0.013/次的残余，长时间运行仍会慢慢漂。
  - **右臂**：R3 +0.277、R1 -0.223、R6 -0.167、R5 -0.109，与 D01 的 R3 +0.283、R1 -0.185 同向、同量级。R3 原始首步偏移 +0.017 没有扣，说明右臂漂移不是靠单步偏移累计，而是模型在这个起点上持续输出同一方向的运动，原因未查明，可能与起点在训练分布外有关。
  - **闸门**：24.8 s 时 R3 目标相对起点 +0.302，超过 0.3，节点锁定故障，此后 124 个周期全部拒绝，手臂停住。闸门在真机上按设计生效。
  - 未判断右臂运动是否朝向方块或盒子：没有截执行后头图，录包里有三路相机，未回放。
- 收尾：lower_node、录包（154 MB，`~/kuavo_vla/bags/groot-exec/E01-20261214.bag`，未拷回）、upper_node、推理容器和专用 dockerd 已停止，运行目录已删除，5555 已释放。20:16 读回：模式 0，站立为 1.0，故障码为零，硬件就绪；双臂停在测试终点，与 vla_ready 最大偏差 0.29（R3），右 j5 0.151。**未放回**。`runs/eval_log.csv` 已记一行失败。[分析](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/E-exec/analysis.txt) · [分析脚本](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/E-exec/analyze_E.py) · [下位机日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/E-exec/lower-01.jsonl) · [上位机日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/E-exec/upper-01.jsonl) · [服务输出](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/E-exec/serviceE2-docker.txt)

## 2026-12-14 · 20:02 诊断测试 E：举臂至 vla-ready

- 用户确认现场条件后，20:02:47 复查：脚本 `0a213c63…`，硬件就绪为 1，站立 3 帧为 1.0，模式 1，无 GR00T 话题，`--dry-run` 通过。同一条命令里的相关进程检查因匹配到自身而没有显示结果，举臂后已单独复查。20:02:51 调用一次 `--pose vla-ready --arm both --leave-raised`，四段依次 13.6、11.4、4.7、1.8 秒，最大跟踪误差 0.131 rad，20:03:26 退出，保持模式 2。[举臂日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/E-exec/raise.txt)
- 举臂后读回：

```
2026-12-14T20:03:39+08:00
no-related-process
mode: 2
samples [2991, 3006, 1453] stance {1.0} fault_max 0.0
vla_ready max_err 0.0386 per_joint [0.004, 0.004, 0.039, 0.02, 0.005, 0.0, 0.001, 0.002, 0.01, 0.009, 0.017, 0.0, 0.0, 0.001]
right_j5 0.2605 limit 0.413
is_ready 1
```

## 2026-12-14 · 20:01 诊断测试 E 的节点已上传，未运动

- 两机新建 `FB-OBS-20261214-02-175958/E-exec/`，原目录未改。下位机：lower_node `cdf5a846…`（含 `--max-travel`、`--arm-only`），mapping 和 profile 与本地一致。在下位机 Python 3.8 上用 LowerCore 模拟“每周期实测再减 0.05”的漂移，第 43 周期偏移 -0.302 rad 时以“超过累计上限 0.300”锁定故障。上位机：upper_node `855f0207…`（含 `--arm-bias`），偏差文件 `7aebae40…`，client、mapping、profile 一致。在 Orin Python 3.8 上用桩客户端自检，左肩原始 -0.5 扣除后为 -0.4491，与 -0.5−(−0.0509) 一致。两机 `--help` 均能运行。
- 20:01 只读状态：硬件就绪 1，模式 1，H12 stance、`enabled=true`、未上锁、无 VR，没有 GR00T 话题或相关进程，下位机剩余 297 GiB。举臂脚本 `--pose vla-ready --dry-run` 通过，两臂在自然垂臂起点。推理服务未启动，未举臂，未运行执行节点。

## 2026-12-14 · 本机 MuJoCo 环境就绪；训练起点类准备位均不满足现有净空约束

- 经用户同意：从下位机只读复制 `kuavo_assets/models/biped_s45` 和 `biped_s49` 到 `.venv/kuavo-assets`、`.venv/kuavo-hand-s49`，XML 哈希前缀 54b325f98e15、1efebdb615cf 与之前一致。在项目 `.venv` 长期安装 MuJoCo 3.3.0、scipy 1.18.1、opencv-python-headless 5.1.0.95 和 imageio 2.38.2，NumPy 为 2.2.6。克隆 NVlabs/ASPIRE 到 `.venv/aspire-upstream`，固定在 `fa00f0ef`。`.venv/` 不进 git。重跑 `optimize_vla_pose`，两臂新旧姿态的角度、离桌、网格侧展、遮挡像素与 `pose-offline.json` 逐位一致；NumPy 2 有矩阵乘法警告，不影响结果。[复现结果](runs/foam-box/pose-check-20261214/repro.json)
- 用同一套检查（往返路径关节范围、直腕、四点 |y|≤0.3563 m、桌面禁入区；末段网格离桌 ≥75 mm、网格侧展不超过原准备位；头图遮挡 ≥10 px；部署余量 ≥0.10）评估 A2、A3、C2、B6 的直腕首帧：8 个单臂候选**全部不通过**。右臂网格侧展 0.46–0.52 m，超过原限值 0.419；路径侧展、离桌（最低 47 mm）和左臂遮挡也有不通过项。沿 vla_ready → 候选 直线二分，仍能通过的最远点 t 只有 0.007–0.079，几乎就是 vla_ready。结论：在现有“右侧靠墙、零侧展”约束下，无法明显靠近训练起点；训练示范起始时双臂外展更大。[检查输出](runs/foam-box/pose-check-20261214/check_candidates.txt) · [明细](runs/foam-box/pose-check-20261214/candidates_report.json)
- 未验证：现场墙面实际距离；12 月 7 日采集时机器人与墙的相对位置；不经直线插值的其他路径。没有修改举臂脚本或部署限值。

## 2026-12-14 · 漂移对策离线实现：累计位移闸门、偏差扣除、候选准备位（未上机）

- `lower_node.py` 新增 `--max-travel`，节点默认 0.3 rad，0 表示关闭。`LowerCore` 新增参数 `max_travel`，不传时不检查，离线回放和优化脚本行为不变。节点首次放行时记录实测臂角作为起点，之后任一关节目标相对起点超过上限即锁定故障；暂停后起点不重置，重启节点才重置。新增 4 项测试：复现 D01 式漂移时被闸门拦下；不加闸门时漂出 0.3 rad 后才由范围检查拦下；暂停后起点保留；参数校验。用 D01 下位机记录逐条回放：不加闸门全部放行，加闸门在第 5.7 s 拦下，当时实测 L1 为 -0.680，实际测试走到了 -1.414。
- 新增 `make_arm_bias.py`，从 13 条训练示范的 704 个近静止帧，逐关节取“动作−状态”中位数，只保留绝对值不小于 0.03 的关节，生成 `profiles/foam-box-20261207-arm-bias.json`，目前只有 L1 为 -0.0509，全关节统计另存在文件里。`upper_node.py` 新增 `--arm-bias`，默认关闭，从每步手臂目标中减去偏差，手部不受影响。日志新增 `arm_bias` 和扣除后的 `arm_steps`，`chunk` 仍是模型原始输出。新增 3 项测试。部署测试共 40 项通过，两节点 Python 3.8 语法检查通过，Ruff 只报 `replay_bag.py` 中原有的一个未使用变量。
- 用 D01 的 37 次推理离线核对：L1 首步偏移由 -0.056 降至 -0.005，第 4 步由 -0.060 降至 -0.009。若扣除全部 14 个关节，R3、L2、L3 反而更偏（例如 R3 由 +0.016 变为 +0.032），因此只扣 L1。R3 在 D01 中 +0.28 的漂移不能用训练偏差解释，未处理。模式 2 静止时 L1 跟踪误差仅 0.003 rad，说明训练数据中 0.05 的偏差不是控制器下垂，更可能来自遥操链路：录下的动作与实际执行的目标不一致。来源未核实。[核对](runs/foam-box/drift-analysis-20261214/check_fix.txt)
- 候选准备位：腕部置零后，C2 首帧与训练首帧的最小距离为 0.216（vla_ready 为 0.697），部署余量 0.212，且是左手完整示范，与当前方块在左侧一致。但所有训练首帧的右臂 R2 都在 -0.39 至 -0.64，即右臂向外展开，可能超出举臂脚本按右侧墙面设定的侧展上限。本机缺 MuJoCo 和机器人模型，未做路径、桌面和墙面检查，因此没有写入举臂脚本。[候选](runs/foam-box/drift-analysis-20261214/start_candidates.txt)
- 未验证：扣除偏差后的闭环（只核对了开环首步）、新闸门在真机上的表现、候选位的碰撞与视野。两节点新版本尚未上传机器人。

## 2026-12-14 · 首测左肩漂移离线分析（仅 Mac，未连机器人）

- [分析脚本](runs/foam-box/drift-analysis-20261214/drift_analysis.py) 读取本地 15 条 v3-groot-v21 示范（其中训练用 13 条，共 3,883 帧），以及 D01 两机日志。[完整输出](runs/foam-box/drift-analysis-20261214/result.txt)
- **主因：训练动作本身带固定偏差。** 13 条训练示范中，左肩 L1 的“动作−状态”均值为 -0.053 rad，中位数相同。近静止的 716 帧仍为 -0.049。右手示范中左臂基本不动，偏差仍有 -0.037。按时间对齐后（左手示范中动作领先状态 0.27–1.67 s），残差仍为 -0.030 至 -0.058。说明遥操指令始终比实测“高”约 0.05 rad，像是重力下垂或跟踪稳态误差；其他关节偏差都小于 0.022。D01 中 37 次推理的 L1 首步偏移为 -0.042 至 -0.083，均值 -0.056，与训练偏差几乎相同：模型学到的是“当前实测再减约 0.05”。真机执行时，下发目标与实测的 L1 平均差只有 -0.034，小于训练里的约 0.05，所以每轮推理都会在新的实测值上再抬一点，累积成单向漂移，没有稳定点。
- **次因：起点在训练分布外。** vla_ready 与 13 条训练首帧的 14 维欧氏距离最小 0.697、中位 1.145 rad。L3 和 R5 超出训练状态范围 0.010 和 0.052 rad。D01 各次观测与任一训练帧的最近距离为 0.66–0.82 rad。终点 L1 为 -1.414，也超出训练状态范围 [-1.308, -0.226]。离线筛选只按 6 条首帧的 RMSE 优化，没有约束“离训练轨迹多远”。
- 未验证：偏差的物理来源（重力下垂、控制器稳态误差或遥操映射），图像对停止条件的作用，扣除偏差后闭环是否收敛。以上结论只来自日志和数据统计，没有新的推理或真机试验。

## 2026-12-14 · 19:38 首测后双臂放回

- 用户确认现场净空后，19:38:28 只读预检：脚本 `0a213c63…`，硬件就绪为 1，站立为 1.0，模式 0，无 GR00T 话题或相关进程，`--action lower --arm both --dry-run` 通过。19:38:39 调用一次放回，从 VLA 测试终点（左 j1 -1.419）出发，走 reach_high → lift_behind → tuck_back → rest，四段用时 5.2、4.7、11.4、16.0 秒，最大跟踪误差 0.119 rad，19:39:19 恢复模式 1。测试终点到 reach_high 的一段事前没有离线检查，本次实测没有报错。
- 19:39:27 独立只读读回：模式 1，硬件就绪为 1，站立全为 1.0，故障码最大值为 0，两臂均在自然垂臂容差内。只代表这一次采样。[预检](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/D-exec/lower-check.txt) · [放回](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/D-exec/lower-once.txt) · [复查](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/D-exec/lower-verified.txt)

## 2026-12-14 · 19:34 首次真机 GR00T 执行（仅手臂 30 秒），左臂单向漂移，失败

- 用户在对话中确认吊挂、实体急停和周围净空后开始。19:29 在新运行目录 `FB-OBS-20261214-02-D` 启动专用 Docker 与 V0 服务，19:30:43 就绪，仅在回环监听。19:33 复查：硬件就绪为 1，站立为 1.0，故障码为零，双臂在 vla_ready（最大误差 0.022 rad），H12 `enabled=true` 且未上锁。另有两个原厂 VR 节点在运行，它们不发布 `/kuavo_arm_traj` 或手部指令，3 秒内两个控制话题均无消息。
- 19:34:22 下位机以 `--execute --arm-only --max-speed 0.3` 启动 D-exec 中的 lower_node，先切模式 0 保持，并开始录包。19:34:36 上位机以 `--action-hz 5 --execution-horizon 4`、同步模式运行 upper_node 30 秒。37 次推理往返 403–430 ms。下位机 forward 29.2 s，共 262 条记录，**没有任何故障**。最大 |指令−实测| 0.094 rad，最大限速滞后 0.093 rad。上位机停发心跳后，下位机回到 hold 和模式 0，随后停止节点。
- **结果**：左肩第 1 轴从 -0.414 单调移到 -1.414 rad，30 秒内抬臂 1.0 rad。右臂第 1 轴移动 -0.19，第 3 轴移动 +0.28 rad。头图中左臂离开视野，没有接近左侧方块，判定失败。原因分析：37 次推理中，左 j1 首步都比当前实测低 0.042–0.083 rad，平均 -0.056，模型输出相当于“当前角减一个固定偏移”，每次只执行 4 步，于是逐次累积成单向漂移，始终不收敛。闸门只限速、限范围和单步差距，拦不住这种缓慢漂移。左 j1 终点距部署下限 -1.578 只剩约 0.16 rad。左手闭合预测仍在 0 和 1 之间跳变，本次未下发。未验证这一偏移来自训练数据中动作与状态的固有差（指令领先于实测），还是状态分布外。
- 收尾：停止 upper、lower 节点、推理容器和专用 dockerd，删除运行目录，5555 已释放。录包 213 MB，在下位机 `~/kuavo_vla/bags/groot-exec/D01-20261214.bag`，未拷回。19:35 复查：模式 0，站立为 1.0，故障码为零，双臂停在测试终点，**未放回**。终点满足举臂脚本 `--action lower` 的高位条件，但从该位置回到 reach_high 的一段路径未经离线检查。已在 `runs/eval_log.csv` 记录一行。[分析](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/D-exec/analysis.txt) · [下位机日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/D-exec/lower-01.jsonl) · [上位机日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/D-exec/upper-01.jsonl) · [执行后头图](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/D-exec/after-head-rot.jpg)

## 2026-12-14 · 19:30 首次真机 VLA 执行准备，未运动

- `lower_node.py` 新增 `--arm-only`，默认关闭。与 `--execute` 一起使用时，不创建也不发布 `/control_robot_hand_position`，手臂逻辑和全部闸门不变。抽出 `_forward()` 并补充 2 项测试，部署测试 33 项通过，Ruff 和 Python 3.8 语法检查通过。原因：实验 C 中左手预测在 0.01–0.96 之间跳变，手通道未核实，且手部指令不限速。
- 两机原部署目录中，lower_node、mapping、client 和 profile 与本地一致。upper_node 是 12-10 旧版，本地已提交版本增加了默认关闭的异步推理。本次所用文件放在两机新目录 `FB-OBS-20261214-02-175958/D-exec/`，原部署目录未改。哈希：lower_node `989a8085…`，upper_node `c85b5a5e…`，mapping `37303d38…`，client `bc6973ed…`，profile `fcf52b1f…`，`--help` 已在两机运行。
- H12 按键监听在运行，`enabled=true`、`estop=false`，节点的 H12 锁检查可以通过。尚未启动执行节点，也未发布 `/groot/cmd/*`，等待现场确认。

## 2026-12-14 · 19:16–19:24 实验 C，vla-ready 准备位 GR00T 只读推理 10/10，未越界

- 用户确认开始只读推理。Orin 重启后专用 Docker 未运行，在新运行目录 `FB-OBS-20261214-02-C` 按实验 B 参数启动。核对 NVMe、包内文件、15 个检查点文件与镜像通过，`SHA256SUMS` 为 `4e885070…`，与 B 相同。服务预热 6 次，第一次 36.3 s，之后稳定在约 405 ms，仅在 127.0.0.1:5555 监听。常驻服务 foundation_stack、传感器预览和 kuavo_bridge 均在运行，未改动。
- 第一次观测失败，没有发出预测请求。下位机经非交互 SSH 启动时未加载 `ROS_HOSTNAME=kuavo_master`，转发节点登记为 `NUC11TNKi7`，上位机将其解析到 <其他网段地址>，收不到 `/groot/observe/arm`。失败日志为 `predictC01.jsonl`。停掉该进程，设置 `ROS_HOSTNAME=kuavo_master` 后重启，话题单一发布者约 49 Hz。[只读联调手册](docs/GR00T-方块入盒只读联调.md) 已补充此项。
- `predictC02.jsonl` 10/10 完成，每块 16×26 且均为有限值，回传哈希 `9450a85a…` 一致。往返中位 414.3 ms，最大 424.5 ms。三路相机同组时间戳最大跨度 56.8 ms。前 1、4、16 步相对实测的最大臂角差分别为 0.078、0.096、0.171 rad，最大差在左肩第 1 轴，16 步平均约 -0.13 rad。**160 步全部在 V0 部署范围内**，右臂第 5 轴预测 0.236–0.277 rad，上限 0.413。实验 B 同一指标为 160/160 越界。用项目 LowerCore 离线逐组推演，10 组都能连续通过 16 步闸门，B 的 10 组都在第 0 步被拒绝。[对照](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/C-vla-ready/comparison.txt)
- 左手闭合预测在静止观测下组间波动很大，首步第 1 维为 0.01–0.96，B 也有类似现象。右手预测除第 2 维为 1 外均为 0，手反馈仍全零。若执行，左手可能在空中闭合。通过离线闸门不代表可以安全执行，未验证碰撞、跟踪、手部通道、闭环或任务成功。
- 收尾：停止转发与推理容器，确认没有残留容器、5555 已释放，结束专用 dockerd，删除运行目录和 socket，系统 Docker 保持运行。19:23 下位机复查：模式 2，站立为 1，故障码为零，硬件就绪为 1，无 GR00T 话题，双臂仍在 vla_ready，最大误差 0.023 rad，未放回。没有运行执行节点，也没有发出预测动作。[服务日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/C-vla-ready/serviceC.txt) · [收尾](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/C-vla-ready/C-stop.txt) · [复查](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/C-vla-ready/after.txt)

## 2026-12-14 · 19:13 实验 C，新脚本举双臂至 vla-ready 并保持

- 用户在对话中确认现场条件并同意举臂。19:13:01 复查：新脚本 SHA-256 为 `0a213c63…`，硬件就绪为 1，站立 3 帧均为 1.0，没有 GR00T 话题或节点，没有残留举臂进程，`--dry-run` 通过。19:13:13 在下位机后台调用一次 `--pose vla-ready --arm both --leave-raised`，四段依次用时 13.6、11.4、4.7、1.8 秒，最大跟踪误差 0.128 rad，19:13:48 退出，保持模式 2。手部按默认发全张指令，与实验 B 相同。[复查](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/C-vla-ready/precheck.txt) · [举臂日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/C-vla-ready/raise.txt)
- 19:14 独立只读读回 3 秒，未创建发布者。2966 帧臂角、2973 帧故障码、1391 帧站立，站立均为 1.0，故障码最大值为 0，硬件就绪为 1。臂角波动 0.00038 rad。相对 vla_ready 最大误差 0.037 rad，在左臂第 3 轴。右臂第 5 轴实测 0.2605 rad，低于 V0 上限 0.413。[读回](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/C-vla-ready/verified.txt)
- 头图旋转 180° 后，橙色方块完整可见，位于约 (166, 247) px，与离线目标 (166, 249) 相符。实验 B 中该处被左手遮住。两手移到画面左右边缘，左手腕线缆靠近方块右侧。两路腕图仍以本体和手指为主，可见的桌面少于实验 B，未见完整操作区。这是单帧目视结果，未定量。[头图](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/C-vla-ready/C-head-rot.jpg) · [对照 B](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/B-head.png)
- 手臂仍举在准备位，没有放回。没有启动 VLA、发出预测动作或修改限值。下一步 10 次 GR00T 只读推理需另行确认，放回也需另行确认。

## 2026-12-14 · 19:10 vla-ready 新脚本上传下位机，只读预检通过

- 经下位机无线地址登录。该地址在本机 known_hosts 中没有登记，用 `HostKeyAlias=<下位机有线地址>` 严格校验已登记的有线主机密钥。新脚本放入新目录 `~/kuavo_vla/FB-OBS-20261214-02-175958/C-vla-ready/`，SHA-256 `0a213c63…` 与本地一致。同批次目录中实验 B 使用的旧脚本 `97a24bb6…` 保留未动。
- 19:09–19:10 下位机 Python 3.8.10 下 `--print-poses` 输出的 vla_ready 与本地一致。硬件就绪为 1，站立话题抽 1 帧为 1.0。`--pose vla-ready --arm both --dry-run` 返回 0，电机故障码为零，两臂均在自然垂臂起点，计划序列 tuck_back → lift_behind → reach_high → vla_ready。预检后没有残留节点或进程。[预检日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/C-vla-ready/dry.txt)
- 预检只订阅，注册了臂手发布者但没有发布消息，没有切换控制模式，也没有举臂、启动 VLA 或修改限值。墙面、纸箱和运动空间尚未现场复核，吊挂和急停未确认，新姿态尚未真机执行。

## 2026-12-14 · 实验 C 第 1 步，举臂脚本新增 vla-ready 选项（仅 Mac 离线）

- [举臂脚本](pipeline/operate/raise_arms_to_grasp.py) 新增 `--pose vla-ready`。过渡点 tuck_back、lift_behind、reach_high 与原来相同，只把最后一段终点换成 `vla_ready`。左右两臂分别取自 [离线结果](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/pose-offline.json) 的 `candidate.rad`，不镜像。默认仍为 `pre-grasp`，原关键帧、放回顺序、限速、跟踪误差中止、起点和故障检查均未改。[使用说明](docs/手臂举起至抓取准备态使用说明.md) 已补姿态表和参数表。
- 新增 [离线测试](pipeline/operate/test_raise_arms_to_grasp.py)，项目 .venv（Python 3.12）4 项通过。覆盖原关键帧逐值不变、默认姿态不变、新序列与放回逆序同离线往返路径一致、新终点与 JSON 逐值相同、直腕，以及两臂距 V0 部署范围至少 0.10 rad。测试同时确认原右臂准备位第 5 轴超限。Ruff、按 Python 3.8 语法解析、`--help` 和 `--print-poses` 已离线通过。
- 本机现有环境缺 MuJoCo 和模型文件，没有重跑网格净空、四点桌沿和头图投影，相关结论沿用上一条记录。没有在 Python 3.8 上实际运行。脚本 SHA-256 从 `97a24bb6…` 变为 `0a213c63…`。没有上传下位机，未运行 `--dry-run`，没有举臂或启动 VLA。下一步须现场复核墙面、纸箱和运动空间，并经人工关卡确认。

## 2026-12-14 · 实验 B 后 ASPIRE 离线准备位候选，未部署

- 新增 [离线筛选](pipeline/aspire/optimize_vla_pose.py) 和 [测试](pipeline/aspire/test_optimize_vla_pose.py)。Mac CPU 使用 ASPIRE fa00f0ef 的项目适配层、MuJoCo 3.3.0、NumPy 1.26.4、PyArrow 18.1.0。仓库根目录运行 `python -m pipeline.aspire.optimize_vla_pose --robot-xml biped_s45/xml/biped_s45.xml --hand-xml biped_s49/xml/biped_s49.xml`，按实际模型位置替换路径，需配套 meshes 和本地 v3 数据。主 XML 哈希前缀分别为 54b325f98e15、1efebdb615cf。
- 每臂抽样 1500 组，仅改末段终点。初选右手网格高度不足，已排除。最终以 A2/A3/C2/A4/A6/B6 首帧为参照，14 轴 RMSE 由 0.341 降至 0.283 rad。右 J5 由 0.5074 改为 0.2603，距原上限 0.413 余 0.1527 rad。保留直腕和原过渡点，部署范围只核对候选终点。[两臂完整角度与指标](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/pose-offline.json)
- 往返每臂 801 点通过运动学关节范围与四点桌沿检查，四点最大 |y| 0.3536 m。改变的末段另按 101 点检查肘至手指网格凸包，桌高 0.0884 m，桌沿含预留从 x=0.245 m 计，左右最低净空 80.1/78.9 mm，网格最大 |y| 分别 0.4064/0.4138 m。原末段同法约 54.8 mm，略低于 55 mm，不能用四点结果替代网格复核。
- [头图投影对照](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/pose-offline.svg) 使用历史标定近似、主点 (320,240)、忽略微小滚转。原姿态复现左手覆盖方块，候选凸包与 30 px 目标区间距约 10.6 px。仅为估计，未验证真实遮挡、腕图、墙面与纸箱净空、自碰、跟踪误差、候选真机推理或执行。未改控制脚本、部署配置或限值。两项单测、Ruff 和独立调用原轨迹检查函数复核通过。

## 2026-12-14 · 实验 B 结束，双臂已放回

- 18:56 原脚本只读预检通过。用户单独确认放回现场条件后，18:57 再查站立、控制模式、手臂和电机反馈，仅调用原脚本一次双臂放回。四段用时 3.4、4.8、11.4、16.0 秒，最大跟踪误差 0.124 rad，恢复模式 1。
- 18:58 独立回读两臂均在自然垂臂容差内，硬件就绪，696 帧站立均为 1，1499 帧电机故障码全零。只代表该次采样。未让 VLA 控制机器人。[预检](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/lower-check.txt) · [执行](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/lower-once.txt) · [复查](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/lower-verified.txt)

## 2026-12-14 · 实验 B，原脚本举臂后 GR00T 仅预测

- 18:46 上下位机重启，初查未站立，未启动或停止原厂控制器。恢复站立后发现 left_wrist_camera 无发布者，驱动报 USB 忙。调用该路原厂相机复位一次，随后三路各 5 秒约 75 帧。已核对举臂脚本哈希、只读预检、控制模式 1、站立及电机反馈。用户确认吊挂、急停和净空后，仅调用原脚本一次举双臂至 pre-grasp 并保留模式 2。四段最大跟踪误差 0.135 rad。未使用 ASPIRE 改轨迹。
- 举臂后实测最大姿态误差 0.016 rad。Orin V0 真实预测 10/10，16×26，往返中位 432.6 ms，最大 445.0 ms。前四步最大差 0.082 rad，160 步均仅右臂第 5 轴超出部署范围（预测 0.473–0.514，实测 0.510，上限 0.413 rad），离线逐组首步均被拒绝。A 与 B 场景也不同，B 已有橙色方块和白板，预测后头图中左手遮住方块所在位置，左腕仅局部可见。未验证遮挡对预测的因果影响。
- 未让模型执行或更改限值。预测文件哈希回传一致，容器和专用 daemon 已停，临时运行目录已清理。18:54 复查站立为 1、故障码为零、双臂仍在准备位，未放回。后续运动另行现场确认。[举臂日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/raise.txt) · [预测对照](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/comparison.txt) · [现场头图](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/B-1797245276623/B-head.png)

## 2026-12-14 · 18:06–18:09 GR00T 真观测只读推理通过，垂臂起点不通过执行前检查

- 按现场授权保持自然垂臂。复用 Orin 专用 Docker 数据目录和已验收镜像，核对 10 项部署文件、15 个检查点文件与镜像 ID，确认 5555 仅由本次容器进程在本机回环监听。四步去噪，6 次预热。独立观测入口从三路实拍和实时臂手反馈取得 10 组 26 维状态，10 次均返回有限的 16×26 预测，未运行执行节点或发送动作，未举臂、切模式或改限值。
- 往返中位 415.36 ms，首请求 524.53 ms 超过 500 ms，其余最大 445.5 ms。相机同组时间戳最大跨度 57.08 ms，全部观测时间戳递增。臂角反馈最大波动 0.000385 rad，手反馈全零。前四步相对各组实测最大差 0.0824 rad，但全部 160 步的左臂第 1、4 轴与右臂第 1 轴超出 V0 目标范围。用项目 LowerCore 离线逐组复核，10 组首步均拒绝。8 组首步左手六个预测值均 ≥0.89。不能从垂臂起点直接执行，不能据此认定模型已经会抓取。未验证物理手通道、其他起点、异步运行或闭环。
- 采样前后站立各连续 3 秒为 1，28 轴电机故障码抽样全零。预测日志回传哈希一致。观测和策略进程已退出，容器自动移除，专用 daemon 已停，临时运行目录已清理，5555 无监听，系统 Docker 保持运行。[预测日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/predict01.jsonl) · [复核摘要](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/prediction-summary.txt) · [服务日志](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/service.txt)

## 2026-12-14 · 18:00 第二阶段仅观测，未举臂

- 现场确认后将独立观测脚本放入两机项目目录的新批次 `FB-OBS-20261214-02-175958`，核对文件哈希。采集前站立 3 秒 1,267 帧均为 1，控制连接 3 秒仅见锁存的底盘零速度。采集前后硬件就绪 1、H12 stance、各抽 3 帧 28 轴故障码均零。没有切模式、举臂、下发动作、启动模型或执行节点。此次观测进程已退出，复查无 GR00T 话题，5555 未监听。
- 10/10 组观测得到有限的 26 维状态，源时间戳均递增。相机接收龄期最大 48.13 ms，臂角 19.27 ms，手 4.20 ms，三路相机同组时间戳最大跨度 20.65 ms。另采约 5 秒，模型键顺序头、左腕、右腕各 75、74、75 帧，实收 14.96、15.00、15.00 Hz，序号连续，各路 JPEG 哈希无重复。实帧按训练映射得到三路 640×480 RGB，头图转正，腕话题依配置交叉读取。双手读数均为零，静态画面不足以独立确认物理左右通道。
- 双臂符合自然垂臂条件，首组与 15 条示范首帧最接近的 B1 仍有单关节差 0.985 rad。对照 A2/A4，现场方块呈黄色、缺少白色背景板、纸盒朝向有差异，腕部未见操作区。建议先复原场景再对照，不据此判断模型接管能力。上位机 5 份数据回传校验一致。[观测摘要](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/summary.txt) · [头图](runs/foam-box/FB-OBS-20261214-02/FB-OBS-20261214-02-175958/model-head.png)

## 2026-12-14 · 17:57 站立状态复核，仅限只读观测

- 下位机硬件就绪多次为 1。直接读取站立话题（不是参数），3 秒 1,445 帧均为 1.0。H12 报 stance、eligible=true、MPC 有效，MPC 约 497 Hz，关节反馈约 1,000 Hz，手反馈约 197 Hz。两次各抽 3 帧，28 项电机故障码均为零。H12 预览服务已 active。
- 部分节点统计计数溢出，另对 13 个控制话题发布连接做 3 秒被动复查，仅收到一条带锁存标记的底盘零速度，无臂手消息。未见 GR00T 话题。arm_mode 仍未知、inhibit 文件仍在，不能证明控制权独占。未确认吊挂及实体急停。未举臂、未发动作、未启动观测节点或推理。[复核证据](runs/foam-box/FB-OBS-20261214-02/site-heNyF4G4/)

## 2026-12-14 · 17:47 核对自动举臂与 V0 接管条件

- 已将用户允许的举臂准备列为预测前可选的独立人工关卡。只读复查下位机仍为 ready_stance、硬件就绪 0、MPC 无反馈。项目目录和原临时路径未找到同名脚本。已注册的贝塞尔动作节点不能据名称认作该脚本。
- 对照本机 `raise_arms_to_grasp.py` 默认准备位、V0 的 LowerCore 限制和两套 26 维数据集。右臂第 5 关节为 0.5074 rad，V0 目标上限 0.4130 rad。按每条首帧 14 个臂关节的最大绝对差计算，15 条中最接近的 B6 状态仍差 0.526 rad，记录动作差 0.513 rad。示范首帧不等于实时预测，未评估实际接管。没有上传、执行举臂或放回、修改限值或运行 VLA。

## 2026-12-14 · 17:45 GR00T 现场第一阶段只读检查，暂停在设备就绪核实

- 通过已登记的主机密钥核实下位机 NUC 和上位机 Orin，双方 ROS 主节点一致，均报告 NTP 同步。下位机根盘剩 301 GiB，上位机 NVMe 剩 245 GiB。三路压缩彩色图各有一个注册发布者，未验证图像内容和频率。专用观测话题无发布和订阅，未见 GR00T 节点。
- 约 3 秒的 ROS 连接计数显示关节反馈约 1000 Hz，灵巧手约 198 Hz，手臂、手指、底盘各有 4、3、6 个注册发布者，所查连接均未新增控制消息，不能据此确认控制权独占。另只读抽取 3 帧电机错误码，每帧 28 项均为零。多次查询硬件就绪值为 0，未查到站立参数，MPC 观测连接计数无增长。H12 报 ready_stance、eligible=false、estop=false，inhibit 文件仍在。未确认实体姿态和急停能力。
- 下位机 H12 预览仍绑定旧末段 .235，当前无线地址末段 .37，报 Errno 99 并反复重启。Orin 专用 Docker 套接字文件存在但无监听，5555 无监听。未改动设备或启动任何节点、容器及推理，未发指令。未进入第二阶段。[现场证据](runs/foam-box/FB-OBS-20261214-02/site-heNyF4G4/)

## 2026-12-14 · 下位机 Wi-Fi 固定地址

- 经有线连接配置用户确认的 <现场 Wi-Fi>，启用自动连接，优先级 100。固定地址 <下位机无线地址>，网关和 DNS 为 <网关地址>。已更新 machines.md。
- 配置前 ARP 未发现占用，启用地址冲突检测。重新激活后确认静态路由、网关 3 次全通、域名解析成功，Mac 无线 SSH 核对有线主机密钥后登录成功。两条有线路由保留。
- 未核实路由器 DHCP 地址池或设置预留，未重启验证，未操作运动控制服务。

## 2026-12-14 · GR00T 方块入盒只读联调准备（Mac）

- 新增[只读联调手册](docs/GR00T-方块入盒只读联调.md)及独立入口。原上位机节点即使配合非执行下位机也会发指令话题。新包仅由下位机转发实测臂角到专用状态话题，上位机默认只采观测，明确开启预测时只写日志。未改常规执行代码。Orin 服务脚本默认核验文件，服务模式使用宿主网络，仅监听回环，尚待现场核实。
- 本地批次 [FB-OBS-20261214-02](runs/foam-box/FB-OBS-20261214-02/) 已生成只读包、10 项文件哈希、观察记录模板和离线证据。使用真实 B2、C5 各 7 帧核对三路视角及映射，状态、动作与训练数据最大绝对差均为 0。新观测函数读取原始反馈生成的 14 组状态全部逐值匹配。已检查不存在的示范、非法帧号、零抽样和重复目录的拒绝行为。
- Python 3.12 一次通过 43 项。3.8 现有环境通过 36 项部署及观测测试，缺 av。临时 3.8 环境通过其余 7 项评测测试，因缺 PIL，头图旋转测试在原 3.8 环境单独复跑通过。Shell 语法、包内校验和差异检查通过。临时环境及重复准备包已清理。
- 未登录机器人或训练机，未运行 ROS、Docker、GPU 推理或发送指令。权重仅打包既有校验清单，未复核现场文件。真实反馈与通道、时间戳、服务连接、执行节点、急停及闭环效果均未现场验收。

## 2026-12-14 · 移除 L2 策略代码 220 行长度门限并放宽单轮步数上限

- **改动**：
  - `pipeline/aspire/real_code_policy.py`：彻底移除 `validate_policy_ast()` 中人为卡死代码长度的 `MAX_CODE_LINES = 220` 校验（模型写详尽日志与边界判断时在 `web_20261214_222103_live` 第 2 轮已达 218 行，极易误伤）；同时将防死循环的 `MAX_PROGRAM_STEPS` 从 `45` 放宽到 `120`，保留全部 AST 与 MuJoCo 物理碰撞护栏不变。
- **已验证**：
  - `pipeline/aspire/test_real_agent_loop.py` **25/25 通过**（9.08 s）；
  - 本机训练台已重启（`http://127.0.0.1:8765`），`GET /` 返回 HTTP 200。
- **尚未验证**：
  - 现场再跑一轮长策略代码，确认不再因行数被拦截。

## 2026-12-14 · 大模型 API 配置管理新增自主选择 Thinking Effort 挡位

- **功能实现**：
  - `pipeline/aspire/agent_api.py`：新增 `REASONING_EFFORT_CHOICES`（`auto_max` / `max` / `xhigh` / `very_high` / `high` / `medium` / `low` / `minimal` / `none` / `default`）、`normalize_reasoning_effort()` 与 `model_reasoning_effort()`；`save_model_profile()` 按配置持久化 `reasoning_effort`（编辑其它字段未传时保留原值）；`model_status()` 同步暴露当前生效思考挡位；`detect_remote_models()` 额外提取各模型在 `/models` 中声明的 `model_efforts` 供界面提示；
  - `pipeline/aspire/real_agent_loop.py` & `pipeline/aspire/real_code_policy.py`：`call_multimodal_deepseek()` 与 L1/L2 闭环默认改用 `reasoning_effort="profile"` 自动读取当前激活 API 配置的 `think effort`（选 `default` 时不传该字段，选 `auto_max` 时自动探测最高挡，选具体挡位直接下发并在上游不支持时自动回退）；
  - `web/index.html` & `web/aspire.js`：在「大模型 API 配置管理」表单中新增「思考强度（Thinking Effort）」下拉选择器、模型声明支持挡位提示、配置列表与顶部徽章的当前思考挡位展示。
- **已验证**：
  - `node --check web/aspire.js` 通过；全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**45/45 通过**（12.05 s），新增 `test_model_profile_reasoning_effort_persistence_and_request_binding` 覆盖保存/保留/非法校验及请求体 `medium`/`default` 绑定；
  - 已以常驻守护进程重启本机训练台（`http://127.0.0.1:8765`），验证 `GET /`、`GET /aspire.js` 均返回 HTTP 200 且 `/api/aspire/models` 正确返回各配置的 `reasoning_effort` 字段。
- **尚未验证**：
  - 强刷网页后在「API 配置管理」中切换具体挡位（如 `medium` / `low` / `none`）并跑一次规划预演或真机任务，现场确认响应速度与思维链长度变化。

## 2026-12-14 · 修复真机合指前 0.14 rad 跟踪滞后偏高、IK 掌面过度俯仰、3 格全景图与思考中断 AttributeError

- **根因查明（拆解 `web_20261214_215221_live` 第 1–3 轮实机日志与外参对比）**：
  1. **相机外参未漂移**：对比 12-11 成功抓取帧（`live_deepseek_01/round_02`）与今天帧（`web_20261214_215221_live/round_01`）桌面四象限高度均为 `0.062–0.069 m`，误差 `< 2 mm`；
  2. **关节到位容差过松导致真机尚未压到底就合指**：原下位机执行器 `SETTLE_ERR = 0.16 rad`（约 9.2°），左臂伸到最远角 `[0.560, 0.355]` 时实测 `end_err = 0.135–0.140 rad`（约 8°），`settle = 0` 直接跳过等待开始合指，在该构型下 `dZ/dj1 ≈ -0.445 m/rad`、`dZ/dj4 ≈ -0.235 m/rad`，滞后直接把真实手掌留在目标上方约 2–4 cm；
  3. **IK 掌面俯仰惩罚偏弱**：原 `(fing_z - want_down) * 4.0` 允许手掌前倾 `-14.4° ~ -15.8°` 来凑低虚拟捏合点 Z，而真实手腕仍停在 `0.153–0.157 m`、拇指/食指末端高于目标约 2 cm；
  4. **全景图只剩 3 格**：第 1 轮模型生成的 `policy.py` 未写任何 `snap_camera=True`，所以只触发了自动合指 + Final Rest + Grasp Wrist 共 3 张；
  5. **思考中断偶发异常**：关闭底层 socket 时 `resp.fp` 置空导致 `readline()` 抛出 `AttributeError: 'NoneType' object has no attribute 'peek'`，未被转换成 `UserStoppedError`。
- **已落地修复**：
  - `pipeline/aspire/real_robot_runner.py`：下位机执行器将 `SETTLE_ERR` 从 `0.16` 收紧至 `0.05 rad`、`SETTLE_STEPS` 提高到 `50`，加入平台期提前退出（`settle >= 14` 且连续 10 拍误差变化 `< 0.0025 rad` 防止被静态重力拖死），并在每段非过渡工作轨迹末尾记录 `q_actual` 与 `q_err` 遥测便于下一轮真机直接核验是否存在静态重力下垂；
  - `pipeline/aspire/real_code_policy.py`：大幅加严 IK 掌面俯仰惩罚（`(fing_z - want_down) * 16.0` + 超过 `-10.4°` 触发 `35.0` 重罚），微调工作下限（捏合点 `>= table_z + 0.005`、手腕 `>= table_z + 0.032`、路径段间隙 `>= 0.030`）；在 `GuardedPolicyCompiler.finalize_safe_return()` 增加自动补拍兜底——当模型给少于 3 个工作 `move` 开 `snap_camera=True` 时，自动均匀挑取最多 5 个关键工作移动点开启拍照；
  - `pipeline/aspire/real_agent_loop.py`：`call_multimodal_deepseek()` 在 `stop_check()` 已置位时捕获包含 `AttributeError` 在内的所有断流异常并统一转为 `UserStoppedError`。
- **已验证**：
  - 离线回放 `web_20261214_215221_live/round_01/policy.py`（原本 0 个 `snap_camera=True`）：自动补拍命中 `['step_1', 'step_3', 'step_4', 'step_5', 'step_7']`（叠加合指、归位、腕部特写共 8 格），且 IK 掌面俯仰 `palm_pitch` 由 `-0.249` 收敛至 `-0.1919`；
  - 全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**44/44 通过**（11.65 s）；
  - 已以常驻守护进程重启本机训练台（`http://127.0.0.1:8765`，PID `2128041`），`GET /` 返回 HTTP 200。
- **尚未验证**：
  - 真机实跑 1 轮，现场确认收紧 `SETTLE_ERR = 0.05` 与 IK 掌面水平约束后抓取高度是否压实、6–9 格全景图是否正常补全，并通过新日志里的 `q_actual`/`q_err` 核对残余跟踪误差。

## 2026-12-14 · 新增 ASPIRE「思考中一键立即中断任务」选项（底层 Socket 0.2 s 断流 + 机械臂运动中安全禁用）

- **功能实现**：
  - `pipeline/aspire/agent_api.py` & `pipeline/aspire/real_agent_loop.py`：`build_api_opener()` 支持可选 `active_conns` 追踪底层 `HTTPConnection`/`HTTPSConnection`；`call_multimodal_deepseek()` 在请求与流式接收期间启动 0.2 s 轻量守护线程监听 `stop_check()`，一旦触发立刻对底层 socket 执行 `shutdown` + `close` 并抛出 `UserStoppedError`——即使模型卡在首包无响应或流式停顿也能在 **< 0.5 s 内**彻底断流中止；
  - `web/aspire_real.py` & `web/server.py`：`POST /api/aspire/real/stop` 支持 `{"abort_thinking": true}`；若处于 `executing` / `calibrating` 机械臂运动阶段则强制拒绝中断、自动降级为安全停止（待本轮动作收尾后停），在思考/采图静止阶段则立即断流（子进程模式同步 `terminate()`）；
  - `web/index.html` & `web/aspire.js`：动作栏新增 **`立即中断思考并停止`** 按钮，仅在模型思考/采图等机械臂静止阶段亮起可用，机械臂运动中自动置灰并提示安全边界。
- **已验证**：
  - `node --check web/aspire.js` 通过；全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**44/44 通过**，新增 `test_abort_thinking_cancels_blocked_http_socket_immediately` 实测对静默卡死 20 s 的本地 TCP 服务端在触发 `stop_check` 后 **< 0.5 s** 即时断流抛出 `UserStoppedError`；
  - 已以常驻守护进程重启本机训练台（`http://127.0.0.1:8765`），`GET /` 与 `GET /aspire.js` 均返回 HTTP 200。
- **尚未验证**：
  - 强刷网页后在真机任务进入模型深度思考时实点「立即中断思考并停止」按钮，确认界面立刻切回已中止且机器人未运动。

## 2026-12-14 · 新增 ASPIRE 执行中实时引导 Prompt（自动注入模型下一次思考）

- **功能实现**：
  - `pipeline/aspire/real_agent_loop.py`、`pipeline/aspire/real_code_policy.py`、`pipeline/aspire/real_robot_runner.py`：新增基于运行目录 JSONL 队列（`run_dir/.human_guidance.jsonl`）的 `consume_guidance_queue()`（同时兼容进程内与 `uv run` 子进程模式）；L1 与 L2 在**每一次调用大模型思考前**（包括下一轮思考与同轮沙盒重试思考）自动消费新追加的现场人工引导，以最高优先级写入 `prompt_payload["human_guidance_for_next_thought"]`，并将采纳记录写入 `rec["human_guidance_received"]` 及发送 `guidance_consumed` 事件；
  - `web/aspire_real.py` & `web/server.py`：新增 `enqueue_live_guidance()` 与 `POST /api/aspire/real/guidance`（仅限本机访问），`job_status()` 同步暴露待生效队列 `pending_guidance` 并在模型消费后自动清空；
  - `web/index.html` & `web/aspire.js`：在「1. 任务指令与真机 ASPIRE 进化发射台」中新增 **「执行中实时引导 Prompt（自动注入模型下一次思考）」** 输入栏与待生效队列徽章；时间线每轮卡片同步高亮显示「本轮注入的现场人工引导」。
- **已验证**：
  - `node --check web/aspire.js` 通过；全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**43/43 通过**（13.41 s），新增 `test_live_human_guidance_injects_into_next_thought_only` 验证第 1 轮执行期间追加的引导精准在第 2 轮思考时注入并落盘；
  - 已以常驻守护进程重启本机训练台（`http://127.0.0.1:8765`），`GET /` 与 `GET /aspire.js` 均返回 HTTP 200。
- **尚未验证**：
  - 强刷网页后在真机任务运行期间实时发送一条引导，现场确认模型在下一轮思考卡片中展示并采纳该引导。

## 2026-12-14 · 修复三轮抓取持续偏高根因：当帧深度图实时测算真实桌面高度 + 修复松手通道误判

- **根因查明（拆解 `web_20261214_204827_live` 三轮实机数据）**：
  1. 静态标定 `table_z_base_m = 0.08842 m` 因机器人重启站姿变化比今天真实桌面高了 **22.9 mm**（实测当帧桌面在 `0.06555 m`），导致 `robot.deproject(..., snap_object=True)` 把抓取 Z 算在 `0.1085 m`（悬空 4.3 cm 掠过方块顶沿）且沙盒硬下限 `table_z + 0.012 = 0.1004 m` 锁死了模型无法继续下探；同时过高的切面还削掉了方块下半身，顺带把 3D 质心 `y` 往外拉偏了约 2 cm（`0.372` vs 真实 `0.3526 m`）；
  2. 第 3 轮模型松手指令为 `[0, 100, 0, 0, 0, 0]`（4 指全张、仅拇指对掌 CMC 通道为 100），旧代码的 `max(cmd) >= 60` 把松手误判成“手指闭合”，导致第 3 轮腕部特写被盒口松手画面覆盖，且 `diagnose_hand_grasp_feedback()` 误报 `HOLDING_OBJECT`。
- **已落地修复**：
  - `pipeline/aspire/real_agent_loop.py`：新增 `estimate_live_table_z()`（用桌面 ROI 2 mm 深度直方图众数峰值 + ±12 mm 内点中位数实时估计当帧真实桌面高度，抗地面/纸盒干扰，不足 800 点或标准差 > 15 mm 时安全回退标定值），接入 L1/L2 闭环；`refine_pick_object_3d()` 补充输出 `object_height_m`；新增 `_is_hand_flexion_closing()` 仅判断弯曲指 `[0, 2, 3, 4, 5]`（排除第 2 维拇指对掌通道），修复 `diagnose_hand_grasp_feedback()` 误判；
  - `pipeline/aspire/real_code_policy.py`：L2 每轮 `scene["table_z"]` 与 `GuardedPolicyCompiler` 安全下限同步切换为当帧实测桌面高度，向提示词透传 `table_z_meta`（含相对旧标定漂移毫米数）与物体实测 `top_z`/`height`，并提醒模型警惕头部 52° 俯拍高度错觉、结合腕部特写核对垂直间隙；
  - `pipeline/aspire/real_robot_runner.py`：下位机 L2 执行器同步改用 `is_flexion_close()`，彻底杜绝 `[0, 100, 0, 0, 0, 0]` 覆盖抓取腕部特写。
- **已验证**：
  - 直接回放今天第 1 轮真机深度图 `web_20261214_204827_live/round_01/head_depth.npy`：`estimate_live_table_z` 检出 37,715 个桌面内点（`std = 4.37 mm`），自动测出 `live_table_z = 0.06555 m`（`delta = -22.9 mm`），`refine_pick_object_3d` 完整识别 1,153 px 方块（实测高度 `5.69 cm`），抓取点自动修正为 `[0.5566, 0.3526, 0.0855]`（同时修正了 2.3 cm 高度偏高与 2.0 cm 横向偏外）；
  - 全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**42/42 通过**（11.36 s）；
  - 已以常驻守护进程重启本机训练台（`http://127.0.0.1:8765`），`GET /` 返回 HTTP 200。
- **尚未验证**：
  - 修复后在真实 Kuavo 4 Pro 上重新启动 L2 实机抓取，现场确认下探高度与抓取入盒效果。

## 2026-12-14 · 修复 L2 执行过程多格全景图截断错位与抓取腕部特写被 release 覆盖的 Bug

- **先安全中断原任务**：调用 `/api/aspire/real/stop` 即时安全中止了 `web_20261214_202940_live` 第 3 轮流式思考（`stopped_by_user`，机器人未运动）。
- **根因与修复（`pipeline/aspire/real_robot_runner.py`）**：
  1. **解除前 4 格截断与假标题错位**：L2 下位机执行器 `REMOTE_EXECUTE_PROGRAM_SCRIPT` 改为按真实步骤名记录全部抓拍帧（最多 12 帧，附 `tag`、`arm`、`is_grasp_close`）存入 `snaps["step_frames"]`；本机 `stitch_execution_photos()` 新增 `_select_key_step_frames()`，当抓拍步数 > 7 时保序保留首步、全部抓取闭合步与尾步并在中间均匀采样，按 **3 列动态网格（最高 3×3 共 9 格）** 给每格贴上**真实步骤名**（如 `1. above_block [left] (Head)` … `7. retreat [left] (Head)` + `8. Final Rest (Head)` + `9. Grasp Wrist (left:close)`），不再硬贴错误的 `4. Released` 标签；
  2. **锁定抓取闭合瞬间的腕部特写**：新增 `grasp_wrist_locked` 标志——仅在手指闭合步（`max(tgt_h) >= 60`）记录并锁定 `snaps["at_grasp_wrist"]` 与 `at_grasp_wrist_tag`，后续 `release` 松手步即使带 `snap_camera=True` 也绝不覆盖抓取腕部特写（纯推压无闭合任务则仍保留首个抓拍腕图兜底）。
- **已验证**：
  - 全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**41/41 通过**，新增覆盖下位机脚本 AST 语法检查、9 步采样保留首/闭合/尾步与 3×3 拼图输出；
  - 已以常驻守护进程重启本机训练台（`http://127.0.0.1:8765`），`GET /` 返回 HTTP 200。
- **尚未验证**：
  - 在 Kuavo 4 Pro 真机上执行新一轮 L2 任务，现场确认拼出的 `summary_grid.jpg` 各格步骤名与抓取腕部特写完全一致。

## 2026-12-14 · 升级原版 ASPIRE 风格记忆库自主评级、验证晋升与原地修订机制

- **核心升级（对齐 `NVlabs/ASPIRE` `main-agent-prompt.md` 技能生命周期）**：
  - 新增零重型依赖模块 `pipeline/aspire/memory_store.py`（`ReflectionMemoryStore`，Web 与 L2 引擎共享）：
    - **两态验证门禁**：模型新沉淀的经验默认标记为 **`candidate`（待验证假设）**，仅在后续实机轮次经实拍/执行验证有效（`grade: useful`）后才晋升为 **`verified`（已实机验证）** 并累加 `evidence_count`；人工补充的经验默认 `verified` 且带 `readonly_for_model = true` 只读保护，大模型无法擅自修改或删除；
    - **自主评级与原地覆盖（Merge, don't append）**：提示词把每条记忆的 `id`、`topic`（`localize`/`grasp`/`transport`/`manipulation`/`general`）、`status`、`trigger`、`code_snippet` 与只读标记发给大模型；模型可通过 `memory_ops` 执行 `grade(useful|misleading|wrong)`、`update`（原地覆盖修订并递增 `revision`）、`delete`（直接删除证伪条目）与 `add`；
    - **Changelog 归档留痕**：所有新增、晋升、原地修订与删除操作均将旧版本与原因原子归档至 `runs/aspire/reflection_memory_changelog.json`，保持主记忆库始终只陈述「当下为真」的结论。
  - `pipeline/aspire/real_code_policy.py`：接入 `ReflectionMemoryStore.apply_model_ops()`（首轮/Dry-Run 禁止自证晋升 `verified`），每轮把 `memory_ops_applied` 写入运行记录供时间线审计展示，同时向后兼容 `lesson_learned`。
  - `web/aspire_real.py`、`web/server.py`、`web/index.html`、`web/aspire.js`：新增 `POST /api/aspire/real/memory/update` 接口（人工也可一键切换 `verified` / `candidate`）；记忆库面板展示「人工铁律 · 只读保护 / 已实机验证 / 待验证假设」徽章、主题标签、修订版本与可展开 Changelog 日志；时间线每轮卡片直接展示「本轮记忆库自主维护」明细。
- **已验证**：
  - `node --check web/aspire.js` 通过；全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**40/40 通过**，新增测试完整覆盖人工铁律只读拦截、模型 `wrong` 原地替换与删除、`useful` 晋升 `verified` 与 Changelog 审计落盘；
  - 已以常驻守护进程重启本机训练台（`http://127.0.0.1:8765`），`GET /api/aspire/real/overview` 正常返回已兼容升级的 3 条既有候选记忆与 `memory_changelog`。
- **尚未验证**：
  - 在真实机器人上跑多轮 L2 任务，现场观察大模型通过 `memory_ops` 对既有候选经验（如 `mem_1797248959320_2`）自主评级、原地修订或晋升。

## 2026-12-14 · ASPIRE 升级流式 SSE 思考、思维链截断自动续想与时间线实时状态

- **先安全停止原任务**：`web_20261214_194457_live` 当时处于第 3 轮 `thinking` 阶段（机械臂未运动），先触发 `/api/aspire/real/stop` 并结束旧服务进程，确保机器人零误动作后再改动并重启。
- **核心改动**：
  - **流式输出（SSE）与思维链截断自动续想**（`pipeline/aspire/real_agent_loop.py`、`pipeline/aspire/real_code_policy.py`）：
    - `call_multimodal_deepseek()` 默认启用 `stream = True`（保留非流式 JSON 兼容与不支持 stream 时自动降级），按 SSE 逐块接收 `delta.reasoning_content` / `delta.reasoning` 与 `delta.content`，不再在推理耗尽单次 `32768` token 时被网关丢弃并返回 HTTP 502；
    - 当 `finish_reason == "length"` 且正文为空（思维链被截断）时，自动保留已收到的思维链（超长时保留头尾摘要）构造续想对话轮次，最多自动续想 **4 段**（合计 5 段 × `32768` token）直到给出完整 JSON 与 Python 策略代码；若正文输出中途截断，同样自动无缝续写；
    - 流式循环内实时检查 `stop_check()`，点击「安全停止」可在思考期间即时抛出 `UserStoppedError` 中止（不再苦等当前长请求或误启动机器人运动）。
  - **「真机多轮自进化时间线 & 视觉证据」实时展示进行中的每一轮**（`pipeline/aspire/real_code_policy.py`、`pipeline/aspire/real_agent_loop.py`、`web/aspire_real.py`、`web/index.html`、`web/aspire.js`）：
    - 后端在每轮 `capturing`、采图出 `scene_grid.jpg`、流式深度思考/续想（每 ~1.5 s 节流写入最新思维链尾部片段与字数）、沙盒拦截重试、编译通过出 `scene_preview.jpg` + `policy_code` 进入 `executing` 等每个阶段，均通过原子替换更新 `run_summary.json`（标记当前轮 `in_progress = true`）；
    - 前端 `pollRealJob()` 在任务运行中自动锁定当前 `run_id` 并每 1.2 s 静默刷新时间线：仅思维链/状态文案变化时原位更新 DOM（图片不闪烁、已展开代码区不折叠），实时展示 `LIVE · 采图中/深度思考中/自动续想中/真机执行中` 徽章、流式思维链预览框以及刚拍到的 0–1000 网格图 / 3D 航点预览图。
- **已验证**：
  - 实测对 `http://127.0.0.1:3425/v1`（`workbuddy-ai/deepseek-v4.1-flash` 与 `wps-comate/deepseek-v4.1-flash`）发起 `stream: true` 短预算截断测试：流式正常收到完整 `reasoning_content` 与 `finish_reason = "length"`（不再 502），喂回续想轮次后 2.2 s 内直接接上原思路输出正确答案；
  - `node --check web/aspire.js` 通过；ASPIRE 全部单元测试 **39/39 通过**（12.63 s），新增覆盖 SSE 思维链截断续想与 `stop_check` 即时中止；
  - 已以常驻守护进程重启本机训练台（`http://127.0.0.1:8765`，PID `1700041`），`GET /` 与 `GET /aspire.js` 均返回 HTTP 200。
- **尚未验证**：
  - 刷新页面后在真实机器人上启动新一轮 L2 任务，现场观察时间线卡片随采图 → 流式思考/续想 → 3D 预览 → 执行实时滚动更新。

## 2026-12-14 · 修复 ASPIRE 多模态推理模型持续 HTTP 502、错误体透传与副本密钥丢失

- **根因查明（实测复现）**：
  1. `workbuddy-ai/deepseek-v4.1-flash` 与 `wps-comate/deepseek-v4.1-flash` 均为**推理（thinking）模型**，内部 `reasoning_content` 与最终回答共用 `max_tokens`；L2 第 2 轮携带上一轮多图与长达 15.9 KB 的原始 `history`（重复嵌套 `policy_code` 与逐段执行明细）时，内部推理直接耗尽原 `max_tokens = 4096`（实测 `reasoning_tokens` 单项就超 5,200+），导致最终 `content` 为空，本机网关 `127.0.0.1:3425` 统一返回 **HTTP 502**（`an empty reply — cut at its length, the whole output spent on reasoning (the request's limit was 4096 tokens: raise max_tokens in the agent, or ask for less reasoning)`），所以切换供应商也会触发同一个 502；
  2. 旧版 `call_multimodal_deepseek()` 在 `HTTPError` 时直接关闭连接丢弃了响应体，页面只看到裸 `HTTP 502`；
  3. Web 端点击「复制并修改」系统密钥环默认配置时未在服务端沿用原 API Key，导致副本配置保存为无密钥（`has_key: false`）。
- **已落地修复**：
  - `pipeline/aspire/agent_api.py`：新增 `build_api_opener()`（本机/私有地址绕过系统 `HTTP_PROXY`）、`extract_http_error_detail()`（提取 JSON `error.message` 并自动脱敏 `Bearer`/`sk-` 密钥）、`pick_highest_reasoning_effort()` / `resolve_highest_reasoning_effort()`（从服务端 `/models` 元数据自动识别当前模型支持的最高 thinking effort 档位，如 `workbuddy-ai/deepseek-v4.1-flash → "max"`、`wps-comate/deepseek-v4.1-flash → "high"`、`auto/deepseek-v4.1-flash → "high"`，无法探测时默认 `"high"`）以及 `save_model_profile()` / `detect_models_for_profile()` 的 `copy_key_from` 服务端密钥沿用；
  - `pipeline/aspire/real_agent_loop.py`：`call_multimodal_deepseek()` 与 L1/L2 统一将 `max_tokens` 设为 **`32768`**、`timeout_s = 240`、`reasoning_effort = "auto_max"`（自动拉满到模型最高档位；若遇到不识别某档位或上限不足 32768 的第三方接口返回 400/422，自动逐级降档重试），遇到推理耗尽型 502/空回复自动增额重试，最终失败时向页面完整透传脱敏后的上游报错详情；
  - `pipeline/aspire/real_code_policy.py`：L2 调用同步设为 `max_tokens = 32768`、`timeout_s = 240`、`reasoning_effort = "auto_max"`，移除压制推理深度的提示词约束，保留 `_compact_round_for_prompt()` 精简上一轮历史（`15,986 B → 3,532 B`）与去重冗余图像；
  - `web/aspire.js`：「复制并修改」时携带 `copy_key_from`，自动在服务端沿用原配置密钥。
- **已验证**：
  - `node --check web/aspire.js` 通过；全部 ASPIRE 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**38/38 全部通过**（11.76 s）；
  - 实测 `resolve_highest_reasoning_effort()` 对本机 `/v1/models` 正确返回：`workbuddy-ai/deepseek-v4.1-flash → 'max'`、`wps-comate/deepseek-v4.1-flash → 'high'`、`auto/deepseek-v4.1-flash → 'high'`，且两家端点均实测接受 `max_tokens = 32768` 与最高档位返回 HTTP 200；
  - 已以常驻守护进程重启本机训练台服务（`http://127.0.0.1:8765`），`GET /` 返回 HTTP 200。
- **尚未验证**：
  - 修复后在真实 Kuavo 4 Pro 机器人上重新启动 Web 端多轮实机抓取闭环（需用户在页面点击执行）。

## 2026-12-14 · 修复下位机采集状态页旧 IP 绑定与 ASPIRE 连接同步

- **下位机「Kuavo 采集状态」服务修复**：下位机无线 IP 变更为 `<下位机无线地址>` 后，`/home/lab/kuavo_vla/operate/h12_capture.json` 仍绑定旧地址 `<下位机无线地址>` 导致 `kuavo-h12-preview.service` 循环重启；已改为 `0.0.0.0` 并重启服务（以后 DHCP 换 IP 不再断连），实测 `GET http://<下位机无线地址>:8765/` 返回 200（`<title>Kuavo 采集状态</title>`）。
- **本机 ASPIRE 页面连接同步**：`web/aspire.js` 监听 `kuavo-connection-changed` 时补上调用 `loadRealOverview()`，在「实时机器人」切换 IP 后 ASPIRE 顶部状态卡自动同步最新下位机地址。

## 2026-12-12 · 上线 L2 真机 Code-as-Policies 全自主反思进化引擎与持久化反思记忆库

- **核心升级（全面放权大模型自主反思、自主写/改真机 Python 策略代码与跨任务沉淀经验）**：
  - `pipeline/aspire/real_code_policy.py`：实现 **L2 真机 Code-as-Policies 闭环** `run_code_as_policies_loop()`：
    - **受限 AST 沙盒 + MuJoCo 实时安全编译器 `GuardedPolicyCompiler`**：大模型可自由编写 `def run_policy(robot, scene):` 组合调用 `deproject(..., snap_object/snap_container)`、`raise_arm`、`move_to`、`set_hand`、`wait`、`lower_arm`，本地 0.2 秒内完成直腕 5-DoF（`j6 = j7 = 0`）IK、右臂靠墙安全（`max |y| ≤ 0.368 m`）与全轨迹桌面避碰校验；任何语法错误或触发物理护栏时，直接将精确物理诊断退回给模型在**同轮内最多自主改代码反思 3 次**（零真机耗时、零碰撞风险），通过后自动渲染多步 3D 航点轨迹预览图，并在程序末尾自动兜底安全张手回垂；
    - **双代码块输出协议**：将反思决策 ` ```json``` ` 与策略代码 ` ```python``` ` 分块解析（`max_tokens = 4096`），彻底避免多行 Python 引号破坏 JSON 或长代码被推理 token 截断；
    - **持久化反思记忆库 `ReflectionMemoryStore`**（`runs/aspire/reflection_memory.json`）：每轮执行后由模型对照多步 3D 航点图、6 格过程图、腕部特写与滑脱检测自主总结 `root_cause` 与 `lesson_learned` 并持久化，未来任何新任务（如换物体、叠衣服）自动携带本机历史教训启动。
  - `pipeline/aspire/real_robot_runner.py`：新增下位机 L2 通用多步双臂程序执行器 `REMOTE_EXECUTE_PROGRAM_SCRIPT`（支持任意顺序的 `move` / `hand` / `wait` 步骤、左右双臂协同、实时电机故障/跟踪滞后急停、自动抓拍关键步头部与腕部实拍并恢复 `arm_ctrl_mode = 1`），CLI 默认启用 `--engine l2`。
  - `web/aspire_real.py`、`web/server.py`、`web/index.html` & `web/aspire.js`：Web ASPIRE 工作台默认切换为 **L2 · Code-as-Policies 自主写代码+反思**（保留 L1 快捷模式切换），时间线直接展示本轮大模型反思、根因复盘、沉淀经验及完整 Python 策略代码；新增「4. 本机持久化反思记忆库」卡片支持查看、人工补充与删除经验。
- **已验证**：
  - 全部真机与 L2 单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**34/34 全部通过**（12.87 s），新增覆盖 AST 沙盒安全拦截、L2 沙盒报错同轮自主改代码修复与反思记忆持久化；
  - 用真机黄色方块失败帧 `web_20261211_204952_live/round_07` 实测调用本机真实 `DeepSeek-V4.1-Flash` 跑 L2 Dry-Run：模型经历 1 次同轮沙盒反思自动改代码后编译通过 24 步完整抓放策略（`grasp_pose` IK 误差 `0.23 mm`，`above_box`/`place` IK 误差 `0.00 mm`，右臂 `max |y| = 0.3539 m`，腕离桌 `5.53 cm`），自动沉淀 1 条越盒教训并生成清晰中文 6 航点 3D 轨迹预览图；
  - 本机训练台服务已重启就绪（PID `2442843`）。
- **尚未验证**：
  - 在 Kuavo 4 Pro 真机上经 Web 端启动 L2 `action_program_v1` 实机执行（黄色方块入盒与真实衣物多步折衣）尚未现场运行。

## 2026-12-11 · 下位机直连 NAS 与读取测速

- 已验证：经 MeatShell 的 `leju xia` 会话，从下位机无线网卡 `wlo1` 访问 `<NAS 地址>:445`，TCP 建连约 59.7 毫秒。复用下位机已有的 NAS 配置，以 `root` 成功认证并列出 `NAS` 共享，协商协议为 SMB 3.1.1，会话加密已启用。
- 已验证：原定每个样本读 64 MiB，首次测试在 70 秒内未完成，改用 256 KiB 分块从三个不同的现有演示 bag 开头限时顺序读取。实测分别为 0.057、0.131、0.135 MB/s，合计读取 2.75 MiB，用时 26.84 秒，综合 0.107 MB/s（约 0.86 Mbps）。
- 未验证写入速度、有线网络速度及慢速原因。未落盘测试数据，未修改 NAS、机器人文件或服务，未触发机器人运动。

## 2026-12-11 · 重构 Web「ASPIRE 通用真机进化工作台」并打通任意任务 / 叠衣服多模态引擎

- **核心升级（纯多模态 DeepSeek-V4.1-Flash，零 GPU、无 Cosmos 依赖）**：
  - `pipeline/aspire/real_agent_loop.py`：在保留原有方块入盒接口的同时，新增通用任意任务与叠衣服闭环 `run_general_multimodal_aspire_loop()`、`render_grid_overlay_image()`（给转正头图叠加 0–1000 归一化坐标参考网格）、`deproject_pixel_to_base()`（邻域深度中值 + 深度空洞桌面射线求交回退）、`render_general_task_preview()`（带绿/青 3D 落点与黄色方向箭头预览图）以及通用安全原语规划器 `plan_guarded_primitive_motion()`（支持 `pick_and_place`、`pinch_and_fold` 叠衣服折衣与 `smooth_press` 抚平，全部强制直腕 `j6 = j7 = 0`、零侧展避墙 `max |y| ≤ 0.368 m`、腕部离桌余量与工作区边界校验）。
  - `pipeline/aspire/real_robot_runner.py`：正式收口下位机只读体检采图 + 通用原语安全执行器（支持从 `plan.json` 动态读取 6 维手型指令与原语类型、实时故障/跟踪误差拦截、6 格图+腕相机特写拼装与安全回垂恢复 `arm_ctrl_mode = 1`），实现 `SSHRealRobotBackend` 与独立命令行入口 `python3 -m pipeline.aspire.real_robot_runner`。
  - `web/aspire_real.py` & `web/server.py`：新增顶层零重型依赖的 Web 真机 ASPIRE 后端（精简 `.venv` 也可秒启，真正启动闭环时缺 `mujoco/scipy/cv2` 自动通过 `uv run` 子进程执行并流式推送进度），挂载 `/api/aspire/real/*` 全套本机受保护接口（强制 `confirmed=True` 人工确认门禁、路径穿越校验、复用全站 `robot_ssh` 连接、一键只读体检、标定限幅微调/复位以及一键安全举臂/放回）。
  - `web/robot_ssh.py`、`web/live.py`、`web/robot_control.py`、`web/robot.js` & `web/server.py`：在「实时机器人」下位机 SSH 配置中支持永久保存可选 SSH 密码（写入被 `.gitignore` 忽略的 `web/robot.local.json`，权限 `0600`，前端绝不回显明文），并将主机密钥策略调整为 `StrictHostKeyChecking=accept-new`（自动登记新固定 IP 的主机公钥）。
  - `pipeline/aspire/agent_api.py`、`web/server.py`、`web/index.html` & `web/aspire.js`：新增 ASPIRE 多大模型 API 配置管理（支持存储、选择切换、修改、删除多套 `base_url` + `api_key` 配置，永久保存于 `runs/.platform/aspire_models.local.json` 权限 `0600`、不进 git，支持一键调用 `/models` 自动检测可用模型列表并保留系统密钥环默认配置）；将 ASPIRE 右侧实时视角升级为**头部主视角 + 物理左腕 + 物理右腕三路连续实时视频流**（复用 `/api/live` 单 SSH 推流、双缓冲无闪烁渲染、支持随时开关/点击放大、离开页签自动暂停释放带宽，按实机 `swapped_wrists` 自动纠偏）并修正标定平整度字段 `table_z_std_mm` 显示。
  - `pipeline/operate/raise_arms_to_grasp.py`、`web/aspire_real.py` & `docs/手臂举起至抓取准备态使用说明.md`：新增 `--action return-ready`（从外部操作后的任意机械臂位置先就地安全拔高、靠墙内收并回正直腕 `clear_above`，再经高空枢纽 `reach_high` 归位到标准举起准备态；若手臂偏低在桌下则自动先 `tuck_back` 绕桌沿）与 `--action return-and-lower`（从任意位置先回举起准备态稳住，再按逆序安全放回双手自然下垂并自动恢复 `arm_ctrl_mode = 1`），并同步接入 Web ASPIRE 快捷运维按钮（均强制人工安全确认弹窗）。
  - `web/index.html`、`web/aspire.js` & `web/README.md`：重构 `#aspire` 为「ASPIRE 通用真机工作台」——顶部 4 张实时状态 KPI 卡、左侧自然语言任意任务发射台（含双臂叠衣服 / 方块入盒 / 任意整理预设、默认零运动 Dry-Run 预演与弹窗确认真机执行）、右侧三路实时视频与标定护栏、下方真机多轮自进化时间线（可点击放大预览图/6 格图/腕部特写，自动展示 `live_deepseek_01` 等历史运行）；原有离线仿真、水瓶点云、Bag 复核与技能库收纳至底部折叠区完整保留。
- **Web 端黄色方块真机首次试跑复盘与 6 项根因修复**（复盘 `web_20261211_204133_live` / `web_20261211_204952_live`）：
  - **查明 4 大根因**：（1）纯靠 VLM 数 0–1000 网格选点偏了约 20 px（`y` 偏左 3.4 cm），右腕特写显示黄色方块卡在大拇指外侧、四指在右侧空捏（抬升阻滞 `[92, 97, 67, 99, 99, 99]` 直接滑脱）；（2）对敞口纸盒直接取点深度穿透至远壁/白板，算出 `x = 0.66–0.70 m` 触发右臂 IK 连续 5 轮拒单，且拒单浪费总轮次并诱导模型切左臂去够右墙边（`IK 误差 248 mm`）；（3）失败后未把上一轮绿/青十字 `scene_preview.jpg` 与滑脱检测反馈回 DeepSeek，导致模型误调 `grasp_z`（`0.025 -> 0.016 m`）而未修横向偏差；（4）PIL 默认字体无法画中文，预览标签出现乱码方块。
  - **已落地修复（`pipeline/aspire/real_agent_loop.py`）**：新增**颜色无关局部 3D 高度连通域精吸附** `refine_pick_object_3d()`、**容器四壁上沿 3D 包围盒中心精吸附** `refine_container_place_3d()`、右臂 IK 内置靠墙惩罚项（`wall_pen`）、同轮最多 2 次纯思考反思重试（不消耗真机轮次）+ 强制同侧选臂兜底、失败滑脱检测 `diagnose_hand_grasp_feedback()` + 将上一轮绿/青十字落点图随腕部特写一并回传 DeepSeek 驱动 `grasp_xy_offset_m` 进化，并加载 Noto CJK 中文字体；同时复位被失败轮误改的 `hand_tcp_calibrated.json`。
  - **回放验证**：用刚才真机实拍的黄色方块失败帧 `web_20261211_204952_live/round_07` 回放真实 `DeepSeek-V4.1-Flash` Dry-Run：第 1 轮零拒单一次通过，纯 3D 精吸附锁定黄色方块正中心 `[0.4815, -0.3382, 0.1084]`（`area = 1039 px`，`grasp_err = 0.23 mm`）与纸盒正上方 `[0.585, -0.0736, 0.3177]`（`drop_err = 0.00 mm`，`max |y| = 0.3613 m`，`wrist_above_table = 5.53 cm`）；全部 32/32 单元测试通过并已重启本机服务。
- **已验证**：
  - 全部真机与工作台单元测试（`test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py`）**32/32 通过**（9.76 s），新增覆盖左右双臂 6 种典型任意外部操作姿态（低位抓块、盒上伸展、歪手腕、半垂桌下、高空前伸、自然垂臂）在 MuJoCo 中的 `return-ready` 与 `return-and-lower` 全轨迹避碰与靠墙安全校验；
  - `node --check web/robot.js web/aspire.js`、HTML 277 个 ID 零重复校验、`git diff --check` 全部通过；
  - 本机训练台（`127.0.0.1:8765`）现场实测 `GET /api/live?cameras=head_cam_h,wrist_cam_l,wrist_cam_r` 三路实时视频流全部在线（`state=connected`，帧延迟 `0.06–0.10 s`），`GET /api/aspire/models` 与 `POST /api/aspire/real/snapshot` 通过。
- **尚未验证**：
  - 在 Kuavo 4 Pro 真机上由外部操作移至任意姿态后实跑 `--action return-ready` / `--action return-and-lower`，以及通过新版 Web 工作台执行真实衣物 `pinch_and_fold` 多步叠衣服实机验收尚未执行。

## 2026-12-14 · 同步方块入盒分支与本地主分支

- 拉取 origin，本地 main 从 `1da2568` 快进到 `050d376`。方块入盒分支已包含该版本，与远端同名分支同步前均为 `44ab82d`。本次提交收录 Orin 推理优化、基准和压测脚本、交接与进度记录，以及 [VLA 自进化落地方案](docs/VLA自进化落地方案-方块入盒.md) 设计稿。未向远端 main 合并。
- 本机部署与推理服务检查共 38 项测试通过。临时复用缓存中的 pyzmq，验证服务与基准入口的帮助信息，Python 语法、Shell 语法和暂存差异检查均通过。未复跑 Orin 推理、真机联调或方案中的首轮实验。空文件 `x` 留在本地。

## 2026-12-13 · 复核方块入盒进度与下一次现场安排

- 核对远端分支和本地工作区。方块入盒分支提交为 `44ab82d`，远端 main 为 `050d376`。12 月 11 日的推理加速改动仍在本地工作区，单独拉取分支无法复现全部优化。README 和计划书开头的 11 月状态早于这轮实验。
- 交叉核对 [清洗记录](runs/demo-clean-2026-12-07/质检与清洗.md) 和 [8000 步评测表](runs/groot-5090/evals/foam-box-hold2-8000-b16-ck8000-all15/summary.md)。15 条可用，留出 B2、C5 后训练 13 条共 3,883 帧。按清洗标注，训练中有完整伸臂过程的仅 6 条，左手 A2、A3、C2，右手 A4、A6、B6。后续补采优先覆盖从统一空手起点到松手、撤手的全过程。
- 复核 Orin [14 帧对照](runs/gr00t-jetpack5/n17-opt/final/bench.json) 和 [30 分钟压测](runs/gr00t-jetpack5/n17-opt/soak30/soak.json)，4,418 次请求无报错，中位数 405 毫秒，最慢 487 毫秒。ASPIRE 的真机成功记录单独计，GR00T 尚无真机闭环成功率。
- 建议现场先核对部署版本、训练场景、真实关节和灵巧手映射、H12 锁及控制权，再按[上机顺序](pipeline/README.md#gr00t-上机部署deploygroot)逐步确认，只读联调通过后另行确认低速同步试验。此次只查仓库和既有证据，未连接机器人或训练机，未重新训练、推理或发出动作。

## 2026-12-11 · 上位机 N1.7 推理加速，离线验收通过

- 新增 `pipeline/deploy/groot/accel.py`，由 `policy_server.py` 的参数启用，**默认全关**：视觉三路合批、动作头缓存 K/V 和时间步参数、语言侧缓存、`cudagraphs` 编译、限制 CPU 线程、多线程解码、启动预热。权重、三路相机、四步去噪和输入分辨率没变。
- 速度达标：连续 100 次请求（计入 JPEG 解码），中位数 570 → 411 毫秒，95% 低于 431，最慢 450。再起真实推理服务，经 ZMQ 连续请求 30 分钟共 4418 次，没有报错，最慢 487 毫秒，温度低于 72 °C，GPU 没有降频。
- 精度达标：B2、C5 共 14 帧（含抓放），动作与完全没改的原版逐值相同；故意喂错画面时手臂差值至少 0.033 弧度，对比有效。
- 发现动作块后半段误差更大：第 0–7 步手臂平均误差 0.019 弧度，第 8–15 步 0.027，优化前后一样。异步推理实际执行的多是后半段，上真机时要重点看。
- 上位机改动：重启后专用 Docker 已停，按原参数恢复；新增 `kuavo-source-opt`、`verification-data-c5`、`run_bench.sh` 和 `evidence/n17-opt`，没有改已验收的 `kuavo-source`、系统设置和常驻服务。证据已拷到 `runs/gr00t-jetpack5/n17-opt/`。
- 本机 38 个单元测试通过，但没有覆盖 `accel.py`，它只在上位机上用真实模型验证过。
- 未验证：没有和 ROS 节点、下位机一起运行，没有发送任何机器人指令，没有做真机闭环。

## 2026-12-11 · 制定上位机推理优化计划

- 新增 [GR00T N1.7 推理优化计划](docs/GR00T-N1.7-推理优化计划.md)：目标 15 Hz、热态请求低于 0.5 秒、不改变推理精度；含步骤、达标标准和备选方案，并从交接文档链接过去。省时多为估计值，各项优化都还没实现或测过。

## 2026-12-11 · 上位机节点增加异步推理，验收脚本补抓放帧

- `pipeline/deploy/groot/upper_node.py` 增加 `--async-inference`：边执行边推理，新动作块跳过取观测之后已经发出的步数。**默认关闭**，不加时仍是执行完一段再停下等推理。推理失败或观测过期时丢弃剩余动作并停心跳，由下位机切到保持姿态。每次推理的日志多记 `skip`（跳过步数）和 `seam_rad`（新旧动作块衔接处的手臂最大差）。
- 本机用真实线程计时，推理用 `sleep` 代替，各跑 12 秒。同步模式每段动作之间都停顿；异步在 5 Hz／0.75 秒、10 Hz／0.75 秒、15 Hz／0.50 秒下没有停顿，15 Hz／0.61 秒仍停 8 次，最长 338 毫秒。要按训练的 15 Hz 连续执行，推理要低于约 0.53 秒。
- 同样的 `--action-hz` 下，异步去掉了停顿，同一时间发出的步数更多（5 Hz 时 12 秒内 56 步，同步为 30 步），机器人平均动得更快。
- `pipeline/eval/groot_server_check.py` 增加 `--hand-events`，自动在每次抓、放前取帧；增加手臂误差与“原地不动”的对比，以及有没有覆盖抓放的提示。PASS 的条件没变。
- 发现原验收的 B2 第 16、64、128 帧都不含抓放（手只在第 153、322 帧附近动作）；第 128 帧的手臂误差 0.018 弧度，比原地不动的 0.011 还大。三帧逐值一致说明不了抓放受不受影响。`--hand-events` 给 B2 选出 141、149、310、318，给 C5 选出 42、50、197、205，已用桩客户端在本地两条录制上核对都覆盖了抓放。
- 单元测试 38 个全部通过，`upper_node.py` 语法兼容 Python 3.8。
- 未验证：没有连机器人和上位机，异步模式没有在 ROS 里运行过，没有用真实模型测过抓放帧。上位机直连 `<上位机无线地址>` 超时，经 <端口> 中继在主机密钥校验处失败，未绕过；代码没有同步到上位机。下位机自己暂停时上位机不知道，`skip` 会偏多，靠下位机的 `max_gap` 和限速兜底。

## 2026-12-11 · 交接上位机 N1.7 离线推理优化

- 整理 [上位机 N1.7 离线推理交接](docs/GR00T-N1.7-上位机交接.md)，记录已验收镜像、检查点、断网复测步骤、性能基线和后续动作头优化方向。将实测过的 <端口> 中继路径补充到 [机器登录命令](machines.md)。对照了本地验收结果与分段计时；00:32 Mac mini 中继可连，上位机转接超时，未启动新实验或改动上位机配置。

## 2026-12-11 · 上位机 N1.7 图像块投影提速

- 用方块入盒留出示范 B2 的 16、64、128 帧分段计时。预热后的基线请求耗时 11.58–11.84 秒，其中视觉骨干入口的 `Conv3d` 图像块投影耗时 10.93–11.23 秒，占约 95%。动作头保持四步去噪的耗时约 0.29 秒。
- 在 `policy_server.py` 增加 `--linear-vision-patch`，让已切成完整图像块的输入用原卷积权重和偏置做批量线性投影。已同步到上位机独立部署目录，并在断网验收入口启用。固定随机种子的三帧对照中，26 维动作逐值一致，预热后的请求耗时降至 0.55–0.62 秒，投影降到 0.35–0.60 毫秒。
- 完整客户端验收三帧均通过，首个请求 1.86 秒，后两个请求分别 0.75 和 0.61 秒。本地 23 个部署单元测试通过。证据见 `runs/gr00t-jetpack5/n17-performance/profile.json` 和 `runs/gr00t-jetpack5/n17-performance/acceptance/n17-foam-box-offline.json`。宿主保持 JetPack 5.1.4，未发送机器人动作指令，未做真机闭环验证。

## 2026-12-11 · 上位机 N1.7 镜像构建完成，方块入盒离线验收通过

- PyTorch 2.7.1 和 torchvision 0.22.1 的 ARM64 安装包已生成。最后一次构建检查在 torchvision 源码目录中误导入源码，导致 `torchvision::nms` 未注册。将检查改为 `python -I`，确认导入的是已安装的扩展，复用已编好的安装包完成镜像 `kuavo-gr00t:jp5-foam-box`，镜像 ID 为 `sha256:b773811bbdb13e6eec5390d7b1c3a4a16e4376dc14b96de946a97ad00211404a`，约 6.38 GB。
- 用上位机 Orin SM 8.7 在 `--network=none` 容器内验证 CUDA 11.8 的 BF16 矩阵乘法和三维卷积，网络接口仅有 `lo`。加载校验过的 `foam-box-hold2-8000-b16/checkpoint-8000`，使用留出示范 B2 的第 16、64、128 帧，三次均返回有限值，四组动作形状依次为 `(1,16,7)`、`(1,16,6)`、`(1,16,7)`、`(1,16,6)`。端到端耗时分别为 12.86、11.29、11.32 秒。服务仅监听容器回环，验收结束后退出。宿主保持 JetPack 5.1.4，未发送机器人运动指令，未进行真机闭环验收。
- 保存了镜像构建、离线推理和 CUDA 验收证据，见 `runs/gr00t-jetpack5/image-build-progress.log`、`runs/gr00t-jetpack5/n17-foam-box-offline.json`、`runs/gr00t-jetpack5/n17-torch-gpu.json`。已清理独立 Docker 下的临时构建容器、编译缓存和依赖下载缓存，保留目标镜像、安装包、检查点、源码及验证证据。

## 2026-12-11 · 新增 Kuavo 4 Pro 专用「安全举臂至抓取准备态」脚本与使用说明

- **新增文件**：
  - `pipeline/operate/raise_arms_to_grasp.py`：单文件零第三方依赖（仅用下位机 ROS1 标准消息）专用脚本，只做「将左臂 / 右臂 / 双臂按零侧展纯前后平面轨迹举起到抓取准备态（以及按逆序安全放回自然垂臂并恢复 `arm_ctrl_mode = 1`）」；支持 `--pose pre-grasp|high`、`--arm both|left|right`、`--speed`、`--hold-seconds`、`--leave-raised`、`--action lower`、`--dry-run`（只读体检）与纯离线 `--print-poses`。
  - `docs/手臂举起至抓取准备态使用说明.md`：中文使用手册，包含运行前检查、两种准备态说明、一键只读体检/举臂/保持/放回命令、参数表、物理安全护栏与常见问题排查。
- **已验证**：
  - 离线通过 `python3 -m py_compile pipeline/operate/raise_arms_to_grasp.py`、`--help` 与 `--print-poses` 检查；
  - 在 MuJoCo 中使用实机桌面参数（`table_z = 0.0884 m`）校验左右双臂完整 `rest → tuck_back → lift_behind → reach_high → pre_grasp → reach_high → lift_behind → tuck_back → rest` 共 160 个密采样插值点：全部通过 `TabletopSafetyZone` 四连杆避碰检查，全程直腕 `j6 = j7 = 0`，最大侧展 `max |y| = 0.3563 m ≤ 0.360 m`（右侧靠墙安全）；
  - **Kuavo 4 Pro 真机实测一次通过**（经用户现场授权，实拍存档 `runs/aspire/real_loop/raise_arms_test/raise_arms_ready_head_up.jpg`）：
    - `--arm both --pose pre-grasp --dry-run`：只读预检 0 故障通过；
    - `--arm both --pose pre-grasp --leave-raised`：36 s 零故障完成 4 段零侧展举臂（`max_err ≤ 0.129 rad`，全部 `settle = 0`），双臂精确镜像停在桌面上方抓取准备位（实测左臂 `[-0.265, 0.233, -0.192, -1.677, -0.503, 0, 0]`、右臂 `[-0.267, -0.229, 0.189, -1.673, 0.509, 0, 0.001]`，双灵巧手全张 `0.0`），头部实拍确认左右对称、不遮挡中央操作区、右侧距墙安全；
    - `--action lower --arm both`：38 s 零故障按逆序 `reach_high → lift_behind → tuck_back → rest` 平稳放回自然垂臂（`max_err ≤ 0.124 rad`，全部 `settle = 0`），并自动恢复 `arm_ctrl_mode = 1`（`result=True`）。
- **尚未验证**：
  - `--pose high`、`--arm left` / `--arm right` 单臂模式及交互式按 `Enter` / `--hold-seconds` 保持分支未逐项单独上机复测（复用同一关键帧表与底层控制函数）。

## 2026-12-11 · 多模态 DeepSeek-V4.1-Flash 驱动 Kuavo 4 Pro 真机 ASPIRE 闭环（自诊断 + 自动换臂 + 视觉终验）实机跑通！

- **新增多模态真机自诊断/自标定/策略闭环模块**：
  - `pipeline/aspire/handeye_calibration.py`：固化 `HandCalibrationParams`（持久化至 `runs/aspire/calibration/hand_tcp_calibrated.json`，内置单次/累计硬限幅：`pinch_local` 偏移限幅 `±4.5 cm`、`grasp_z_above_table_m ∈ [0.014, 0.045] m`、`surface_ray_offset_m ∈ [0.0, 0.045] m`）、`build_bimanual_calibration_plan()`（6 点直腕高空双臂手眼联合标定轨迹生成器）与 `solve_bimanual_calibration_from_dir()`（2D 轮廓联合求解 6-DoF 外参 + `depth_scale` + 桌面 RANSAC）。
  - `pipeline/aspire/real_agent_loop.py`：实现由本机已配置的多模态 **`workbuddy-ai/deepseek-v4.1-flash`** 驱动的真机 ASPIRE 闭环 `run_multimodal_real_aspire_loop()`，涵盖：
    - `call_multimodal_deepseek()`：直接向模型发送当前头部反投影预览图、上一轮 6 格执行过程图、腕部相机抓取瞬间特写与结构化遥测，模型自主输出 JSON 决策（`execute_grasp` / `run_bimanual_calibration` / `done`、带硬限幅的 `calibration_patch` 与策略参数/6 维手型指令）；
    - `perceive_table_scene()`：融合双臂全局标定 `depth_scale`、光照鲁棒 HSV 与 3D 离桌高度过滤（`top_z > table_z + 0.025 m` 排除平铺棕色纸板桌沿、`rim_mask < table_z + 0.19 m` 排除白色泡棉背板）；
    - `plan_guarded_bimanual_grasp()`：底层不可绕过的直腕 5-DoF（`j6 = j7 = 0`）掌心朝下逆解、零侧展纯前后抬放、右臂靠墙限幅（`max |y| <= 0.368 m`）及腕部离桌余量校验。
  - `pipeline/aspire/test_real_agent_loop.py`：新增 5 项离线单元测试，覆盖限幅持久化、JSON 解析、双臂标定轨迹安全校验、3 轮多模态自修复闭环及不可达目标拦截。
- **实机全流程 3 轮在线闭环验证（`workbuddy-ai/deepseek-v4.1-flash` 实车决策，`runs/aspire/real_loop/live_deepseek_01/`）**：
  - **第 1 轮（右臂试抓 → 碰盒沿弹落 → DeepSeek 视觉防误判）**：DeepSeek 看图保持标定不变并输出右臂策略（`grasp_err = 0.20 mm`，`drop_err = 0.02 mm`，`max |y| = 0.356 m`），Kuavo 4 Pro 零故障完成右臂抓起与抬升（`fb = [88, 90, 67, 83, 74, 81]`），在斜放纸盒上方 `drop_above_rim = 0.105 m` 松手时方块碰左侧盒沿弹落至桌面左侧；DeepSeek 收到 6 格过程图与末帧头图后准确诊断「橙色方块仍在桌面、纸盒为空」，未误判 `done`。
  - **第 2 轮（DeepSeek 自主换左臂并提高投递高度 → 实机精准入盒）**：机器人重启恢复 `stance` 后重拍场景（方块位于左侧 `[0.468, +0.188, 0.108]`、纸盒居中 `[0.536, -0.024]`），DeepSeek 联合第 1 轮过程图与第 2 轮实拍自主切换 **`arm = "left"`** 并将 `drop_above_rim_m` 提高至 `0.20 m`；安全护栏规划直腕左臂轨迹（`grasp_err = 0.00 mm`，`drop_err = 0.93 mm`，`wrist_above_table = 7.05 cm`，越盒最低指尖 `0.397 m`），真机零故障执行（99 s，左腕特写显示三指严密正中捏住，阻滞反馈 `[81, 84, 57, 84, 78, 97]`），橙色泡棉方块稳稳落入纸盒内部并安全回垂恢复 `arm_ctrl_mode = 1`。
  - **第 3 轮（DeepSeek 视觉终验主动收官）**：复拍头部 RGB-D（`block_area_px = 0`，桌外目标清空），将第 3 轮实拍图与第 2 轮 6 格图、左腕特写送交 DeepSeek-V4.1-Flash，模型视觉确认盒内橙色方块落位且原桌面为空，自主返回 **`"action": "done"`** 结束闭环。
- **已验证**：
  - `py_compile` 及 `test_real_bridge.py` + `test_real_aspire.py` + `test_real_agent_loop.py` **25/25 全部通过**（6.61 s）；
  - 实机端到端验证了由多模态 `deepseek-v4.1-flash` 驱动的 3 轮真机闭环（右臂抓起碰盒沿弹落 → 拒绝误判 → 自主换左臂调高投放精准入盒 → 视觉确认 `done`），全程 0 电机故障、0 碰墙/碰桌/碰盒。
- **尚未验证**：
  - 在真机上人为注入手眼或 `pinch_local` 偏置后，由 DeepSeek 在线触发 `run_bimanual_calibration` 或 `calibration_patch` 自修复的实机破坏性回归尚未实跑（已在 `test_real_agent_loop.py` 中离线单测覆盖）；
  - 连续多轮（如 10 轮）随机摆位成功率统计、以及叠衣服等长程柔性体操作任务尚未实机测试。

## 2026-12-11 · 双臂 6 点直腕手眼精标定、右臂靠墙侧全自主「方块入盒」及移位盲测连成！

- **双臂 6 点直腕高空手眼联合标定与四项关键实机发现**：
  - 复盘 12-10 右臂第 5 步 A–F 试跑，先后定位两项根因：（1）强脑手大拇指在 `[65, 85]` 行程过浅、需对齐同机遥操包 `A4` 下发满程闭合 `[100, 100, 100, 100, 100, 100]`，且**下降全程必须保持全张 `[0, 0, 0, 0, 0, 0]`、手臂到位停稳后再先对掌 `[0, 100, 0, 0, 0, 0]` 后捏紧**，避免掌心朝下时大拇指提前往下折；（2）12-10 单侧左手标定带入 `j6 = +0.35`（反向手腕轴）导致拟合出 `Δyaw = +14.9°` 假偏角，外推到右侧放大成 10–17 cm 误差。
  - 经用户确认执行**双臂 6 点直腕高空标定**（先左 3 点、再右 3 点，全程 `j6 = j7 = 0`、`max |y| ≤ 0.349 m`、158 s、0 故障并自动恢复 `arm_ctrl_mode = 1`），核验左右双臂 FK 与实机 `/tf` 均吻合至 **`0.00–0.24 mm`**。
  - **纯 2D 轮廓 6 点联合拟合 + 深度尺度发现**：采用不依赖深度数值的 6 姿态 2D 骨架轮廓联合解算，左右 6 帧肘—腕—掌骨架全部亚厘米压合中轴线，解得全局外参 `origin = [0.118, 0.000, 0.697] m`、下俯 `51.92°`、航向 `+3.54°`、滚转 `-0.18°`；再以纯 2D 几何真实距离反核 `/head_camera/depth/image_raw`，实测头部深度存在 **`depth_scale = 1.1205`** 的系统尺度偏小，补偿后整张桌面高度标准差降至 **`2.26 mm`**（`table_z = 0.0884 m`）。新标定已落盘至 `runs/aspire/calibration/head_camera_to_base_calibrated.json`。
  - **腕相机近景自诊断揪出两项通用几何规律**：（1）深度相机只看到 5.5 cm 方块朝向镜头的前表面，需沿相机视线补 `+2.6 cm` 至块心；（2）仿真默认 `r_grasp_tcp` 位于腕部局部 `[-0.020, +0.040, -0.148]`（偏小指侧约 3.5 cm），修正为真实「拇指-食指-中指」三指对捏中心 **`[+0.015, ±0.040, -0.138]`** 并锚定 `grasp_z = table_z + 2.0 cm` 后，腕相机实拍方块严丝合缝卡在三指正中央。
- **第 6 步与第 7 步 D（全自主右臂靠墙侧「泡棉方块入盒」两次实机成功，全程零人工报偏差！）**：
  - **第 6 步（右侧黑叉）**：仅靠头部 RGB-D + 新双臂外参自主识别方块 `[0.515, -0.346, 0.114]` 与纸盒 `[0.582, -0.022]`，零人工报数一次流畅完成「零侧展抬臂 → 到位两段式抓块 → 高举入盒 → 安全回垂恢复 `arm_ctrl_mode = 1`」（103 s，0 故障，`min_y = -0.358 m` 安全避墙，自主视觉自检 `466 -> 0` 通过）。
  - **第 7 步盲测（用户任意移近方块 + 纸盒被挪至桌面左侧）**：第 7 步 A/B 机器人通过自检与右腕近景相机自主诊断出近端反光与 `r_grasp_tcp` 偏小指问题，自动应用 HSV 光照鲁棒检测 + 视线面心补偿 + 真实三指对捏中心；第 7 步 D 在方块与纸盒均不在原位的情况下，**全自动重定位移位后的方块与左侧纸盒，三指死死捏中方块（反馈 `[85, 90, 73, 76, 73, 89]`）并精准投入移位后的纸盒中央**（100 s，0 故障，`min_y = -0.358 m`，自主自检 `2439 -> 337` 通过）。
- **实机验证成果正式收口入库**：
  - `pipeline/aspire/real_perception.py`：新增 `load_camera_calibration_full()` 支持读取 `depth_scale` / `table_z_base_m`；优化 `CalibratedColorSegmenter` 橙色方块 HSV 阈值以兼容强顶光；`RealScenePerception.locate_object()` 新增 `surface_ray_offset_m` 视线面心补偿。
  - `pipeline/aspire/kuavo_real_aspire.py`：正式固化 `REAL_PINCH_LOCAL_OFFSET`、`REAL_HAND_OPEN` / `REAL_HAND_PRE_OPPOSE` / `REAL_HAND_CUBE_PINCH`，新增 `KuavoKinematicsSolver.fk_pinch_pose()` 与 `solve_straight_wrist_pinch_ik()`（锁死直腕 `j6=j7=0`、掌心朝下、抑制手指上翘、右臂靠墙限位 `j2 >= -0.24`）。
  - `pipeline/aspire/kuavo_real_bridge.py`：`ROS1KuavoTransport.DEFAULT_TOPICS` 补充双腕相机彩色话题。
  - `pipeline/aspire/test_real_aspire.py`：新增 `test_calibration_full_depth_scale_and_surface_ray_offset` 与 `test_straight_wrist_pinch_ik_bimanual_and_wall_safe`。
- **已验证**：
  - `test_real_bridge.py` + `test_real_aspire.py` **20/20 全部通过**，`py_compile` 与 `git diff --check` 通过；
  - 实机验证双臂 6 点直腕手眼精标定、右臂靠墙侧全自主「泡棉方块入盒」（第 6 步）以及方块/纸盒双移位盲测入盒（第 7 步 D），全程 0 电机故障、0 碰墙/碰桌/碰盒。
- **尚未验证**：
  - 用 DeepSeek 在线驱动 `KuavoRealAspireAdapter` 直接执行真机多轮自进化闭环、连续 10 轮左右随机摆位成功率统计，以及后续叠衣服长程多步任务尚未实机测试。

## 2026-12-10 · 上位机移动盘导入与 N1.7 Docker 构建

- **检查点导入**。首次只读复制约 295 MiB 后，内核反复重置 USB 设备并报告 `sda` 读取错误。移动盘重新识别后从暂存进度续传，落盘到 NVMe 的 `/media/data/kuavo_vla-gr00t-jp5-build/weights/foam-box-hold2-8000-b16/checkpoint-8000`。共 9,536,429,753 字节，15 个文件从 NVMe 读回后均通过 5090 源端 SHA-256 核对，原盘已卸载。恢复前的内核记录和最终校验日志保存在 `runs/gr00t-jetpack5/orin-nvme-checkpoint-import.log` 和 `runs/gr00t-jetpack5/orin-nvme-checkpoint-verified.log`。
- **镜像和离线推理**。复用独立 Docker daemon 和 NVMe 构建目录。Mac 补齐大包后，CUDA 11.8 工具链已装进 Ubuntu 22.04 基础镜像 `kuavo-gr00t:jp5-cuda118`。由于通用 Ubuntu 容器没有 `nvidia-l4t-core`，校验后直接在容器内解包兼容库。基础镜像在断网容器中执行 SM 8.7 GPU 内核，正确回读 `11887`，证据见 `runs/gr00t-jetpack5/orin-toolchain-gpu-kernel.log`。已恢复 PyTorch 2.7.1 的 `psimd` 子模块工作树，并使构建脚本在 `USE_NCCL=0` 时跳过 NCCL 下载。CMake 已识别 CUDA 11.8，Ninja 已开始编译，torchvision 源码已确认在 v0.22.1。N1.7 推理镜像尚未产出，未用方块入盒检查点运行推理。未升级宿主系统，未启动机器人控制节点或发送运动指令。
- **编译恢复**。上位机约 21:03 意外重启，现有日志未定位原因。已恢复 NVMe 上的独立 Docker daemon，复查检查点 15 个文件的 SHA-256 仍全部通过，日志见 `runs/gr00t-jetpack5/orin-nvme-checkpoint-post-reboot.log`。Tegra CUDA 11.8 的 NVML 开发包提供的是空头文件，在 Dockerfile 中关闭 PyTorch 的可选驱动分配器扩展，沿用标准 CUDA 分配器。当前保留编译缓存，以四路并行恢复构建。

## 2026-12-10 · 方块入盒检查点拷到新 U 盘并校验通过

- 将 5090 上 `foam-box-hold2-8000-b16/checkpoint-8000` 拷到新 U 盘的 Ventoy NTFS 数据分区（UUID `B602B93D02B90381`），目录为 `Kuavo-GR00T-foam-box-hold2-checkpoint-8000/checkpoint-8000`。共 8.9 GiB，原始目录结构与两块完整权重均保留，并在上一层放置 `CHECKPOINT-SHA256SUMS`。没有覆盖已有文件，也没有对其他分区写入。
- 同步落盘后卸载并重新挂载，从 U 盘读回校验。15 个文件的 SHA-256 全部与 5090 源文件一致。最终目录已发布，临时目录不存在，复查整块 USB 设备的各分区均未挂载。验收日志保存在 `runs/gr00t-jetpack5/usb-b602b93d02b90381-copy.log`。本次完成检查点交接，尚未从 U 盘导入上位机或运行模型。

## 2026-12-10 · 5090 拷贝方块入盒检查点到 U 盘，读回失败

- 识别并挂载用户插入的 FAT32 U 盘 `F2EE-2C99`。将 `foam-box-hold2-8000-b16/checkpoint-8000` 写入五个小于 4 GiB 的 tar 分卷。共 9,536,450,560 字节，与源端生成的 tar 总长度相同，但逐文件比较报告 `model-00001-of-00002.safetensors` 内容不同及 tar 头异常，所以未将暂存目录改名为交付目录。
- 只读定位首个不匹配字节为分卷 00 的偏移 504,684,544（约 481.3 MiB）。每 64 MiB 抽读 4 KiB，146 个窗口只有 9 种内容，后续多个分卷读回同一块数据。此次无法确认标称容量是否真实，已确认该盘上的完整副本不可用。5090 原始检查点 15 个文件复查 SHA-256 全部通过，源文件未改动。证据在 `runs/gr00t-jetpack5/usb-f2ee-2c99-readback.txt`，原始文件清单在同目录。
- 损坏副本只留在 U 盘的隐藏 `.partial` 目录，避免再向异常介质写入。U 盘已安全卸载。需要另一块至少有 10 GiB 可用空间的介质或联通的 NAS 才能重新拷贝和验收。

## 2026-12-10 · 构建 JetPack 5 的 N1.7 候选镜像

- 经确认，在上位机 NVMe 的 `/media/data/kuavo_vla-gr00t-jp5-build` 启动独立 Docker daemon，系统原有 Docker 的镜像和容器仍为 0。新增 `pipeline/deploy/groot/Dockerfile.jetpack5`，以 Ubuntu 22.04 容器编译 CUDA 11.8、Orin SM 8.7 的 PyTorch 2.7.1 和 torchvision 0.22.1。宿主保持 JetPack 5.1.4。Dockerfile 已同步到上位机构建目录，SHA-256 与仓库一致。用默认镜像源和清华镜像分别尝试，已终止较慢的重复构建，当前仍在下载基础包。
- 用独立 daemon 在 `--network=none` 容器内加载 CUDA 11.8 兼容库，用 NVRTC 编译 `compute_87` PTX，并在 Orin 上实际运行，回读预期结果 `11887`。证明 Docker 能使用 CUDA 11.8 GPU。证据在 `runs/gr00t-jetpack5/container-cuda118.txt`。已备好 12 月 7 日留出示范 B2 的真实三路图像、状态和原动作。PyTorch 未编译完成，目标镜像和方块入盒推理均未通过验收。

## 2026-12-10 · 核对 5090 到上位机的局域网传输

- 5090 当前有线接入校园网。上位机的有线和无线地址均不在 5090 子网。实测 Linux 默认经下位机转发，绑上位机 Wi-Fi 则经 Wi-Fi 网关。上位机两个有线口和 Wi-Fi 对 5090 的链路本地 IPv6 均无法完成邻居发现，反向探测也失败。用备用有线口对 5090 的两个有线 IPv4 地址发探测，均无 ARP 邻居。确认现有接线下没有测到同 VLAN 的直连路径，未修改任何网络配置。
- 现有路由能 SSH 传输。经多个入口单路读取约 25–66 KiB/s，8 路并发小块实测合计约 91 KiB/s。8.9 GiB 目标检查点未传完，不能用于 Orin 离线验收。继续确认同 VLAN 接入或双方可访问的 NAS；未动 5090 现有网线、网络配置和 GPU。

## 2026-12-10 · 验证 JetPack 5 上定制 N1.7 镜像的 CUDA 11.8 路线

- Mac 直连上位机，核对官方 Orin Dockerfile 仍以 L4T R36.4 和 CUDA 12.6 为基线。查询 NGC 镜像清单，确认可获取 L4T R35 系列的 `l4t-base:35.4.1`，压缩层约 252 MiB。PyTorch 2.7 的上游矩阵列出 CUDA 11.8，JetPack 5 也有对应的 CUDA 兼容包，因此可优先尝试为 Orin SM 8.7 构建 PyTorch 2.7.1 + CUDA 11.8 的隔离镜像。[PyTorch 2.7 发布矩阵](https://github.com/pytorch/pytorch/blob/v2.7.1/RELEASE.md#release-compatibility-matrix) · [NVIDIA CUDA 11.8 兼容包说明](https://docs.nvidia.com/cuda/archive/12.2.2/cuda-for-tegra-appnote/index.html#cuda-upgradable-package-for-jetson)
- 在 `~/kuavo_vla/` 临时解包 NVIDIA 的 `cuda-compat-11-8` 和 `cuda-nvrtc-11-8`，逐包校验 SHA-256，仅用单进程的 `LD_LIBRARY_PATH` 加载。实测驱动 API 报 11.8，识别 Orin SM 8.7，GPU 内存读写正常。另用 NVRTC 11.8 生成 `compute_87` PTX，经兼容驱动加载并执行 CUDA kernel，回读到预期结果 `8818`。这是宿主单进程的 CUDA 验证，尚未验证 Docker 内 GPU、PyTorch 编译、N1.7 检查点加载或离线推理。
- 已清理两个临时目录，复查两包未安装到系统，Docker 镜像和容器仍为 0。默认 Docker 数据位于根分区，剩 17 GiB，不能承担完整构建。`/media/data` NVMe 剩 263 GiB，拟用独立数据目录预留 80 GiB 作为构建和离线检查点预算，完成后清理仅本任务使用的中间镜像和缓存。大体积构建待确认，未修改宿主系统、现有 Docker 设置、ROS 和机器人服务。

## 2026-12-10 · 直连核对保留 JetPack 5 的 N1.7 部署路径

- 从 Mac 直连上位机。实测 `cuDriverGetVersion` 返回 `11040`，`cuInit` 成功，Conda `vla` 的 PyTorch 2.1/CUDA 11.4 能识别 Orin。宿主未安装 `cuda-compat` 包，NVIDIA 容器运行时的 `l4t.csv` 明确列出宿主 Tegra `libcuda.so.1`。默认 Docker daemon 仍无镜像或容器。本机源码的官方 Orin Dockerfile 用 L4T R36.4 和 CUDA 12.6，超出 [NVIDIA 为 JetPack 5.x 列出的 CUDA 12.2 兼容上限](https://docs.nvidia.com/cuda/cuda-for-tegra-appnote/index.html#use-the-right-upgrade-package)。
- 复测现有 `.venv`，CUDA 12.6 版 PyTorch 2.10 导入时找不到对应 CUDA 库，二进制还要求 `GLIBC_2.35`、`GLIBCXX_3.4.30`，宿主 glibc 为 2.31。其它相关环境能用的是旧 GPU PyTorch 或 CPU 构建。查询 PyTorch 的公开 wheel 索引，所查 CUDA 11.8、12.1、12.4、12.6、12.8 变体中，Python 3.10 的 PyTorch 2.7 ARM64 CUDA 包只在 12.8 索引找到。未找到能直接替换进现有环境的 GPU 包。
- 只读复核 5090 上两个方块入盒检查点均为 `Gr00tN1d7` 与 `new_embodiment`。若保持 JetPack 5，另行适配 CUDA 12.2 下的 PyTorch，或转换这份检查点并尝试 [Embodied.cpp](https://github.com/SEU-PAISys/Embodied.cpp)，均需新的运行时与离线验证。Embodied.cpp 的 Orin 文档以 JetPack 6 为例，工具链也比宿主当前的 GCC 9.4/CMake 3.16 新，尚未验证 Kuavo 的三路输入、26 维输出或延迟。未升级系统、安装包、拉取镜像、复制权重或运行模型。

## 2026-12-10 · 登录上位机检查旧 GR00T 环境与 Docker

- 刚开机时上位机 Wi-Fi 地址无 ARP 响应，先经下位机无线入口登录，两端均核对已登记的 SSH 主机密钥。NetworkManager 日志显示约在启动后第 51 秒，`wlan0` 才取得原地址 `<上位机无线地址>`。之后用该地址直连 SSH 成功，并复查 Docker 镜像数量。实测系统为 JetPack 5.1.4（L4T R35.6.0）、glibc 2.31、CUDA 11.4、TensorRT 8.5.2。根分区剩 17 GiB，`/media/data` 的独立 NVMe 剩 263 GiB。
- 用免密 `sudo` 只读查询 Docker。默认 daemon 的 NVIDIA 运行时已注册，镜像和容器均为 0。`/media/data/Isaac-GR00T` 仓库有 `n1.6-release` 和 `n1.6.1-release` 标签，当前 `main` 是 N1.7。检查了本地模型目录、模型缓存、相关 venv 和 Conda 环境，未找到独立 N1.6 权重或已验证的 N1.6 GPU 环境。本地有 N1.7 基座、Cosmos-Reason2-2B 和其他 N1.7 微调权重，未发现目前方块入盒的 `checkpoint-8000`。
- 实测 `/media/data/Isaac-GR00T/.venv` 的 Python 3.10.18 能启动，已装的 PyTorch 2.10.0 为 CUDA 12.6 构建。导入 PyTorch 时缺 CUDA 12 库，`ldd` 也证实其二进制要求最高到 `GLIBC_2.35`，高于宿主的 2.31。Conda `vla` 中 PyTorch 2.1/CUDA 11.4 可识别 GPU，Python 3.8 和 Transformers 4.45.2 较旧。`c518` 与 `venv-reference` 的 PyTorch 实测为 CPU 构建。现有环境没有一套能直接加载当前 N1.7 检查点。
- 核对 5090 源码副本的官方 Orin 容器基于 `l4t-jetpack:r36.4.0`、CUDA 12.6。[NVIDIA 的 CUDA 兼容表](https://docs.nvidia.com/cuda/cuda-for-tegra-appnote/index.html#use-the-right-upgrade-package)列出 JetPack 5.x 的官方升级包最高为 CUDA 12.2。未升级系统、安装依赖、修改 Docker、复制权重、加载模型或启动机器人节点。

## 2026-12-10 · 追查原 GR00T 部署与 N1.6 环境的复用条件

- 核对原部署说明的命令：上位机客户端访问本机 `127.0.0.1:5555`，该端口由 SSH 转发到文达通 GPU 机。说明中的检查点明确写为 `grootn1.7_leju`，服务端使用 `cuda:5`。这份说明仅能确认那套 N1.7 远端推理链路。仓库未找到另一次在上位机本地运行 N1.6 的启动记录。上位机直连与经下位机跳转仍未成功，未查到现机旧环境、镜像或引擎的版本。
- 只读核对 5090 上当前方块入盒检查点的 `config.json`，模型类型为 `Gr00tN1d7`，视觉语言模型为 `nvidia/Cosmos-Reason2-2B`。N1.6 的 Eagle 模型加载代码无法直接读取这份检查点。若上位机另有 N1.6 本地推理环境，需先读取其 JetPack、CUDA、Python、PyTorch 版本，再确认哪些依赖可用于 N1.7。未加载模型、安装依赖或启动节点。[NVIDIA 版本变更说明](https://github.com/NVIDIA/Isaac-GR00T#key-changes-from-n16)

## 2026-12-10 · 复核方块入盒 GR00T 检查点能否在上位机直接推理

- 只读登录 5090，确认 `foam-box-lr-8000-b16/checkpoint-8000` 与 `foam-box-hold2-8000-b16/checkpoint-8000` 各占 8.9 GiB。训练所用 GR00T 源码副本的 Orin 指南以 JetPack 6.2、CUDA 12.6、Python 3.10 为基线。[NVIDIA 当前主分支的 Orin 指南](https://github.com/NVIDIA/Isaac-GR00T/blob/main/scripts/deployment/README.md#jetson-orin-setup)已改为 JetPack 7.2、CUDA 13.2、Python 3.12。最近一次记录的上位机为 JetPack 5.1.4、CUDA 11.4、Ubuntu 20.04、Python 3.8，无法按任一路径直接本地部署。
- Mac 直连与经下位机跳转均未建立上位机 SSH 会话。约 17 GB 可用磁盘来自 11 月的实测，当前余量、独立推理环境和三路图像的本地推理性能未复测。未上传权重、安装环境、运行推理或启动机器人节点。

## 2026-12-10 · 上位机直连 5090；核对在上位机本地推理的条件

- **直连**：按用户要求，把上位机的 `<专用密钥>.pub` 追加到 5090 的 `authorized_keys`（28 行变 29 行，其余未动）。上位机新建 `~/kuavo_vla/deploy/ssh_5090.conf`，主机密钥单独固定，走自己的无线 `wlan0`；新增 `pipeline/deploy/groot/via_iface.py`。登录 3 次均成功。
- **传输很慢，未解决**：模拟一次推理的数据量（上行 135 KB、下行 7 KB，不含推理），单次耗时：经下位机 0.7–2.9 秒，`wlan0` 限制 MSS 1300 时 0.6–2.4 秒，Mac 到 5090 0.3–2.1 秒。经下位机和不限 MSS 的 `wlan0` 在 15–18 秒内没测满 12 次。5090 有线口为千兆全双工。慢在哪一段没有查出。
- **直连推理没有通过**：从上位机经默认路由（经下位机）跑 30 次推理，80 秒超时，没有得到延迟数据。推理服务和转发已关闭，未发任何机器人指令。
- **本地推理**：上位机为 AGX Orin 64 GB、JetPack 5.1.4、Ubuntu 20.04、CUDA 11.4。GR00T N1.7 官方要求 Orin 用 JetPack 6.2、CUDA 12.6、Python 3.10；官方测得 Orin 单次推理 217–343 ms。没有在上位机实测。
- 模型会把图缩到短边 256，现在传的是 640×480；先缩小再传可减少传输量，未做。

## 2026-12-10 · 部署节点遵守 H12 急停锁；5090 换地址后恢复公网入口

- **急停锁**：`lower_node.py` 每个周期检查下位机的 `~/kuavo_vla/.h12-capture/estop`。上锁即停止下发并锁定故障，解锁后要重启节点；按键监听停止或处于只记录模式时暂停，恢复后自动继续。`--execute` 时不能跳过检查，只记日志时可用 `--ignore-h12-lock`。已同步到上下位机，SHA-256 与仓库一致。
  - 已验证：单元测试 23 项在 Python 3.12 和 3.8 下通过。下位机隔离 ROS（`127.0.0.1:11411`，不加 `--execute`）：读到真实的 12-07 锁后停止放行；在临时目录模拟上锁，约 16 ms 后停止，解锁后仍停止，重启节点后恢复。
  - 未验证：实际长按 D 触发、`--execute` 下的停止效果。真实的锁文件未改动。
- **5090 换地址**：`<5090 旧地址>` → `<5090 地址>`，主机密钥与原登记一致。上下位机均能直连新地址的 22 端口。
- **公网入口**：5090 换网后主路由表没有默认路由，隧道一直报网络不可达。`~/lzx/tunnel/run.sh` 改为没有默认路由时绑定 `enp14s0` 的地址（原文件备份为 `run.sh.bak-20261210`），并重启隧道；公网服务器上结束了占着 <端口> 端口的旧隧道会话，没有改配置。从 Mac 经 `<公网域名>:<端口>` 登录正常。没有改 5090 的系统网络。
- 5090 上遗留的推理服务（PID 2922622）已关闭。

## 2026-12-10 · 清理下位机磁盘，修复桌面崩溃、重复登录和上位机隧道

按用户要求进行，全程未启动控制器，未发任何运动指令。

- **清理下位机**：删除 VS Code C++ 索引缓存、`~/.ros/coredumps` 内容、废纸篓、pip 缓存，共释放约 81 GB，根分区由 187 GB 降到 111 GB。废纸篓里还有一份此前没清空完的 `kuavo-ros-control` 残留，一并删除。`~/kuavo_vla/bags`（22 个 bag，6.3 GB）和 `~/kuavo-ros-opensource` 未删。
- **Xorg 崩溃（下位机）**：实时内核 5.15.158-rt76 的 i915 不支持本机核显（8086:a7a0），没有 `/dev/dri`，lightdm 每约 4 秒拉起 Xorg 失败一次；控制器启动时打开了核心转储，于是每次都写文件。新增 `/etc/systemd/system/lightdm.service.d/require-gpu.conf`，没有显卡设备时不启动桌面。验证：lightdm 保持未启动，两分多钟内 Xorg 未再启动、无新转储；VNC `:1`、NX、H12 各服务仍在运行。
- **重复登录（下位机登上位机）**：原厂 `upper_computer_service.py` 只用于楼梯识别，`remote-config.json` 里的账号 `kuavo` 在上位机不存在，连不上就无限重试，实际失败约 4.6 万次（此前所说 9 万多次是同一次尝试被记了两行）。在 `load_kuavo_real.launch` 加参数 `upper_computer_service`，默认 `false`；需要时传 `upper_computer_service:=true`。原文件备份在下位机 `~/kuavo_vla/fix-20261210/load_kuavo_real.launch.orig`。验证：`roslaunch --nodes` 前后对比，默认只少这一个节点，传 `true` 与原来一致。楼梯识别服务此前因连不上也从未可用。
- **隧道重连失败（上位机）**：开机约 23 秒无线上线，约 28 秒有线拿到地址并抢走默认路由，此前建好的 SSH 隧道作废；服务器 <中转服务器> 约 2 小时后才释放端口，其间一直报端口被占。历史日志中每段失败最长约 120 分钟，与此相符。受影响的是 `robot-foundation-tunnel` 和 `robot-sensor-tunnel` 两个，均加 `stable-route.conf`：路由稳定 20 秒后才连，重试间隔由 5 秒改为 40 秒；等待脚本为 `/usr/local/bin/wait-stable-route`。
- **未验证**：隧道本次仍在等服务器释放端口，预计 18:15 前后自行恢复，未等到；开机时不再断线要下次开机确认；launch 改动要下次启动控制器确认。机器人突然断电或中途断网仍会占住端口约 2 小时，根治需在 <中转服务器> 的 sshd 设置 `ClientAliveInterval`，没有该机登录权限，未做。`robot-motion-tunnel` 有同样隐患，因涉及运动通道未改。
- **停用运动隧道（上位机，同日 16:44，用户确认）**：`robot-motion-tunnel` 把上位机 8767 端口的动作接口开放给 <中转服务器>，其后的节点会注册 `/cmd_vel` 和步态切换，可能与遥操作或 GR00T 抢控制。确认控制器未运行后执行 `sudo systemctl disable --now robot-motion-tunnel`。8767 只监听本机回环地址，隧道断开后外部无法经它访问。`robot-motion-bridge`、`robot-motion-worker` 未停。恢复：`sudo systemctl enable --now robot-motion-tunnel`。

## 2026-12-10 · GR00T 部署适配拷到机器人，只读联调（部分完成）

- 拷贝：`pipeline/deploy/groot/` 的 `mapping.py`、`client.py`、`upper_node.py`、`lower_node.py` 和映射配置，放到上位机、下位机新建的 `~/kuavo_vla/deploy/groot/`，SHA-256 与仓库一致。没有改动已有代码、服务和急停标志。
- 拷贝前后的代码改动：下位机转发 `/groot/state/arm` 限到 50 Hz 以内（`/sensors_data_raw` 约 1000 Hz）；两处订阅加 `tcp_nodelay`。隔离环境实测转发约 31 Hz，关节反馈龄期不超过 0.02 秒。
- 已验证：
  - 上下位机都是 Python 3.8.10、numpy 1.24.4、pyzmq 18.1.1；下位机能导入 `kuavo_msgs`，上位机能导入 rospy。
  - 实时相机：三路各 15 Hz。按映射处理后与训练画面比对，头部正立，左右腕视角与训练一致，相机接线没变。对比图在 `runs/groot-5090/live-check/compare.png`。
  - 上位机用实时画面请求 5090 上的 `foam-box-lr-8000-b16/checkpoint-8000` 共 15 次：往返 138–361 ms，推理约 53 ms。经 Mac 两段 SSH 转发；关节状态用的是数据集中的一帧，动作没有使用。
  - 两个节点在下位机隔离的 ROS 主节点（`127.0.0.1:11411`，回放 A1 的相机和状态话题）上用替身推理服务跑通。`--execute` 未开，没有创建 `/kuavo_arm_traj` 和手部指令话题。缺数据时不下发；杀掉推理服务约 2 秒后下位机停止放行。
- 未验证：
  - 真实关节反馈和 `/dexhand/state`：机器人刚开机，运动控制器没启动，没有这两个话题。灵巧手左右通道因此没有现场确认。
  - 真模型加 ROS 节点的完整链路：测试中途 5090 从局域网掉线（下位机解析不到它的地址，公网入口也不通）。掉线时推理服务还在运行（PID 2922622），未能关闭。
  - `--execute` 下的任何行为。
- 上机前要处理：
  - 桌面场景与训练时不同：多了彩球、易拉罐、模型盒，纸箱和推车的位置也变了。
  - `/joy_node`、`/humanoid_plan_arm_trajectory_node` 也是 `/kuavo_arm_traj` 的发布者，上位机另有 `/control_center_motion_worker` 会发布 `/cmd_vel`，会和部署节点抢控制。
  - 12-07 的急停锁定仍在，未改动。
  - 5090 的无线不稳定。推理机掉线后约 2 秒才停，期间手臂停在最后的目标上。

## 2026-12-10 · 下位机重跑 H12 采集隔离测试，15/15 通过

- 经下位机无线地址 `<下位机无线地址>` 登录（另一旧地址拒绝连接），用提交 `1da2568` 的代码在临时目录运行 `test_capture.py`，Python 3.8.10。14 项在独立网络与挂载空间内通过，真实 `~/kuavo_vla` 挂为只读。
- `test_recover_copy` 在该隔离空间内报「无法确认原文件无人使用」：`fuser` 无权查看其他进程，恢复工具按设计拒绝。改以普通 `lab` 用户、ROS 主节点指向无效端口单独重跑后通过。
- 部署核对：仓库 `pipeline/operate`、`pipeline/record` 的 54 个文件中 39 个与下位机一致，13 个未部署（`live_ros.py`、`pose_stream.go`、`replay_haptic.py` 与 `quest_apk/`），2 个 systemd 单元仅 `operate/h12/` 下的副本较旧，`/etc/systemd/system` 中生效的版本与仓库一致。三个服务均 `active`，预览状态页返回 200。
- 只读发现：12-07 17:50 的急停锁定仍在（`estop`、`inhibit` 文件存在，`estop_status` 为 `confirmed`），当时最后一次 `fault-stop` 记录为「未确认实测锁臂反馈」。未改动。预览页现绑定 `<下位机无线地址>:8765`，H12 若仍存旧地址会打不开。
- 测试前后急停标志的修改时间不变，临时目录已清理。未按键、未启动控制器、VR 或录制。记录中仍未见实测：纯离线冷启动、回退脚本演练。

## 2026-12-10 · Kuavo-VLA-1.0 权重到手，评估能否用在本机

- 权重由用户下载到 Mac 的 `~/Downloads/LET-KUAVO-VLA-1.0-models/`，3 个分片的文件大小与文件头一致，索引中的张量齐全。6.38B 参数，bf16，12.75 GB。
- 核对结果（只读代码、配置和数据，没有加载过模型）：
  - 接口对得上：官方 `lingbot-vla-v2/configs/robot_configs/kuavo.yaml` 要求左臂 7、左手 1、右臂 7、右手 1，三路图像 `head_cam_h`、`wrist_cam_l`、`wrist_cam_r`，与 `-grip1` 数据集相同。
  - 关节角都在官方统计的最小值到最大值之间。左手集有 67% 的帧左肩第 1 关节动作超出官方 1%–99% 区间，右手集右肩第 1 关节为 27%。
  - 归一化统计有 24,471,172 帧，等于 680 小时 × 10 Hz，`config.json` 的输出目录是 `output_jimo600_32gpu`。据此推测是通用预训练权重，没有针对单个任务训练过。
  - 官方部署代码不能直接用：它按 `/cam_h`、`/cam_l`、`/cam_r` 取图，双手按 [左 6, 右 6] 取值，没有本机的头部 180° 旋转和左右手、腕部相机交换。应沿用 `pipeline/deploy/groot/` 的映射和下位机安全检查。
  - 微调：官方文档的例子是 4 张 A6000，每张至少约 49 GB 显存，5090 放不下全量微调。`train_expert_only` 只训动作专家（1.79B），能否放进 32 GB 未验证。
  - 2026-12-10 查看：5090 空闲显存约 23 GB，系统盘剩 16 GB；4090 空闲显存约 7 GB。
- 未验证：模型加载、显存占用、推理速度、在本机数据上的开环误差。

## 2026-12-10 · 实机零侧展双臂抬放、4 点 RGB-D 手眼精标定与首次纯 ASPIRE 实机「泡棉方块入盒」成功！

- **第 3 步 C/D（人工关卡 · 零侧展纯前后平面抬放双臂实测通过）**：
  - 加固 `pipeline/aspire/real_perception.py::align_camera_extrinsics_to_table_plane()`：增加确定性 RANSAC 离群点剔除、朝向相机的法向定向及 `max_plane_rms_mm` / `max_correction_angle_deg` / `min_pitch_down_deg` 硬拦截（新增单测 `test_table_plane_ransac_rejects_vertical_face_and_outliers`）。
  - 第 3 步 C 先验证左臂三段式抬放（53.6 s，0 故障、`max_err = 0.137 rad`）；针对现场指出右侧靠墙无法 68 cm 侧展的问题，将 `pipeline/aspire/kuavo_real_aspire.py::SAFE_TRANSIT_QPOS` 重构为**纯前后平面零侧展「先往后深度屈肘 `tuck_back=[1.00, 0.12, 0, -2.40]` → 贴身抬高 `lift_behind=[-0.70, 0.20, 0, -2.40]` → 高空前伸 `reach_high=[-0.65, 0.15, -0.10, -1.70]`」**（左右镜像对称，最大侧展 `|y| ≤ 0.349 m`，仅比肩宽多 5.6 cm，新增单测硬约束 `|y| ≤ 0.36 m`）。
  - 第 3 步 D **双臂同步实机实测一次通过**（62.4 s，14 轴 0 故障、`settle = 0`、`max_err ≤ 0.149 rad`、高空稳态 `0.026 rad`，双臂安全回垂后恢复 `arm_ctrl_mode = 1`）。
- **4 点高空 RGB-D 手眼精标定与三项关键实机硬件发现**：
  - 第 4 步 A 在 `5090-2` 单次调用 `Cosmos-Reason2-2B`（2.5 s、峰值显存 4651 MiB，用完即退）精准框出左侧橙色泡棉方块与中央纸盒并忽略右侧芬达易拉罐干扰物；第 4 步 B 实机首跑全程零故障跑通但抓空（现场目测短 15 cm、偏右 5 cm、偏上 1–2 cm）。
  - 经用户确认执行**高空 4 点 RGB-D 手眼精标定**（全部点高于桌面 `15–27 cm`、0 故障），用深度背景差分 + 4 帧实测 `q_actual`（验证 `actual_tf_wrist == fk_wrist` 至 `0.0 mm`）刚体配准解出精确 6-DoF 外参并持久化至 `runs/aspire/calibration/head_camera_to_base_calibrated.json`（相机原点 `[+0.190, +0.024, +0.640] m`、下俯 `48.32°`、航向 `+14.9°`），在 4 标定帧与留出的第 4 步 B 实拍图上均达到亚厘米级像素重合。
  - **三项实机 Sim2Real 关键发现**：（1）线上 `/head_camera_calibrated_mount` 除缺 `+48°` 俯仰外，相机原点也有 `Δx = +15.7 cm, Δy = +4.6 cm, Δz = -7.4 cm` 偏差；（2）实机抓矮方块需真正**掌心朝下内旋（`j5 < 0`，验证手指卷曲法向 `n_palm_z = -0.93 ~ -0.99`）**，第 4 步 D 曾误用 `j5 > 0` 翻成掌心朝天；（3）第 4 步 E 实拍证实实机左手腕 `j6` 方向与 `biped_s45.xml` 相反（`j6 = -0.35` 反将手掌抬高偏移约 10 cm），**锁死直腕 `j6 = 0, j7 = 0`（5-DoF `j1..j5`）** 后彻底消除手腕方向误差，IK 误差 `0.4–1.0 mm`。
- **第 4 步 F/G（人工关卡 · 首次纯 ASPIRE 实机「泡棉方块入盒」全流程成功！）**：
  - 换电池重启后重拍自动重新定位（自动补偿站位偏移 `+5.0 cm`），第 4 步 F 采用「零侧展贴身抬臂 + 直腕锁死掌心朝下 + `swapped_hands` 强脑手 `cube_grasp`」**首次实机抓起并高举泡棉方块**（强脑手反馈 `[44, 79, 72, 83, 75, 91]` 实测触块阻滞，落盒偏左约 4 cm 落于盒外壁旁）。
  - 第 4 步 G 将拇指闭合微调至 `[65, 85, 92, 92, 92, 92]`、投盒点右移 `4.7 cm` 对准盒底中央（误差 `0.6 mm`）：**实机一次流畅完成「后屈肘抬臂 → 掌心朝下抓起泡棉方块（触块反馈 `[64, 84, 83, 79, 77, 83]`）→ 高举越过盒沿 → 盒口正上方松手释放 → 橙色泡棉方块稳稳落入纸盒内部 → 逆序安全收臂回垂并恢复 `arm_ctrl_mode = 1`」**，总耗时约 89 s，28 电机 **0 故障**、**0 碰桌/碰盒**，右侧芬达易拉罐干扰物原封不动。
- **已验证**：
  - `test_real_bridge.py` + `test_real_aspire.py` **18/18 通过**；
  - 实机验证零侧展双臂同步抬放（第 3 步 D）、4 点 RGB-D 手眼精标定、直腕掌心朝下左臂抓取并成功将泡棉方块投入纸盒（第 4 步 G，1/1 成功）。
- **尚未验证**：
  - 右臂靠墙侧实机抓方块入盒、连续多轮随机摆位重复抓取成功率，以及后续叠衣服长程多步任务尚未实机测试。

## 2026-12-10 · 实机上机联调第 1–3 步、卡桌沿事故复盘与 3D 桌面全连杆避碰硬护栏

- **第 1 步（纯只读感知与坐标核验，零运动）**：
  - 实机站立后核对全部 6 路只读流在线：`/sensors_data_raw`（9.2 ms，28 轴）、`/dexhand/state`（8.7 ms）、`/sensor_data_motor/motor_error_code`（6.5 ms，28 电机 0 故障）、头部彩色 `/head_camera/color/image_raw/compressed` 与配准深度 **`/head_camera/depth/image_raw`**（`640×480`、`16UC1` mm、有效深度 83.38%、RGB-D 时间差 13.78 ms、实机内参 `fx=367.10, fy=367.15`）；修正 `pipeline/aspire/kuavo_real_bridge.py` 默认深度话题名及 `KuavoKinematicsSolver` 与 `ARM_JOINT_LIMITS_RAD` 的 7 号腕关节限位交集。
  - 经用户同意在 `5090-2` 单次加载 `Cosmos-Reason2-2B`（用完即退出，零常驻显存），面对右侧橙色芬达易拉罐干扰物与背景红椅仍精准框出左侧泡棉方块 `[202, 197, 244, 243]` 与中央纸盒 `[286, 167, 429, 296]`。
  - **关键实机外参发现**：线上 `/head_camera_calibrated_mount`（`192.168.26.12`）给出的相机下俯角仅为 `7.48°`，而用当前帧 13,299 个水平桌面深度点拟合平面法向量测得真实下俯角为 **`53.21°`**（缺 **`+45.74°`** 俯仰）。新增 `pipeline/aspire/real_perception.py::align_camera_extrinsics_to_table_plane()` 按实时桌面法向量重力调平后，实测桌面 `z = +0.183 m`，方块中心 `(0.432, +0.156, +0.228) m`（相对桌面高 4.9 cm）、纸盒中心 `(0.440, -0.077, +0.251) m`（盒沿高 11.7 cm），经现场目测吻合。
- **第 2 步（人工关卡 · 强脑手单指低幅标定，只动手不动臂）**：
  - 经现场确认，分阶段向 ROS `left_hand_position` / `right_hand_position` 发送低幅测试并回零，反馈跟踪误差 ≤ 1%、0 故障；现场肉眼确认**先动物理右手、再动物理左手**，实机证实 `hand_profile="swapped_hands"`。
- **第 3 步（人工关卡 · 空桌左臂轨迹空跑）与卡桌沿事故复盘**：
  - 3A 首轮在 `0.40 rad/s` + 腕部 `j6/j7=0.69` 条件下触发 `0.40 rad` 跟踪滞后保护并自动切回模式 `1`；确认下位机 `/arm_move_spd_half_up_body = 0.15` 且 `j7` 实机软限位约 `±0.28 rad`。
  - 3B 复测降速至 `0.16 rad/s`、腕部收紧至 `±0.35 rad`，虽无电机故障，但**在 `start ↔ ready` 关节空间直接线性插值时，左手卡到桌沿**（现场确认手部未损坏，已关机停止试验）。
  - **事故根因（FK 精算确认）**：（1）沿用了仿真 `ready=[-0.55, 0.22, -0.20, -1.15]`，未按实机桌高 `z = +0.183 m` 重算，该姿态手心 `TCP=[0.546, 0.288, +0.186]` 仅高于桌面 3 mm；（2）从垂臂 `start`（`TCP=[0.009, 0.253, -0.260]`）直接向 `ready` 做关节插值，中间步前臂与手在 `z = -0.065 ~ +0.055 m` 穿过桌沿正面（`x = 0.25–0.50 m`），`return_start` 阶段 `j4` 卡死在 `-1.007 rad` 才触发跟踪中止。
- **已落地的离线硬防护改动**：
  - 在 `pipeline/aspire/kuavo_real_aspire.py` 新增 `TabletopSafetyZone`、`fk_arm_check_points()`（同步核验 `tcp`、`wrist`、`forearm_mid`、`elbow` 4 连杆）、`validate_arm_trajectory_clearance()`，在 `move_to_pose` / `go_home` 出口对**每一个中间插值点**强制做 3D 桌面禁入区校验，任一步闯入即拦截下发。
  - 按现场要求新增「**先往后屈肘 (`tuck_back`) → 原地抬高越过桌面 (`lift_behind`) → 再往前伸 (`reach_high`)**」三段式抬臂及逆序收臂关键帧（`SAFE_TRANSIT_QPOS`、`plan_safe_raise_keyframes`、`plan_safe_lower_keyframes`），左右臂镜像对称。
- **已验证**：
  - `test_real_aspire.py` + `test_real_bridge.py` **17/17 通过**：新增 `test_tabletop_guard_rejects_direct_sweep_and_accepts_tuck_lift_reach` 复现本次 `ready -> start` 直接线性插值并验证其被桌面禁入区拦截，同时验证左右双臂三段式抬臂与逆序收臂全部中间步（含 4 连杆）均零违规；`test_table_plane_extrinsics_alignment_recovers_large_pitch_offset` 验证 `+45°` 俯仰偏差自动校正。
- **尚未验证**：
  - 机器人已关机，新的三段式「先往后屈肘抬起再前伸」轨迹与 `TabletopSafetyZone` 尚未在真机实测，也尚未进行第 4 步实机抓取。

## 2026-12-10 · 新增项目全景图

- 新增 `docs/项目全景图.html`（单文件网页，无外部资源），按计划书、README、模块文档和 WORKLOG（11-09 至 12-10）整理：两条路线的关卡进度、设备与数据流向图、路线 A 12 步与 ASPIRE 11 步的状态与证据、H12 无 Mac 采集按键、数据家底、计划书 10 个任务进度、时间线、安全防护层、已知问题、后续工作与建议顺序、名词解释。
- 已在内置浏览器 1440 宽下逐段查看，修正设备图中的文字重叠。只读本地文件，未连接机器人、训练机或 NAS。
- 整理时发现的文档差异：README 写 SmolVLA 第 10 步 loss 为 1.357，11-16 的 WORKLOG 记为 1.843；计划书和 README 的现状仍停在 11-16（抓水瓶）。均未修改。

## 2026-12-10 · 开放 ASPIRE 6 维逐指灵巧手原语（仿真与真机适配层对齐）

- **改动**：
  - `pipeline/aspire/qiangnao_mapping.py`：新增 `HAND_PRESETS`、`coerce_qiangnao_6()`（支持 6 维物理通道 `[thumb, thumb_aux, index, middle, ring, pinky]` 列表或按手指名传部分字典），补充 `pinch`（精细捏取）与 `flat_spread`（五指展平）预设。
  - `pipeline/aspire/kuavo_box_env.py`、`pipeline/aspire/kuavo_real_aspire.py`、`pipeline/aspire/box_agent_loop.py`：同步在 `ToolRegistry` 开放 `set_hand_fingers`、`set_hand_preset` 与 `get_hand_state`，同步更新 LLM 提示词；改为按每手 6 维目标持续插值，修复 `move_to_pose`/`go_home` 会覆盖自定义逐指姿态的问题；并修正仿真自碰撞过滤，不再将同侧手内正常拇指碰掌面/指尖误判为自碰撞（仍严格拦截手臂/手碰躯干与双臂互撞）。
- **已验证**：
  - 新增并运行 19 项 ASPIRE 单元测试全部通过（`test_box_env.py` 4/4、`test_real_aspire.py` 3/3、`test_real_bridge.py` 12/12，0 skipped）：覆盖 MuJoCo 中使用 6 维逐指字典指令抓取泡棉方块并入盒（确认 `move_to_pose` 期间自定义 6 维目标保持不变）、真机适配层 `set_hand_fingers` + `set_hand_preset("pinch")` 的 `swapped_hands` 路由与默认只读互锁（`command_publish_count == 0`）。
- **尚未验证**：
  - 6 维逐指原语尚未在真机强脑手上做单指低幅标定与实机捏取/叠衣测试。

## 2026-12-09 · GR00T 上机部署适配（pipeline/deploy/groot）

- 起因：`reference/kuavo-groot-deploy/` 与本项目训练数据有 5 处不一致（见下一条）。按训练数据的规则重写了部署链路，放在 `pipeline/deploy/groot/`，说明在 `pipeline/README.md`；计划书任务 10 改为使用这套节点。参考目录未改动。
- 内容：
  - `mapping.py`：共用映射，兼容 Python 3.8。
  - `profiles/foam-box-20261207.json`：由左右两套数据集的 `kuavo_source.json` 生成，两套映射相同。另记 15 条示范中手臂动作的范围，外扩 0.2 rad。
  - `policy_server.py`：训练机上的推理服务。接收 JPEG 原图，用与训练导出相同的 PIL 解码和头部旋转，默认只监听本机。
  - `client.py`、`upper_node.py`：上位机节点。只依赖 rospy、numpy、pyzmq，发布弧度绝对角和 ROS 字段顺序的手指指令。
  - `lower_node.py`：下位机节点。默认只记日志、不下发，`--execute` 才控制机器人。
    - 检查：急停（锁定）、心跳 0.5 s、指令 1.5 s、关节反馈 0.1 s、硬限位与训练范围、目标与实测差不超过 0.25 rad。
    - 下发：目标从实测角出发，按 0.5 rad/s 限速逼近。
    - 停下时：暂停或故障时切保持姿态，退出时切保持姿态，不切自动摆臂。
  - 阈值依据：人遥操作数据里指令与实测角之差中位数 0.011 rad，99% 分位 0.128，最大 0.36；相邻帧指令变化最大 0.104 rad。
- 已验证：
  - 用 bag 逐帧核对映射（`check_against_bag.py`）。左手 9 条、右手 6 条，每条抽 5 帧，共 75 帧：
    - 状态和动作与数据集逐位相同；数据集动作换算回指令，与录到的 `/kuavo_arm_traj` 相差不到 4e-6 度，与 `/control_robot_hand_position` 完全相同。
    - 头部图像旋转后与数据集视频帧平均差不超过 4.4 个灰度级（视频压缩造成），不旋转则不低于 58。
    - 腕部图像按交换后的话题取，差不超过 3.9；换成另一个话题，差不低于 44。
    - 左右手不交换时，37 帧的状态或动作对不上。确认导入和导出没有重复交换。
  - 单元测试 16 个（`test_deploy.py`），在 Python 3.12 和 3.8 下都通过。测出并修好了一个 bug：上位机在某个话题从未收到时会崩溃。四个机器人端脚本在 3.8 下编译通过。
  - 全链路回放（`replay_bag.py`）：5090 上用 `foam-box-hold2-8000-b16/checkpoint-8000` 起 `policy_server.py`，经 SSH 端口转发，从 Mac 回放留出的 B2、C5 两段 bag，每 8 步请求一次：
    - B2 发了 44 次请求、352 步，C5 发了 38 次请求、304 步。
    - 往返中位数 134 ms 和 130 ms，服务端推理 48 ms。原图方式约 600 ms。
    - 手臂指令与录到指令的平均差为 0.87° 和 1.25°，手指平均差为 1.4 和 1.0（满量程 100）。
    - 下位机闸门全部放行，目标与实测之差最大 0.16 rad。
    - 测完已关闭服务和端口转发。
- 未验证：
  - 两个 ROS 节点没有在机器人上运行过，rospy、`kuavo_msgs` 和手臂控制模式服务的调用都只看过代码。
  - 上位机有没有 pyzmq、上位机到训练机的路由都未核实。
  - 回放是开环的，不代表闭环效果。
  - 执行时推理会阻塞，动作块之间会停顿约一次往返的时间。

## 2026-12-09 · GR00T 开环评测、推理服务连通检查、留出示范重训

- 新增脚本：
  - `pipeline/eval/groot_open_loop.py`：沿用 GR00T `open_loop_eval.py` 的流程，每 16 帧推理一次。输出每段示范的 26 维对比图，以及左臂、左手、右臂、右手四组平均绝对误差。
  - `pipeline/eval/groot_server_check.py`：不依赖 torch 的推理服务检查。
  - `pipeline/gr00t/make_holdout.py`：从 v2.1 数据集去掉指定示范，生成训练子集。
  - `pipeline/gr00t/train_groot.sh`、`pipeline/eval/eval_groot.sh`、`pipeline/eval/eval_watch.sh`：训练机命令行入口，工作目录由 `GROOT_WORKDIR` 传入。
  - 用法写在 `pipeline/README.md`。以上脚本已同步到训练机 `kuavo/pipeline/`。结果复制在本地 `runs/groot-5090/`，不含 npz。
- 开环评测，全量训练的 `foam-box-lr-8000-b16/checkpoint-8000`，15 条示范都参加过训练：
  - 平均绝对误差：左臂 0.018、右臂 0.018 弧度；手部开合量（0–1）左手 0.019、右手 0.008。单次推理 49 ms。
  - 两套数据的任务描述相同，模型靠画面区分操作手，不动的那只手误差约为 0。
  - 偶尔松手提前，例如 C3 第 215 帧附近。
- 推理服务连通检查：
  - 在 5090 上用 `reference/kuavo-groot-deploy/policy_server_lite.py` 加载该检查点，只监听本机 5555 端口。Mac 经 SSH 端口转发，用 `policy_client_lite.py` 发送数据集中的真实帧，左手 C3 测 5 帧、右手 A4 测 4 帧。
  - 每次都返回 4 组动作，形状为 (1,16,7/6/7/6)，没有 NaN。往返约 0.6 秒，主要耗在经隧道传 3 张原图；服务端推理 49 ms。测完已关闭服务。
  - 返回的键名不带 `action.` 前缀；参考代码按后缀匹配，不受影响。
- 参考部署代码与本项目数据不一致的地方。都未修改，上机前必须改：
  1. `Gr00tPolicy` 已经用当前状态把手臂相对动作还原成了绝对角。实测：把输出直接当作绝对角，与记录动作的误差约 0.02；当作"状态+增量"时误差为 0.4–0.7。参考 `kuavo_groot_adapter.decode_action_chunk` 会再加一次当前角度，手臂目标会变成约 2 倍当前角。
  2. 训练用的头部图像旋转过 180°，参考节点没有旋转。
  3. 腕部相机左右交换：`wrist_cam_l` 对应 `/right_wrist_camera`，`wrist_cam_r` 对应 `/left_wrist_camera`。参考节点的默认话题与此不同。
  4. 手部通道：物理左手的反馈在第 6–12 位，控制它要写 `right_hand_position`。参考代码按 [左 6, 右 6] 直接对应。
  5. 训练时手部状态是反馈值除以 100（0–1）。上位机读取 `/dexhand/state` 时的单位未核实。下发时参考代码乘以 100，与训练一致。
- 留出示范重训 `foam-box-hold2-8000-b16`：
  - 数据：左手留出 B2（原第 4 条，348 帧），右手留出 C5（原第 4 条，226 帧）。用剩下的 8+5 条、3,883 帧训练，统计量由 GR00T 按子集重算。
  - 设置：其余与上一轮相同；数据加载进程 2 个，2.61–2.72 步/秒，比 1 个时快约 2%。用时 3,067 秒，平均 loss 0.107。
  - 评测方式：每 2000 步存一次检查点，训练中同时在 GPU 上评测，评测约占 7.2 GB 显存。守护脚本有 bug，`--episodes` 参数没有传进去，所以每个检查点都评了全部 15 条，其中包括留出的 B2、C5。bug 已修正；结果目录名改为 `-all15`。
  - 留出示范上操作手的误差（臂为弧度 / 手为开合量）：

    | 检查点 | B2 左臂 / 左手 | C5 右臂 / 右手 |
    | --- | --- | --- |
    | 2000 | 0.037 / 0.076 | 0.043 / 0.186 |
    | 4000 | 0.028 / 0.047 | 0.045 / 0.071 |
    | 6000 | 0.025 / 0.042 | 0.035 / 0.030 |
    | 8000 | 0.021 / 0.049 | 0.033 / 0.018 |

  - 结果解读：参加训练的示范上，同一检查点操作臂误差约 0.013–0.021；留出示范大约是它的 1.4–1.9 倍。留出误差到 8000 步还在下降，开环指标上看不出过拟合。全量训练的 ck8000 在 B2、C5 上（参加过训练）分别为 0.015、0.020。
  - 产物：`runs/foam-box-hold2-8000-b16/checkpoint-8000/`。顶层重复的权重已逐字节核对后删除。训练机系统盘剩约 17 GB。
- 未验证：
  - 开环评测每次推理都用真实状态，误差不会累积，不代表闭环效果。
  - 留出只有 2 条，结论不稳。
  - 推理服务只在训练机本机和 Mac 隧道上测过，没有从机器人上位机访问。
  - 参考部署代码的 5 处不一致没有修改，也没有上机。

## 2026-12-09 · 5090 训练机首轮 GR00T N1.7 微调（方块入盒左右手合训）

- 环境：在共用 5090 训练机（共用账号，只写 `~/lzx/`）部署 GR00T 代码、项目的 `launch_finetune.py` 与 `leju_config.py`。GR00T-N1.7-3B、Cosmos-Reason2-2B 权重经 Mac 从 ModelScope `nv-community` 下载后传过去，逐文件 SHA 校验一致。服务器上 `uv sync` 下载超时，改在 Mac 上按 linux 平台 `uv pip install --target` 装好再同步到 `GR00T/.venv`：torch 2.9.0+cu128、transformers 4.57.3、bitsandbytes 0.49.2，没有装 tensorrt、deepspeed、flash-attn。服务器没有 FFmpeg 4–7，torchcodec 改用 PyAV 15.1 自带的 FFmpeg 7.1 库（`ffmpeg7/lib`，补 soname 软链接，训练脚本里设置 `LD_LIBRARY_PATH`），测试解码 359 帧 H.264 正常。
- 数据：方块入盒左手 9 条 2,665 帧加右手 6 条 1,792 帧，用的是 26 维 GR00T v2.1 导出（`*-left-v3-groot-v21`、`*-right-v3-groot-v21`），74 个文件 SHA 一致。训练方式：冻结视觉与语言骨干，训练动作映射层和动作头，可训练参数 1.62B，占 51.5%。优化器为 8 位 AdamW，bf16，批量 16，数据加载进程 1 个，完全离线运行。启动脚本 `~/lzx/train_groot.sh`。
- 冒烟测试：20 步，约 2.65 步/秒，显存峰值 21.7 GB，loss 1.45→1.08，checkpoint 能保存。目录已删除。
- 正式训练 `foam-box-lr-8000-b16`：8000 步，18:17–19:08，用时 3,013 秒，2.66 步/秒，平均 loss 0.138。每 10 步记录的 loss 从 1.46 降到 0.1 附近，第 4000 步后在 0.035–0.065 之间，最后一次记录 0.043。显存约 21.7 GB；GPU 利用率约 94%，SM 忙碌 68–100%，显存带宽约 30%。数据加载进程约占 5 个 CPU 核。下次可试 2 个数据加载进程。
- 产物：`~/lzx/runs/foam-box-lr-8000-b16/checkpoint-8000/`（8.9 GB，含 `statistics.json`、`embodiment_id.json`）。训练结束时顶层另存了一份相同的权重，后来逐字节核对一致后删除。日志在 `~/lzx/logs/`。
- 公网入口：在 <公网服务器> 新建受限用户 `<隧道账号>`，只能做 `127.0.0.1:<端口>` 反向转发，不能执行命令。sshd 加了 Match 块，改前备份为 `sshd_config.bak-20261209-163733`。由 systemd socket 把公网 <端口> 转到 <端口>，ufw 放行 <端口>。5090 上 `~/lzx/tunnel/run.sh` 用独立密钥保持反向隧道。`ssh -p <端口> <用户>@<公网入口>` 已验证能登录。登录命令写入 `machines.md`。
- 未验证：没有划出验证集，loss 只是训练集上的数值，可能过拟合（15 条示范、8000 步约 29 轮）。没有做离线推理检查，也没有上机。反向隧道是 nohup 启动的，5090 重启后不会自动恢复。

## 2026-12-09 · 申请 Kuavo-VLA-1.0 权重

- 用户在 Safari 中自行提交了 HuggingFace `LejuRobotics/LET-KUAVO-VLA-1.0-models` 的访问申请（需人工审核）。本记录依据用户告知，未核实审核状态。审核进度通知走 OpenLET 开发者 QQ 群 1043359345。
- 据项目主页：该模型基于 LingBot-VLA-2.0，用 100 个工业任务约 680 小时、10 Hz 的 Kuavo 遥操数据再训练，双臂动作 16 维；官方 25 个真机任务平均成功率 48.3%（同测 GR00T N1.7 为 6.7%）。微调走 LeTools-Learning（GPL-3.0）。模型许可证页面未写明。

## 2026-12-09 · 方块入盒左右手各派生 16 维数据集

- 用 `lerobot-v3-grip` 导出（与 `POST /api/datasets/export` 同一函数）生成 `datasets/kuavo-20261207-put-the-foam-block-in-the-box-left-v3-grip1`（9 条 2,665 帧，56 MB）和 `…-right-v3-grip1`（6 条 1,792 帧，38 MB）。原 26 维数据集未改动。
- 检查：两套 `inspect_dataset.py` 通过；LeRobot 0.4.4 加载后动作 16 维、头部图像 3×480×640；手臂值与原集逐位相同，开合量等于五指平均；视频与原集逐字节相同；`kuavo_source.json` 保留原逐条记录并新增 `hand_reduction`。操作手开合动作范围 0–1，非操作手全程 0。拇指辅助偏离中位数的帧：左手集左手 40 帧，右手集 0 帧。
- 未导出 GR00T 版本，未训练，未与 26 维版本做对比实验。

## 2026-12-09 · 导出新增「手压成 1 维」选项

- 起因：对照乐聚 LeTools-Learning，官方双臂模板把每只手记成 1 个开合量（共 16 维）。读 12-07 方块入盒两套数据，操作手动作中拇指、食指、中指、无名指、小指数值完全同步（相关系数 1.0），只有拇指辅助（第 2 通道，X/A 控制）独立；左手集 40 帧不为 1，右手集全程为 1。
- `pipeline/convert/export_dataset.py` 新增 `write_grip`：由 26 维 v3 数据集派生 16 维版本（左臂 7、左手 1、右臂 7、右手 1），开合量取五指平均，拇指辅助的取值统计和部署还原规则写入 `kuavo_source.json` 的 `hand_reduction`。视频与任务表原样复制，状态和动作的每条及全局统计量重算。导出页和 `POST /api/datasets/export` 新增格式 `lerobot-v3-grip`；GR00T 导出、`inspect_dataset.py`、GR00T 训练前检查、`smolvla_infer_check.py` 改为按维度识别 26／16 维两种布局。
- 已验证（输出都在会话草稿目录，`datasets/` 未新增数据集）：左手集派生后 `inspect_dataset.py` 通过，LeRobot 0.4.4 能加载，单帧状态和动作为 16 维、三路图像可解码；手臂值逐位相同，开合量与五指平均一致，其余列和 3 个视频文件逐字节相同；用同一方法重算原 26 维统计量与原文件一致（最大差 2e-16），新统计量与数据直接算出的均值、标准差相差小于 4e-6。右手集经导出接口派生后再导出 GR00T v2.1，modality 手部切片为 1 维，通过 GR00T 训练前检查；原 26 维 GR00T 数据集仍通过该检查。在 8766 端口另起一份训练台确认导出页：新格式只列 26 维 v3 数据集，默认名加 `-grip1`，提示文字正确，切换格式无控制台报错。未在页面上实际点导出。
- 未验证：未用 16 维数据训练 SmolVLA 或 GR00T，`smolvla_infer_check.py` 的 16 维分支未实际运行。推理服务（任务 6）尚未实现 1 维到 6 维的还原。`pipeline/convert/test_camera_mapping.py` 有 2 个 `import_bag` 用例报错，改动前后相同，与本次无关。

## 2026-12-09 · 纯 ASPIRE 代码即策略深化：多代自进化、5090-2 Cosmos-Reason2-2B 真实画面感知与 19 段真机 Dry-Run

- **纯 ASPIRE 多代自进化与随机压力测试**：
  - 升级 `pipeline/aspire/kuavo_box_env.py` 与 `pipeline/aspire/box_agent_loop.py`：新增 6 场景困难基准 `hard_eval`（含旋转方块、变高/偏置纸盒、蓝绿干扰物、不同头角及浅俯角滑脱边界）、域随机化采样器 `sample_randomized_case()`、校正后的 3 路仿真相机 15 Hz 轨迹录制与综合 `fitness_score`；新增 20 场景双臂随机压测入口 `pipeline/aspire/stress_test_box.py` 与可选 GR00T v2.1 导出脚手架 `pipeline/aspire/export_sim_lerobot.py`（按用户决定先专注纯 ASPIRE，暂不启动 GR00T 混训）。
  - 第 2 代困难进化（`run-20261209T141330.458702Z-b9214638`，4 场景 `hard_eval`）：基线 `0/4`（fitness `0.0566`）→ Gen 1 `model_r1_1`/`1_2` `4/4`（`1.0457`/`1.0498`）→ Gen 2 `model_r2_2` **`4/4`**（fitness **`1.0531`**），留出集 **`4/4`**（`1.0469`）；20 场景随机压测 `18/20`（90.0%，暴露 `seed=104`/`109` 浅俯角抓握滑脱）。
  - 第 3 代定向进化（`run-20261209T144010.258865Z-a67a0c84`，扩展 6 场景 `hard_eval`）：模型在 `model_r2_1` 自主演化出**抓取后视觉复检 + 滑脱重定位多偏航重试（`yaw_retry`）**策略，扩展 `hard_eval` 由 `5/6` 升至 **`6/6`（100%，fitness `1.0391`）**，留出集 **`4/4`（100%）**，20 场景随机压测提升至 **`19/20`（95.0%，左 `9/10`、右 `10/10`，平均 fitness `1.0204`，最大盒倾角 `0.03°`，0 撞壁）**。
- **开放词汇真机感知与统一真机 ASPIRE 适配层**：
  - 新增 `pipeline/aspire/real_perception.py`（RealSense RGB-D 掩码反投影、Kuavo 头部 FK/手眼外参、颜色/HTTP 开放词汇分割接口）和 `pipeline/aspire/vlm_perception_server.py`（基于 `Cosmos-Reason2-2B` 的 `/segment` 与 `/verify` HTTP 服务及批量评测脚本）。
  - 在 `5090-2`（工作目录隔离在 `/data/ljy/kuavo_vla/`，只读复用 `~/lzx/GR00T/models/Cosmos-Reason2-2B`）对全部 **19 段真实 2026-12-07 Kuavo 头部相机帧（A1–C7）**实测：在红椅、瓦楞纸桌面及机械手半遮挡干扰下，泡棉方块与纸盒定位均为 **`19/19`（100%）**，推导的左右操作臂 **`19/19`（100%）** 与真实记录一致；同时记录 2B 零样本问答验收漏判了 `B5`/`C1`（17/19），真机闭环需以几何核验为主。
  - 在 `pipeline/aspire/kuavo_real_bridge.py` 补齐默认只读互锁（`read_only=True`）的 `ROS1KuavoTransport`；新增 `pipeline/aspire/kuavo_real_aspire.py` 与单测 `pipeline/aspire/test_real_aspire.py`，支持将仿真进化出的 `selected_program.py` 不改代码接入真机感知、多初值有界 IK 与安全执行桥。
- **已验证**：
  - 19 段真实 Kuavo 画面 + `Cosmos-Reason2-2B` 定位的端到端离线只读 Dry-Run：`selected_program.py` **`19/19` `program_ok=True`**、**`19/19` 选臂正确**、每段规划 `92–158` 步安全限幅航点，且 **`19/19` 被默认只读互锁拦截（`command_publish_count == 0`）**；Gen-3 `yaw_retry` 程序同样完成真实画面 Dry-Run 验证。
  - 单元测试全部通过（0 skipped）：`test_box_env.py` 3/3、`test_real_bridge.py` 12/12、`test_real_aspire.py` 3/3、`test_camera_mapping.py` 3/3、`test_composite.py` 6/6（合计 **27/27**）；`py_compile` 与 `node --check web/aspire.js` 通过。
- **尚未验证**：
  - 机器人当前关机，尚未做实机头相机手眼标定、实机对齐深度图上的 3D 定位误差复核、ROS1 实机只读订阅接入、强脑手单指标定与人工关卡真机执行；也尚未在 `5090-2` 启动 GR00T 混训。
  - 此前误操作到 `5090-3` 的临时目录 `/data1/kuavo_vla` 已彻底清理且确认零残留进程。

## 2026-12-09 · 基于 19 段「方块入盒」真机清洗数据升级本机双臂 MuJoCo ASPIRE 仿真与闭环

- **真机清洗数据离线分析（`kuravo_bags/clean/20261207-put-foam-block-in-box/`）**：
  - 读取 `清洗清单.json`、`质检与清洗.md` 及全部 19 段 `put the foam block in the box` 清洗 bag（物理左手 10 段 A1–A3/B1–B3/C1–C4，物理右手 9 段 A4–A6/B4–B6/C5–C7，复核通过 17 段、B5/C1 失败），用 Kuavo v45 MuJoCo 模型逐段计算抓握/最高抬升/释放时刻双臂 TCP 正运动学与头角，并抽帧复核失败根因：B5 因右臂抬升偏低（`peakZ=0.352 m`、`relZ=0.334 m`）撞倒/推偏纸盒；C1 因左臂释放偏高偏后（`rel=[0.507, -0.003, 0.500]`）导致方块落到盒后；同时已将 `kuravo_bags/` 加入 `.gitignore` 防止大包误入 git。
- **双臂 MuJoCo 环境与 ASPIRE 闭环改动**：
  - 新增 `pipeline/aspire/kuavo_box_env.py`：固定底座 Kuavo v45 + v49 **左右双手**（14 轴双臂 + 20 轴双灵巧手 + `l/r_grasp_tcp`），中央为可倾倒自由刚体纸盒（`freejoint`），左右摆位点放置橙色泡棉方块；仅通过上游 `ToolRegistry` 暴露公开头部 RGB-D 定位（`"orange foam block"`、`"cardboard box"`）与 `arm="left"|"right"` 运动/手部原语；独立物理验收覆盖同侧臂选择、夹持、越过盒沿、盒内落点、纸盒直立未移位（捕捉 B5）、松手撤离（捕捉 C1）与碰撞检测。
  - 新增 `pipeline/aspire/box_agent_loop.py`：支持 Fix Loop / Evolutionary Search，自动关联 19 段真机清单摘要，输出上游 `RunRecorder` 证据与留出 4 场景关键帧汇总图 `summary-grid.jpg`。
  - 工作台接入：`web/aspire_workspace.py`、`web/server.py`、`web/aspire.js`、`web/index.html` 新增 `box_loop`（「双臂方块入盒智能体闭环」）模式与关键帧拼图接口；新增单测 `pipeline/aspire/test_box_env.py` 并更新 `docs/ASPIRE落地方案.md`。
- **已验证**：
  - 真实 LLM 闭环实测（`runs/aspire/box_loop/kuavo/mujoco/01-foam-box-loop/0000/run-20261209T102717.019740Z-b9dc7a0d`，`workbuddy-ai/deepseek-v4.1-flash`，Fix Loop）：模拟单臂写死 + B5 低抬升 + C1 偏心释放的基线程序在开发 `0/4`（平均进度 `0.2619`）、留出 `0/4`（`0.1758`）；经 1 轮 LLM 诊断修订（`model_r1_1`）后，开发 **`4/4`**（平均进度 `0.9850`），独立留出 **`4/4`**（平均进度 `0.9878`，离桌抬升 21.5–21.7 cm、纸盒倾角 0.00°–0.01°、0 次撞壁、0 自碰撞），并人工复核 `summary-grid.jpg` 确认 4 个左右手留出场景均干净入盒。
  - 单元测试：全量回归 **39/39 通过**（含 `test_box_env.py` 2/2、`test_real_bridge.py`、`test_camera_mapping.py`、`test_composite.py`、`test_haptic.py`）；工作台 `aspire_workspace.runs` / `trace` / `cube_summary_grid(..., mode="box_loop")` 验证正常；`py_compile`、`node --check web/aspire.js` 与 `git diff --check` 通过。
- **尚未验证**：
  - 本次生成策略尚未在真机或真机安全执行桥 ROS1 实时链路上试跑，也尚未做真机灵巧手单指标定与共享训练机 GPU 策略训练。

## 2026-12-09 · 下位机部署 VR 三路相机新拼接布局并验证实机三路预览

- **下位机部署（`<下位机无线地址>`，`~/kuavo_vla/operate/quest_usb_video/`）**：
  - 确认当前无 VR 会话和录制进程运行；原文件备份至 `/home/lab/kuavo_vla/operate/quest_usb_video-bak-20261209-154250`。
  - 经暂存目录原子同步 8 个文件（`composite.py`、`announce.py`、`preview_frame.py`、`test_composite.py`、`session.sh`、`haptic.py`、`haptic_node.py`、`test_haptic.py`，与仓库 `main` SHA-256 逐一核对一致）；未动 `~/kuavo-ros-opensource/` 与原厂控制器。
  - 重启只读预览服务 `kuavo-h12-preview.service`（此前 2026-12-07 已将下位机 `~/kuavo_vla/operate/h12_capture.json` 的 `preview_address` 从 `<下位机无线地址>` 更新为 `<下位机无线地址>`，备份为 `h12_capture.json.bak-20261207-170042`）。
- **已验证**：
  - 下位机 Python 3.8.10 运行 `test_composite.py` + `test_haptic.py` 共 **24/24 通过**，`py_compile` 与 `bash -n session.sh` 通过；系统 Python 3.8 与 `quest_video/env/bin/python` 均可导入新布局（`960×800`），`announce.camera_event(17988, 960, 800)` 正常生成 16 字节 protobuf 载荷。
  - 实机三路 ROS 相机实时预览验证：`kuavo-h12-preview.service` 为 `active`，`GET http://<下位机无线地址>:8765/` 返回 HTTP 200，`GET /frame.jpg` 返回 HTTP 200、`X-Fresh-Cameras: head,right_wrist,left_wrist`，解码尺寸为 **`480×400`**（对应 `960×800` 新布局的 0.5× 等比缩放）。
- **尚未验证**：
  - 尚未在连接下位机 USB 的 Quest 3 上走完整 `session.sh start` / 「进入 VR」并现场核对实机三路画面与手柄震动。

## 2026-12-09 · 方块入盒清洗片段上传 NAS

- NAS 新建 `kuravo_bags/clean/20261207-put-foam-block-in-box/`，放入 19 段第二版清洗 bag（含复核失败的 B5、C1）、`清洗清单.json` 和 `质检与清洗.md`，共 21 个文件。原包目录 `kuravo_bags/demonstration/` 未改动。
- 12-08 经外网入口 `<NAS 外网地址>` 传完 A1–A6 后暂停（约 0.2 MB/s）。今天改走局域网 `<NAS 地址>` 续传，其余 15 个文件约 40 秒传完。脚本先写 `.part` 再改名，NAS 上无残留。
- 21 个文件逐个算 SHA-256，与本地一致；19 段 bag 也与清单中的 `clip_sha256` 一致。LeRobot 数据集未上传。续传脚本在 `runs/demo-clean-2026-12-07/脚本/nas_upload.sh`。

## 2026-12-07 · 按复核结果重新导出方块入盒数据集

- 用户在训练台复核完 19 段第二版片段：B5、C1 失败，其余 17 段成功。按复核重新导出：左手 9 条 2,665 帧（同前），右手 6 条 1,792 帧（去掉 B5；B4、C6 仍因断帧被拒）。两套通过 `inspect_dataset.py`，`kuavo_source.json` 中每条复核均为成功。复核前的版本移到 `~/.Trash/demo-clean-20261207-v2-pre-review/`。
- 这次没有重新回读末帧，清洗片段和导出代码与上一版相同。清洗结果尚未上传 NAS。

## 2026-12-07 · 采集方案加入复位等待规则

- `docs/方块入盒采集方案-2026-12-07.md` 第四节新增「复位等待」：停录前复位的人不进画面；一个 bag 连续录多次时，至少等松手后 3 秒、机械臂抬离并停稳再伸手，手从桌边进、不经过盒口上方。快检增加一条：松手后 3 秒内有复位的手进画面就重录。依据是今天重切时看到的复位时刻。只改了文档，未在现场试行。

## 2026-12-07 · 方块入盒片段重切终点并重新导出

- 第一版切片按松手后固定 1.5 秒截断（C 批 0.4–0.7 秒），多数片段停在手悬在盒口，没有落稳和回撤。逐段看松手后 7 秒的头部画面，把终点改到复位的手越过白板之前、回撤到位后约 1 秒或松手后 5 秒中最早的一个，避开 ≥0.1 秒断帧；保留时长 1.2–5.0 秒，C6 未变。19 段重切，逐条消息哈希一致，共 6,072 帧。
- 复查落点时发现 C1 方块没进盒（落到盒后，复位的人从盒后捡回），在训练台标为失败；A6、C2 确认入盒。
- 训练台：19 段第二版导入 `clean-20261207-v2/`，全部通过质量检查。C3–C7 沿用用户已标的「成功」。C6 重切后与旧 bag 逐字节相同、录制 id 不变，把其元数据里的 `file` 改指新目录（改前备份在会话草稿目录）。旧 18 条录制、旧清洗 bag、旧导入目录和两套旧数据集移到 `~/.Trash/demo-clean-20261207-v1/`。A1、C6 回放索引可生成。
- 重新导出左右手 LeRobot v3（同名）：左 9 条 2,665 帧（去掉 C1），右 7 条 2,026 帧（B4、C6 仍因断帧被拒）。导出只去首部静止段，保留松手后尾段。两套通过 `inspect_dataset.py`，LeRobot 回读每条末帧：头部正立、松手后、方块在盒中。
- 未逐条在训练台播放全部片段，A1–A6、B1–B6、C2 仍待人工复核。未导出 GR00T，未训练。详见 `runs/demo-clean-2026-12-07/质检与清洗.md`。

## 2026-12-07 · 训练台录制与回放页改为左列表、右回放

- `web/index.html`、`web/recordings.js`：录制列表移到左侧并固定，回放在右侧；下载与导入收进顶部折叠栏，没有录制时自动展开。列表项改为显示 bag 文件名、录制时刻、时长和复核结果，按录制日期分组。回放标题旁加「上一条／下一条」和序号，抓取结果与「保存复核」移到标题右侧。头部画面放大为左侧大图，双腕在右侧上下排列，进度条紧贴画面，3D 模型和曲线移到下方。键盘：↑↓ 换录制、空格播放、←→ 逐帧、1／2 记成功／失败并保存。`web/README.md` 同步说明。
- 已在内置浏览器验证：1512×900 下列表与回放并排，头部画面 575×440、腕部 287×216（原先约 200×150）；↓ 两次切到第 3 条、→ 20 次前进到 1.37 秒、空格播放与暂停正常，滚动后列表仍在左侧；1024×768 下改为上下排列，用「上一条／下一条」切换；375 宽手机视图无横向溢出；控制台无报错。
- 未实际按 1／2 键保存复核（避免改动现有复核结果），该路径复用原「保存复核」表单提交，未单独验证。实时机器人页的相机网格未改动，未回归检查。
- 发现训练台里 A1 有两条：`c5a67741…`（任务 `put the foam block in the box`，映射 `swapped_wrists`，20:03 导入）和 `cdfdd178…`（任务为默认的 `pick up the water bottle`，标准映射，21:10 导入），同一个 bag。经用户同意删除后者：训练台没有删除接口，把它的 `.sqlite3` 和 `.replay-v1.json` 从 `datasets/raw-episodes/` 移到废纸篓 `~/.Trash/raw-episodes-duplicate-A1-20261207/`，可放回恢复。之后列表为 31 条，`clean-20261207/` 下 19 条，A1 只剩前者。已导出的左手数据集和清洗清单里出现的同一哈希是 bag 的 SHA-256，不是这条录制，不受影响。

## 2026-12-07 · 方块入盒按主手导出 LeRobot v3

- 由训练台中 19 段清洗片段导出两套数据集：左手 `kuavo-20261207-put-the-foam-block-in-the-box-left-v3`（10 条，2,875 帧），右手 `…-right-v3`（7 条，1,841 帧）。头图旋转 180°，腕相机 `swapped_wrists`，手指组按物理左右互换，任务文本不变。
- B4、C6 因头部断帧在固定 15 Hz 网格上缺少 100 ms 内的对齐帧，被导出器拒绝，未进入右手集。两套均通过 `inspect_dataset.py`；LeRobot 0.4.4 回读抽帧确认头部正立、操作侧腕部和手指变化一致。
- 未导出 GR00T，未划分训练集和评测集，未训练。详见 `runs/demo-clean-2026-12-07/质检与清洗.md`。

## 2026-12-07 · 方块入盒录制质检、清洗与导入

- 离线质检今日 5 个原包（987.9 秒）。三路相机约 15 Hz，两路指令齐全，灵巧手反馈 0–99；173408、174001 各有 3 处、5 处 ≥0.2 秒头部断帧。172514、172539 为试录和调试，未切。画面核对确认腕相机和手指指令仍为左右对调。
- 33 次闭手中 19 次成功入盒，14 次抓空或掉落（174001 占 12 次）。切出 19 段清洗 bag（左手 10、右手 9；完整伸臂 10、近端或重试 9），共 5,708 帧，逐条消息哈希与原包一致。已导入训练台，任务文本 `put the foam block in the box`，映射 `swapped_wrists`，全部通过导入质量检查。报告、清单和切点证据在 `runs/demo-clean-2026-12-07/`。
- 发现的问题：左右手混用同一句任务文本；172630 与后两包头部俯仰相差约 11°，后两包加了棋盘格标尺；画面里常有人。A6、C1、C2 的落点和 B4、C2、C6 的断帧需在训练台回放确认。未标注成功、未导出、未训练。

## 2026-12-07 · 今日 5 个 bag 上传 NAS

- 将下位机 `~/kuavo_vla/bags/demonstration/` 中 12 月 7 日 17:25–17:49 的 5 个 bag（共 3.25 GB）经有线拉取，写入 NAS `kuravo_bags/demonstration/`（Mac 挂载的 `smb://<NAS 地址>/NAS`）。未覆盖已有文件，下位机原件保留。
- 5 个文件的 SHA-256 与下位机原件逐一核对一致，无 `.part` 残留。未做 `check_bag.py`、导入训练台或画面复核，任务内容和成败尚未确认。

## 2026-12-07 · 下位机有线直连改为固定地址

- Mac 的 USB 网卡直插的是下位机备用 USB 网卡 `<USB 网卡>`，不是 `192.168.26.1` 所在的内网网卡。该口原为 DHCP，取不到地址时反复停用，只能间歇用 IPv6 链路本地地址登录。
- 经用户同意，经 Wi‑Fi 登录下位机，将 NetworkManager 连接 `Wired connection 1` 改为固定 `<下位机有线地址>`、不设默认路由，并已写入配置文件。原配置为 `ipv4.method auto`，恢复命令为 `sudo nmcli con mod "Wired connection 1" ipv4.method auto ipv4.addresses ""`。Mac `USB 10/100 LAN` 改为手动 `<Mac 有线地址>/255.255.255.0`。
- 验证：ping 无丢包；`ssh lab@<下位机有线地址>` 带或不带 `-B en5` 都能登录，主机密钥与已登记的下位机一致；经下位机跳转登录上位机成功。下位机默认路由和 `192.168.26.0/24` 内网路由未变。未验证重启后配置是否保持，训练台实时页仍按 `192.168.26.1` 找有线下位机，未改。`machines.md` 已更新。

## 2026-12-07 · 泡棉方块入盒采集方案

- 用项目 `.venv` 离线读取 `datasets/kuavo-20261205-*` 共 9 套导出，统计逐条帧数、双臂关节跨度和手指开合时刻。与入盒直接相关的只有 3 条左手「已握方块入盒」，共 245 帧。完整抓起加入盒仅有右手蓝球 2 条，分别为 13.0 秒和 19.5 秒。非操作手静止指令有 0.00 和 0.17 两种。
- 据此新增《方块入盒采集方案-2026-12-07》：右手从空手抓起方块放入固定纸盒，任务文本 `put the foam block in the box`，五个训练摆位 30 条，两个评测摆位 6 条；开录前先用标记样本核对腕相机和手指通道。
- 仅做离线分析和文档，未连接机器人，未采集、训练或运行评测。摆位间距沿用抓方块清单，L 点离盒较近，可达性需现场确认。

## 2026-12-07 · Quest 3 VR 三路相机改为上主下双腕无遮挡拼接与右手腕 180° 正立（本机头显实测定稿，未同步下位机）

- **背景与渲染约束**：核对 Quest 3 端 `Kuavo_Hand_Track_MR` 的 `QuadHeightResizer.ResizeQuadHeight`，确认 VR 视频面板水平宽度固定、下边缘锚定，高度按 `宽 / (camera_info.width / camera_info.height)` 自动缩放；横向三列拼接在固定宽度下会把整块画面压扁，且拉大面板易造成左右大幅转眼。因此改为“主视角适度缩小 + 下排双腕居中放大并排”的无遮挡两行拼接。
- **代码改动**：
  - `pipeline/operate/quest_usb_video/composite.py`：默认布局改为 `tiled`（`960×800`，16 像素对齐）：上排主视角 `616×462`（居中、4:3、旋转 180°），下排物理左腕（ROS `right_wrist`）与物理右腕（ROS `left_wrist`）各 `384×288`（居中并排、零遮挡，单腕面积比原画中画 `312×234` 增大 51%）；物理右手腕增加 `rotate_180=True`（左右+上下翻转，在显示层与主视角保持同向正立、不改 ROS 话题和录制的 bag）；文字标签加黑边描边；支持通过 `KUAVO_VR_LAYOUT` 在 `tiled`、`tiled_tall`（`960×896`）、`tiled_large_head`（`960×960`）、`side_by_side`（`1552×528`）、`pip`（旧版 `960×720`）间切换。
  - `pipeline/operate/quest_usb_video/announce.py`：改为从 `composite.get_layout()` 读取当前画布宽高写入 `KuavoVrEvents.camera_info`，保证 Quest `QuadHeightResizer` 按真实宽高比渲染无变形。
  - `pipeline/operate/quest_usb_video/preview_frame.py`：H12 预览缩略图改为固定宽度 480 等比缩放（默认输出 `480×400`），避免非 4:3 画布被压扁。
  - `pipeline/operate/quest_usb_video/session.sh` 与 `docs/kuavo-basic/Quest一键启动与录制.md`：更新就绪提示与文档说明。
  - 新增 `pipeline/operate/quest_usb_video/test_composite.py`：覆盖边界、16 像素对齐、4:3 比例、零遮挡、左右腕映射、右手腕 180° 旋转及 `PreviewFrame` 等比缩放。
- **已验证**：
  - 单元测试：`test_composite.py` 6/6、`test_haptic.py`、`test_camera_mapping.py`、`test_real_bridge.py` 全部通过（基于最新 `main` 复测通过）；修改文件均通过 `py_compile`，`session.sh` 通过 `bash -n`，`git diff --check` 无告警。
  - 本机 Quest 3（`<头显序列号>`）USB 实时推流验证：通过 Gnirehtet + WebRTC 循环播放 `datasets/aspire/demonstration_20261202-151737-190199242.bag` 真实抓方块三路帧，头显日志确认收到对应 `CameraInfo` 与视频帧（0 丢包）；用户佩戴 Quest 3 现场对比了 `tiled`、`side_by_side`、`960×896` 与 `960×800`，确认定稿为 `tiled`（`960×800`，主 `616×462` + 双腕 `384×288` + 右手腕 180° 旋转）。测试完成后已清理本机临时推流与 `adb reverse`。
- **尚未验证**：
  - 尚未将本次改动同步部署到下位机 `~/kuavo_vla/operate/quest_usb_video/`；
  - 尚未在真机上电后结合真实 ROS 相机话题、完整 `session.sh start` 流程及 H12 手机 Wi-Fi 预览页联调验证。

## 2026-12-06 · 复核远端 PR #5

- GitHub 无开放 PR。PR #5 已于北京时间 00:13 合入远端 `main`（`59c20b5`），本次仅复核该合并提交。
- 真机接入前需处理两项执行桥问题：离线复现非有限观测时间戳被判为有效；轨迹执行循环逐步发送，但 `control_hz` 没有用于控制发送节拍。USB 震动节点也接受 `KUAVO_HAPTIC_PORT`，会话脚本初始转发和清理却固定使用 18000。
- 复核通过：执行桥、映射和震动的 24 项离线测试；使用一段本地真实抓黄方块 Bag 导入两种手部映射，逐帧核对 165 帧状态和动作，并验证同源哈希、独立索引及导出来源字段；19 个 Python 文件、两个 Shell 脚本和两处 JavaScript 改动的语法检查通过。`git diff --check` 标记了接口文档 3 处 Markdown 硬换行空格。
- 验证边界：H12 补充回归有 8 项通过，另 7 项在本机缺少 ROS／OpenCV 依赖；ASPIRE 抓瓶入口缺少本地上游源码，未运行仿真。未执行正式数据集导出、Quest 端到端验收或真机验证，也未占用训练机显卡。

## 2026-12-06 · 修复 PR #5 离线复核发现的三处问题

- ASPIRE 执行桥拒绝非有限观测时间戳和非有限双臂反馈。轨迹执行按 `control_hz` 在航点之间等待，等待结束后重新校验急停、观测时效和单步限幅；默认只读互锁继续生效。
- Quest 震动的建立、断线重建和停止清理使用同一个下位机本地端口，头显端仍为 18000。会话记录本地端口，停止时等震动进程退出再尝试清理，转发暂时无法清理时保留记录供重试。
- 离线验证通过：Python 3.12 执行桥、导入映射和震动共 31 项测试，Python 3.9 重跑震动 18 项；震动文件通过 Python 3.8 语法检查，USB 会话脚本通过 Bash 语法检查，改动通过 `git diff --check`。使用替身验证无效反馈拦截、等待后触发急停以及自定义端口的启停与重连。
- 未连接或操作机器人、Quest 和训练机。未在 ROS/Quest 真机链路验收。

## 2026-12-05 · 移除本地水瓶试录并恢复抓取的接近过程

- 将 11 月 12 日的两条抓水瓶 bag、本地回放索引及对应四份 LeRobot／GR00T 导出移至 macOS 废纸篓。复查训练台录制、待导入 bag 和数据集列表，水瓶试录均已移除。
- 按六个原包的时间轴复核其余 12 段的任务起点。两条右手抓方块改为 20:21:18 原包的 62.00–80.80 秒、20:26:09 原包的 0.00–15.40 秒。旧切点前新增区间内，右臂单关节最大反馈角度跨度分别约 46°、19°。另恢复绿球、紫球和一条蓝球入盒的接近过程。五条修订 bag 已替换训练台原短切，列表现有 12 条。原 NAS bag 和先前的清洗证据保留。
- 生成四套以 `-reach-v3` 结尾的 LeRobot 数据集，共五条、1,193 帧，其中抓方块两条、510 帧。校验裁剪区间的原始消息载荷和时间戳，逐帧核对 26 维状态、动作及三路解码图像，实测训练台和 LeRobot 回读均通过。首版与修订版不可按独立示教合并计数。
- 《泡棉方块下一轮采集清单》补充了首帧和伸臂途中验收。切点对照图及逐条处置见 `runs/demo-clean-2026-12-05/接近过程复核/`。未训练或运行实机评测。

## 2026-12-05 · 训练台导入清洗 bag 与右手抓方块采集清单

- 本地训练台导入 12 个清洗片段，按文件哈希逐条核对仅有一份，任务和腕相机映射与清单一致。抓起泡棉方块 5 条、持泡棉方块入盒 3 条、蓝球入盒 2 条、抓起绿球与紫球各 1 条。左腕严重遮挡的小黄方块片段已核对未导入。
- 12 条均通过导入质量检查，逐条回读中间帧及三路 640×480 图像。训练台的成功标注仍为待复核。原始 bag 回放使用腕相机映射，此前 LeRobot 导出另含头图转正和手指物理侧校正。
- 新增《泡棉方块下一轮采集清单》，沿用已有右手示教的稳定头姿，规划五个训练点 30 条、两个独立评测点 6 条。本次仅在本地导入和回读，未执行新采集、训练或实机验证。

## 2026-12-05 · 抓方块演示的头部视角与 GR00T 输入复核

- 离线抽查 5 个抓起泡棉方块清洗片段，按至少 20 毫秒间隔读取 `/sensors_data_raw` 的两个头部关节反馈。20:19:57 和 20:21:18 两段的单轴最大角度跨度分别为 6.97°、5.75°，另外三段各轴跨度均不超过 0.13°。这些读数描述片段内实际运动，不能据此还原锁头开关。
- 现有 GR00T 配置读取三路当前图像、26 维双臂双手状态和任务文本，预测 16 步双臂双手动作。头部角度与控制指令未纳入模型。未运行训练或实机验证。

## 2026-12-05 · 通过备用入口复查训练机显卡

- 通过用户提供的备用入口免密连通 RTX 4090 训练机，项目目录和既有 SmolVLA 训练入口可用。备用登录命令已记入 `machines.md`。
- 两次查询显存均已用 16,302 MiB／总计 24,564 MiB，有 11 个计算进程。复查时可用 7,781 MiB，瞬时 GPU 利用率为 0%。显卡仍被占用，按用户指定的空闲条件暂未上传数据、启动训练或运行评测。

## 2026-12-05 · 抓泡棉方块 SmolVLA 短训前检查

- 当前训练机的 SSH 入口两次在密钥认证前断开，绑定本机网卡直连超时。训练台配置使用同一入口，本机没有现成转发。未取得 RTX 4090 的占用信息，未上传数据或启动训练。
- 本机核对抓起泡棉方块数据集的 5 条演示来自 5 个不同原包。留出候选为片段 `20261204-202118_pick_up_foam_block.bag`（93 帧），其余 4 条共 309 帧。尚未落盘拆分、评测或生成 loss 和动作曲线。未连接机器人。

## 2026-12-05 · 按任务导出 LeRobot v3 并复核三路视频和动作

- 排除左腕严重遮挡的小黄方块片段。其余 12 段写入 `datasets/kuavo-20261205-*-v3` 的 5 个单任务数据集，共 1,129 帧，15 Hz。头部导出画面转正，腕部使用 `swapped_wrists`。抽帧发现本批 bag 的左右手指反馈和指令字段与物理左右相反，分别按物理侧互换六维组，手臂采用既有顺序。各数据集的 `meta/kuavo_source.json` 记录源 bag 和映射。
- 解码并比对 3,387 张导出视频帧，校验视频和动作共用的 15 Hz 时间轴，逐帧回查 26 维状态与动作。源腕帧与头帧最大偏差 36.8 毫秒，两路动作指令最大 17.4 毫秒，两路反馈最大 16.4 毫秒。固定帧率重采样有 2 帧沿用相邻输出的头部源图，最大时间网格偏差 61.2 毫秒。
- 5 套数据均通过 `inspect_dataset.py`，用 LeRobot 0.4.4 回读了每段 4 个时刻。逐段抽帧确认校正后的指令与反馈主变化侧一致，`lerobot-dataset-viz` 生成了蓝球放置样例的完整回放。验收清单和回放位于 `runs/demo-clean-2026-12-05/LeRobot导出/`。仅完成离线检查，未训练、未上机。

## 2026-12-05 · NAS 演示录制质检与清洗

- 离线检查 `demonstration/` 的 7 个完整原包，合计 427.7 秒，解码 19,237 张图像。两份 `.bag.part` 的索引起点超出各自文件大小，排除。三路相机全包平均约 15 Hz，最大间隔 302 毫秒。7 个原包均含双臂和手指指令，灵巧手反馈观测范围 0–99。
- 在本机 `runs/demo-clean-2026-12-05/` 交付 13 段共 94.1 秒的裁剪 bag、逐包质检、回放证据、清洗清单和录制建议。排除多任务之间的复位、失败交接、无关等待与破坏动作连续性的断帧。1 段小黄方块因左腕大面积遮挡标为待复核。映射使用 `swapped_wrists`，保留原始图像与话题。
- 核对 225,417 条裁剪消息的原始载荷和时间戳哈希，13 段均通过项目导入器及 26 维状态／动作的 15 Hz 重采样预检。未运行完整 LeRobot／GR00T 导出、训练或实机验证。NAS 原文件未改动。

## 2026-12-05 · 同步远端主分支

- 本地切换到 `main`，从 `6fce33e` 快进到 `b49f598`（8 个提交）。原 Quest 分支的两个本地提交已保留，原未提交的工作记录与远端现有条目逐字一致。本机继续忽略 `kuavo/`。
- 验证本地提交与 `origin/main` 一致。同步范围内的 Python 3.8、Shell、JavaScript（含预览页内联脚本）语法及 JSON 格式检查通过。提交差异检查仅报告审查文档中的两处 Markdown 硬换行。
- 未运行联调测试、未部署，也未连接实机或训练服务器。

## 2026-12-03 · Quest 侧震动桥 APK 与接口文档入库

- 将 Quest APK 侧的必要改动放入 `pipeline/operate/quest_usb_video/quest_apk/`：`haptic_bridge.c`（TCP 18000 → `ovrp_SetControllerVibration`）、NDK 构建文件、`patch_apk.sh`、`haptic_send.py`、已编译的 `libs/arm64-v8a/libhapticbridge.so`，以及 `proto/` 下的 Quest 侧 schema。
- 新增接口文档 [`docs/kuavo-basic/Quest手柄震动接口.md`](docs/kuavo-basic/Quest手柄震动接口.md) 和构建部署文档 [`docs/kuavo-basic/Quest手柄震动APK.md`](docs/kuavo-basic/Quest手柄震动APK.md)；`docs/kuavo-basic/README.md` 与《Quest一键启动与录制》已加入入口。
- 修改版 APK 只动 `AndroidManifest.xml` 的 `VIBRATE` 权限、`UnityPlayerActivity.onCreate()` 的 `System.loadLibrary("hapticbridge")` 和 `lib/arm64-v8a/libhapticbridge.so`；`libil2cpp.so`、`global-metadata.dat` 与原有 UDP/WebRTC 链路保持原样。
- 已在 Quest 3 `<头显序列号>` 安装并启动验证：设备 APK SHA-256 `b50353e79ecca387992f80532c89d9d75c82a98f0547f5e0154e674e625ce893`；日志出现 `JNI_OnLoad`、`haptic TCP server listening on 127.0.0.1:18000`、`OVRPlugin vibration API resolved`；`adb -d forward tcp:18000 tcp:18000` 已建立。
- `session.sh` 现有的 `haptic_port=18000`、`adb forward` 和 `haptic_node.py` 后台启动逻辑与本接口一致；机器人侧继续使用 `haptic.py`/`haptic_node.py`，不改协议。

## 2026-12-03 · 灵巧手接触触发 Quest 手柄震动（已部署下位机，未在头显上验收）

- 按用户提供的修改版 MR App 接口（头显 `127.0.0.1:18000` TCP，20 字节 `KHPT` 帧，连续模式 250 ms 看门狗），新增 `pipeline/operate/quest_usb_video/haptic.py`。其中包括帧打包、单连接 TCP 客户端（断线节流重连，连续失败时重建 `adb forward`）、按手指的接触判定、震动策略和左右路由；脉冲模式在服务端同步阻塞，所以不使用。
- 新增只读 ROS 节点 `haptic_node.py`：订阅 `/dexhand/state`、`/control_robot_hand_position` 和 `/kuavo_vla/arm_capture_mode`（裸手跟随时不震动），每 30 ms 一拍，SIGTERM 时先发停止帧再退出。该节点不发布任何话题，不让机器人运动。
- `session.sh` 的 USB 启动流程新增 `adb forward tcp:18000` 和后台 `haptic` 进程（失败只告警，不影响视频）；停止流程先停 `haptic`，再移除 forward。`KUAVO_HAPTIC=0` 可关闭。
- 新增 `replay_haptic.py`，用于 Bag 离线回放；`docs/kuavo-basic/Quest一键启动与录制.md` 补充了说明。
- **已验证（纯离线）**：
  - `test_haptic.py` 15/15 在 Python 3.14 和 3.8 下都通过，覆盖帧布局与截断、实测数值的接触判定与滞回、合到底不误报、开头强震、保持、单手松开、全松停止、断流停止、裸手禁用，以及用假 Quest 服务端测试心跳序号、关闭时发停止帧、断线重连和不可达时节流。
  - `haptic_node.py` 在 Python 3.8 下 `py_compile` 通过，`session.sh` 通过 `bash -n`。
  - 12-02 叠方块 Bag 回放：只有右手柄有接触，共 4 段，分别是 12.09–12.27、15.48–17.82、18.00–18.87、27.39–68.79 s，与已记录的三次尝试和松手时间（约 69.8 s）对得上。第 1 次尝试（记作抓空）时，食指停在 58，与指令相差 32，effort 约 400，判为接触；是碰到方块还是被拇指挡住，单看数据无法区分。
  - 11-12 抓水瓶 Bag 回放：没有接触。手指都合到 99，effort 回落到 0，与该段未确认抓到瓶子的记录一致。
- **同步下位机（21:39）**：
  - 从 Linux 工作站用 `ssh -B eno1` 连接下位机（这台机器没有 `en0`）。同步前确认：下位机的 `session.sh` 与仓库修改前版本（HEAD）的 SHA-256 一致，没有 VR 相关进程在运行，18000 端口空闲，没有接 Quest。
  - 原文件备份为 `~/kuavo_vla/operate/quest_usb_video/session.sh.bak-20261203-213904`。把 `haptic.py`、`haptic_node.py`、`session.sh`、`test_haptic.py` 经暂存目录原子替换后，与本地 SHA-256 一致。没有重启任何服务，也没有改动 `~/kuavo-ros-opensource/`。
  - 下位机 Python 3.8.10 上 `test_haptic.py` 15/15 通过，`bash -n session.sh` 通过。在 ROS 环境中能导入 `kuavo_msgs/robotHandPosition`（`uint8[]` 的左右手字段）。
  - 节点空跑 6 秒（当时运动控制器未启动，`/dexhand/state` 没有发布者）：`rosnode info` 显示只发布 `/rosout`，订阅了三个预期话题；连不上 18000 时只记录日志；收到 SIGTERM 后 1 秒内退出，节点也已注销。
- **尚未验证**：
  - 通过 `quest_session.sh start-vr --usb` 走完整启停流程（forward 的建立与移除、后台进程管理），以及控制器运行时 `/dexhand/state` 的实时输入；
  - 修改版 APK 的 H1–H7 验收，以及接口文档中幅度 0 对单手柄的实际效果（是只停这一个手柄还是两个都停）；
  - 现场确认左右路由；吊架人工关卡下实抓时的震动时延和体感；下位机 18000 端口是否被占用。

## 2026-12-03 · 离线完成灵巧手左右通道治理、6↔10 关节映射与 ASPIRE 真机安全执行桥

- **历史与最新 Bag 通道核对（纯离线）**：
  - 复核 `datasets/aspire/` 两份真实 Bag（2026-11-12 抓水瓶与 2026-12-02 叠方块）及 `pipeline/operate/kuavo_quest_head/capture_ik.py` 第 51–52 行左右手指令互换补丁，确认该机在 11-12 与 12-02 两个时期均存在物理左右腕相机互换（`swapped_wrists`）与灵巧手通道左右互换（`swapped_hands`：`/dexhand/state[0:6]` 与 `left_hand_position` 对应物理右手，`[6:12]` 与 `right_hand_position` 对应物理左手，而双臂关节 `[12:19]` / `[19:26]` 未互换）。
- **可追溯 `hand_profile`（不改动原始 Bag 与 ROS 话题）**：
  - 在 `pipeline/convert/bag_episode.py`、`web/episodes.py`、`pipeline/convert/export_dataset.py`、`web/server.py`、`web/index.html`、`web/recordings.js` 全链路新增 `hand_profile`（`standard` / `swapped_hands`）与 `hand_mapping`；与 `camera_profile` 一并版本化索引键（不静默复用旧索引），历史无标记索引保持默认 `standard`，导出元数据写入 `meta/kuavo_source.json`。
- **强脑手 6 路 ↔ v49 仿真 10 关节双向映射**：
  - 新增 `pipeline/aspire/qiangnao_mapping.py`（标明 `calibrated_on_hardware=False`），提供 6 路 `[thumb, thumb_aux, index, middle, ring, pinky]`（0–100）与 v49 仿真 10 关节的双向映射、ASPIRE 归一化开合预设（`cube_grasp` / `bag_tripod`）及物理/ROS 通道互转，并已接入 `pipeline/aspire/kuavo_cube_env.py` 驱动 MuJoCo 仿真手。
- **ASPIRE Kuavo 真机安全执行桥（离线替身版）**：
  - 新增 `pipeline/aspire/kuavo_real_bridge.py` 与 `pipeline/aspire/test_real_bridge.py`：默认 `allow_physical_motion=False` 硬件运动互锁（只读查询放行、运动下发前直接拦截），集成关节/灵巧手/电机故障码/头部 RGB-D 观测时效与跨流同步检查、多步轨迹中途过期即中止并丢弃剩余航点（覆盖审查意见 06）、急停回调拦截、14 轴关节限幅、单步最大 `0.05 rad` 跳变限速及 `swapped_hands` 物理路由。同步更新[ASPIRE 落地方案](docs/ASPIRE落地方案.md)。
- **已验证（纯离线，未操作实机）**：
  - `python3 -m unittest pipeline/convert/test_camera_mapping.py pipeline/aspire/test_real_bridge.py` **9/9 全部通过**，覆盖 `swapped_hands` 导入/版本化索引/导出元数据、6↔10 往返映射、默认只读互锁、过期/不同步/电机故障/急停拦截、多步轨迹中途断流中止、单步限速与 `swapped_hands` 路由；`py_compile` 与 `node --check` 全部通过。
  - 在临时目录用 `camera_profile="swapped_wrists", hand_profile="swapped_hands"` 导入真实 12-02 叠方块 Bag（1217 帧）：复核第 469 帧（物理右手捏持黄色方块）中物理左手 `[7:13]` 全 `0.0`、物理右手 `[20:26]` 为 `[0.83, 0.99, 0.58, 0.53, 0.99, 0.99]`，与物理右臂及画面完全一致。
  - 接入 6 路强脑手映射后重跑本机 MuJoCo 小方块叠放 5 场景（使用上一轮 LLM 生成的 `selected_program.py`）：开发 `2/2`（平均进度 `0.9836`）、留出 `3/3`（平均进度 `0.9814`）全部通过。
- **尚未验证（需机器开机并在场确认）**：
  - 真机单指低幅标定（实测 0–100 对应实际手指弯曲角与开口毫米数，以把 `calibrated_on_hardware` 升级为实测标定值）；
  - ROS1 实机传输层接入及吊架人工关卡空跑/实抓验收。

## 2026-12-03 · 分析 NAS 最新小方块叠放 Bag 并跑通本机 MuJoCo ASPIRE 智能体闭环

- **NAS 最新 Bag 离线分析（`demonstration_20261202-151737-190199242.bag`）**：
  - 从 NAS 下载至 `datasets/aspire/`（275.23 MiB，SHA-256 `33f7383ee98e4c7af22f57e59fe8c6cd700e29ebd6b3e7cbe60684ffe90ed358`），输出完整统计、1 Hz 正运动学轨迹与三路抽帧图至 `runs/aspire/cube-bag-analysis/`。
  - 连续性检查通过：总时长 82.479 秒、1217 个对齐帧（17 帧因相机瞬时抖动丢弃），81,728 条 `/sensor_data_motor/motor_error_code` 全程 0 故障；无深度、`CameraInfo` 与 `/tf`。
  - 动作分段与几何特征：纸箱桌面摆放蓝、红、黄、绿四个约 5 cm 小方块，由物理右臂完成「尝试 1 抓空（11.6–12.8 s）→ 尝试 2 滑落（15.1–19.6 s）→ 尝试 3 拇指对掌+食中指成功捏起黄色方块（26.9–36.0 s，`r_palm z ≈ 0.285 → 0.38 m`）→ 左移约 10–13 cm 并在人工微调红色底座方块后对准下降（40.5–67.5 s，`r_palm z ≈ 0.318 m`）→ 松手撤离稳叠（69.8–77.4 s）」。
  - **关键发现**：除物理左右腕相机互换（`swapped_wrists` 已验证与画面一致）外，该 Bag 中 `/dexhand/state[0:6]`（`l_thumb..l_pinky`）与 `left_hand_position` 实际对应闭合抓方块的**物理右手**，`[6:12]` 与 `right_hand_position` 对应**物理左手**（与 `/sensors_data_raw` 右臂 `[19:26]` 跨左右不一致），后续训练与真机部署须核对并显式处理。
- **搭建本机 MuJoCo 小方块抓叠环境与 ASPIRE 智能体闭环**：
  - 新增 `pipeline/aspire/kuavo_cube_env.py`：基于 Kuavo v45 固定底座 + v49 右手（7 轴右臂 + 10 轴手指 + `r_grasp_tcp`），搭建 4 色 5.2 cm 自由刚体方块桌面场景（2 个开发场景 + 3 个留出场景），并接入上游 `NVlabs/ASPIRE`（`fa00f0e`）的 `ToolRegistry` 与 `ProgramExecutor` 沙箱，仅暴露头部 RGB-D 公开定位与位姿/手部运动原语，不泄露仿真真值。
  - 新增 `pipeline/aspire/cube_agent_loop.py`：实现基于真实 LLM 诊断与修订的完整 Python 策略代码 Fix Loop / Evolutionary Search，自动输出上游 `RunRecorder` 归档与 5 场景前后对比汇总图（`summary-grid.jpg`），并接入本地训练台 `web/aspire_workspace.py`、`web/server.py`、`web/aspire.js`、`web/index.html`（模式 `cube_loop`）。同步更新[ASPIRE 落地方案](docs/ASPIRE落地方案.md)。
- **已验证**：
  - 本地 Python 3.12 + Mesa CPU EGL 实测头部纯 RGB-D 定位误差 2.3–6.7 mm（5 场景黄/红方块）。
  - 调用本机密钥环配置模型（`workbuddy-ai/deepseek-v4.1-flash`）跑通完整 Fix Loop（归档 `runs/aspire/cube_loop/kuavo/mujoco/00-cube-stack-loop/0000/run-20261202T161322.439995Z-d57b0e2b`，总耗时 140.8 秒）：基线程序开发 `0/2`（进度 0.132）、留出 `0/3`（进度 0.115）；智能体经 1 轮诊断修订后的控制程序通过**开发 `2/2`（进度 0.984）与独立留出 `3/3`（进度 0.981）**，5 场景抬升 12.45–13.30 cm、叠高 5.15–5.17 cm、水平偏移 0.51–1.21 cm，0.8 秒保持全程黄红接触、手完全撤离、0 碰桌、0 自碰撞、0 IK 失败，并已肉眼核验 5 场景汇总关键帧图。
  - `py_compile`、`node --check web/aspire.js`、工作台 `aspire_workspace.catalog/trace/cube_summary_grid` 与密钥防泄露扫描均通过。
- **尚未验证**：
  - 未启动本地网页服务用浏览器实点「小方块叠放智能体闭环」按钮及 Evolutionary Search 多候选模式；
  - 尚未在真机核对灵巧手左右通道互换的硬件接线/驱动根因、仿真 10 关节与真机 6 路指令映射，也未在真机或 Isaac Sim 执行小方块抓叠任务。

## 2026-12-02 · 修复全链路审查意见（01/02/03/05/07/08，按要求跳过 04/06/09）

- 依据[独立审查文档](docs/全链路审查意见-2026-12-02.md)完成 6 项修复（按用户指定不改动 04、06、09）：
  - **01（长按 D 与原厂短按门控）**：在 `pipeline/operate/h12/listener.py` 中将 `ESTOP_HOLD_NS` 提高至 `1.05s`（严格高于原厂 `1.0s` 短按阈值），并限定仅在 `factory == "stance"`、`route_approved == True` 且拨杆位于已核验无冲突的 `E中 F左 (1002, 282)` 或 `E左 F中 (282, 1002)` 时触发；持键换挡、未知／非站立状态、禁用档位及 `C+D` 任意先后顺序均立即取消项目判定，保留原厂 `C+D` 停控。同步收窄 `pipeline/operate/h12/preview.html` 教程与 `dispatch.py` 提示，去掉任意拨杆及行走态承诺。
  - **02（H12 无帧断流防护）**：在 `DLongPressToggle.feed()` 中统一加入 `250ms` 无帧间隔、时间戳回退、`SBUS!=1` 与 `link_epoch` 变化复位；断流恢复后持键及首次松手均不触发切换或误解除，跨越断流保留 `estop` 锁文件，必须先观测到有效全松帧才接受下一次长按。
  - **03（急停请求与反馈确认分离）**：在 `pipeline/operate/h12/listener.py` 中新增结构化 `estop_status`（`idle` / `requested` / `confirmed` / `failed`）与 `run_estop_confirmation()`：触发时先建锁并仅报 `estop-requested`（已禁止新接管、待确认）；后台校验 MPC 时效、捕获所有发布／停止服务异常，并轮询 `/ik_ros_uni/capture_hold_status`（或无 VR 时的 `/humanoid/mpc/arm_control_mode`）、`/sensors_data_raw` 双臂／双腿关节速度及 `/humanoid_get_current_gait_name == "stance"`，全部通过后才转 `confirmed`；任何失败或超时均转 `failed` 并保持锁定。H12 `preview.html`、Quest `sender.py` 叠加文字和本地 `tone()` 统一消费该状态。
  - **05（NAS 安全同名策略）**：修改 `pipeline/operate/h12/nas_upload.py` 的 Python `smbprotocol` 与 CLI `smbclient` 两条路径，移除改名前的 `remove`/`del` 目标文件逻辑，统一改为“拒绝覆盖同名归档、永不删除旧归档”；改名异常时先核对远端状态再报错，仅清理 `.part`。同时在 `NasUploader` 重试入队／失败时清除 `done` 标记，并在 `preview.html` 优先渲染 `errors`，避免重试失败仍显示「已传 NAS」。
  - **07（可追溯物理腕相机映射）**：在 `pipeline/convert/bag_episode.py` 新增 `CAMERA_PROFILES`（`standard` 与 `swapped_wrists`），不改动原始 ROS 话题与 `.bag`；`web/episodes.py` 保留 `bag_sha256` 并将非标准映射索引键版本化（避免静默复用旧索引），历史无标记索引兼容默认 `standard`；`web/replay_diagnostics.py` 改用 `bag_sha256` 校验原包；`pipeline/convert/export_dataset.py`、`web/server.py`、`web/index.html`、`web/recordings.js` 全链路透传并落盘 `camera_profile` 与 `camera_topics` 至 `meta/kuavo_source.json`。
  - **08（Bag 列表自动刷新与并发保护）**：在 `pipeline/operate/h12/preview.html` 中同时跟踪 `state.bag` 与 `state.record`（`shouldRefreshBags`），同一路径由 `录制中`/`启动或保存中` 转为 `已保存`/`已落盘待检查`/`数据检查失败`/`录制中断` 时自动刷新列表；增加 `bagLoadSeq` 与 `nasStateSeq` 单调序号防迟到旧响应覆盖，并保留其他已勾选 Bag 与进行中的 NAS 上传进度。
- 已验证：
  - 本地 `py_compile`、`node --check`、密钥扫描均通过；新增 `pipeline/convert/test_camera_mapping.py`（2/2 通过，验证 `standard` 与 `swapped_wrists` 共存、原包 SHA-256 一致、旧索引不静默复用、历史索引兼容与导出元数据追溯）。
  - 同步 6 个下位机文件并仅重启 `kuavo-h12-capture.service` 与 `kuavo-h12-preview.service`（均 `active`，`/status` 返回 `estop_status`）；在下位机 Python 3.8 + ROS Noetic 环境运行 `test_capture.py` **15/15 全部通过**（覆盖 01 按键/换挡/`C+D` 边界、02 断流恢复双向状态、03 五类反馈场景、05 双路径故障注入、08 自动刷新与选择保留）。
  - 在真实 NAS 独立临时目录 `_verify_05` 完成非破坏性探针：首次上传校验一致，不同内容同名上传被拒绝且原件字节完整未改，测试目录已清理。
- 尚未验证：
  - 现场人工关卡下实按长按 `D` 触发／确认／解除急刹，以及 Quest 头显内实眼复核急停提示状态；
  - 在 H12 浏览器端录制一条真实 Bag 现场观察保存后列表自动出现，并勾选上传真实大体积 Bag；
  - 用带真实左右标记的实机 Bag 端到端走一遍 `swapped_wrists` 导入、网页回放与 LeRobot／GR00T 正式导出。

## 2026-12-02 · 整理独立代码审查意见

- 将全链路审查的 6 项 P1 和 3 项 P2 写入[独立审查文档](docs/全链路审查意见-2026-12-02.md)，逐项补充触发条件、影响、证据、修复方向和验收标准。
- 核对九项意见、源文件引用和 Markdown 链接。文档沿用上一轮的静态审查和离线验证结果，本次未重跑功能测试或操作设备。

## 2026-12-02 · 全链路代码审查与离线复核

- 对照计划书审查当前工作树、`main` 的 `580d771` 和 H12 联调分支 `61f41f1`，覆盖原厂控制与 Quest／H12、录制及 NAS、Bag 导入与转换、训练调度、ASPIRE 仿真及真机部署参考。联调分支已包含 NAS 实现，`main` 尚未合并；三个 ASPIRE 抓瓶脚本目前仅存在于工作树。
- 优先问题：项目长按 D 与部分原厂短按动作重叠，完全断流后恢复首帧持键可能被当作连续长按，页面仅凭锁文件宣称全机刹停。H12 预览端口的删包、清空回收站及上传无服务端鉴权；SMB 写入通过删旧副本再改名完成，改名失败会丢失旧归档。部署参考的 VLA 输入未检查时效。12 月 2 日记录的物理腕相机互换目前只纠正 H12／Quest 显示。训练任务在服务端未串行。
- 在临时目录完成 Python、Shell、JS、内联脚本及 JSON 语法检查。H12 现有套件中 10 项在替身 ROS 消息和隔离 HTTP 下通过，真正的 `rosbag` 恢复测试未跑。用合成时间戳确认断流首帧误判，用替身 SMB 确认改名失败会移除旧副本，用替身进程确认两种训练模板可同时进入运行。
- 一段本地真实 Bag 重新导入通过，得到 1082 个对齐帧；复核 15 Hz 重采样、三路解码和 26 维状态及动作。训练台本机 HTTP、模拟训练自检、ASPIRE 追踪与 MP4 分段读取通过。MuJoCo RGB-D 抓瓶复跑 1 个开发和 4 个留出瓶位全通过，Isaac 输入打包与 OpenUSD CPU 预检通过，共 17 个活动关节、42 个网格和 5 个场景。
- 本轮未访问实机、训练服务器或实际 NAS，未运行运动、真实训练、LeRobot／GR00T 完整写出、Isaac PhysX 或真机推理。11 月 30 日 H12 无 Mac 采集与断流锁臂、12 月 2 日小样本 SMB 上传均引用既有现场记录。仅追加本次审查记录。

## 2026-12-02 · 统一 H12 与 Quest 三路视频正立合成（修正左右腕显示位置、标签及 VR 整帧预旋转）

- 下位机抓帧实拍确认：本机头部相机倒装 180°，且 `/right_wrist_camera` 实际对应物理左手、`/left_wrist_camera` 实际对应物理右手；同时 Quest MR App 渲染端会将收到的 WebRTC 整张画布旋转 180°（导致此前单独挪动小窗坐标后，Quest 内小窗画面与文字仍倒立）。
- 在 `pipeline/operate/quest_usb_video/composite.py` 中统一改为按正立人眼视角合成整张 960×720 画布（`CAMERA_SPECS`）：头部旋转 180° 标 `head`，左下角 `(40, 477)` 显示 `/right_wrist_camera` 并标 `left_wrist`，右下角 `(608, 477)` 显示 `/left_wrist_camera` 并标 `right_wrist`（原始 ROS 话题与 bag 录制不做任何改动）。
- `pipeline/operate/quest_usb_video/sender.py` 在正立画布上叠加顶部状态文字并共享给 `preview_frame.py`（H12 页面直接复用正立帧，省去二次合成）后，再对发往 Quest WebRTC 的整帧做 `cv2.rotate(canvas, cv2.ROTATE_180)`，抵消 Quest MR App 的 180° 渲染翻转，使 Quest 与 H12 两端的主视角、左下/右下双腕画面、标签和状态条全部正立一致。
- 同步部署下位机并重启 `kuavo-h12-preview.service`：抓取实机 `/frame.jpg` 核验主视角正立、左下 `left_wrist`（物理左手）、右下 `right_wrist`（物理右手）全部正确，`test_capture.py` 11/11 通过。
- 尚未验证：下次进入 Quest USB VR 时在头显内实眼复核整帧预旋转后的显示效果。

## 2026-12-02 · Kuavo 采集状态页面新增 Bag 选择上传 NAS（SMB）功能

- 新增 `pipeline/operate/h12/nas_upload.py` 与脱敏示例 `pipeline/operate/h12/h12_nas.example.json`，并在 `.gitignore` 增加 `*.local.json`（真实 NAS 地址、账号与密码仅保存在下位机本地 `0600` 私有文件 `~/kuavo_vla/operate/h12_nas.local.json`，不入代码、不进 git、不写入日志与 API 响应）。
- 上传引擎采用单线程后台队列（不阻塞 H12 相机预览与机器人控制）：优先使用 Python `smbprotocol`（兼容非标准 SMB 端口，按 `<remote_dir>/<task>/` 自动建目录、1 MiB 分块写入 `.part` 实时汇报百分比、核对远端字节数后原子重命名为 `.bag`），缺失时自动回退至 `smbclient -A <0600 authfile>`；严格复用 `resolve_bag_path` 拦截路径遍历、符号链接与 `.bag.active`／正在录制文件。
- 扩展 `pipeline/operate/h12/preview.py`（`GET /bags` 附带 `nas` 状态，新增 `GET /bags/upload-status` 与 `POST /bags/upload`）及 `pipeline/operate/h12/preview.html`（全 ES5 兼容，`node --check` 通过；「Bag 录制管理」新增复选框多选、全选、批量「上传所选到 NAS」、单条「上传 NAS」、实时进度条与已上传标签）。
- 在下位机以 `lab` 用户安装 `smbprotocol==1.15.0`（`--user`，未改动系统库与机器人代码），写入 `0600` 本地配置并同步部署，重启 `kuavo-h12-preview.service` 后实测：
  - `GET /bags/upload-status` 返回 `configured=true`、`target="NAS/kuravo_bags"`；
  - 真实端到端探针调用 `upload_file_to_nas()` 上传 4,864 字节样例至 NAS 子目录并校验大小后清理通过；
  - 下位机 `test_capture.py` **11/11 全部通过**（含新增 `test_nas_upload_queue_and_security`，验证未配置拦截、路径遍历拦截、排队上传与错误信息密码脱敏）。
- 尚未验证：在 H12 浏览器端人工勾选并上传一段真实大体积 `.bag` 至 NAS 的完整耗时与界面体验。

## 2026-11-30 · 升级长按 D 为全机受控急刹（锁臂 + 中断手臂轨迹 + 双腿零速回 stance）并写入页面教程

- 核实下位机原生接口与 `kuavo_humanoid_sdk` `stance()` 实现：`/cmd_vel`（`geometry_msgs/Twist`）、`/humanoid_switch_gait_by_name`（`kuavo_msgs/switchGaitByName`）、`/humanoid_stop_single_step_control`（`std_srvs/Empty`）、`/interrupt_arm_traj` 及 `/bezier`、`/cubic_spline` 停止轨迹服务（`std_srvs/Trigger`）。
- 升级 `pipeline/operate/h12/listener.py`：长按 `D`（≥ 0.7s）触发快速急停且 `mpc` 活跃时，除写入 `estop` 文件 50ms 内锁死双臂外，后台异步线程立即连发零速 `/cmd_vel = 0` + 请求步态 `"stance"` + 取消单步与预设手臂轨迹；锁定期间持续压零速（非 `stance` 时补发 `"stance"`），不卸力、不干扰原厂 `C+D` 停控；再次单独长按 `D`（≥ 0.7s）解除并停止发送，双臂保持锁定、双腿保持站立。
- 同步更新 `pipeline/operate/h12/preview.html`：升级顶部急停红条并在「傻瓜式录制教程」中完整补充全机快速急停与三级安全防护说明（`node --check` 通过）。
- 同步部署下位机并仅重启 `kuavo-h12-capture.service` 与 `kuavo-h12-preview.service`：三个服务均 `active`，`/status` 返回 `route_approved=true`、`eligible=true`、`estop=false`，下位机 `test_capture.py` **10/10 通过**。
- 尚未验证：现场实按长按 `D` 触发/解除全机急刹（站立态、VR 跟随态，以及若需验证的行走低速急刹）、以及 `QUEST_CAMERA_LAYOUT` 头显内两手画中画位置与左右顺序。

## 2026-11-30 · 实现 H12 单独长按 D 快速急停锁定与再长按 D 解除

- 按现场需求，在不改动原厂 `~/kuavo-ros-opensource/` 代码的前提下，在项目层实现“任意拨杆单独长按 `D`（≥ 0.7s）快速急停锁定、再次单独长按 `D` 解除”：
  - `pipeline/operate/h12/listener.py` 新增 `DLongPressToggle`（必须从全松进入、仅 `D` 按下达到 0.7s 瞬间立即触发且防连发；若同时按下 `C` 等其他面键则取消判定，不影响原厂 `C+D` 停控，触发时清空短按缓存避免松手误触保存/退 VR），通过独立锁文件 `~/kuavo_vla/.h12-capture/estop` 切换状态，触发播三低音、解除播上行两音。
  - `pipeline/operate/kuavo_quest_head/capture_link.py` 检查 `estop` 文件，进入急停后 50ms 内撤销跟随并原地锁臂（机器人保持站立不卸力）；解除后双臂仍保持 `hold` 锁定，须人工重按 `X+A` 或双手 OK 接管。
  - `pipeline/operate/h12/dispatch.py` 在 `estop` 存在时拦截 `start-vr` / `record-start`，仍允许 `stop-vr` / `record-stop`。
  - `pipeline/operate/h12/preview.html` 顶部新增红色急停锁定横幅并在「傻瓜式录制教程」补充说明；`pipeline/operate/quest_usb_video/sender.py` 在头显顶部状态条叠加 `ESTOP LOCKED (HOLD D)`。
- 同步部署下位机并仅重启 `kuavo-h12-capture.service` 与 `kuavo-h12-preview.service`，三个服务均 `active`，`/status` 返回 `"estop": false`，下位机 `test_capture.py` **10/10 全部通过**（含新增 `test_d_long_press_estop_toggle` 与 `CaptureLink` 的 `estop` 回归）。
- 尚未验证：现场实按 H12 长按 `D` 触发/解除急停（含 VR 跟随中锁臂与解除后不自动跟随）、以及新 `QUEST_CAMERA_LAYOUT` 头显内两手位置与左右顺序。

## 2026-11-30 · Quest 腕部画中画布局调整及 H12 页面新增教程与 Bag 管理

- 完成三项现场易用性改造并同步部署下位机（未改动原厂服务与机器人控制节点）：
  1. Quest 腕部视角改至左下/右下：在 `pipeline/operate/quest_usb_video/composite.py` 新增 `QUEST_CAMERA_LAYOUT`（将双腕小窗由画布底部 `y=477` 调整至顶部 `y=56` 以抵消 Quest MR App 上下翻转），`sender.py` 使用该布局；H12 预览仍使用原 `CAMERA_LAYOUT` 保持左下/右下。下一次进入 VR 需现场复核头显内左右手位置。
  2. H12 页面新增「傻瓜式录制教程」折叠卡片（`pipeline/operate/h12/preview.html`，全 ES5 兼容，`node --check` 通过），覆盖准备/站立、进 VR、开录、保存、退 VR、停控及三条安全铁律。
  3. H12 页面新增「Bag 录制管理」：在 `pipeline/operate/h12/preview.py` 新增 `GET /bags`、`POST /bags/delete`（严格限制 `bags/<task>/*.bag` 两级普通文件，禁止删 `.bag.active` 和当前录制文件，软删移入 `bags/.trash/` 防误删）与 `POST /bags/empty-trash`；仍拒绝一切机器人控制接口。
- 重启 `kuavo-h12-preview.service` 后实测：`GET /bags` 正常列出 8 个已录制 bag，`GET /frame.jpg` 返回 HTTP 200（23.7 KB），下位机 `test_capture.py` 9/9 通过（含新增路径遍历、`.bag.active` 拦截、软删与清空回收站测试）。
- 尚未验证：新 `QUEST_CAMERA_LAYOUT` 在 Quest 头显内的实际位置与左右顺序、H12 页面实机点击删除与教程展开效果。

## 2026-11-30 · H12 预览负载采样与 Quest／H12 断流锁臂实机验收通过

- 音频双回退修复部署与验证：在 `pipeline/operate/h12/listener.py` 的 `tone()` 中按 `[device, "plughw:CARD=Device,DEV=0", "default"]` 依次回退，同步下位机并重启 `kuavo-h12-capture.service` 后零 `aplay` 报错，`test_capture.py` 9/9 通过。
- 预览负载采样（`~/kuavo_vla/h12_benchmarks/20261130-201211/`，同站立姿态各 60 秒只读对比）：
  - `preview-on`（H12 实机全程拉三路 JPEG，结束时 `requested_age=0.13s`）：MPC `463.27 Hz`（27,826 条，最大间隔 `25.3 ms`），控制器超时日志 `0` 条，CPU 忙碌率 `40.5%`。
  - `preview-off`（停止预览服务）：MPC `448.35 Hz`（26,928 条，最大间隔 `13.9 ms`），控制器超时日志 `0` 条，CPU 忙碌率 `42.0%`。结论：机上预览编码不构成控制负载瓶颈，无需迁往上位机或降级。
- 故障断流锁臂实机演练（吊架保护下，同一 VR 会话完成）：
  - `20:22:02` `E中F左 + B` 进入项目 USB VR（`20:22:36` 连通，USB WebRTC RTT `2–27 ms`），按 `X+A` 接管双臂。
  - **Quest USB 拔线（2A）**：`20:24:04` 拔线后 `VR就绪=False`，双臂原地锁定无异常运动；`20:24:28` 插回后骨骼与手柄自动恢复（`VR就绪=True`），重连后不自动跟随，按 `X+A` 人工重新接管正常。实测边界：物理拔掉 USB 会销毁 ADB reverse / Gnirehtet 视频隧道，插回后头显端视频定格不自动重建，需退出并重进 VR 重建视频。
  - **H12 关机断流（2B）**：`20:25:50` 关机触发 `SBUS=0`、`VR就绪=False`，双臂立即撤销跟随原地锁定；`20:26:15` 重新开机恢复 `SBUS=1`，`h12_epoch` 变更，重连后保持锁定不自动跟随。
  - **退出与防重复**：`20:26:45` `E中F左 + D` 退出 VR，实测锁臂反馈 `success: True`（最大误差 `1.21°` ≤ 2°），干净退出无残留进程，零 `aplay` 报错；`20:27:02` 重复按 `stop-vr` 安全返回“没有可退出的项目会话”。退后 28 轴电机故障码全 `0.0`。
- 尚未验证：纯离线冷启动（关 H12 与机器人现场 Wi-Fi 全流程采集）、回退脚本实机演练（备份目录 `/home/lab/kuavo_vla/h12-backup-tx5jFZpH`）。

## 2026-11-30 · 带双臂/手指动作录制与录制中直接退出 VR 自动保存验收通过

- 20:00 整机开机后按原厂流程站稳（`factory=stance, eligible=true`），全程无 Mac 使用 H12 实体键完成带动作录制与“录制中直接退出 VR”验收：
  - `20:03:11` `E中F左 + B` 进入项目 USB VR（`20:03:45` `Quest 已连通`）→ `20:03:55` `E左F中 + B` 开始录制 `demonstration_20261130-200402-538048224.bag`（`390.6 MB`）→ 期间按 `X+A` 接管双臂并执行双臂与灵巧手动作。
  - `20:05:44` 录制中直接按 `E中F左 + D`（`stop-vr`）：先登记退出并禁止接管 → `20:05:45` 锁臂实测反馈通过（`success: True`，实测关节和桥接目标相对锁定角最大误差 `1.01°`）→ `20:05:46` 停止 VR 与 Gnirehtet → `20:05:54` 自动收尾并保存 bag（`action=stop-vr, ok=true`）。
  - `check_bag.py --require-continuous --require-actions` **全部通过**：录制时长 `104.693 秒`，三路相机共同覆盖 `104.620 秒`（头 `14.99 Hz` 1569 条、左腕 `15.00 Hz` 1571 条、右腕 `15.00 Hz` 1571 条），`/sensors_data_raw` `985.59 Hz`、`/dexhand/state` `192.42 Hz`、`/kuavo_arm_traj` `91.52 Hz`（7089 条）、`/control_robot_hand_position` `93.58 Hz`（9574 条）、`/sensor_data_motor/motor_error_code` `985.59 Hz`。退后无残留进程，28 轴电机故障码全 `0.0`。
- 现场确认：Quest VR 与 H12 网页双端主视角均为正方向；本次 104.693 秒录制期间已实测 H12 断网与恢复，录制全程连续不断、最终仍为同一份完整 bag；冷启动无交互登录时 `/run/user/1000/pulse` 不存在导致 `audio_device="default"` 报 `Unknown PCM default`（而在有 PulseAudio 会话时硬件口报 busy），已在 `pipeline/operate/h12/listener.py` 改为 `device`、`plughw:CARD=Device,DEV=0`、`default` 自动回退。
- 尚未验证：纯离线冷启动、H12/Quest 断流锁臂实机演练、负载采样 `benchmark.py` 及回退。

## 2026-11-30 · 无 Mac H12 4 步采集闭环首次走通与主视角方向拆分修复

- 现场反馈 H12 浏览器中头部主视角上下颠倒 180°；首次在共享 `composite.py` 旋转 `head` 后，现场实测确认 Quest MR App 渲染端自带 180° 翻转导致 VR 内反倒。随后在 `composite.py` 增加 `rotate_head=False` 参数：`sender.py`（Quest 推流）保持不旋转，`preview.py` 与 `preview_frame.py`（H12 浏览器预览）单独启用 `rotate_head=True`，使 Quest VR 与 H12 网页同时正方向，原始 ROS 话题与 bag 方向不变；已同步下位机，重启 `kuavo-h12-preview.service`，`test_capture.py` 9/9 通过。
- 站立前排障记录：19:26 首次拉起控制器因 RUIWO 电机总线超时（`BM_ERROR_BUSTIMEOUT`）退出；19:36 二次启动时 `EcMasterJobTask` 偶发段错误退出；复位至 `initial` 后再次拉起正常屈腿，28 轴电机故障码全 `0.0`，通过 H12 原厂流程（`E左F右 + C`）成功站稳（`factory=stance`、`eligible=true`、`mpc=true`）。
- 无 Mac 4 步采集闭环实机验收（全程由 H12 实体键触发，零 `aplay` 报错）：
  - 19:43:38 `E中F左 + B` 一键进入项目 USB VR 成功（`vr_ready=true, ik=true, bones=true, joystick=true, arm_mode=hold`）；19:47:29 `E中F左 + D` 退出 VR 成功，实测锁臂反馈 `success: True`（实测关节和桥接目标相对锁定角最大误差 `0.87°`）。
  - 19:47:39 `E中F左 + B` 重进新版 USB VR（19:48:09 `Quest 已连通`）→ 19:48:14 `E左F中 + B` 开录 → 19:48:40 `E左F中 + D` 保存成功（`/home/lab/kuavo_vla/bags/demonstration/demonstration_20261130-194821-198289336.bag`，75.9 MB）。
  - `check_bag.py --require-continuous` **通过**：时长 `18.408 秒`，三路相机共同覆盖 `18.325 秒`（头 `14.82 Hz`、左腕 `15.00 Hz`、右腕 `15.00 Hz`），`/sensors_data_raw` `967.86 Hz`、`/dexhand/state` `196.78 Hz`、`/control_robot_hand_position` `100.01 Hz`、`/sensor_data_motor/motor_error_code` `967.93 Hz`。因本轮未按 `X+A` 接管双臂，`/kuavo_arm_traj` 为 0 条（`--require-actions` 待带动作录制验收）；19:48:47 `E中F左 + D` 退出时项目 VR 进程干净停止，因未进入跟随无桥接目标，`capture_hold_status` 如实返回 `未确认锁定模式或桥接目标`。退后无残留 VR/录制进程，28 轴电机故障码全 `0.0`。
- 尚未验证：带双臂/手指动作的录制（`--require-actions`）、录制中直接按 `E中F左 + D` 退出并自动保存、Mac/H12 并发请求、录制中 H12 断网再恢复、离线冷启动、机身提示音听感确认、H12/Quest 断流锁臂、负载采样 `benchmark.py` 及回退。

## 2026-11-28 · 人工关卡站立、H12 预览现场验收与无 Mac 启动 VR 链路排障

- 现场确认 H12 浏览器打开 `http://<下位机无线地址>:8765` 正常显示三路相机画面与采集状态。按原厂流程屈腿准备后，只读核查 `/joy_node/capture_state=stance`、28 轴电机故障码全 `0.0`、`/humanoid_controller/real_initial_start` 就绪；经用户当场确认安全站立，22:06 调用一次 `/humanoid_controller/real_initial_start` 成功，复查 `/hardware/is_ready=1`、`/state_estimate/estimate/is_stance=1.0`、MPC 约 499 Hz、`/status` 显示 `eligible=true`。
- 经现场确认站稳与三路画面后，将下位机 `h12_capture.json` 设为 `enable_actions=true` 并仅重启 `kuavo-h12-capture.service`；随后在实机调试中定位并修复 4 项问题（代码已同步仓库与下位机，未改动原厂服务）：
  1. 冷启后 `adb` 对 Quest 3 (`2833`) 报 `no permissions`：在下位机新增 `/etc/udev/rules.d/51-meta-quest.rules`（`MODE="0666", GROUP="plugdev"`）并重载，实测 `adb devices` 立即识别为 `Quest_3 (device)`。
  2. H12 浏览器三路画面卡帧：`pipeline/operate/h12/preview.html` 去掉 `XHR blob + createObjectURL`，改为原生 `<img>` 单请求直接刷新（`node --check` 通过）。
  3. 机身提示音 `aplay` 报 `Device or resource busy`（`lab` 用户 `pulseaudio` 占用 USB 声卡）：为 `kuavo-h12-capture.service` 添加 `Environment=XDG_RUNTIME_DIR=/run/user/1000`，下位机 `h12_capture.json` 的 `audio_device` 设为 `"default"`，重启后零 `aplay` 报错。
  4. `pipeline/operate/quest_session.sh` 的 `verify_vr_stopped()` 误将原厂常驻节点 `/humanoid_quest_control_with_arm` 判为项目 VR 命令源残留：已修正为仅检查 `^/(quest_filtered_monitor|ik_ros_uni)$`。
- 22:18:35 实测由 H12 实体键 `E中F左 + B` 触发无 Mac `start-vr --usb`：门控放行、Gnirehtet 与 USB 三路视频就绪、IK 与手柄路由建立并收到手柄帧；因 Quest 3 电量耗尽追踪数据断续，20 秒输入检查主动中止并干净清理所有 VR 进程（无 `verify_vr_stopped` 误报、无残留进程、无 `.bag.active`）。因 Quest 需充电，联调暂告一段落。
- 尚未验证：Quest 充满电后的完整无 Mac 4 步闭环（进 VR → 开录 → 保存 → 退出 + `check_bag.py`）、录制中直接退出与 Mac 并发、Wi-Fi 断网隐藏/恢复、机身音频现场听感、H12/Quest 断流锁臂、负载采样 `benchmark.py` 及回退。回退备份目录仍为 `/home/lab/kuavo_vla/h12-backup-tx5jFZpH`。

## 2026-11-28 · 修复 H12 预览页面旧浏览器兼容与冷启 `/dev/shm` 目录缺失

- 整机冷重启后核查：原厂服务与两个项目 systemd 单元均正常自启，上位机三路相机话题恢复在线，`/joy_node/capture_state` 返回 `initial`。现场在 H12 浏览器打开 `http://<下位机无线地址>:8765` 持续停在静态“正在连接”，且实测 `/frame.jpg` 返回 204。
- 定位三处原因并在仓库修复后同步下位机（保留最初备份 `/home/lab/kuavo_vla/h12-backup-tx5jFZpH`，未改动原厂服务）：
  1. `pipeline/operate/h12/preview.html` 使用 ES2019 无参数 `catch {}` 及 `AbortController`，H12 旧版安卓浏览器报语法错误导致脚本未运行；已改写为 ES5 + `XMLHttpRequest` 兼容实现，本地 `node --check` 通过。
  2. `pipeline/operate/h12/preview.py` 与 `pipeline/operate/quest_usb_video/preview_frame.py` 仅在启动时建 `/dev/shm/kuavo-h12-1000`，冷启后目录被清理导致 `local()` 报 `Errno 2`；已改为每次写入前 `mkdir(mode=0o700, parents=True, exist_ok=True)`。
  3. `kuavo-h12-capture.service` 与 `kuavo-h12-preview.service` 将 `ROS_IP=kuavo_master` 改为 `ROS_HOSTNAME=kuavo_master`，消除 `invalid ROS_IP` 告警。
- 重启两个项目服务后实测：`/frame.jpg` 返回 HTTP 200（`X-Fresh-Cameras: head,left_wrist,right_wrist`，`480x360` JPEG，24.8 KB，帧龄 0.05s），`/status` 返回完整状态且三路相机在线，服务日志零告警，`test_capture.py` 9/9 通过。
- 尚未验证：H12 浏览器刷新后的现场画面显示与三路遮挡、重新站立后启用 `enable_actions=true` 的无 Mac 功能联调、断网/断流、负载与回退。

## 2026-11-28 · 下位机安装 H12 采集与预览服务并验证 9/9 隔离测试

- 经现场确认停控（21:50:15 原厂日志 `Trigger: stop From stance to initial`，核对控制器、MPC、VR 与录制均已退出），将仓库 `pipeline/operate` 与 `pipeline/record` 打包校验 SHA-256（`8eb21884e708555049616ba89e5e7488da1d1c4bca67a1b156e40d13ca62a72c`）上传至下位机独立暂存目录 `~/kuavo_vla/h12-stage-20261128`，以 `lab` 执行 `operate/h12/install.sh` 完成安装。回退备份目录：`/home/lab/kuavo_vla/h12-backup-tx5jFZpH`。
- 写入 `~/kuavo_vla/operate/h12_capture.json`：保持 `enable_actions=false`，填入 1b 核准的 `approved_joy_subscribers`（`["/humanoid_sqp_mpc", "/humanoid_joy_control_auto_gait_with_vel", "/nodelet_manager"]`）与 `approved_channel_subscribers`（`["/nodelet_manager"]`），确认无线地址 `<下位机无线地址>:8765`、USB 音频设备 `plughw:CARD=Device,DEV=0`、可用磁盘 251 GiB。
- 在维护窗口重启 `ocs2_h12pro_monitor.service` 后 3 秒就绪，实测 `/joy_node/capture_state` 返回 `success: True, message: "initial"`，`/h12pro_channel` 保持 `sbus_state=1`。启用并启动 `kuavo-h12-capture.service` 与 `kuavo-h12-preview.service`，三个服务均为 `active` 且两个项目服务为 `enabled`。
- 实测预览服务 `http://<下位机无线地址>:8765/status` 返回 HTTP 200（`factory=initial`、`h12=true`、`route_approved=true`、`enabled=false`、`free_gib=250.7`）；只读边界检查 `POST /status` 返回 HTTP 501、`GET /api/start-vr` 返回 HTTP 404。在下位机运行 `python3 ~/kuavo_vla/operate/h12/test_capture.py`，9/9 项隔离回归全部通过（含只读 HTTP、锁臂近期反馈、相机过期与最新帧、中断 bag 副本恢复与连续性检查）。
- 注意事项：重启 `ocs2_h12pro_monitor.service` 重启了 ROS Master，目前上位机三路相机节点尚未重新注册至新 Master（`rostopic list` 无相机话题）；两个项目 systemd 单元中 `ROS_IP=kuavo_master` 会打印 `invalid ROS_IP` 告警但节点 URI 仍为 `http://kuavo_master:<port>/`。
- 尚未验证：上位机相机恢复在线后的 H12 Wi-Fi 三路预览、重新站立后 `/joy_node/capture_state=stance`、启用 `enable_actions=true` 的无 Mac 功能联调、离线音频/Quest 提示、断流锁臂、负载采样及回退。

## 2026-11-28 · H12 阶段 1b 站立与项目 USB VR 态只记录验收通过

- 接手路线 A 联调。通过 MeatShell 的 `leju xia` 只读复核：`/hardware/is_ready=1`、`/state_estimate/estimate/is_stance=1.0`、`/humanoid_mpc_observation` 约 455 Hz、28 轴电机故障码全 `0.0`；`joy_node`（PID `2034`）状态转换日志连续可追溯至 21:01:28 进入 `stance`；三份原厂文件 SHA-256 与 1a 核对一致；`/h12pro_channel` 有效（`sbus_state=1`）。
- 1b-1（`stance` 态，项目 VR 未运行）：限时只读监听（`~/kuavo_vla/h12_1b_logs/stance_1b1_20261128-212212.log`）精确命中 `E中F左 + B` 短按 3 次（452.0 / 408.0 / 372.0 ms），换挡全程面键全松；`/joy` 全程全 0，原厂无状态转换或回调。
- 1b-2（`stance` + 项目 USB VR 运行中，经用户确认启动 `quest_session.sh start-vr --usb`）：确认三路视频收包、骨骼帧活跃（`bone_active=True`）、`/kuavo_vla/arm_capture_mode=starting`、双臂底层模式 `[1.0, 1.0]`。限时只读监听（`~/kuavo_vla/h12_1b_logs/vr_1b2_20261128-214454.log`）在骨骼帧活跃期间精确命中 9 次短按：`E左F中 + B` ×3（184.1 / 212.0 / 224.0 ms）、`E左F中 + D` ×3（216.3 / 160.0 / 200.0 ms）、`E中F左 + D` ×3（187.7 / 188.0 / 212.0 ms）。`/joy` 全程全 0，原厂无状态转换，试按后站立与电机故障码正常。
- 现场审核后的 `stance` / 项目 VR 订阅者基线：`/h12pro_channel` 为 `/joy_node`、`/nodelet_manager`；`/joy` 为 `/humanoid_sqp_mpc`、`/humanoid_joy_control_auto_gait_with_vel`、`/nodelet_manager`（进入项目 USB VR 后无新增订阅者）。
- 尚未验证：下位机正式安装 `pipeline/operate/h12/`、原厂私有只读状态接口 `/joy_node/capture_state`、启用 `enable_actions=true` 后的无 Mac 功能联调、Wi-Fi 预览、机身音频、断流锁臂与回退。

## 2026-11-28 · 人工关卡：首次站立与反馈复查

- 用户现场确认可安全站立并明确委托执行。确认现有原厂控制器仍在准备状态、28 项电机故障码为 0 后，21:10:21 发送一次小写 `o`，随后提交该终端输入。控制器就绪值仍为 0，未收到 MPC 观测。核实当前 `/nodelet_manager` 提供原厂站立服务后，21:12:12 调用一次 `/humanoid_controller/real_initial_start`，服务返回成功。
- 21:12:23 和 21:12:34 两次复查硬件就绪值均为 1；收到持续更新的 MPC 观测，当前步态为 `stance`，28 项电机错误码均为 0。站立控制反馈通过，实体姿态由现场确认。未执行走动、Quest VR 或录制，尚未确认上一轮短路保护的根因。

## 2026-11-28 · 重启后核对 H12 屈腿等待站立

- 用户重启并操作 H12 后，经 MeatShell 只读复查。21:00:34 下位机开机，原厂日志出现 `initial → ready_stance → stance`。H12 原始通道有效，E 最左、F 最右；控制台已到准备姿态并明确等待小写 `o` 确认首次站立。原厂 H12 状态机的 `stance` 与实际站立反馈此时不同。
- 关节反馈已恢复，28 项电机错误码单帧均为 0，复查时 `/hardware/is_ready=0`，未收到 MPC 观测。前一轮驱动器保护的根因未查实，当前采样不能确认已排除。未发站立确认或任何动作，未验收实体站立。

## 2026-11-28 · 实机只读核对 H12 无响应

- 经用户同意，本轮使用 MeatShell 的 `leju xia` 会话只读检查下位机。原厂监控运行，`/h12pro_channel` 实测 `sbus_state=1`，`/joy_node` 已订阅。原厂日志记录 20:43 从 `ready_stance` 切到 `stance`，20:51 还有 `walk` 和 `trot` 转换；这些是原厂状态机日志，未据此确认实体站立或行走。
- 控制器控制台约 20:43 报 EtherCAT `EC_NOTIFY_CYCCMD_WKC_ERROR`，关节 10–13 报功率器件短路保护，随后硬件因严重电机错误触发软件急停并退出。复查 `/hardware/is_ready=0`，关节反馈无发布者，未收到 MPC 观测。当前无短路根因结论。
- 下位机两个项目 H12 采集和预览 systemd 单元均为 `not-found`，采集配置未读到。未启动或重启控制器，未发按键、运动或复位命令。原厂遥控链路已核实，实机运动和项目 VR／录制适配均未验收。

## 2026-11-28 · 核对 H12 助手的连接状态入口

- 现场照片显示 H12 已开机并停在安卓桌面。查阅云卓手册，确认助手可查看连接状态，页面可显示 `CONNECT`。现场报告机身已上电、急停已释放。
- 未读到现场接收机连接状态或下位机的 H12 通道与原厂状态。未操作实机。

## 2026-11-28 · 核对 H12 原厂入门操作

- 对照原厂面板图与本机 OCS2 按键说明，核对 H12 电源键、E/F 拨杆、A–D 面键与摇杆位置，以及原厂准备、站立和行走的状态顺序。原厂实体遥控与项目 Wi-Fi 预览分开。
- 本次未核实现场原厂状态和遥控链路，未试按或操作实机。

## 2026-11-28 · 尝试远程读取 H12 现场状态

- 从当前工作环境请求下位机预览的 `/status`，未收到 HTTP 响应。本机没有项目指定的 `en0` 接口，可用的下位机保存会话为密码认证，未使用。现场可用 H12 或同一 Wi‑Fi 上的手机打开只读页面核对。
- 未核实现场 H12 链路、采集服务是否启用或按键功能，未下发任何动作。

## 2026-11-26 · 核对 H12 现场验收起点

- 对照集中联调说明、安装器和监听器，确认首次安装默认关闭动作，已有配置会保留。下一道关卡是复核现场配置、原厂实时状态和 ROS 订阅者，并在站立及项目 USB VR 状态下完成只记录试按。
- 本次仅核对本地实现与验收顺序，未连接下位机、部署、启用服务或试按。现场安装状态及 1b 结果待核实。

## 2026-11-23 · 工作台播放 Isaac Sim 原生仿真录像

- 获得本次共享显卡和许可确认后，在 4090-2 的 `~/LZX/kuavo_vla/aspire_isaac/bottle-grasp.VXaVXz/record-development-1.F9iALA/` 录制开发瓶位。Isaac Sim 侧视相机输出 47 帧，编码为 640×480、12 fps、3.92 秒的 H.264 MP4。运行耗时 108 秒、退出码 0，复查显卡 63 MiB、无计算进程。
- 校验归档以及记录清单的 SHA-256 后，将录像和 12 条追踪事件导入本地 ASPIRE 工作台。抽查首帧、接近、抬升和保持画面，画面可辨认 Kuavo 左手和红瓶。实测 Chrome 进入 ASPIRE 后可播放并拖动进度，视频分段读取响应为 206。
- 录像对应 1925 个物理步，保持阶段净空约 0 厘米，红瓶留在桌上。本次仅验证单个开发瓶位的仿真录像、播放及抓取净空。未验收抓取接触、RGB-D 或真机。

## 2026-11-23 · 4090-2 单瓶位 PhysX 回放及画面接入

- 获得共享显卡与 NVIDIA Omniverse 许可确认后，用 Isaac Sim 6.0.1 回放开发瓶位。核对 `base_link` 初始高度 0.98 米和全部 17 个关节名，完成五段共 1925 个物理步。保持阶段最低净空约 0 厘米，未达到 7 厘米。食指和小指 MCP 实测接近 0°，目标 60°；导入后两者的目标角仍在 USD 限位内。追踪及轨迹已归档到本地工作台。
- 首次无许可标记的非交互启动在加载 PhysX 前退出；用户确认后仅为本次子进程注入标记。回放结果已保存，Kit 在关闭阶段以 139 退出，复查显卡回到 63 MiB、无计算进程。新版录制入口改用 Kit 的快速关闭。
- 增加 Isaac Sim 侧视 RGB 采集和 MP4 播放，训练机已通过含侧视相机的 CPU 预检，本机通过 MP4 全量与分段读取检查。原始物理回放未录帧，现有记录可看追踪。原生画面需在下一次获准的录制中验证。未操作真机。

## 2026-11-23 · 核对 H12 遥控器适配进展

- 对照本地主分支、H12 实现、联调说明和 11 月 21 日记录，确认无 Mac 采集代码已合入。现场证据覆盖原厂 `initial` 状态下的四组按键、长按和一次断链重连；站立及项目 VR 状态下的按键复核、正式安装启用和无 Mac 全流程验收仍待联调。
- 本次只核对仓库和已有实测记录，未连接下位机或重跑测试，未确认机器人当前服务状态。

## 2026-11-23 · 4090-2 上的 ASPIRE Isaac Sim 抓瓶准备

- 经 MeatShell 部署到 `~/LZX/kuavo_vla/aspire_isaac/bottle-grasp.VXaVXz/`，复用 `x2real` 现有 Isaac Sim 6.0.1 环境。在固定底座的 Kuavo v45 左腕装入 v49 灵巧手，打包桌面、45 克圆柱瓶、五个瓶位和探测轨迹，并复用 ASPIRE 上游 `fa00f0e` 的记录器。回放使用已知仿真瓶位。
- 本地 MuJoCo 已知瓶位与 RGB-D 定位各复跑一遍，每遍 1 个开发、4 个留出瓶位全部通过接触和净空判定。在 4090-2 禁用 CUDA 的预检中，便携 MJCF 编译成功，17 个活动关节、42 个网格及五套轨迹核对通过。用 OpenUSD 25.11 生成并重开五份桌面与瓶子碰撞场景。预检结果位于远端 `preflight-final/`，本机工作台可读取 ASPIRE 追踪。
- 已准备无界面 Isaac Sim 回放入口。检查时 4090 显存为 63 / 24564 MiB、利用率 0%，无计算进程。等待共享显卡使用确认。PhysX 机器人导入、动作回放、手指夹持接触、碰撞及 Isaac RGB-D 尚未验证。未操作真机。

## 2026-11-23 · 同步上游主分支

- 本地 `main` 从 `20e1a3c` 快进到 `580d771`，新增 6 个上游提交，包含 Quest USB 遥操控制台与 H12 无 Mac 采集。
- 合并了工作记录中的两边新增条目，核对网页合并后保留上游内容和本地 ASPIRE 单臂仿真入口。其余本地改动及未跟踪的仿真脚本通过字节校验。
- 已核实 `HEAD` 与 `origin/main` 一致，`git diff --check` 通过。本次未运行功能测试，未部署到机器人或训练机。

## 2026-11-21 · H12 无 Mac 迁移进度验收（Mac 侧）

- 结论：未达到验收。阶段 1a 完成；1b 在原厂 `initial` 状态的短按、长按和一次物理重连证据成立，站立和项目 VR 状态未测；阶段 2–5 代码完成但未安装；无 Mac 验收清单六项均未开始。
- 用仓库观察器重新回放三段实机边沿日志，得到 15 次短按：E中F左＋B 6、＋D 3，E左F中＋B 3、＋D 3，时间与时长逐条和记录一致。比记录多出的一次是 22:16:26 链路恢复后的 B 短按（132 毫秒），已单独记录；22:07 的 14 次统计早于它。
- `runs/h12-development/kuavo-h12-capture.tar.gz` 的 28 个文件与提交 729afa4 逐字节一致，工作区无未提交改动。`test_capture.py` 仍为 Mac 5/9 通过。
- 未验证：Mac 位于 192.168.1.x，下位机 SSH 超时，下位机 4 项测试、安装和服务状态未核对；未进行任何实机操作。

## 2026-11-21 · 核对 H12 无 Mac 采集的开发进度

- 在 Mac 复核未提交的 H12 采集版本：`pipeline/operate/h12/` 共 16 个文件，按键映射为 E中F左＋B／D 进入／退出项目 VR、E左F中＋B／D 开录／保存，示例配置默认 `enable_actions=false`；预览服务只有 GET 入口。记录中列出的调度退出优先、断流保持、磁盘预算、中断恢复、音频提示、Quest 叠加、上位机编码转发、纯状态降级、两个 systemd 单元和原厂私有只读挂载均能在代码中找到对应实现。
- `test_capture.py` 9 项中 5 项在 Mac 通过；另 4 项（只读 HTTP、锁臂需近期实际反馈、相机过期与最新帧、副本恢复）缺少 `cv2`、`rosbag` 或 ROS 消息包，需在下位机运行。改动及新增的 Python 文件按 3.8 语法解析无误，Shell 语法与 shellcheck（warning 级）零告警，`web/robot.js` 和预览页内联 JS 语法通过，示例配置为有效 JSON。此前的 X+A、头部长按、过肩限速和会话锁修复在工作区中仍保留。
- 未验证：Mac 当前位于 192.168.1.x，下位机 SSH 超时，下位机上的 4 项测试、部署状态和服务状态均未核对。H12 采集版本及相关改动全部未提交；未安装、未启用，现场联调各项仍待进行。

## 2026-11-21 · H12 无 Mac 采集开发，集中联调待办

- 在仓库实现四组 H12 操作、现场原厂状态只读接口、订阅者审核、Mac/H12 共用调度、退出优先和自动保存；补入 Quest／H12 断流保持、锁臂反馈查询、反馈过期时停止项目 VR 命令源。新增下位机离线音频、Quest 上的状态提示、独立 Wi‑Fi 只读状态和三路 JPEG、上位机编码转发与纯状态降级。
- 录制增加按时长和速率估算的磁盘预算、低余量自动收尾、保存检查、掉电中断报告和副本恢复。示例预算按本机 6 段 bag 的平均 2.5–3.4 MiB/s 上调至 5 MiB/s × 30 分钟，加 1024 MiB 收尾空间。已提供两个 systemd 单元、原厂服务私有只读挂载、可备份与回退的安装脚本、预览负载采样及[集中联调说明](docs/H12集中联调.md)。
- 开发中在下位机临时目录使用隔离 ROS 地址，首次 5 项回归通过（门槛、磁盘、退出抢占、网页只读、重连短按）；临时目录已清理。最终 Mac 版另通过 5 项独立回归及 Python 3.8 语法、JS、Shell、静态检查。最终扩展 ROS 套件未在下位机重跑：Mac 已切出现场网段，SSH 不可达。正式脚本和单元未在实机安装或启用。本轮未触发站立、VR 或录制。站立和项目 VR 中的 1b、物理锁臂、声光感知（本版使用音频）、无线预览性能、掉电、副本恢复和端到端验收待集中进行。

## 2026-11-21 · 更新 README 训练台截图并增加局部特写

- 上位机相机驱动 19:04 启动，仍注册在 21:30 前的 ROS 主节点上，下位机看不到相机话题。经用户同意重启上位机 `robot-sensor-drivers.service`（仅相机与激光雷达），三路彩色画面恢复约 15 Hz。用户在现场按原厂 H12 流程启动控制器并站立，只读确认步态 `stance`、关节反馈约 1000 Hz、MPC 观测约 500 Hz。
- 用本机无界面 Chrome 只读截取八页整页和八张局部特写（流程进度、连接诊断、现场控制、三路相机、机器人状态、回放播放器、录制异常与话题检查、任务详情），未点击控制按钮。README 截图节改为按页展开，注明截图时状态。头部相机画面左下角有人的手臂入镜，看不到面部，未做模糊。
- 训练机上的训练台服务未运行，数据集页训练机一列和新建训练的训练机连接停在"读取中"；任务详情为本机管线自检的模拟日志，README 已注明。本机无 ASPIRE 仿真记录，该页为空状态。机器人截图后保持站立，由现场处理。
- 2026-12-23 补记：这批截图和对应的 README 改动没有合入 `main`。训练台界面在 12-19 重做过，截图已过时，且有人的手臂入镜；本条只保留现场记录。

## 2026-11-21 · 1b 只读项目事件与边界验证

- 新增 Mac 侧 CSV 观察器 `pipeline/operate/h12_button_observer.py`，仅记录通道变化与候选短按松开事件。三段实机边沿日志回放共 14 次，四种组合分别 5、3、3、3 次。四种组合各跑 7 组隔离输入：启动按住、长按、多帧重复松开、SBUS 失效、静默间隔、持键切挡、多个面键；检查异常输入后下一次正常短按可识别。
- 现场配置复核：四种候选的单独短按和长按在 initial 与 stance 均未匹配原厂转换或急停规则。启用限时只读实时观测，记录按键原始边沿、项目候选事件、原厂状态抽样和 /joy 订阅者。等待现场长按、遥控器开机按住和链路恢复样本；尚未验收站立或项目 VR 工作状态。
- 22:13–22:16 现场日志：计划内四次长按均有完整边沿（1.896、1.884、1.896、1.912 秒）；另有断链前 B 长按 1.868 秒及恢复后 B 长按 1.844 秒。唯一 short_release 为 22:16:26.176 的 B，132 毫秒。SBUS=0 约 69.764 秒，恢复首帧面键全松，14.776 秒后才出现 B 按下，未观察到首有效帧带 B 按住。22:08:01–22:16:50 的 1056 次原厂状态抽样均为 initial，/joy 无订阅者。
- 22:19 使用上次实测 SBUS 断链与恢复的时间戳，在隔离回放中将恢复首帧置为 B 按住，分别保持 132 毫秒和 2 秒；两种情况下第一次松开均无事件，下一次独立短按均仅一条。该输入为构造值。增开限时步态、MPC、Quest 骨骼、IK、项目接收节点与 /joy 输出按键日志；现场仍为 initial，进入目标状态后还需核实新增订阅者。

## 2026-11-21 · 1b 原厂实时状态取证

- 21:39:09 从运行中 joy_node（PID 276438）主循环的 node.robot_state_machine.state 连读三次，均为 initial。采用只读进程采样，没有暂停节点。/joy 唯一发布者为 /joy_node，无订阅者。原始通道 SBUS=1，起始 E左F右，A–D 全松。开启十分钟原始通道边沿日志，21:40:14 收到 E中F左＋B 的按下与松开，间隔 144 毫秒，A/C/D 均保持松开，两帧 SBUS=1。首项原始通道验证通过。
- 21:43 补测时操作员报告两次短按，原始通道记录四组完整 B 边沿，时长依次为 144、136、144、132 毫秒。四组均为 E中F左、SBUS=1。操作员随后确认现场有额外按键。四组均有按下和松开，计入该组合的原始通道短按样本。
- 21:49:12 试按前复核原厂状态为 initial，/joy 无订阅者。21:50:25 至 21:50:27，E中F左＋D 三次短按均收到完整按下与松开，时长依次为 184、188、144 毫秒。六个边沿中 A/B/C 均松开，SBUS=1。本次仅验证原始通道。
- 21:59:24 试按前实读 initial，/joy 无订阅者。E左F中先 B 三次（约 132、132、132 毫秒），再 D 三次（约 160、172、184 毫秒），共十二个边沿，顺序和次数与操作员报告一致，SBUS=1。至此四种候选组合均已取得原始通道短按样本；动作绑定与其他状态尚待验证。

## 2026-11-21 · 实机恢复原厂 H12 通道

- 21:29 复核实机运动控制器、VR 遥操和录制均未运行。21:30 在会话锁内重启原厂 `ocs2_h12pro_monitor.service`。原始通道约 250 Hz，SBUS 为 1，`/joy_node` 接收原始通道。
- 21:32 再查，`/joy` 仅由 `/joy_node` 发布，无订阅者。原厂节点的启动日志确认初始化成功，但没有输出实际状态值，1b 仍待确认。此次没有试按。ROS master 重启后节点列表尚未出现相机节点。

## 2026-11-21 · 避免项目控制台与原厂 H12 同名启动

- 下位机脚本在项目手动启动前和 tmux 实际入口检查原厂服务及节点归属，原厂负责时复用已启动的控制器，站立交由原厂状态机。增加只读 H12 状态与维护恢复顺序。比对现场 auto/manual launch 节点图，验证六种守卫输入、Bash 语法、部署摘要和实际只读状态。没有重启或试按；H12 通道及原厂状态尚未恢复确认，1b 暂停。

## 2026-11-21 · 手柄跟随双臂时可长按 B 切换头部

- 现场反馈手臂解锁后无法解锁头部。只读查看下位机 ROS 日志：头部切换只在 20:30 手臂解锁前成功；20:58、20:59 手柄接管后无切换记录，也无头显姿态报警。原长按判定要求两只手柄扳机、握把和摇杆都低于 0.1，任一帧超出即作废，握持手柄跟随时难以满足。
- 长按判定改为只要求 X、Y、A 未按且摇杆回中，扳机和握把不再参与。原厂 B 相关组合只涉及 X、Y，单独 B 仍不透传。逻辑测试覆盖握把 0.9、扳机 0.6 时可切换一次，摇杆推动或按住 X、A 时不切换，X+B 照常透传。下位机隔离环境重跑 X+A 与原有回归测试全部通过。
- 部署前确认与上次部署一致，备份为 `head_gesture.py.bak-xa-start`，部署后比对 SHA-256，Python 3.8 编译通过。接收器节点重启（含 Quest 断连后自动重启）或重进 VR 时加载；实机未验证。
- 另见：Quest 无数据时接收器约每 205 秒退出并自动重启，重启会清除头部跟随状态，本次未处理。

## 2026-11-21 · X+A 兼作原厂 IK 启动确认

- 用户部署后重进 VR（20:53），X+A 仍不抬臂。只读确认 VR 窗口停在原厂 IK 的「Waiting for OK-guesture」：原厂主循环要等双手 OK 或两只手柄前扳机同时过半约 0.5 秒才运行。期间 IK 不发手臂指令，项目层状态也在主循环里发布，`/kuavo_vla/arm_capture_mode` 无发布者，上一项拦截未生效；X+A 翻转了 11 次模式。
- 项目 IK 适配器在原厂启动等待期间以「starting」发布状态，并在收到模式 2 请求（原厂 X+A 或项目接管请求）时放行等待，原有扳机和 OK 确认保留。手柄过滤在 starting 状态也拦截模式 2 下的 X+A。
- 下位机隔离网络命名空间验证 8 项：启动等待下模式 2 仅手柄或见过裸手时拦下 A 并放行，模式 1 时转发 A、原厂回调模式 2 后放行，适配后的等待循环包含放行与状态共享，以及上一项四种情况。原有回归测试通过。部署前确认下位机与提交 0064f4b 一致，备份为 `.bak-0064f4b`，部署后比对 SHA-256，Python 3.8 编译通过。
- 当前 20:53 启动的 VR 会话仍是旧逻辑，需重进 VR 生效；实机未验证。

## 2026-11-21 · X+A 在底层已处于模式 2 时直接交给手柄

- 在下位机只读记录 X/A/B/Y 按键、追踪来源和手臂模式（日志 `~/kuavo_vla/xa_probe/xa_probe_204413.log`）。用户现场操作：单独按住 X 4.2 秒无闪断；三次 X+A 各只产生一个 A 按下沿和一次模式请求。之前连续翻转确为多次按压。
- 原因：录制开始时模式反馈为 `(1, 2)`。原厂状态机按第二项翻转，首次 X+A 请求模式 1，手臂复位；第二次才切到 2。项目层在等待或锁定、底层停在模式 2 时都会出现。
- 修复：项目 IK 约 10 Hz 发布 `/kuavo_vla/arm_capture_mode`。手柄过滤在 X 按住、A 按下沿、项目层状态为等待或锁定且模式反馈第二项为 2（两者 0.5 秒内更新）时，整次按压不向原厂转发 A，改发 `/kuavo_vla/controller_takeover`，由原接管条件交给手柄。其他情况保持原厂行为。
- 在下位机隔离网络命名空间用真实过滤回调、ArmCapture 和 ROS 话题验证四种情况：模式 2 加等待时拦下 A 并接管，模式 1 时转发，手柄已控制时转发，项目层状态过期时转发。原有裸手、手柄接管回归测试通过。两个文件部署前与仓库一致，已备份为 `.bak-20261121`，部署后比对 SHA-256，下位机 Python 3.8 编译通过。
- 当前 VR 会话不受影响，下次进入 VR 生效。实机 X+A 接管未验证，需现场站稳、安排急停后确认。更新了 [Quest 操作手册](docs/kuavo-basic/Quest一键启动与录制.md) 的手柄切换说明。

## 2026-11-21 · 提高手柄跟随过肩抬手的肩部速度上限

- 现场反馈手柄跟随中抬手迟缓。只读核对原厂 Python IK：任一只手高过肩时，肩俯仰限速从 120°/s 降到 20°/s。近期 bag 中 `/kuavo_arm_traj` 约 100 Hz，与 10 ms 控制周期一致，实际即为 20°/s。
- 在项目 IK 适配器中把过肩限速改为 60°/s，手低于肩时仍为 120°/s，其余关节与原厂工作区不变。部署前确认下位机版本与仓库一致，备份为 `capture_ik.py.bak-20261121`，部署后比对 SHA-256，并用下位机 Python 3.8 对原厂 IK 套用适配、编译通过。
- 当前 VR 会话不受影响，下次进入 VR 生效。实机抬手速度与手感未验证，需现场站稳、安排急停后佩戴确认。
- 另见 VR 窗口记录：两次「手柄已接管双臂」后手臂模式在 2、1 之间连续翻转十余次，同时 Quest 接收器反复超时重连。原因未查明，本次未处理。

## 2026-11-21 · 修复 adb 服务长期占用 VR 会话锁

- 现场重启 VR 时会话锁被占用。只读确认持有者是进入 VR 时拉起的 adb 后台服务（PID 116793），当时 VR IK 节点未运行。经用户要求关闭该服务后，锁已释放。
- 原因：USB 视频脚本在持锁期间首次调用 adb，自动启动的 adb 服务继承了锁句柄。现于 `quest_usb_video/session.sh` 开头关闭继承的锁句柄，由调用方继续持锁。下位机部署版本原与仓库一致，已备份为 `session.sh.bak-20261121` 后部署，并比对 SHA-256。
- 用临时锁文件和部署后脚本的环境设置复测：持锁期间启动的 adb 服务未打开锁文件，命令结束后锁可立即获取。测试用 adb 服务已关闭。完整的 USB 进入 VR 与退出流程未在本次复测。

## 2026-11-21 · 阶段 1a：H12 按键静态筛选

- 对照现场 OCS2 配置、运行参数、全局停止与按键边沿判定，在 Mac 离线回放 288 个状态与单键组合；输出[按键矩阵和候选分配](docs/H12按键组合只读核对.md)。原厂状态与下游订阅者仍须在人工关卡复核。本轮没有现场试按或部署。

## 2026-11-21 · 修订 H12 迁移计划的按键、停机及验收条件

- 按现场 OCS2 配置逐状态核对占用键，增加先停跟随再保存、离线反馈前置、MPC 负载对照、断线锁臂目标及回退步骤。只读核对网络配置、现有锁和试验日志；历史按键试验的原厂状态未知。本次仅改文档，已检查表格、链接和验收清单。

## 2026-11-21 · H12 无 Mac 现场采集迁移计划

- 新增[迁移计划及验收清单](docs/H12无Mac现场采集迁移计划.md)，列出离线按键、在线预览、VR 与录制状态、Quest 反馈及回退条件。已检查文档表格和相对链接；本次仅编制计划。

## 2026-11-20 · 三路画面整体靠下

- 在固定 960×720 视频面板内将主画面等比缩至 896×672 并贴底，两腕窗保持左右布局。上沿下移 48 像素，主画面中心下移 24 像素。使用下位机三路真实相机消息生成并检查合成帧及边缘，已部署至下次视频会话；头显内观感待佩戴确认。

## 2026-11-20 · 按现场反馈增加扳机前半程弯曲量

- 左右扳机在四分之一、半程、四分之三行程分别输出 34、63、84，后段逐渐放缓。下位机隔离网络验证实际 IK 的 101 组左右反向输入、五个弯曲通道及端点。已部署并核对文件，未重启遥操，新曲线的实物手感待确认。

## 2026-11-20 · 调整前扳机抓取手感

- 用连续曲线减缓轻扣和接近全扣时的弯曲变化，保留全开与全闭。下位机隔离网络中使用原厂 IK 和项目适配器验证左右反向的 101 组输入、单调性及端点。补丁已部署，下次启动 VR 会话生效；实物手感待佩戴验证。

## 2026-11-20 · 排查 USB 握手后手柄无新帧

- 下位机中继只读探测收到一次握手和 662 个 1069 字节数据包；随后多次探测仅握手，Unity 记录过失焦及暂停，头显报告休眠时三路视频收包仍增长。现场遥操未启动。
- 下位机已部署前台唤起、重复握手复用同一头显数据进程及 20 秒手柄订阅检查；至少连续一秒有新帧才放行。已核对部署文件、Python/Bash 语法；再次持续收到输入和实际抓取均未验证。

## 2026-11-20 · 修复进入 VR 时的手柄路由检查

- 现场确认原始话题多出 nodelet 管理器订阅，且首次检查早于 IK 订阅注册。改为在版本校验过的 Quest 接收器内先处理 B 键，再发布手柄输入。启动等待 IK 和控制器订阅并检查新输入；检测到旧版会话时提示先退出。
- 在下位机独立网络命名空间以真实 ROS 主节点和接收器验证 UDP 协议帧到过滤话题：左右扳机独立变化、松开归零、单按 B 被过滤，且无原始话题发布者。检查部署文件一致及 launch 节点解析。保留现场正在运行的旧会话，新会话的佩戴和动作验证待现场切换。

## 2026-11-20 · Quest 前扳机比例抓取

- 一键启动显式使用前扳机控制手指弯曲，沿用现有左右接线适配、拇指触摸通道和 Y 键冻结。控制台显示过滤后左右扳机行程百分比，路由检查失败时打印节点名。
- 已部署并比对下位机两个文件的 SHA-256，重载控制台并检查页面、Python、JS、Bash 和 XML。隔离网络中调用已部署的 IK，用 202 组左右反向行程验证按下和释放，五个弯曲通道误差不超过一个指令单位。未启动实机遥操；此前原始手柄话题出现额外订阅者 /nodelet_manager，需核实后再做整机验证。

## 2026-11-20 · 在实时机器人控制台启停动作录制

- 增加任务名、「开始录制动作」和「结束录制并保存」。下位机使用独立 tmux 会话执行现有 record --unlimited，保留站立、电机和 Quest/IK 检查。关闭网页不影响录制；结束时只向该会话发送 Ctrl+C，检查 bag 已关闭且可读取索引，输出保存路径。
- 部署下位机脚本并重载控制台。在独立 ROS 主节点回放真实相机数据，验证会话管理脚本重复启动、重复结束及 bag 读取，得到 29 条相机消息。实测网页命令接口、非法任务名校验、录制状态查询和已有 6 份 bag 的列举。未启动实机动作录制或另行下载现场 bag；现场状态未确认 Quest 骨骼帧和 IK。

## 2026-11-20 · 控制台默认使用 Quest USB 遥操与三路画中画

- 网页「进入 VR」留空地址生成 `start-vr --usb`，显式 IPv4 保留 Wi-Fi。下位机沿用站立、电机、IK 与手柄路由检查，USB 模式检查原生 App 视频接收包增长和三路相机新鲜度，并为原厂 UDP 接收器提供保留数据报边界的本地骨骼中继。关闭 VR 时先结束遥操，再关闭项目的 USB 服务。
- 已将工具放入下位机持久目录，部署启停脚本，接管当前视频实例并复测重复启动；重启本地控制台，实测命令预览 API、现场视频接收计数、USB 中继真实握手和部署文件摘要。独立接收器本次握手后等待姿态超时，新增中继到 IK 的连续姿态和实机控制留待佩戴并完成现场确认后验证。此次未发送机器人动作。

## 2026-11-20 · 放大头显相机主视图

- 主视图由 640×480 放至整个 960×720 视频面板，左右腕以 336×252 画中画叠加。保留 4:3 比例，腕窗遮盖部分主视图。
- 已部署至下位机并重连原生 App，确认三路输入刷新、头显接收视频包及 Unity 视频纹理回调。截图保存于 `runs/quest-usb-native/immersive.png`。

## 2026-11-20 · 佩戴 Quest 时视频与骨骼并行验证

- 头显唤醒、Wi-Fi 关闭，乐聚 App 通过下位机 USB 同时接收三路合成视频并回传骨骼。按设备时间戳，10.974 秒内解析 767 帧，每帧 26 个位姿，平均 69.8 Hz，帧间隔中位数 14 毫秒，最大 28 毫秒。
- 同期三路相机数据均在刷新，WebRTC 保持 connected，头显报告的累计 RTP 接收包数从 30410 增至 31998。未测端到端视频延迟，未下发动作。

## 2026-11-20 · Quest 乐聚 App 内三路相机出画

- 验证系统授权后 USB 隧道建立，头显虚拟地址为 10.0.0.2。调整发送端候选地址过滤并部署到下位机，限定相机公告的单轮等待时间。
- Quest Wi-Fi 关闭，原生 Unity 客户端返回 SDP 应答，ICE 已连接，Unity 记录 OnVideoFrameReceived；接收端报告累计收到 8842 个 RTP 包，三路 ROS 图像持续刷新。头显截图显示两个眼睛均有合成画面，保存在 `runs/quest-usb-native/quest-screen.png`。
- 本轮并行骨骼采样未取得有效帧。先前单独验证的 72 Hz 不作为同时运行结果。

## 2026-11-20 · Quest 原生 App 三路相机 USB 接入联测

- 新增 `pipeline/operate/quest_usb_video/`，订阅头部、左腕和右腕压缩图像，合成为 960×720 的 WebRTC 视频轨；使用原厂 KuavoVrEvents 通知 Quest 信令地址和尺寸。下位机将发送端和依赖放在 `~/kuavo_vla/quest_video/`。
- 头显关闭 Wi-Fi 时，原生 Unity 客户端经 ADB 反向 TCP 转发连接，返回视频 SDP 应答。仅有回环接口时，媒体连接未完成。在下位机使用独立 WebRTC 接收端连续解码 12 个真实合成帧，核对尺寸与三个画面区域。
- 已在 Quest 安装 Gnirehtet 并发起仅路由下位机视频地址的 USB 虚拟网络连接。首次系统 VPN 确认、原生 App 实际解码和骨骼并行帧率尚待核验。测试未启动运动控制。

## 2026-11-19 · OK 恢复改用实测角和 IK 双零点

- <现场 Wi-Fi> 恢复后确认下位机已重启，控制器及 VR 未运行。旧日志记录两次识别 OK，缺少现场逐项误差。在隔离网络、独立 ROS master、现场 IK 适配器及 S45 模型上，用姿势差约 46°、桥接目标匹配的输入复现旧版绝对 IK 对齐门槛阻塞。
- 改为确认桥接目标对齐实测角、IK 输入稳定、模式服务及 MPC 双确认后再锁存两个零点，按变化量输出。验证输入静止时指令保持、移动后限速、关节限位内输出、拒绝/延迟时不放行；指令验证未涉及实机负载和实际位移。隔离证据在 runs/arm-gesture-verification/ok-relative-check.log。
- 备份后同步两个项目文件并校验摘要。仅执行 VR 启停入口，因缺少站立或电机反馈而未启动 VR。未启动控制器、未触发站立，现场验收待进行。

## 2026-11-19 · 裸手 OK 与底层模式 2 联调

- 接管前持续下发实测双臂角，对照 VR 桥发出的 MPC 目标；调用 VR 模式服务后，再查询 MPC 并等待新模式反馈为 [2,2] 才放行。隔离 ROS 用实际 IK 源码及替代服务验证远目标、拒绝、延迟、重试和模式丢失。同步两个项目文件并核验摘要，仅重启 VR。
- 现场收到约 72 Hz 裸手帧，日志两次记录识别 OK 后等待对齐，但未记录接管成功提示。期间观测到底层 [2,2] 和 [1,1]；未证明由裸手请求触发。仍未通过现场验收。Mac 随后切到 192.168.2 网段，SSH 中断。本地补充追踪丢失和对齐条件诊断，尚未同步。证据在 runs/arm-gesture-verification 的 ok-mode2-check.log、ok-live-205242.log。

## 2026-11-19 · 现场暂停复测

- 仅重启 VR。只读订阅双臂目标、关节反馈、WBC 末端高度、骨骼和手势事件。首次 OK 和停止手势均识别；暂停时双腕高度保持约 1.40/1.39 米。之后头显报告手柄输入，双腕跌至约 0.55 米，再出现手柄接管与抬臂。回到裸手后再次识别 OK，但 MPC 模式为 1，明确拒绝外部轨迹，双腕仍在约 0.55 米。未观察到裸手姿势对齐恢复事件。已提醒现场暂停，结束只读监测。原始证据：`runs/arm-gesture-verification/live-resume-20261119-204217.log`。

## 2026-11-19 · 跟随断流与裸手暂停恢复

- 现场只读检查发现接收器在 200 次握手尝试后退出，骨骼话题无发布者。增加项目 launch 接收进程重启；裸手恢复时持续保持暂停角，要求 14 维 IK 目标与暂停角各差不超过 10°、持续 0.2 秒后放行，持续限制裸手目标变化速度。
- 网络命名空间内验证真实接收节点退出后更换 PID、原厂 IK 适配加载、旧锁臂与手柄测试，以及远目标拦截、近目标恢复和限速。已备份并同步项目文件、核验摘要。无现场垂臂片段的同步轨迹；未重启当前 VR，未进行实机动作复测。

## 2026-11-19 · 导出 Quest 3 乐聚遥操安装包

- 通过 USB 从 Quest 3 导出 Kuavo_Hand_Track_MR（`apk_work/KUAVO_HAND_TRACK_MR/KUAVO_HAND_TRACK_MR-299.apk`，不在仓库中），包名 `com.unity.lejukuavohandQuest3`，版本 0.0.1（299）。包管理器仅列出 base.apk，应用 OBB 目录为空。
- 核对应用标签，APK 压缩数据校验通过，头显与本地 SHA-256 均为 `68edede9f3254ff453a3a0f96d35dc6f2a90b38c2d4052df2c7d168386445a8c`。本次仅导出安装包。

## 2026-11-19 · 裸手切回手柄与拇指行程

- 确认初始等待 OK 时灵巧手独立更新。修复裸手锁定后收到原厂模式 2 仍拦截 IK 的问题，交接要求新鲜手柄姿态和双臂反馈，从反馈角限速过渡。裸手手指计算改用掌心参考，消除拇指与食指中点随动。
- 在隔离网络的私有 ROS 主节点上用现场 IK 和合成输入复测裸手启停、左右抓握、断帧、模式交接及双侧拇指指令行程。解析 launch 确认 palm 参数，备份并校验三个下位机项目文件。未重启正在使用的 VR，真人连续骨骼、实际拇指行程与机械臂接管仍待现场验收。

## 2026-11-19 · VR 直连地址与启动诊断

- 修复网页留空时只能广播发现的问题。下位机项目启动器读取本机配置，显式 IPv4 优先，已有会话按完整参数匹配。已备份旧脚本，校验传输摘要和 Bash 语法，更新操作手册。
- 现场确认后仅重启 VR，核实空参数启动实际传入头显地址，接收器和 IK 均响应。头显 UDP 握手连续超时、Wi-Fi 邻居解析失败，未收到骨骼帧。已关闭本次 VR 会话，复核控制器反馈 stance。实机遥操仍待网络恢复后验证。

## 2026-11-19 · 裸手暂停锁住双臂，校正手柄和裸手的左右抓握

- 项目启动器为已核对 SHA-256 的现场 Python IK 增加会话内适配。双手 OK 持续约 1 秒开始或恢复，双手停止手势锁存传感器 12:26 的双臂角并换算成度保持。双腕目标顺序不变，灵巧手两个输入模式在同一发布点对调左右六维指令以补偿用户报告的实物反向。
- 在仅有 lo 的独立 Linux 网络命名空间启动私有 roscore，加载下位机实际 IK 代码和 ROS 消息。以合成手势、关节反馈及真实 IK 手指发布函数核验双侧非对称手柄/裸手输入、初次跟随、停止锁存、目标和反馈漂移、短手势、恢复限速及断帧。验证脚本存于 runs/arm-gesture-verification。
- 备份后同步三个项目文件，逐项校验 SHA-256，并通过 roslaunch --args 检查安装后的 IK 入口。已更新手册。未重启现场 VR，未进行真人手势识别与实机机械手闭合验收，也未更改历史 Bag。

## 2026-11-19 · B 实体按键隔离验证通过，部署到下位机

- 网页关闭 VR 的旧任务因等待 20 秒超时返回失败，随后核对 VR 进程与 tmux 窗口已退出，实机手柄话题无发布者。将关闭等待延长至 45 秒；新超时值未做实机启停复测。
- 独立 UDP 接收器持有项目启停锁，无 ROS 发布者，轮询生产手柄话题的发布者。真实 B 短按 0.11 秒零透传、零切换；长按 1.73 和 2.46 秒各切换一次、零透传；X+B 与 Y+B 各 15 帧均判定透传，无头部切换。仅在内存统计结果。
- 已备份并同步项目脚本与 ROS 包，六个文件逐项核验 SHA-256；下位机只解析启动节点、Quest 重映射并核对 ROS 消息依赖。未启动新版 VR，运行时路由与实机头部运动待验收。

## 2026-11-19 · 现场操作锁排查

- 检查时此前的 flock 和 Python 进程已退出，启停锁可取得。单独更新本地及下位机当前版本的锁处理，未同步其它待验证功能。tmux 启动子进程显式关闭锁描述符，锁冲突时返回打开文件的进程信息。远端备份、语法与传输内容已核对，用独立临时锁验证互斥及子进程存活时父进程释放锁。未启停控制器或 VR，先前硬件初始化失败仍待现场排查。

## 2026-11-19 · 站立采集改用右手 B 实体长按（待现场核验）

- 为 Quest Python 接收节点单独重映射原始手柄话题，项目节点过滤 B 后向原控制话题发布。一键启动检查 ROS 发布者和订阅者。独立短按屏蔽，长按 1.5 秒切换头部，X/Y 先按再按 B 的组合继续透传。更新现场手册。
- 本地用按键序列验证短按、连续保持、两次长按、修饰键顺序及中断后的 B 屏蔽；从下位机只读获取原厂 launch，验证生成文件仅新增接收节点重映射。未同步到下位机，未启动新节点，真实手柄隔离验证、ROS 运行时路由及实机运动待验收。

## 2026-11-20 · 头部多姿态验收与观测目标逆解（人工关卡）

- 沿用现场头部授权，仅发小幅头部目标。偏航目标相对变化 −2.5°，实测约 −1.49°。达到稳定反馈后采样，保持偏航目标再试俯仰，实测相对提高约 2.14°。未加大动作来追偏航目标。
- 三个静止姿态采了 35 对有效 RGB-D，逐帧按各自时间戳转换到 base_link。相对基准，彩色板中心最大变化 1.18 毫米、法向最大变化 0.77°，深度板中心最大变化 1.68 毫米。验证小角度停稳后的一致性，未验证转头过程或绝对基座精度。
- 将真实板中心输入 v45/v49 固定底座左臂仿真逆解，现有抓瓶腕姿下未获得可行解，已知可达的仿真点通过同一检查。报告和逆解结果存于 runs/aspire/calibration/charuco-multipose-KFECiumg/。下一轮实拍轨迹空跑需要在左手前方桌面摆放实际可抓目标。

## 2026-11-20 · 头部取景与 TF 复测（人工关卡）

- 用户现场授权控制头部找角度。先只读核对当前 TF 偏航 −3.48°、俯仰 +13.40°，连续 5.5 秒未收到头部目标或 Quest 摇杆消息。计划只改俯仰约 2°，按反馈与新画面核验。
- 首次发布后未见角度变化，首次检查没有区分观察节点自身连接与执行端连接。再次确认到 /nodelet_manager 的 TCPROS 连接、基座稳定和无其他输入后，重发同一目标 [−3.48°, +15.40°]。/joint_cmd 采用目标，实测反馈到 [−3.47°, +15.21°]。只发送了头部俯仰调整。
- 停稳后采 19 对 RGB-D，全部完成全板解算和按帧 TF 转换，RGB 和深度的基座坐标三维距离差中位数 1.97 毫米，P95 3.59 毫米。完整报告见 runs/aspire/calibration/charuco-after-head-tTkEKZq4/report.json。未验证头部运动期间或同一固定参照物的完整跨姿态稳定性。

## 2026-11-20 · 全板入镜后复测基座坐标

- 重新采集整块 ChArUco 板入镜的 24 对 RGB-D 帧。每对均可分别按 RGB 和深度时间戳查到 base_link。标定板较远，使用多尺度检测的 ArUco 标记中心和抗异常点的单应匹配，再用相机内参求解全板位姿。24 对均解算成功，每帧接受标记数中位数 11。
- 板中心在 base_link 下的 RGB 中位坐标为 [1.060, -0.198, 0.081] 米，深度平面为 [1.062, -0.198, 0.080] 米。逐帧三维距离差中位数 2.22 毫米、P95 4.70 毫米，平面法向夹角中位数 0.45°。记录保存在 runs/aspire/calibration/charuco-full-iynCRTuL/report.json。
- 本轮仅验证当前静态板位的收帧、时序变换和两种感知方式的一致性。未以独立基座参考点测量绝对误差，未采转头期间数据，未进行运动控制。

## 2026-11-20 · 重新采帧并验证实机 base_link 变换

- 现场开始调试后采了 22 对新的 RGB-D 帧。全部按 RGB 拍摄时间取得头部光学 frame 到 base_link 的 TF。在线机身链包含两个头部关节，head_camera_link 由 head_camera_calibrated_mount 挂在 zhead_2_link 下。
- 板的一部分出画，改用局部 ArUco 标记计算位姿。22 对图像都可在可见区域测量编号 5 的标记中心，RGB 换算到 base_link 的中位坐标为 [0.862, -0.219, 0.052] 米，配准深度为 [0.856, -0.218, 0.057] 米。
- 本批采样中的相机姿态变化不到 0.02°。完成当前姿态的时间同步和坐标换算，未验证头部运动中的跟踪或全板、基座绝对定位精度。报告保存在 runs/aspire/calibration/charuco-current-PZYUMral/report.json。全程只读。

## 2026-11-20 · 核对 v45 模型的基座和相机连杆

- 在训练台 v45 模型中确认 base_link 到两个头部关节的几何定义，以及 zhead_2_link 到 camera 和 camera_base 的固定安装变换。实拍使用驱动的 head_camera_link，尚未验证它与模型连杆的对应关系和拍摄时的实际头部角度。
- 再次只读查询在线 ROS 图，/joint_states 与 /sensors_data_raw 仍无发布者，TF 仍只有相机驱动发布。当前无法用在线头部关节反馈核对实拍时的基座坐标。

## 2026-11-20 · 用 ChArUco 板复核真机 RGB-D

- 用现场 7×5、DICT_5X5_50 标定板，方格 40.3 毫米、标记 29.6 毫米。收 73 帧 RGB 与 67 帧深度，筛出 22 对，21 对可解算。小标记用多尺度检测，角点换回原始像素，与 CameraInfo 一致。配对时间差中位数 13.79 毫秒。
- 彩色 PnP 重投影 RMS 中位数 0.31 像素。板中心光轴深度约 894 毫米，独立深度平面给出约 900 毫米，逐帧差中位数 +5.73 毫米。平面法向夹角中位数 0.58°，深度回算格长中位数 40.42 毫米。该结果覆盖当前距离与姿态。
- 原始头部画面上下颠倒。核对工作台实时、回放和 ASPIRE 复核预览使用 CSS 旋转 180°。几何计算使用原始帧、CameraInfo 与原生光学 frame。按拍摄时刻可转换到 head_camera_link，仍无 zhead_2_link 和 base_link。结果保存在 runs/aspire/calibration/charuco-tlg1fKmW/report.json。未验证全视场绝对精度、机身坐标或运动。

## 2026-11-20 · 跑通 ASPIRE 单臂 MuJoCo 抓瓶

- 大小臂保留 v45 几何与关节定义，复核腕部位置和关节属性后装入 v49 左手。底座、非工作关节和桌面固定，瓶子由重力、碰撞和摩擦驱动。接入头部 RGB-D 瓶位拟合、左臂逆运动学和掌面与四指接触判定。
- 通过工作台 HTTP 入口实跑本机 CPU 仿真。开发瓶位 1/1、独立留出瓶位 4/4 均通过。保持 0.8 秒期间，各瓶位的最低瓶底离桌 120.31–120.44 毫米。模拟接触判定全程通过，未检测到手臂碰桌或超过检查阈值的自碰撞。张开手指的同轨迹对照正确判定失败。
- 运行追踪保存 15 次感知、规划与执行调用，并留下各瓶位的轨迹和抓取前后画面。验收记录为 run-20261120T122833.499631Z-5efda873。语法、差异及本机工作台入口通过。
- 使用固定底座、固定桌高、已知圆柱尺寸和仿真相机数据。未验证整机平衡、实机手指映射、真机基座坐标或控制。下一次真机只读几何验收需要现场摆放可测量的标记物。

## 2026-11-20 · 核查下位机的灵巧手仿真资产

- 只读检查 kuavo_assets。v45 的整机 URDF、Gazebo URDF 和 MJCF 没有可动手指，手部命名的网格对应腕部。v48/v49 的配置均标注 qiangnao，URDF 每侧有 10 个手指转动关节，并包含碰撞几何、惯性和可找到的手指网格。
- 将 v49 的 XML 和网格读取到本机忽略目录 runs/aspire/hand-model-check/s49.WnrS7XSc。MuJoCo 3.3.0 在 CPU 上加载场景并步进 5 次，核验每侧有 10 个手指关节、10 个位置执行器及 10 个启用碰撞的手指几何体。
- 未移植到 v45 或测试抓瓶。仿真每手 10 个关节与真机每手 6 路指令的对应关系，以及腕部安装坐标和接触表现仍需核对。

## 2026-11-20 · 真机头部 RGB-D 与 TF 只读实测

- 在下位机订阅 5 秒，收到并解码头部 RGB 74 帧、深度 75 帧，两路均为 640×480、约 14.98 Hz。70 个内部时间戳样本按最近帧配对，绝对差中位数 13.81 毫秒，P95 13.88 毫秒。深度为 16UC1，第二次抽样的有效像素比例中位数 88.75%。
- 读取到 Orbbec 的软件配准和帧同步参数，两路图像共用彩色光学 frame。两路内参矩阵相同，彩色畸变系数非零，深度标定畸变为零。将 RGB 去畸变后，在 8 对实拍帧比较有效深度跳变与最近的彩色边缘，各帧中位距离均为 1 像素，84%–94% 的深度边缘距彩色边缘不超过 3 像素。人为横向或纵向错移 20 像素后，重合比例下降。这验证了当前场景的近似对齐，未用标定物核对绝对测距或全视场精度。
- 在图像时间戳成功取得彩色光学 frame 到 head_camera_link 的 TF，用真实深度像素反投影并验证坐标往返一致。机身的 zhead_2_link 和 base_link 在当前 TF 树中不存在，TF 发布者仅有三台相机驱动，/joint_states 无发布者。模型里的相机连杆命名与驱动不同，需核对实装外参及头部姿态来源。未测机身坐标精度、目标定位或运动控制。

## 2026-11-20 · 核对 ASPIRE 真机接入前提

- 通过已配置的公钥复查下位机，确认系统 Python 3.8.10，ROS Master 可从下位机查询。手臂和手部指令话题当前均无订阅者，关节和手部反馈均无发布者。
- ROS 图中发现头部彩色、深度、两路 CameraInfo 以及 TF 有发布者。只核对了注册信息，未验证实际收帧、深度对齐、坐标变换连通性或定位精度。
- 核对上游真机示例和本仓库回放、仿真、模型修订边界，整理 Kuavo 只读感知、仿真抓瓶、执行适配和人工关卡的依赖。未启动控制器或执行实机动作。

## 2026-11-20 · 配置下位机 SSH 公钥登录

- 通过 MeatShell 既有会话将本机 ED25519 公钥追加到下位机 lab 用户的授权列表，保留原有条目。核验目录权限为 700，授权文件权限为 600，均由 lab 所有。
- 用会话返回的主机公钥核对直连目标，将已核对的主机公钥加入本机 known_hosts。关闭密码与交互认证，成功通过本机有线网卡以公钥登录，核对账号和主机名。
- 本次验收范围为 SSH 公钥登录。未使用 sudo 或验证 ROS 控制。

## 2026-11-20 · 只读核验 ASPIRE 下位机连通性

- 从 MeatShell 会话「leju xia」确认下位机地址。通过本机有线网卡 eno1 连到 SSH 端口，但本机公钥未获接受。该会话配置为密码认证，按项目约定使用公钥尝试登录。
- 从本机直连 ROS Master 的 11311 端口，核对 getPid、getSystemState 和 getTopicTypes 返回。两次查询中，手臂和手部指令话题均有发布者但没有订阅者。/sensors_data_raw 没有发布者，/dexhand/state 未注册。
- 本次验收范围为 SSH 连通性和 ROS 话题注册信息。未收到实时关节状态，未调用运动服务、发布指令或验证 ASPIRE 实机控制。

## 2026-11-19 · 同步最新仓库

- 已快进到 `20e1a3c`，HEAD 与 origin/main 一致。更新前未提交的 ASPIRE 改动保存在 `stash@{0}`。
- 本次验证仓库同步，未运行训练、仿真或真机测试。

## 2026-11-18 · 本地实现 Quest 右手 B 独立长触

- 新增项目 ROS 包、VR 包装 launch 及纯订阅观察模式。默认无头部指令，长触 1.5 秒切换跟随与按关节反馈锁角。手册补入手势、识别反馈及部署前的只读核验流程。
- 本地检查脚本语法、XML 和按键状态机，覆盖短触、连续长触、松开重触、其他输入与帧间断。现场没有手柄话题，用户要求延后验证。未同步新版，未启动实机节点，未验证真手柄、头部动作或运行中与其他节点的交互。

## 2026-11-18 · 网页进入 VR 默认关闭头部跟随

- 核对下位机实际解析的 launch 和 Python 监控节点源码，确认头部指令受 enable_head_control 控制。项目启动脚本显式传 false，已备份并原子替换下位机项目副本，语法及 SHA-256 一致。
- 通过下位机 roslaunch --dump-params 验证 /monitor_quest3/enable_head_control 为 false。更新现场手册。未启动节点或验证实机动作。

## 2026-11-18 · 更新 GitHub 首页与训练台完整截图

- 重写 README 的进度、Mac 启动步骤、从 Bag 到检查点的操作流程及文档索引，按既有实测区分 SmolVLA 短训、GR00T 显存限制和 ASPIRE 仿真范围。
- 在本机 Chrome 逐页截取八个当前标签的完整页面，回放页使用实际录制；另收录历史 200 步短训验收图。已检查截图尺寸、图片解码、版面和 README 相对链接。本次仅更新文档，未启动实机或训练。

## 2026-11-18 · 审查 ASPIRE PR 与头部相机方向校正

- 审查 PR #1 的工作台接口、本地任务、模型候选表达式和回放改动。通过 Python 解析、JavaScript 语法、工作台 HTTP 接口、真实 Release Bag 的 SHA-256、1082 帧索引和三路图像读取检查。Mac 未复跑依赖 Linux Mesa 的仿真或外部模型。
- 按相机标识在实时预览、录制回放和 ASPIRE Bag 复核中将头部图像旋转 180°。使用 Chrome 和真实录制检查了三路回放图像的解码及变换，仅头部应用旋转。校正在显示层进行，原始 Bag、导出及训练像素保持原方向。未核验当前实机画面。

## 2026-11-16 · 整合 ASPIRE 工作台提交

- 在独立工作树将 ASPIRE 变更整合到最新 `main`，保留上游训练台入口，复测通过后检查提交范围。工作台显式选择 Mesa 软件 EGL 设备。
- Python 和 JavaScript 语法检查通过。通过本机 HTTP 验证 Kuavo 仿真 RGB-D，瓶子点云 2348 点、投影误差 P95 为 0.20 毫米。固定分割规则对比完成，本地进化评测 13 个候选，留出场景平均 IoU 为 95.8%。本机模拟 API 验证两轮模型修订。
- 用 Release Bag 复测 1082 帧、三路相机帧读取、调用追踪和待验证技能保存。未复测真实模型端点、登录密钥环和浏览器视觉，未使用共享 GPU 或操作真机。

## 2026-11-16 · 训练台接通训练机：数据集同步、远端启动训练、流程导航（阶段 C、D）

- 新增「新建训练 → 训练机连接」。填写 SSH 和项目目录后保存在不进 git 的 `web/training.local.json`，训练台按需自己建立到训练机 8876 的 SSH 转发，不再需要手工开转发和设置 `KUAVO_TRAINING_PORT`（设置了仍沿用）。「运行位置」可选训练机或本机，训练机的模板、数据集和显卡占用由转发读取，预览、启动和停止都转给训练机训练台。需要数据集的真实训练在启动前弹窗显示显卡占用并确认。
- 数据集页新增「训练机」列和「同步到训练机」。后台把数据集打包经 SSH 传到训练机的临时目录，逐个文件核对 SHA-256 一致后再改名放进 `datasets/`。训练机已有同名且内容相同时直接标记已同步，内容不同时拒绝覆盖。页面显示阶段和字节进度。实测 `kuavo-bottle-200932-v3`（9 个文件）和对应 GR00T v2.1 同步成功，另用命令行逐个文件核对哈希一致，临时目录已清理。
- 任务页适配 SmolVLA：检查点按 `commands.json` 模板里的 `checkpoints` 配置查找（GR00T 为 `output/checkpoint-N`，LeRobot 为 `output/checkpoints/N/pretrained_model`），显示步数和路径。学习率识别 LeRobot 的 `lr:`。失败时优先显示异常行，其次脚本的「错误：」行，显存不足单独提示。`server.py` 里按模板名写死的 `gr00t` 分支改为模板的 `runtime: "groot"`。SmolVLA 模板在本机启动时提示切到训练机。
- `train_short.sh` 训练成功后在 CPU 上跑 `smolvla_infer_check.py`，任务页把首、中、尾三帧的四组平均绝对误差显示成表格，作为评测页雏形。用训练机上 11-16 那次 200 步真实日志验证：解析出 20 个 loss 点（1.843 到 0.277）、学习率、第 200 步检查点和四组误差。
- 概览新增「流程进度」：连接机器人、录制演示、下载到 Mac、导入与检查、人工复核、导出、同步训练机、训练、结果九步，全部来自实测数据（下位机录制列表缓存 60 秒，训练机信息缓存 20 秒），每步给出入口按钮。静止预检录制不计入演示。
- 同步 `web/`、`pipeline/` 到训练机（先打包备份到训练机 `backups/code-20261116-before-sync.tgz`，rsync 不带 `--delete`，未动 `runs/`、`datasets/`、`.venv-groot`）。重启了 `runs/platform.pid` 对应的训练台进程两次，重启前确认没有运行中的任务。原进程不响应 SIGINT，改用 SIGTERM。新进程仍只监听 `127.0.0.1:8876`，PID 已写回 `runs/platform.pid`。
- 从 Mac 网页在训练机启动了一次管线自检（不占显卡）：任务页显示 50/50 步、loss 曲线、学习率和耗时，退出码 0。
- 用户同意后，复查训练机显卡（其他用户占 5.8 / 24.0 GB），从 Mac 网页在训练机启动 SmolVLA 200 步短训：任务 `20261116-171827-smolvla`，数据集 `kuavo-bottle-200932-v3`，批量 4。页面运行中实时显示进度和学习率，结束显示 200/200、退出码 0、耗时 89.9 秒；loss 从第 10 步 1.357 降到第 200 步 0.277（与原始日志核对过，是本次数据），检查点 `runs/20261116-171827-smolvla/output/checkpoints/000200/pretrained_model`。CPU 离线推理三帧输出均为 `(50, 26)` 有限值，四组平均绝对误差为左臂 0.061、左手 0.016、右臂 0.075、右手 0.127，任务页以表格显示。至此一个 bag 从下位机出发，全程经网页走到训练机上的检查点和 loss 曲线。
- 文档：更新 `web/README.md`（训练机连接、数据集同步、远端训练、模板字段、训练机训练台重启方法）、`pipeline/README.md` 各模块状态、`docs/计划书.md` 训练机硬件（RTX 4090 24 GB）、工作目录和磁盘。
- 未验证：GR00T 20 步短训没有跑（此前 8 位 AdamW 下仍显存不足，需要整卡空闲，本次显卡被其他用户占用约 6 GB）。数据只有 1 条演示，推理用的是训练过的帧，误差不代表泛化。检查点配置里状态维度仍记为 6，部署前需核对。录制页「人工复核」入口可用，但两段录制的抓取结果仍待用户判断。经用户同意，删除了训练机上 11-16 命令行那次短训的输出目录 `runs/20261116-163532-smolvla/`（1.3 GB，含其第 200 步检查点），保留了它的三个日志文件；系统盘剩约 58 GB。截图在 `runs/pipeline-e2e-verification/`。

## 2026-11-16 · 实机只读验收、Bag 下载、录制脚本同步与数据链路（阶段 A、B）

- 实时页对真机验收：SSH 已连通、ROS 主节点在线、28 轴关节和 12 维灵巧手反馈实时更新、电机故障码 28 项全 0，三路相机预览打开后均为 640×480 实时画面，3D 模型状态为「实时关节 · 28 轴」。把端口临时改成不可达的 2299，诊断显示 SSH 连接失败、其余项等待 SSH，随后恢复为带 `en0` 的连接。Quest 骨骼帧话题当时无数据（未开 VR）。全程没有点控制器、站立、进入 VR、关闭 VR 四个按钮。
- 通过录制页从下位机下载 `pick_up_the_water_bottle_trial_20261112-200932-642980765.bag`：143098806 字节，SHA-256 `580c2c58…37c5f7`，与下位机原件一致。
- 下位机 `~/kuavo_vla/record/record_episode.sh` 备份为 `record_episode.sh.bak-20261116` 后更新为本地版（只多录 `/sensor_data_motor/motor_error_code`），SHA-256 一致，`bash -n` 通过。做了一次 5 秒静止试录（只订阅话题），`check_bag.py` 通过，电机故障码话题 4773 条约 995 Hz。试录保存在下位机 `bags/recording_preflight/recording_preflight_20261116-165959-190376805.bag`。
- 网页走完数据链路：导入（44.8 秒、667 对齐帧、数据检查通过）→ 回放和诊断（9 项异常：右腕和左腕相机帧间隔、2 处对齐跳帧；旧 bag 没有电机故障码，页面已提示）→ 点击异常跳转到对应时刻 → 导出 `kuavo-bottle-200932-v3`（首尾静止裁剪后 640 帧）→ 导出 `kuavo-bottle-200932-v3-groot-v21`。`inspect_dataset.py` 显示手在 0 到 1、手臂在合理弧度范围内。抓取结果仍为「待复核」，需要用户看回放判断。
- 修掉的问题：直接打开 `#recordings` 等地址不切页（现在支持地址栏切页并回写地址）；回放区 3D 模型盖住头部相机（`aspect-ratio` 与最小高度冲突）；任务描述只是占位文字导致导入被浏览器拦下（改为默认值，并记住上次填写）；导出名称需手填（按录制时间建议不重名的名称）；下载时没有进度（显示大小和已用时，列表标出已在本机的录制并默认选中未下载的）；在其他页面切换连接或重启后，录制页操作才提示「请刷新」（实时状态带连接版本号，页面自动同步）；重启训练台后下位机连接丢失（保存在不进 git 的 `web/robot.local.json`）；数据集和任务表格每 2.5 秒重建导致按钮点击落空（内容不变不再重建）；窄屏数据集名称逐字换行。
- 390 像素深色模式下七个页面均无横向溢出。

## 2026-11-16 · 网页直接执行控制器、站立和 VR 启停

- 四个操作入口接入后台 SSH 执行，逐项现场确认后提交，网页显示进行中的日志和退出结果。通过请求编号去重并限制单个在途操作，执行中阻止切换 SSH。刷新可恢复本次服务运行期间的执行状态，SSH 中断显示结果待确认。
- 已备份并更新下位机项目操作脚本，语法检查和 SHA-256 核验一致。启动与站立沿用既有前置检查，并接受本次操作对应的网页现场确认。
- 用本地执行替身和 Chrome 验证确认、取消、实时日志、重复请求、并发限制、失败结果、刷新恢复和窄屏弹窗。未在实机执行启动、站立或 VR 启停，实机动作待现场确认验收。

## 2026-11-16 · 训练台 SmolVLA 模板改为实测命令

- `web/commands.json` 的 SmolVLA 模板改为调用 `pipeline/smolvla/train_short.sh`，限定 LeRobot v3 数据集，默认 200 步、批量 4。`web/server.py` 增加 `{pipeline}` 占位符。`commands.json` 被整体重新排版，内容上只改了这一个模板。
- 在 Mac 上直接调用命令生成函数，确认 v3 数据集生成的命令正确，v2.1 数据集被拒绝。
- 未验证：没有从网页启动过，没有同步到训练机（训练机上运行的是 11-12 的旧版训练台，更新需要重启服务）。任务页按 `checkpoint-*` 目录找检查点，SmolVLA 的 `checkpoints/000200` 不会显示，loss 曲线能否从日志正确解析也未核对。

## 2026-11-16 · 修复下位机分步站立脚本版本不匹配

- 现场页面生成的 `stand` 命令对应新版接口，下位机现有旧脚本仅支持 `start`。已备份旧文件并更新 `~/kuavo_vla/operate/quest_session.sh`，通过语法检查、帮助输出和本地远端 SHA-256 一致性核验。
- 只读确认当前没有唯一的实机控制器，`/hardware/is_ready` 未设置，站立服务不存在。未执行运动启动或站立。现场需先在终端执行「启动控制器」并按提示确认，准备完成后再执行「站立」。

## 2026-11-16 · RTX 4090 跑通 SmolVLA 200 步短训

- 新增 [短训入口](pipeline/smolvla/train_short.sh) 和 [离线推理检查](pipeline/eval/smolvla_infer_check.py)。只读复用训练机已有的 `lerobot` 环境（0.5.2）和已缓存的 `smolvla_base` 权重，没有往共享环境里装东西，新文件都在项目目录内。v3 数据集同步到训练机后 SHA-256 一致。
- 与模板的差异：基座的相机名是 `camera1` 到 `camera3`，用 `--rename_map` 对应三路相机。该环境的 torchcodec 加载失败，视频解码改用 `pyav`。需要 `--policy.push_to_hub=false`。
- 先在 CPU 跑 2 步通过。用户确认后在 GPU 跑 200 步、批量 4，约 36 秒完成，退出码 0。loss 从第 10 步的 1.843 降到第 200 步的 0.277，第 200 步检查点已保存在训练机 `runs/20261116-163532-smolvla/`。当时显卡上有两个其他用户的任务占 5.4 GB，训练期间整卡峰值 8.5 GB，本任务约占 3.1 GB。
- 用该检查点在 CPU 上对首、中、尾三帧做离线推理，输出均为 `(50, 26)` 的有限值，四组平均绝对误差在 0.008 到 0.29 之间。日志保存在 `runs/smolvla-4090-200step/`。
- 未验证：数据只有 1 条演示且推理用的是训练过的帧，误差不代表泛化。检查点配置里状态维度仍记为基座的 6（实际输入 26 维，经补齐到 32 维后进入模型），部署前需核对。训练台的 SmolVLA 模板未改成实测命令，未从网页启动过。实验跟踪、开环评测图和推理服务（任务 6）未做。未连接机器人。

## 2026-11-15 · 增加 Mac 一键关闭训练台

- 根目录新增 `关闭训练台.command`，复用启动器和互斥锁，确认服务标识、项目路径及唯一监听进程后发送退出信号。重复关闭提示已关闭。
- 实测关闭成功、重复关闭及重新启动，健康接口恢复正常。检查了脚本语法。本地服务现已重新启动。

## 2026-11-15 · 增加 Mac 一键启动训练台

- 根目录新增可双击的启动入口，使用项目现有 Python 环境。后台服务健康检查通过后自动打开本机网页，重复启动复用同一服务，日志写入 `runs/.platform/server.log`。配置本机端口被其他服务占用时显示错误。
- 实测从未运行状态启动成功，系统打开网页命令返回成功。再次执行后监听服务 PID 相同，健康接口确认当前项目，概览接口正常。已检查脚本语法并更新项目入口说明。

## 2026-11-14 · 持久化 ASPIRE 模型凭据

- 将 Magpie 服务地址、DeepSeek 模型 ID 和 API 密钥存入本机 GNOME 登录密钥环。保留整组环境变量覆盖方式，模型任务只接收所需配置。
- 清除启动环境中的 ASPIRE 变量后重启工作台，确认密钥环自动加载成功，并通过工作台完成一次真实模型的仿真代码修订。未测试系统重启后的登录解锁或真机。

## 2026-11-14 · 接入 DeepSeek V4.1 Flash

- 本机 Magpie 代理的模型列表未返回 DeepSeek V4.1 Flash，补全接口实测接受 `workbuddy-ai/deepseek-v4.1-flash` 并返回相同模型 ID。用该模型重启 ASPIRE 工作台，密钥通过进程环境注入。
- 模型响应解析兼容 JSON 代码块，格式错误时重试一次。真实模型通过工作台完成自动改代码和进化搜索，留出场景平均 IoU 分别为 48.2% 和 97.6%，初始规则为 17.7%。核对两次成功运行的产物、工作台响应及服务日志，均未发现密钥。未操作真机。

## 2026-11-14 · 重新启动本地 ASPIRE 工作台

- 在本地后台启动工作台，监听 `127.0.0.1:8765`。通过 HTTP 核对首页、9 条运行记录、1082 帧 Bag 索引和 2348 个仿真点云点。服务报告模型 API 尚未配置。本次未启动 ASPIRE 任务或连接机器人。

## 2026-11-14 · 接入 ASPIRE 智能体修订与进化搜索

- 工作台新增自动改代码和进化搜索。当前候选是 MuJoCo 红瓶的 RGB 分割表达式。模型根据开发场景的 IoU、误报和漏报提议修订。本地进化运行两代，按开发场景分数筛选，最后评测留出场景。选中代码及各轮评分保存到上游运行记录。
- 通过训练台 HTTP 接口实跑本地进化，评测 13 个不同候选，留出场景平均 IoU 为 95.8%，初始绝对阈值为 17.7%。用本机模拟 Chat Completions API 验证自动改代码和模型参与的进化搜索，核对两轮反馈、无效候选拒绝和密钥不进入输出。未配置真实模型端点，未验证真实模型响应、浏览器视觉、抓取或真机。

## 2026-11-14 · 接入 ASPIRE 本地工作台并复核 Bag 中的狗

- 已设置并触发北京时间凌晨 2 点的一次性续作。对 Release Bag 建立 1082 帧只读回放索引。左腕多个抽帧可见狗靠近机械手，尚未确认抓取。工作台提供 8 个抽查位置和三路相机切换。
- 通过训练台 HTTP 接口实跑 MuJoCo RGB-D、Bag 回放和红瓶分割规则对比，检查上游 RunRecorder 的调用、评测结果及技能记录持久化。固定的相对红色阈值在 2 个留出仿真场景的平均 IoU 为 97.1%。本地技能笔记保持待验证。
- 修复本机 Python 3.10 读取 Bag 时缺少 `hashlib.file_digest` 的问题。服务已重启，接口与 JavaScript 语法已验证，浏览器视觉未验收。未运行真机、共享 GPU 或上游智能体自动改码与进化搜索。

## 2026-11-14 · 展示 ASPIRE 仿真观测

- 本地训练台新增 ASPIRE 页，读取最新完整的仿真记录，展示头部 RGB、深度、瓶子掩膜和可旋转点云。用 CPU 重新生成预览产物，核对 2348 个点和 0.20 毫米仿真表面误差 P95。
- 本机服务已重启。通过 HTTP 检查预览数据和四个媒体接口，确认非法运行编号返回 404。使用隔离脚本检查加载、旋转、重置和空状态。应用内浏览器未授权访问，未做浏览器视觉验收。未运行抓取或连接机器人。

## 2026-11-13 · 验证 Kuavo v45 的 ASPIRE 仿真观测

- 用户确认目标仓库为 `NVlabs/ASPIRE`，复查 `main` 仍指向 `fa00f0e`。加载乐聚官方 v45 MJCF，通过本地 Mesa CPU 渲染读取双臂各 7 轴与 640×480 仿真 RGB-D。观测脚本在内存中添加头部相机、静态桌面与圆柱瓶。
- 使用上游 `CameraObservation` 和 `mask_to_point_cloud`，将仿真真值掩膜投影到 `base_link`，得到 2348 个点，到瓶子表面距离的 P95 为 0.20 毫米。核对了相机图、深度、掩膜、关节数据和输出清单。记录保存在 `runs/aspire/sim/`。
- 该 MJCF 缺少独立手指关节。未验证瓶子检测、动力学抓取、控制器、真实相机标定或真机运动。

## 2026-11-13 · 试接 NVIDIA ASPIRE v1.0 的回放记录器

- 核对 NVIDIA 官方 `main` 的 `fa00f0e`，提交标题为 `ASPIRE v1.0 release`，GitHub Releases 列表为空。微信文章被浏览器站点安全策略拦截，未确认文章所指仓库。上游源码固定到本地 `.venv/aspire-upstream`，通过 `src` 导入记录器。
- 新增 `pipeline.aspire.replay`，复用本项目 Bag 对齐和诊断，并调用上游 `RunRecorder` 与 `TaskContext`。真实 Release Bag 对齐 1082 帧，抽样 4 帧，核对 28 轴姿态、26 维状态与录制指令、12 张 640×480 图、8 个调用事件和清单中 28 个文件的 SHA-256。越界帧被拒绝且未创建输出目录。
- 当前验证覆盖离线回放和记录。上游 `CameraObservation` 需要标定 RGB-D，`RobotState` 需要本体标识、各臂末端位姿与单值夹爪状态。Kuavo 的 6 维灵巧手及仿真接口仍需适配。未启动模型服务、仿真、真机或训练任务。

## 2026-11-13 · 检查 ASPIRE 的 Release 录制

- 下载私有仓库 `bag` Release 的 234,817,496 字节 ROS1 Bag 到 `datasets/aspire/`，SHA-256 与 GitHub 一致。在本地 `.venv` 安装项目固定的 `rosbags`，复用对齐和诊断逻辑，得到 72.340 秒录制中的 1082 个对齐帧。三路 JPEG 和两路状态连续性通过。右腕有 4 处约 132–134 毫秒间隔。Bag 缺少深度、相机标定、TF 和电机故障码。
- 抽看三路图像及最后 10 秒，腕部画面有带红标的瓶子，未确认抓起。分析 JSON 和抽帧图保存在 `runs/aspire/`。整理 [ASPIRE 落地方案](docs/ASPIRE落地方案.md)，核对 NVIDIA 已公开 YAM 示例。未运行检测器、仿真或真机，未连接机器人及训练机。

## 2026-11-13 · 启动本地 Kuavo 训练台

- 使用本机 Python 3.10 启动训练台，监听 `127.0.0.1:8765`。HTTP 验证首页、姿态脚本、3D 模型配置与网格、录制列表接口均返回 200。当前环境未安装 `rosbags`，未测试 Bag 导入或回放，也未连接机器人或训练机。

## 2026-11-13 · 从 GitHub 同步本地项目

- 本地 `main` 从 `36bd800` 快进至 `2a939ab`，与 `origin/main` 指向同一提交。确认 `.env`、`datasets/`、`runs/` 仍被 Git 忽略。`git diff --check` 在此次拉取的 Three.js 文件中报告 5 处行尾空白。未运行应用测试，也未连接机器人或训练机。

## 2026-11-13 · 实时连接诊断与录制 3D 联动

- 实时页区分 SSH、ROS 心跳、关节反馈及三路相机状态。录制页对齐帧同时驱动三维模型、三路图像和动作曲线，支持按相机间隔、对齐跳帧、关节中断和电机故障记录跳转。旧索引从原始 Bag 补建。录制脚本新增电机故障话题。
- 使用现有真实 Bag 验证 1082 个 28 轴姿态和 4 处相机间隔异常。Chrome 验证进度跳转、异常定位、旧 Bag 缺少电机数据的提示、连接诊断分支和窄屏布局。用测试 Bag 验证电机故障区间、关节缺失与对齐跳帧。截图保存在 `runs/replay-diagnostics-verification/`。实机 SSH 超时，ROS 实机取流未验收，录制脚本尚未同步到下位机。

## 2026-11-13 · 修复 3D 模型肩部和躯干缺面

- 对比原版 s45 STL 与降面版本，确认降面破坏了肩部与躯干外观。重新打包官方全部三角形，仅合并重复顶点，并使用 gzip 传输。关节层级与角度映射沿用现有实现。
- 在 Chrome 检查 650 和 1280 像素下的正面及侧面，并核对 HTTP 解压内容与完整网格字节一致。截图保存在 `runs/kuavo-mesh-verification/`。本次验证为离线参考姿态。

## 2026-11-13 · 实时页接入 Kuavo 4 Pro 网格模型

- 用乐聚 s45 URDF 关节树和视觉网格替换原先的姿态示意，加载本地 Three.js 渲染器。概览跟随 28 轴数据，实时页支持旋转、缩放、正面、侧面和重置，同时保留三路相机并显示接收时间。无新关节数据时实时页回到参考姿态。
- 用 Chrome 和真实 Bag 提取的两组 28 轴样本及三路图像验证姿态变化、相机联看、断线回退与 390 像素布局。截图位于 `runs/kuavo-3d-verification/`。登记的下位机 SSH 超时，实机联看、基座 TF 和 Gazebo 闭环未验收。

## 2026-11-13 · 在概览自定义存储目录

- 增加数据集和训练输出目录的编辑及恢复默认入口。后端验证目录可写，保存到本地配置，原有文件保留在原路径。本地训练或数据写入期间禁止切换。
- 在隔离服务中用 Chrome 验证带中文和空格的路径、刷新后保留、错误路径拦截、恢复默认。实际运行管线自检，核对任务记录写入自定义目录，并验证任务运行时拒绝切换。未改动正式目录配置，未运行模型训练。

## 2026-11-13 · 调整实时面板、分步操作和相机开关

- 姿态与现场控制面板在双栏等高，窄屏改为单栏。删除面板内两段 VR 关闭和恢复说明，命令默认折叠，仍可直接复制。控制器启动、站立和进入 VR 分开生成命令，下位机项目脚本保留一键入口及现场确认。
- 三路相机预览默认关闭，支持独立和批量启停，首页相机入口会开启对应预览。网页关闭预览后退出对应 ROS 订阅，关节等遥测持续更新。
- 在 Chrome 验证四条命令的复制与折叠、723 像素双栏对齐、320 像素无横向溢出，以及单路、批量与首页相机入口。用本地替身验证分步命令的阶段隔离、前置检查和 ROS 相机订阅切换。截图保存在 `runs/live-panel-verification/`。下位机有线和无线 SSH 均超时，未同步新版脚本或验证实机操作及取流。

## 2026-11-13 · 训练台接入实时姿态、SSH 选择和 Bag 下载

- 概览和实时页以 28 个实测关节角驱动姿态示意，参考乐聚公开 s45 URDF 的关节轴和主要连杆偏移。过期后显示等待状态。实时页新增 Quest 骨骼帧状态，以及复用既有脚本的只读状态查询、启动与关闭 VR 命令。实机启动和站立保留终端现场确认。
- 实时页可选择 SSH 用户、主机、端口和网卡。录制页复用同一连接，可直接下载最新已保存的 Bag，也可选指定录制。下载完成校验大小和格式，按 SHA-256 保存，自动选入导入表单。已更新训练台说明和 Quest 手册。
- Chrome 使用真实试录的两组 28 轴反馈验证两处姿态、断流回退、SSH 切换、命令复制和 320 像素布局。在隔离的本机 SSH 服务上通过网页下载真实 224 MiB Bag，验证按选定文件及按最新文件两条入口，源文件与下载文件 SHA-256 一致。另验证了路径穿越、过期连接及跨站请求被拒绝。证据保存在 `runs/robot-console-verification/`。
- 下位机登记的无线和有线 SSH 地址均超时，实机实时数据、现场状态查询和从实机下载尚未验证。未执行实机启动、站立、VR 启停或恢复命令。

## 2026-11-13 · 将乐聚夸父本体融入训练台首页

- 复用项目内乐聚手册的 Kuavo 4 Pro 产品图，加入头部与双腕相机定位入口，并展示项目实际使用的关节数、相机数和训练帧率。
- 在本机 Chrome 核对产品图加载、三路相机入口定位、真实录制入口，以及桌面和 320、390 像素窄屏布局。验收截图保存在 `runs/kuavo-robot-design-verification/`。本次未验证实时相机取流，也未同步训练机。

## 2026-11-13 · 更新训练台视觉与响应式布局

- 统一训练台的侧栏、蓝色主题、卡片、表格、表单和相机画面样式。概览显示真实的数据集和任务计数，并提供实时机器人与录制导入入口。移动端改为顶部导航，支持系统浅色和深色模式。
- 在本机 Chrome 检查桌面浅色和移动端深色，验证 320 与 390 像素宽度下七个页面可切换且无整页横向溢出。使用已有真实录制检查三路画面、导出来源和数据集列表，并核对 GR00T 命令预览。截图保存在 `runs/frontend-style-verification/`。本次仅更新本机前端，未部署到训练机或运行训练。

## 2026-11-12 · 在本地网页集成实时监看、数据处理和训练结果

- 增加下位机只读 ROS 监看，支持头部和双腕画面、关节与灵巧手反馈、动作指令、电机故障码和控制器就绪状态。Mac 直连网卡取得机器人网段地址后优先走有线。实测登记的无线地址及机器人有线地址的 SSH 均超时，Chrome 验证了断线提示，三路实时画面和遥测待现场连通后验收。
- Chrome 在隔离目录直接上传真实的 72.3 秒 bag，验证三路回放，并从当前录制跳到导出，生成 1083 帧的 LeRobot v3 和 GR00T v2.1。
- 同一网页的任务页通过现有 SSH 转发读取真实训练结果，确认上次任务进度为 1/20、显存不足，loss 和检查点未记录。GR00T 短训改为逐步记录 loss，启动器已同步到训练机。本次未启动训练或下发运动命令。截图保存在 `runs/platform-integration-verification/`。

## 2026-11-12 · RTX 4090 实跑 GR00T 短训

- 使用 SSH 密钥连到当前训练机，按用户确认的 `~/LZX/kuavo_vla` 部署训练台和 v2.1 数据。同步后 11 个数据文件 SHA-256 一致，训练机现有 GR00T 环境通过 CLI 和双臂相对统计检查。训练台只监听回环地址，通过 SSH 转发查看。
- GPU 空闲后从训练台启动。首轮卡在共享环境的 DeepSpeed 缺 CUDA 工具包。项目内新建环境链接复用已有包并排除单卡无需的 DeepSpeed，未改共享环境。第二轮原版 AdamW 分配优化器状态时显存不足。
- 增加可选 8 位 AdamW，独立环境内安装并核验 bitsandbytes。第三轮同一基座、数据和训练范围完成 1/20 步，随后其他任务占用显存，第二步反向传播 OOM。平台确认退出码 1、未写 loss、未生成检查点。此后连续观察未等到稳定空闲时段，未继续启动。三轮日志保存在 `runs/groot-4090-20step/`。

## 2026-11-12 · 接入 GR00T N1.7 短训配置

- 新增 Kuavo 本体配置，注册三路相机、任务文本和 16 步四组动作。左右臂用关节空间相对动作，左右手用绝对值。训练台对 GR00T 仅提供 v2.1 数据集，默认 20 步、批量 1、冻结视觉和语言骨干，只训投影层和动作头。短训保存第 20 步检查点，任务页可显示检查点路径和保存的 loss 步数。
- 用 NVIDIA 固定版本的 CLI 解析了平台命令，并用真实导出数据的本地副本生成左右臂相对统计。官方读取器读回三路相机及任务文本，抽取的 16 步动作样本为 `(1,16,7)`、`(1,16,6)`、`(1,16,7)`、`(1,16,6)`。Chrome 验证了筛选、默认值、预览和本机环境缺失提示，证据保存在 `runs/groot-training-verification/`。
- 训练机登记的 SSH 入口在密钥认证前断开，绑定 Wi-Fi 重试被拒绝连接。未能查看训练机当前显卡和磁盘，也没有训练机项目工作目录确认。未上传数据、下载权重、占用 GPU 或运行训练。本次验证的是训练输入和平台入口，基座加载、模型输出形状、真实 loss 和检查点尚未验证。

## 2026-11-12 · 跑通 LeRobot v3 和 GR00T v2.1 导出

- 训练台新增导出页和 API，使用乐聚转换器采用的 LeRobot 写入接口，把现有 Kuavo 对齐结果写成 v3，再调用固定版本且校验过 SHA-256 的 NVIDIA 官方转换器生成 v2.1 并写入 `meta/modality.json`。核对 LeTools-Learning 为 GPL-3.0，kuavo_data_challenge 仓库未标明许可。本项目复用本地对齐代码和 LeRobot 的公开接口。两种数据集在页面分开展示，拒绝覆盖已有名称。
- 在 Chrome 用 20:19 的真实 bag 完成两步导出，两次 API 均返回 201。产物为 `datasets/kuavo-bottle-trial-v3/` 和 `datasets/kuavo-bottle-trial-v3-groot-v21/`，均为 1 条、1083 帧、15 Hz。原索引 1082 帧，本次首尾静止判定为 0 帧，固定 15 Hz 重采样后为 1083 帧。两种格式逐帧状态、动作、时间戳及任务索引一致，六个 MP4 均为 1083 帧。
- 用 LeRobot 0.4.4 和 NVIDIA 官方 `LeRobotEpisodeLoader` 在 Mac 读回首、中、尾的三路图像及任务文本，对比了四组状态和动作。导出值有限、手部在 0 到 1。截图存于 `runs/export-ui-verification/`，记录仍为待复核。本次未执行模型训练、标准数据集编辑或训练机部署。

## 2026-11-12 · 跑通本地训练台的录制与回放

- 在现有训练台接入 bag 导入、三路同步回放、进度定位、26 维状态与动作曲线、话题检查及人工复核。操作步骤写入 [训练台手册](web/README.md)，更新了平台设计的页面现状。
- Chrome 从空目录导入真实的 72.340 秒 bag，验证 1082 个对齐帧、三路图像、播放和暂停、拖动定位、复核结果刷新后仍在、移动端布局及既有训练自检任务完成。验收截图保存在本机 `runs/recording-ui-verification/`。正式录制仍待人工复核。
- 本地服务运行在 `127.0.0.1:8765`。未部署到训练机，LeRobot v3、GR00T 导出和真实模型训练待接入。

## 2026-11-12 · 接通平台录制数据后端

- 在现有本地训练台加入 ROS1 bag 导入、话题连续性检查、三路相机与 26 维状态和动作对齐、分页查询、图像读取和人工复核。按 SHA-256 去重，已导入的回放索引保存在 `datasets/raw-episodes/`。记录了安装步骤和接口。原始 bag 仍保存在 Mac 下载目录。
- 用 20:19 的 72.340 秒真实 bag 验证，三路相机共同覆盖 72.208 秒，得到 1082 个对齐帧。通过 HTTP 检查全部帧的维度与灵巧手范围，抽解码三路共九张图，验证重复导入、复核更新、无效路径和既有训练台查询。另用独立目录验证从原件重新导入和损坏文件拒绝。试录的抓取结果仍待人工复核。
- 本次完成录制数据接口。LeRobot 和 GR00T 导出、训练与前端回放待接入。未连接机器人或训练服务器。

## 2026-11-12 · 将最新试录拷到 Mac

- 将 20:19:18 开始的试录拷到 Mac 的 `~/Downloads/kuavo-bags/pick_up_the_water_bottle_trial_20261112-201918-816113816.bag`。文件大小 234817496 字节，与下位机原件的 SHA-256 一致。

## 2026-11-12 · 核对 20:19 的新增录制

- 下位机已保存 `pick_up_the_water_bottle_trial_20261112-201918-816113816.bag`，20:20:32 写入完成，时长 72.340 秒。连续性检查通过，三路相机约 15 Hz，关节、灵巧手反馈和两路动作指令均有记录。未回看画面确认是否抓取成功。

## 2026-11-12 · 验收两段 Quest 抓水瓶试录

- 下位机新增 `200744-354047066` 和 `200932-642980765` 两段已保存的 bag，时长 38.485 秒和 44.773 秒。两段均通过连续性检查，三路相机约 15 Hz，关节和灵巧手反馈齐全，手臂与灵巧手指令及反馈都有数值变化。
- 抽看三路相机画面。第一段未看到抓起水瓶，第二段右腕画面能看到瓶子靠近手部，但未确认机器人夹稳并提离桌面。两段可用于验证采集链路，暂计 0 条已确认的成功演示。未改动原始 bag。

## 2026-11-12 · 只读排查 Quest 手臂接管

- 首次状态检查显示站立正常，Quest 骨骼帧未通过检查。VR 接收日志多次出现握手成功后等待数据超时。复查时 IK 节点在线，收到手柄和骨骼消息及手臂轨迹，抽样 28 项电机错误码为 0，手臂模式从 `[1, 2]` 切换为 `[2, 2]`（外部控制）。本次未发送按键或运动命令，未确认现场手臂是否实际跟随。

## 2026-11-12 · 一键录制支持不限时

- 一键脚本的 `record` 增加 `--unlimited`，复用录制脚本的无时长参数模式。省略选项仍默认 30 秒。[Quest 手册](docs/kuavo-basic/Quest一键启动与录制.md)补充新命令与旧版用法。
- Bash 语法、ShellCheck 和帮助输出通过。隔离检查确认默认 30 秒、显式 60 秒、不限时三种参数传递正确，且不限时录制仍会在站立、电机或 Quest 检查失败时退出。下位机 SSH 超时，本次未同步或实机试录。

## 2026-11-12 · 补充无时长上限的录制用法

- 在 [Quest 手册](docs/kuavo-basic/Quest一键启动与录制.md)补充直接调用现有录制脚本、按 `Ctrl+C` 保存的命令。核对了直接调用省略秒数时的参数处理、一键入口的 30 秒默认值和手册命令的 Bash 语法。本次仅更新文档，未连接实机试录。

## 2026-11-12 · 补充录制时长设置

- 在 [Quest 手册](docs/kuavo-basic/Quest一键启动与录制.md)补充时长参数示例、省略参数默认 30 秒和提前停止保存的步骤。核对脚本默认值、参数格式和手册命令的 Bash 语法。本次仅更新文档，未连接实机试录。

## 2026-11-12 · 补充 bag 拷贝到 Mac 的命令

- 在 [Quest 手册](docs/kuavo-basic/Quest一键启动与录制.md)补充单文件和按任务批量复制命令，默认保存到 Mac 的 `~/Downloads/kuavo-bags/`。核对了保存路径、登录文档链接、网卡绑定选项和 Bash、Zsh 语法。下位机的只读 SFTP 检查连接关闭，实际传输未验证。

## 2026-11-12 · 补充下位机手动录制说明

- 在 [Quest 手册](docs/kuavo-basic/Quest一键启动与录制.md)补充 VR 启动后手动开录、在录制终端停止并保存，以及查找 bag 文件的步骤。核对录制命令、时长参数和文件路径与脚本一致，并检查手册中的 Bash 命令语法。本次仅更新文档，未连接实机或试录。

## 2026-11-11 · 复查一键启动后的站立状态

- 18:28 只读核对：18:26 启动的实机控制器仍在运行，EtherCAT 已进入 `OP`，日志显示 28 个电机使能，抽样错误码均为 0。控制台出现等待站立提示，`/hardware/is_ready=0`，短时未收到 MPC 观测。步态查询虽然返回 `stance`，现场尚未进入站立反馈。未发送站立指令。

## 2026-11-11 · 独立整理 Quest Markdown 手册

- 将一键启动、Quest MR 按键、录制、验收、退出和实测状态整理到 [Quest 3 一键启动与录制](docs/kuavo-basic/Quest一键启动与录制.md)，更新原控制方法和 pipeline 的文档入口。核对命令、相对链接和脚本参数。本次仅更新文档。

## 2026-11-11 · Quest 直连试录与一键控制台入口

- 以头显 Wi-Fi IPv4 指定地址后收到 Quest 骨骼帧。保留试录 `~/kuavo_vla/bags/pick_up_the_water_bottle_trial/pick_up_the_water_bottle_trial_20261111-181623-990562626.bag`。时长 44.756 秒，三路相机各 671 帧。关节和手部反馈在约 17 秒处中断，控制器日志记录严重电机错误并触发软件急停。未定位硬件故障原因。试录不计入成功演示，停止了本次 Quest 进程。
- 新增 [Quest 控制台脚本](pipeline/operate/quest_session.sh)，部署到下位机 `~/kuavo_vla/operate/`。复用录制脚本，增加现场确认、避免重复启动、步态和电机错误码检查、Quest 直连、录制、验收与停止 VR 入口。补写 [VR 操作手册](docs/kuavo-basic/控制方法.md#一键启动与录制)。
- 验证 Bash 语法和 ShellCheck，核对部署文件哈希。实机下位机验证状态查询、无站立反馈时拒绝录制、无交互时拒绝启动、非法 IP 拒绝和无 VR 实例时的退出分支。新验收入口通过静止预检，正确拒绝这次反馈中断的真实 bag。新脚本的实机启动到完整抓取仍待电机故障排查后验证。

## 2026-11-11 · 恢复 Quest Python IK，等待头显数据

- 用户报告头显已连接。下位机复查仍无骨骼帧，VR 终端记录 `/ik_ros_uni` 因找不到 `pydrake` 退出。
- 用系统 Python 实际导入了预装的 `/opt/drake/lib/python3.8/site-packages/pydrake`。只重启本次 Quest 实例，在其进程环境加入 Drake 的 Python 和共享库路径。复查 `/ik_ros_uni`、`/monitor_quest3` 均已运行。更新[控制方法](docs/kuavo-basic/控制方法.md)的 VR 启动环境。
- 重启后短时仍未收到头显骨骼帧，完整演示和 bag 验收尚未执行。

## 2026-11-11 · 控制台站立成功，Quest 接收端等待连接

- 现场确认后调用一次 `/humanoid_controller/real_initial_start`，返回成功。复查 `/hardware/is_ready=1`、步态为 `stance`，收到 MPC 观测。站立前抽查 28 项电机错误码均为 0。
- 从独立的 `vr_remote_control:quest` 窗口启动 Quest Python IK。三路相机和灵巧手均有实时数据，Quest 接收端在广播等待。初次抽查尚未收到头显骨骼帧，未开始抓取试录。

## 2026-11-11 · 单次重启通过准备状态检查

- 现场重新确认后，在 `humanoid_robot:retry` 启动一套控制器。18:06:39 的启动日志显示 RuiWo 初始化成功、EtherCAT 扫到 14 个从站，并从 `INIT` 进入 `OP`。此次启动未复现前一次段错误，触发原因仍未定位。
- 复查只有一套实机控制器，28 个电机使能、0 个错误，关节、灵巧手和电机状态均收到消息。控制台等待首次站立，`/hardware/is_ready=0`。未触发站立、Quest 或试录。两次启动日志和崩溃转储保留。

## 2026-11-11 · 实机试跑卡在 EtherCAT 初始化

- 下位机可连接，三路相机均收到实时帧，录制和验收脚本的校验值与本地一致。现场确认后，在 `humanoid_robot:controller` 中以系统 Python 3.8.10 启动一套控制器。
- 18:02:49 的实机启动通过 `xacro`，RuiWo 执行器初始化成功，EtherCAT 扫到 14 个从站，随后在 `INIT` 阶段退出。内核记录 `EcMasterJobTask` 段错误，现有 core 的回溯为 `memmove` 及两帧 `libros_hardware_plant_cxx.so`。该库未含调试符号，Build ID 为 `6f2fc65714a2e894f1438b1f3666e168d79ddf2b`。内核为 `5.15.158-rt76`。尚未定位触发原因。
- 下位机保留启动日志 `/root/.ros/stdout/2026-11-11_18-02-49/stdout.log` 和 core `/root/.ros/coredumps/12101/core.EcMasterJobTask.12244.1794391385`。复查实机控制器已退出，关节反馈无发布者。本次未触发站立、启动 Quest 或录制新演示，完整流程待故障定位后验证。

## 2026-11-11 · 修正 Conda 终端启动 ROS Noetic 的流程

- 用户从 `lab` 的 Conda `base` 启动控制器时，Noetic 的 `xacro` 误用 Python 3.13，在生成 `robot_description` 时退出。站立参数和接口未建立。
- 在下位机以干净的 root Bash 加载系统 Python 3.8.10。实际执行原失败的 `xacro` 命令通过，`roslaunch --nodes` 成功解析出控制器、硬件和 H12 节点。更新[控制方法](docs/kuavo-basic/控制方法.md)的控制器和 VR 环境步骤。本次未运行实机启动命令，保留原故障日志。

## 2026-11-11 · 补录机身上电顺序

- 对照乐聚的 Kuavo 4 Pro 电气接口说明和遥操教程，在[控制方法](docs/kuavo-basic/控制方法.md)补入吊挂准备、机身开机、电池指示和驱动上电步骤，与现有控制台启动、站立和试录流程衔接。此次仅核对文档，未执行实机开机。

## 2026-11-11 · 补全控制台站立确认和 Quest 操作

- 补全[控制方法](docs/kuavo-basic/控制方法.md)中的三窗口流程、控制台站立服务、就绪值与步态检查，以及 Quest 绝对跟随的操作边界。
- 本次通过下位机直连和上位机跳转均未连通，无法复查当前是否站稳。沿用前次实测过的启动配置和录制入口，未启动控制器、发布运动指令或录制。

## 2026-11-10 · 记录不依赖 H12 的 Quest 启停与录制流程

- 在[控制方法](docs/kuavo-basic/控制方法.md)增加 Bash 操作流程，复用现有 Quest Python IK、`record_episode.sh` 与 `check_bag.py`，区分实机控制器、VR 和录制窗口。
- 下位机只读核对当前实机已就绪，Quest 启动文件能解析出监控及 IK 两个节点，三路相机都收到一帧，录制和验收入口存在。当前已有 Quest 实例，但短时未收到头显骨骼数据。本次未启停节点或试录，尚未验证 Quest 遥操到录制的完整流程。

## 2026-11-10 · 站立恢复并检查 Quest 自动发现

- 只读确认现场恢复后的实机控制器运行，硬件就绪值为 1，MPC 观测和 H12 输入均可读取。
- 另一个终端已运行 Quest IK，`/monitor_quest3` 正在广播。命令行里的 `ip_address:=QUEST_IP` 未提供真实地址，本机源码会将其当作未指定地址并进入自动发现。短时订阅未收到头显骨骼或手柄数据，录制未启动。

## 2026-11-10 · 机身报警缓解后启动仍出现 CAN 超时

- 用户报告现场已恢复后，21:58 的启动输出 `/root/.ros/stdout/2026-11-10_21-58-17/stdout.log` 显示 RuiWo CAN 适配器打开成功，但 ID 1 至 e 仍全部报 `BM_ERROR_BUSTIMEOUT`，清故障码和使能失败，执行器初始化返回 3。此后控制器退出。
- 复查时 USB-CAN 可枚举，实机控制器未运行，`/hardware/is_ready=0`，关节话题无发布者，未发现可读取的电池或驱动供电话题。本次只读，尚未核实驱动电源输出、实体急停或 CAN 物理链路。

## 2026-11-10 · 重启后复现 RuiWo CAN 超时

- 下位机开机时间为 21:51:41。21:53:20 启动的 H12 实机实例未进入准备状态。实际启动输出 `/root/.ros/stdout/2026-11-10_21-53-20/stdout.log` 记录 RuiWo ID 1 至 e 均报 `BM_ERROR_BUSTIMEOUT`，清故障码失败，执行器初始化返回 3。21:53:35 管理器退出，随后出现卸载告警和清理进程的信号记录。
- 复查时 USB-CAN 仍可枚举，未发现运行的实机控制器，`/hardware/is_ready=0`，关节话题无发布者。未确认电机供电、急停状态、CAN 链路或机身鸣响的具体原因。未再次启动或复位。

## 2026-11-10 · 机身持续鸣响排查

- 用户确认是机器人本体的滴滴声或尖鸣。只读抽查上下位机均未发现音频播放设备被占用。实机控制器仍未运行，`/hardware/is_ready=0`，关节话题无发布者。
- 乐聚 Kuavo 4 Pro 电气接口说明列出换电板蜂鸣器的低电量或电池拔出、过温、过流提示。当前缺少现场指示灯和鸣响节奏，未确认声音来源或保护类型。未重启、复位或发送控制指令。

## 2026-11-10 · 控制器退出后状态复查

- 下位机日志显示，站立后的控制器于 21:46:45 因必需的 `nodelet_manager` 退出而关闭。21:47:11 有一次启动，硬件节点加载失败，该实例于 21:47:27 退出。尚未核实两次退出的底层原因。
- 复查时无实机控制器运行，`/hardware/is_ready=0`，关节话题无发布者，短时未收到 H12 输入或 MPC 观测。Quest 遥操和录制均未运行，只有先前静止预检文件，抓水瓶演示仍为 0 条。本次只读检查。

## 2026-11-10 · 记录 H12 启动和下位机 Bash 操作

- 在[控制方法](docs/kuavo-basic/控制方法.md)补录本机 H12 启动命令、单实例检查、首次站立与接触力保护后的重试入口，并区分启动控制台与另开的 SSH Bash。
- 只读复查当前运行实例使用 H12 手动启动配置，硬件就绪值为 1，收到 MPC 观测。核对了下位机已有的键盘脚本、`/joy` 发布者、IK 节点及头部命令的消息类型和角度单位。当前站立后的复查已通过，键盘操控、头部回中示例和 Quest 遥操仍未进行实机验证。

## 2026-11-10 · 首次站立后复查

- 用户完成现场操作后，只读确认 `/hardware/is_ready=1` 且收到 MPC 观测，H12 信号正常。当前未发现 Quest 骨骼数据发布或录制进程，下一步是连接 Quest 3 做试录。

## 2026-11-10 · H12 按键收到但再次触发站立保护

- 当前控制器仍在运行。H12 的 `sbus_state=1`，`/joy_node` 已订阅，采样中的 E、F 分别在最左和最右。
- 21:38:58 日志记录 H12 成功调用站立服务，随后再次报 `ready_stance` 映射错误。左脚接触力约 134.89 N，低于 140.88 N 阈值，控制器退回下蹲等待。复查 `/hardware/is_ready=0`，短时未收到 MPC 观测。H12 的状态切换发生在该保护之前。
- 未发送指令或重启。现场接触条件调整和再次站立未验证。

## 2026-11-10 · CAN 超时后复查启动状态

- 只读确认下位机已有一套 H12 实机控制器运行，H12 输入正常，关节与灵巧手反馈均恢复。一次电机错误码采样的 28 项均为 0。
- `/hardware/is_ready` 为 0，短时未收到 MPC 观测，尚未验证站稳。本次未启动控制器或发送控制指令。

## 2026-11-10 · 重复启动与 RuiWo CAN 超时

- 下位机日志显示，21:28 启动的 H12 实机控制器仍在运行时，21:34:22 又启动了一套相同配置。原控制器和 H12 发布者随后因同名 ROS 节点注册被关闭。后一次启动报告多个 RuiWo 电机 `BM_ERROR_BUSTIMEOUT`，清故障码和使能失败。两者的时间顺序已核实，尚不能确认 CAN 超时是否完全由启动重叠引起。
- 只读复查未发现运行的实机控制器、关节反馈发布者或 H12 输入话题。BUSMUST USB-CAN 设备仍可枚举，未发现进程持有设备。设备枚举无法验证电机供电、急停状态或 CAN 总线实际通信。未重启、未复位设备、未调用运动接口。

## 2026-11-10 · 核对 H12 按键及站立保护

- 只读核对运行中的 H12 进程使用 OCS2 配置和本机按键映射，补充[控制方法](docs/kuavo-basic/控制方法.md)中的步态、VR 录包和楼梯快捷键。未发送按键或运动指令，未逐个实机验证。
- 控制台记录一次 H12 站立服务成功调用，随后站立保护报告左脚约 140.37 N，低于 140.88 N 阈值，机器人退回下蹲等待，短时订阅未收到 MPC 观测。H12 还报了 `ready_stance` 键错误，下位机源码中该触发名缺少对应通道映射。两处现象均未改动或重试。

## 2026-11-10 · 恢复实机控制器和 H12 输入

- 收到用户恢复指令后，先确认无实机控制器进程，再在 `humanoid_robot:h12_recovery` 窗口以 `joystick_type:=h12 start_way:=manual` 启动一套控制器，保留原窗口的故障日志。
- 验证仅有一套实机启动进程。H12 日志确认初始状态为 `ready_stance`，收到接收器正常连接的输入，`/joy_node` 已订阅。关节和灵巧手反馈均已恢复，控制台等待首次站立，电机 28 个使能、0 个错误。EtherCAT 启动期间的冗余链路提示随后恢复并进入 `OP`。
- 未调用站立服务、发送按键或运动指令，未验证按键触发后的站立动作。

## 2026-11-10 · 仓库改为私有并补齐内容

- GitHub 仓库 `Shimmersss/Robot-Harness` 改为私有。此前公开期间只有首次提交，那次提交不含密码、登录地址、`reference/` 和官方手册副本。
- 补传了之前排除的三样：`machines.md`、`reference/kuavo-groot-deploy/`、`docs/kuavo-basic/official/`。README 增加"仓库的可见范围"一节，说明这三样只适合私有。
- 仍不进 git：`.env`（密码）、`datasets/`、`runs/`、`.claude/`。

## 2026-11-10 · H12 接管失败排查

- 只读核对了 ROS、控制台和 H12 监控日志。21:23 左右出现同名节点注册冲突，原实机控制器退出，原 H12 输入发布节点也收到了关闭请求。
- 复查时未发现运行的实机运动控制器进程，`/sensors_data_raw` 无发布者，`/h12pro_channel` 已不存在。保留的 `humanoid_robot` 会话只剩 shell。未重启控制器或服务，未发送运动指令，未验证恢复。

## 2026-11-10 · 核对 H12 首次站立入口

- 只读检查确认实机控制器仍在 `humanoid_robot` 会话运行。当前以 `start_way:=auto` 手动启动，`/manual_h12_init_state` 未设置，不能仅凭控制台的准备提示判断 H12 已同步到 `ready_stance`。下位机源码显示，H12 若仍在初始状态，站立键组合会先尝试重新启动控制器。
- 将这一区别补充到[控制方法](docs/kuavo-basic/控制方法.md)。本次未触发站立、遥操或录制。

## 2026-11-10 · 仓库框架与首次上传

- 新增 [README.md](README.md)（项目总览、进度、目录、系统构成、不在仓库里的东西）、[pipeline/README.md](pipeline/README.md)（各模块的作用、运行位置、对应任务和状态）、`.gitignore` 和 `machines.example.md`。
- 仓库是公开的。三台机器的登录命令和旧推理机的地址从文档里移到了本地文件 `machines.md`；文档里提到共用服务器上其他人目录和环境名的地方已改成不指名的说法。
- 不进 git 的内容：`.env`、`machines.md`、`reference/`（含其它服务器地址和相机序列号）、`docs/kuavo-basic/official/`（乐聚官方手册的副本）、`datasets/`、`runs/`、`.claude/`。
- 上传前对待提交的文件搜索了地址、账号、序列号和个人路径，没有命中。

## 2026-11-10 · 录制脚本与静止预检

- 新增 [录制脚本](pipeline/record/record_episode.sh)和 [bag 检查脚本](pipeline/record/check_bag.py)，部署到下位机 `~/kuavo_vla/record/`，核对了本地与远端文件校验值。
- 8 秒实机静止预检通过。证据保存在下位机 `~/kuavo_vla/bags/recording_preflight/recording_preflight_20261110-211124-939978235.bag`，约 25 MB，不计入演示。三路图像各 116 帧、约 15 Hz，共同覆盖 7.626 秒。关节 7726 条、约 1000 Hz，手部 1529 条、约 198 Hz。两个指令话题均为 0 条。
- 录制进程平均使用单核约 3.9%，采样期间 EtherCAT 平均周期维持约 500 微秒，暂保留原始关节频率。遥操负载、闭手读数、遥操指令来源和左右臂切片仍需实际演示确认。
- 检查脚本拒绝了从预检 bag 提取的单帧样本，正确报告缺话题和时长不足，临时样本已删除。预检后未发现仍在写入的 bag，等待现场站立和 Quest 3 遥操就绪。

## 2026-11-10 · 数据与训练平台设计

- 新增[数据与训练平台设计](docs/数据与训练平台设计.md)：可用的开源件、数据三层结构、九个页面、训练过程和结果要看什么、去噪的三种做法和先后顺序。各开源仓库只看了介绍和文档，没有读代码、没有运行、没有核对许可。
- 修改[计划书](docs/计划书.md)：任务 2 改为以乐聚官方转换器为基础，标准层用 LeRobot v3，GR00T 用仓库自带脚本转 v2.1；任务 5 加入实验跟踪和开环评测；任务 7 扩为平台第一版（浏览、实验、评测、导出）；任务 9 加入留出演示和按检查点的误差表；任务 10 加入试验记录。
- 这次只改了文档，没有执行任何任务。

## 2026-11-10 · 启动实机运动控制器

- 用户确认在现场、已吊挂且急停在手后，在下位机 `humanoid_robot` 会话中按现有 H12 流程启动实机控制器。终端进入等待首次站立确认的阶段，控制器保持运行。
- 启动日志显示 28 个电机使能、0 个电机错误。EtherCAT 初始化时报告冗余链路断开，随后报告链路恢复并进入 `OP`。部分碰撞几何仍出现解析错误，与计划书中记录的问题一致。
- 短时只读订阅收到 `/sensors_data_raw` 约 1000 Hz、`/dexhand/state` 约 198 Hz，3 秒内未收到 `/humanoid_mpc_observation`。未触发首次站立，未进行遥操和试录。

## 2026-11-10 · 实机运动控制器启动前检查

- 通过 SSH 只读检查下位机。ROS 主节点在线，机型参数为 45，H12 监控服务在运行。未发现实机运动控制器进程或 `humanoid_robot` 会话，`/sensors_data_raw` 当前没有发布者。
- 核对了下位机 H12 脚本使用的实机启动入口。等待现场确认，尚未启动控制器或触发站立，未验证准备状态和实时传感器反馈。

## 2026-11-10 · 计划书

- 新增[计划书](docs/计划书.md)，交给编码智能体执行：规则、环境、数据约定、十个任务及各自的验收标准，标出了哪些任务需要用户在场。新增 `AGENTS.md` 作为入口。
- 计划书是文档，其中的任务都还没有执行。训练命令和数据集格式版本两处标了"未核实"。
- 运动控制器在读完数据后已关闭，进程和 tmux 会话都已清理。

## 2026-11-10 · 上下位机只读检查

- 这台 Mac 已能免密登录上位机和下位机。新增[实测记录](docs/实测记录.md)：连接方式、机器人配置、机器上已有的 GR00T N1.7 部署脚本和 EVO-1 脚本。
- 按实测修正[操作学习方案](docs/方案.md)：末端为灵巧手、动作 26 维、三路相机、基座改为 GR00T N1.7、复用已有部署脚本。
- 5090 训练机也已能免密登录并做了只读检查：多人共用，有现成的 lerobot 环境，没有 GR00T 和 Kuavo 的仓库、权重或数据。
- 之前的 GR00T 权重和数据找不回，决定从头做。把下位机上的部署脚本复制到 `reference/kuavo-groot-deploy/`，据此写了[数据与训练管线](docs/数据与训练管线.md)：数据约定、要新建的环节、要在机器人上确认的事。
- 训练台的 GR00T 模板改为 N1.7；参数名对照过公开文档，未运行。
- 经用户确认后，在下位机 tmux 会话 `humanoid_robot` 里启动了运动控制器（与 H12 遥控器使用的命令相同），停在准备姿态，未站立。读到关节顺序、手部指令单位和各话题频率，写入管线文档第 3 节。
- 除启动控制器外没有发送其它控制指令，未改动三台机器上的文件。运动控制器未运行，实时关节数据未读取。

## 2026-11-10 · 操作学习方案与训练台

- 新增[操作学习方案](docs/方案.md)：抓矿泉水瓶和叠衣服两个任务，SmolVLA、GR00T、ASPIRE 三条路线，共用地基和阶段安排。方案未在机器人上执行。
- 新增本地[训练台](web/README.md)（`python3 web/server.py`）：扫描数据集、按模板启动训练、显示 loss 曲线和日志、停止任务。
- 已验证：自检任务从启动到完成、停止任务、数据集扫描（用临时样例，已删除）、跨站请求拦截、参数校验。SmolVLA 和 GR00T 的命令模板按记忆填写，本机无显卡和 lerobot，未做真实训练。

## 2026-11-09 · Kuavo 控制方法速查

- 新增[控制方法速查](docs/kuavo-basic/控制方法.md)，对照《机器人站立.docx》和乐聚手册记录实机启动、首次站立、H12、VR、键盘、桌面动作、ROS1、Python SDK 及 5-W 接口。
- 核对启动命令、按键的适用状态、本地链接和接口锚点。实机命令未执行。

## 2026-11-09 · Kuavo 基础调用资料

- 保存 15 页官方 Beta 手册、5 张站内插图，以及官方仓库固定提交的 5 个 Python 示例和许可证。覆盖启动与仿真、ROS1、Python WebSocket、H12/VR 和 5-W 专用接口。
- 添加[基础调用索引](docs/kuavo-basic/README.md)，按常用操作串联文档、接口和示例。
- 检查离线文档和索引的本地链接、插图、代码块和 Python 语法。验证范围为资料及示例文件，未连接机器人执行调用。
