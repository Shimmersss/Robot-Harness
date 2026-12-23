# Kuavo 训练台

本地网页，用来查看数据集、启动训练任务、看 loss 曲线和日志。录制数据后端支持导入 Kuavo ROS1 bag、检查话题、查询对齐后的图像和状态、动作，并保存人工复核结果。

Mac 上双击项目根目录的 [启动训练台.command](../启动训练台.command)。服务就绪后自动打开 <http://127.0.0.1:8765>，再次双击会复用已启动的服务。终端关闭后服务继续运行，启动日志保存在 `runs/.platform/server.log`。机器人连接在实时页选择。

概览页的「流程进度」按连接机器人、录制演示、下载到 Mac、导入与检查、人工复核、导出、同步训练机、训练、结果九步显示真实状态，每步有入口按钮。下位机录制列表每 60 秒、训练机信息每 20 秒刷新一次。地址栏可直接打开某一页，例如 <http://127.0.0.1:8765/#recordings>。

首次使用前准备项目环境，也可用下面的命令在终端启动。

关闭网站服务时双击根目录的 [关闭训练台.command](../关闭训练台.command)。脚本确认项目路径与监听进程后结束服务，重复关闭会提示已经关闭。再次使用时双击启动入口。训练任务及实机控制器通过各自的任务和现场流程管理。

```bash
uv venv --python 3.12
uv pip install -r web/requirements.txt
.venv/bin/python web/server.py
```

## 导入与回放

1. 打开[录制与回放](http://127.0.0.1:8765/#recordings)。左侧是录制列表，按录制日期分组，显示 bag 文件名、时长和复核结果；右侧是回放。页面会选中最近一次已导入的录制。窗口宽于约 1180 像素时列表固定在左侧，滚动页面也不会离开；更窄时列表在上方，可用回放标题旁的「上一条／下一条」切换。
2. 导入时展开顶部「下载与导入 Bag」。直接从电脑选择已保存的 `.bag`，或从导入目录的列表选择已有文件。填任务描述并点「导入」。上传的原件留在导入目录的 `uploads/` 下。没有任何录制时这一栏会自动展开。
3. 头部画面在左侧大图，左腕、右腕在右侧上下排列，进度条紧贴画面下方。点「播放」或拖动进度条，三路画面按同一个帧号更新。3D 模型和关节曲线在进度条下方，用「关节」选择要对比的状态反馈和动作指令。
4. 抓取结果和「保存复核」在回放标题右侧。展开「话题检查」查看消息数、频率和最大间隔。点「转换这段录制」会带入当前录制，依次导出 LeRobot v3 和 GR00T v2.1。

键盘（焦点不在输入框时）：↑／↓ 切换录制，空格播放／暂停，←／→ 逐帧（按住 Shift 一次 15 帧，约 1 秒），1 记为成功并保存，2 记为失败并保存。

回放中，3D 模型、三路图像和曲线游标跟随同一对齐帧。「录制异常」列出相机帧间隔超过约 100 毫秒、关节反馈中断超过 100 毫秒、对齐时跳过的帧，以及已录入的非零电机故障码。点击异常会跳至最近可播放的帧。首次打开已有录制时，会从原始 Bag 补建姿态与异常索引。新版录制脚本包含电机故障码，历史 Bag 缺少该话题时会显示无法判断电机状态。

从下位机取文件时，先在「实时机器人」设置 SSH，再点「下载最新 Bag」。也可点「读取下位机录制」，选择一段后点「下载所选 Bag」。只列出 `~/kuavo_vla/bags/<任务>/*.bag` 中已保存的录制。下载结果默认保存在 Mac 的 `~/Downloads/kuavo-bags/robot/` 下，页面显示完整路径并在导入列表中选中该文件。

## 实时机器人和训练机任务

- 将 Mac 接入机器人网络，打开「实时机器人」，输入 `用户@主机`、SSH 端口和可选网卡。使用本机 SSH 密钥和已登记的主机密钥。所选连接同时供概览、实时监看、现场命令和 Bag 下载使用，重启训练台后恢复启动时的默认配置。默认连接变量见[机器说明](../machines.example.md)。 [实时机器人](http://127.0.0.1:8765/#live)
- 概览和实时页的 3D 模型由下位机反馈的 28 个关节角驱动，使用乐聚公开 s45 URDF 的关节树与视觉网格。实时页支持拖动旋转、滚轮或按钮缩放、正视和侧视，能同时查看三路相机和各画面的接收时间。机身原点固定在视图中心，实时页离线时显示参考姿态。关节与相机各自采样。离开概览和实时页后，订阅会自动结束。 [乐聚 s45 URDF](https://github.com/LejuRobotics/kuavo-ros-opensource/blob/d488db0d20d2bc5f1d90118245adaf4033f07da4/src/kuavo_assets/models/biped_s45/urdf/biped_s45.urdf)
- 相机预览默认关闭，可单独或批量打开。关闭时会退出对应的网页监看订阅，关节等遥测继续更新。
- 「连接诊断」分别显示 SSH、ROS 主节点、28 轴反馈和三路相机状态。已启用的相机会区分话题缺失、等待首帧和数据超时。
- 「检查状态」查询控制器、站立和 Quest/IK 状态。依次点击「启动控制器」「站立」「进入 VR」，在弹窗中核对下位机并勾选现场条件后执行。日志与结果显示在原面板，刷新页面可继续查看本次服务运行期间的最后一次操作。进入 VR 默认使用下位机 USB 直连，头部画面铺满，左右腕显示为画中画。显式填写 Quest IPv4 可切回 Wi-Fi。执行期间锁定操作和连接切换。SSH 中断时提示结果待确认。可展开「查看命令」继续使用终端方式。下位机须使用项目最新的 Quest 脚本。 [Quest 操作手册](../docs/kuavo-basic/Quest一键启动与录制.md)
- 进入 VR 后填写任务名，点击「开始录制动作」。演示结束后点击「结束录制并保存」，在「录制与回放」读取或下载已保存的 bag。刷新页面后用「检查状态」查看下位机的实际录制状态。
- 网页上选择的下位机连接保存在本机 `web/robot.local.json`（不进 git），重启训练台后沿用；点「恢复默认连接」会删除这条记录。

## 训练机：同步数据集和远端训练

1. 打开「新建训练」，在「训练机连接」点「修改连接」，填训练机的 `用户@主机`、SSH 端口、项目目录和训练台端口（默认 8876），点「保存并连接」。地址见[机器说明](../machines.example.md)。设置保存在本机 `web/training.local.json`（不进 git）。训练台按需自己建立 SSH 转发，使用本机 SSH 密钥和已登记的主机密钥。设置了 `KUAVO_TRAINING_PORT` 时沿用已有转发。
2. 打开「数据集」，在「训练机」一列点「同步到训练机」。后台把数据集打包经 SSH 传到训练机项目目录 `datasets/` 下的临时目录，逐个文件核对 SHA-256 一致后再改名放到位，页面显示阶段和进度。训练机已有同名且内容相同时直接标记已同步；内容不同时拒绝，不覆盖训练机上的数据。
3. 回到「新建训练」，「运行位置」选「训练机」，选模型和数据集。页面显示训练机当前显存占用，真实训练启动前会弹窗再确认一次。按团队约定，占用共享显卡前先征得同意。
4. 「任务」页的「任务来源」选「训练机」，可查看进度、loss 曲线、学习率、耗时、日志和检查点，也可以停止任务。训练失败时显示日志里的异常行或显存不足提示。SmolVLA 训练结束后自动在 CPU 上对首、中、尾三帧做离线推理，页面显示四组平均绝对误差。

训练机上的训练台由项目目录里的 `runs/platform.pid` 记录进程，环境变量在 `runs/platform-env.sh`。更新代码后在训练机项目目录重启（先确认没有运行中的任务；该进程不响应 Ctrl+C 信号，用 TERM）：

```bash
kill -TERM "$(cat runs/platform.pid)"
source runs/platform-env.sh
setsid nohup .venv-groot/bin/python -u web/server.py --host 127.0.0.1 --port 8876 >> runs/platform.log 2>&1 < /dev/null &
echo $! > runs/platform.pid
```

## 目录

在「概览 → 存储位置 → 修改位置」可以分别修改数据集和训练输出目录。保存后立即使用新路径，重启后保留。支持绝对路径、相对项目根目录的路径和 `~`。不存在的目录会创建。恢复默认会重新使用 `web/commands.json` 中的路径。原目录里的数据、录制索引和训练结果留在原处，Bag 原件仍由 `KUAVO_BAGS_DIR` 管理。

| 路径 | 用途 |
| --- | --- |
| `datasets/` | 放 LeRobot 格式的数据集，每个数据集一个文件夹，内含 `meta/info.json` |
| `datasets/raw-episodes/` | 保存导入后可回放的录制、话题统计和人工复核状态 |
| `runs/` | 每个任务一个文件夹，含 `job.json`、`log.txt` 和模型输出 `output/` |
| `web/commands.json` | 训练命令模板 |

网页 3D 资源存放在 `web/assets/`。s45 模型固定到乐聚提交 `d488db0d20d2bc5f1d90118245adaf4033f07da4`，保留 52 个关节定义和 38 个视觉网格。保留原始 STL 的三角形，合并重复顶点后用 gzip 压缩传输。解压后的二进制文件按 `model.json` 中的偏移读取，每段依次包含小端浮点顶点和无符号 32 位三角形索引。渲染器使用本地打包的 Three.js 0.179.1 及 OrbitControls，许可证随资源保存。

## 录制数据接口

默认扫描 `~/Downloads/kuavo-bags/`。启动服务前可用 `KUAVO_BAGS_DIR` 指定其他导入目录。服务直接读取已关闭的 `.bag`，原文件保留在导入目录。按 SHA-256 去重，重复导入同一文件返回现有记录。

| 方法和路径 | 参数及结果 |
| --- | --- |
| `GET /api/bags` | 列出可导入的文件，`file` 为导入目录内的相对路径 |
| `POST /api/episodes/import` | JSON 字段 `file`、`task`，其中 `task` 填完整的任务描述。返回演示 ID、时长、话题统计和验收结果 |
| `GET /api/episodes` | 按录制开始时间列出演示 |
| `GET /api/episode?id=…` | 查看某段演示的元数据 |
| `GET /api/episode/frames?id=…&offset=0&limit=100` | 分页获取每帧的录制相对时间、状态和动作，帧号从 0 开始 |
| `GET /api/episode/image?id=…&frame=0&camera=head_cam_h` | 获取该帧压缩图像。相机名可选 `head_cam_h`、`wrist_cam_l`、`wrist_cam_r` |
| `POST /api/episodes/review` | JSON 字段 `id`、`outcome`，结果可填 `unreviewed`、`success` 或 `failure` |

对齐使用 bag 里的头部图像录制时间作为基准。双腕图像就近取样，最大时间差 50 毫秒。关节、手和指令的最大时间差 100 毫秒。按左臂 7、左手 6、右臂 7、右手 6 输出 26 维状态和动作。手臂用弧度，灵巧手反馈和指令按实测范围除以 100。整路动作指令缺失时，取下一张头部图像对应的反馈，并在 `action_sources` 标明来源。

三路图像和两路反馈都要通过连续性检查。抓取成功由人工复核。回放索引保存在 SQLite 中，训练页面读取独立的 LeRobot 数据集。

## 导出 LeRobot v3 和 GR00T v2.1

在 Mac 上复用训练台的 Python 3.12 环境。首次启用导出时安装数据写入依赖和 NVIDIA 转换器，并确认终端能找到 `ffmpeg`。

```bash
uv pip install --python .venv/bin/python -r web/requirements-export.txt
uv pip install --python .venv/bin/python --no-deps lerobot==0.4.4
mkdir -p .venv/kuavo-upstream
curl -fL 'https://raw.githubusercontent.com/NVIDIA/Isaac-GR00T/3b49067943eb1ab2eb2203b93d461c4390c78da3/scripts/lerobot_conversion/convert_v3_to_v2.py' \
  -o .venv/kuavo-upstream/convert_v3_to_v2.py
printf '%s\n' '94bc600b613be43133aabcddde64ca3188048a09cd84e293afe4d5a79614e24c  .venv/kuavo-upstream/convert_v3_to_v2.py' \
  | shasum -a 256 -c -
ffmpeg -version
```

重启训练台后打开[导出页](http://127.0.0.1:8765/#exports)。

1. 选择 **LeRobot v3**，选一段通过数据检查的录制，填数据集名称，点「开始导出」。
2. 完成后页面会选中刚生成的 v3 数据集，并切到 **GR00T v2.1**。确认名称后再次点「开始导出」。也可单独选择已有的 v3 数据集转换。
3. 在「数据集」页分别查看两种格式。文件都在 `datasets/<数据集名称>/`，已有名称会保留原文件。
4. 需要每只手只用 1 个开合量时，选 **LeRobot v3 · 手压成 1 维（16 维）**，再选一份 26 维的 v3 数据集，默认名称加后缀 `-grip1`。生成后同样可以接着导出 GR00T v2.1。

### 手压成 1 维

状态和动作从 26 维变为 16 维，依次为左臂 7、左手开合 1、右臂 7、右手开合 1，与乐聚 LeTools-Learning 双臂模板的布局相同。手臂数值原样保留。每只手的开合量取拇指、食指、中指、无名指、小指五个通道的平均值，0 为张开，1 为握紧。不计入拇指辅助（每只手第 2 个通道，即拇指旋转）：手柄遥操时它由 X/A 感应面单独控制，与其余五指无关。

12-07 方块入盒两套数据的动作中，五指数值完全同步（相关系数 1.0）。左手集的拇指辅助有 40 帧不是 1，右手集全程为 1。

派生时复制原数据集的视频、任务表和元数据，视频不重新编码，只改写 `data/` 下的状态和动作列，并按新维度重算每条演示和整个数据集的统计量。`meta/kuavo_source.json` 新增 `hand_reduction`，记录来源数据集、新布局、压缩规则和两只手拇指辅助的取值统计。部署时按其中 `deploy_expand` 的规则还原：五指都取开合量，拇指辅助取 `thumb_aux.<手>.action_median`。推理服务还没有实现这一还原。

`inspect_dataset.py`、GR00T 训练前检查和 SmolVLA 离线推理检查都按维度识别 26 维和 16 维两种布局。GR00T 的 modality 分组名不变，`left_hand` / `right_hand` 的切片改为 1 维。

LeRobot 写入使用与[乐聚转换器](https://github.com/LejuRobotics/LeTools-Learning/blob/8647bc58770ef8e79ba9526334d25a2259d505f9/kuavo_data/CvtRosbag2Lerobot.py)相同的 `LeRobotDataset` 接口，由项目已有的 bag 对齐层提供 Kuavo 4 Pro 的三路图像和 26 维向量。导出时用约 0.27 秒的关节变化判断首尾静止段，阈值为手臂 0.03 弧度、手指满量程的 3%。随后按 15 Hz 就近取帧，无平滑处理。试录的复核状态和裁剪结果记录在 `meta/kuavo_source.json`。

GR00T v2.1 由 [NVIDIA 官方转换器](https://github.com/NVIDIA/Isaac-GR00T/tree/3b49067943eb1ab2eb2203b93d461c4390c78da3/scripts/lerobot_conversion)在本地副本上生成，平台补写 `meta/modality.json`，含左右臂、左右手、三路相机和任务文本映射。两个数据集中的手臂动作均为绝对目标角。

也可在项目根目录检查导出的帧数、维度和数值范围。

```bash
.venv/bin/python pipeline/convert/inspect_dataset.py datasets/kuavo-bottle-trial-v3
.venv/bin/python pipeline/convert/inspect_dataset.py datasets/kuavo-bottle-trial-v3-groot-v21
```

导出接口为 `POST /api/datasets/export`。JSON 字段为 `format`、`source`、`name`。格式为 `lerobot-v3` 时来源是录制 ID，为 `lerobot-v3-grip` 或 `groot-v2.1` 时来源是 v3 数据集名称，其中 `lerobot-v3-grip` 只接受 26 维的来源。完成后返回数据集位置和统计。

## 训练模板

| 模板 | 状态 |
| --- | --- |
| 管线自检 | 可用。不训练，输出模拟日志，用来验证任务流程 |
| SmolVLA 微调 | 已在 RTX 4090 实测。调用 `pipeline/smolvla/train_short.sh`，复用训练机已有 lerobot 环境，只能在训练机运行 |
| GR00T N1.7 微调 | 已接入 Kuavo modality 和 v2.1 数据校验，需在配好的 NVIDIA 训练机运行 |

改 `commands.json` 后保存即可，不用重启服务。模板可选字段：

| 字段 | 作用 |
| --- | --- |
| `runtime` | 设为 `groot` 时使用 GR00T 的环境检查、启动器和缓存目录 |
| `checkpoints` | 检查点查找规则：`glob`（相对任务目录）、`step`（取步数的正则）、`marker`（目录里必须有的文件）、`history`（可选，训练结束后从中读 loss） |
| `requires_paths` / `requires_hint` | 启动前检查的路径和缺失时的提示 |
| `default_steps` / `default_batch` | 页面默认的步数和批量 |

### GR00T 短训

先在计划书指定的训练机工作目录准备 [Isaac-GR00T](https://github.com/NVIDIA/Isaac-GR00T/tree/3b49067943eb1ab2eb2203b93d461c4390c78da3) 的 GPU 环境和 [N1.7 基座权重](https://huggingface.co/nvidia/GR00T-N1.7-3B)，将导出的 v2.1 目录同步到训练台的 `datasets/`。下载环境和权重前检查磁盘并确认空间计划。使用训练机前先用 `nvidia-smi` 核对显卡占用。机器登录见[机器说明](../machines.example.md)。

在训练机上的项目根目录运行，路径按该工作目录填写：

```bash
export KUAVO_GROOT_REPO="$PWD/Isaac-GR00T"
export KUAVO_GROOT_PYTHON="$KUAVO_GROOT_REPO/.venv/bin/python"
export KUAVO_GROOT_MODEL="$PWD/models/GR00T-N1.7-3B"
.venv/bin/python web/server.py
```

通过 SSH 转发打开训练机的训练台。在「新建训练」选「GR00T N1.7 微调」，数据集选 `kuavo-bottle-trial-v3-groot-v21`，预览并启动。短训默认 20 步、全局批量 1，冻结视觉和语言骨干，只训练投影层和动作头。训练输出在「任务」页显示，短训在第 20 步保存检查点。实验日志保留在训练台本地。

[`leju_config.py`](../pipeline/gr00t/leju_config.py) 使用 16 步动作窗口。左右臂在训练时以当前关节角为参照转成增量，左右手用绝对值，数据集继续保存绝对目标。训练器会在 v2.1 数据目录生成相对动作统计。真实试录的抓取结果仍待人工复核，短训用于验证流程。

在 24 GB 的 RTX 4090 上，若默认 AdamW 在初始化优化器状态时显存不足，可在项目专用的训练环境安装 `bitsandbytes==0.49.2`，启动训练台前设置 `KUAVO_GROOT_OPTIM=adamw_bnb_8bit`。平台预览会显示使用的启动器和优化器。当前 4090 训练台的环境变量保存在训练机项目的 `runs/platform-env.sh`。

## ASPIRE 通用真机进化工作台

打开 [ASPIRE 工作台](http://127.0.0.1:8765/#aspire)，可直接在网页中用纯多模态 `DeepSeek-V4.1-Flash`（零 GPU 占用、无需 Cosmos 服务）驱动 Kuavo 4 Pro 执行**任意桌面任务与双臂叠衣服多步折衣**：

1. **顶部状态条**：实时展示大模型就绪态、复用自「实时机器人」的下位机 SSH 连接、双臂手眼与手部标定参数以及当前运行阶段。
2. **任务发射台**：内置「双臂叠衣服（多步长程）」「橙色泡棉方块入盒」「任意物体抓取与整理」预设，也支持任意自然语言任务指令；提供**「仅规划预演（零运动 Dry-Run）」**（先采图并画出 3D 起止点与箭头预览、核验直腕/避墙/离桌护栏，绝不动机器人）与**「启动真机自进化执行…」**（强制 3 项现场安全确认弹窗门禁）。
3. **快捷运维与标定**：支持零运动「只读体检 & 拍场景」、人工确认后一键调用 `pipeline/operate/raise_arms_to_grasp.py` 安全举臂/放回垂臂，以及带硬限幅（±4.5 cm）的手部标定微调与一键复位。
4. **真机多轮自进化时间线**：自动加载 `runs/aspire/real_loop/*` 历史运行，逐轮展示 DeepSeek 诊断、3D 预览图、6 格过程全景图、腕部抓取瞬间特写（点击可放大）及完整 JSON 决策与手指阻滞遥测。原有离线 MuJoCo 仿真、水瓶点云、Bag 复核与技能库保留在底部折叠区中。
5. **完整思考过程**：模型的思考和正文（JSON 决策与策略代码）在每次调用时原样追加到 `runs/aspire/real_loop/<运行号>/live_stream/round_NN_{reasoning,content}.txt`，网页按字节偏移每 0.26 s 增量拉取并匀速显示，可向上翻看全部内容、跟随最新、展开或复制全文；已结束的轮次折叠在卡片里，展开后一次性加载。早于此功能的运行记录只能看到最后 1200 字片段。
6. **指令历史**：「仅规划预演」或「启动真机执行」成功后，任务指令连同引擎、手臂、轮次记入浏览器本地历史，并自动并入历史运行记录里的指令。点「历史指令」可搜索、置顶、删除和一键填入；指令框里 Alt+↑/↓ 翻历史，Ctrl/⌘+Enter 直接预演。现场引导框会补全发送过的引导。
7. **Harness 系统提示词**：页面顶部切到「Harness 系统提示词」可编辑 L2 / L1 闭环的系统提示词，支持与内置默认逐行对比、撤销、恢复默认和载入历史版本。自定义版本保存在 `runs/aspire/system_prompts.json`（不进 git），闭环每次调用模型前重新读取，下一次思考即生效；每轮记录的 `system_prompt_info` 标明用的是默认还是自定义版本。

若 `web/server.py` 在精简 Python 环境中运行而缺少 `mujoco/scipy/cv2`，后端会自动通过 `uv run` 子进程调用 `pipeline/aspire/real_robot_runner.py` 并流式回传进度。

## 限制

- 默认只监听本机。要从局域网其它电脑访问，加 `--host 0.0.0.0`；网站没有登录，只应在可信网络里这样做。
- 网页只能按模板启动命令，不能提交任意命令。
- 任务不排队。一张显卡同时只应跑一个训练。
- 服务重启后，之前启动的任务会继续运行，但结束时的退出码无法记录，状态显示为"中断"。
- loss 曲线从日志里的 `step` 和 `loss` 字段解析，日志格式不同的模型可能解析不到。学习率识别 `learning_rate` 和 `lr`。
