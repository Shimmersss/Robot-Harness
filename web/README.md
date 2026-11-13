# Kuavo 训练台

本地网页，用来查看数据集、启动训练任务、看 loss 曲线和日志。录制数据后端支持导入 Kuavo ROS1 bag、检查话题、查询对齐后的图像和状态、动作，并保存人工复核结果。

在项目根目录启动，然后打开 <http://127.0.0.1:8765>。

```bash
uv venv --python 3.12
uv pip install -r web/requirements.txt
.venv/bin/python web/server.py
```

## 导入与回放

1. 打开[录制与回放](http://127.0.0.1:8765/#recordings)。页面会选中最近一次已导入的录制。
2. 直接从电脑选择已保存的 `.bag`，或从导入目录的列表选择已有文件。填任务描述并点「导入」。上传的原件留在导入目录的 `uploads/` 下。
3. 点「播放」或拖动进度条。头部和双腕画面按同一个帧号更新。用「关节」选择要对比的状态反馈和动作指令。
4. 展开「话题检查」查看消息数、频率和最大间隔。核对抓取结果后点「保存复核」。点「转换这段录制」会带入当前录制，依次导出 LeRobot v3 和 GR00T v2.1。

回放中，3D 模型、三路图像和曲线游标跟随同一对齐帧。「录制异常」列出相机帧间隔超过约 100 毫秒、关节反馈中断超过 100 毫秒、对齐时跳过的帧，以及已录入的非零电机故障码。点击异常会跳至最近可播放的帧。首次打开已有录制时，会从原始 Bag 补建姿态与异常索引。新版录制脚本包含电机故障码，历史 Bag 缺少该话题时会显示无法判断电机状态。

从下位机取文件时，先在「实时机器人」设置 SSH，再点「下载最新 Bag」。也可点「读取下位机录制」，选择一段后点「下载所选 Bag」。只列出 `~/kuavo_vla/bags/<任务>/*.bag` 中已保存的录制。下载结果默认保存在 Mac 的 `~/Downloads/kuavo-bags/robot/` 下，页面显示完整路径并在导入列表中选中该文件。

## 实时机器人和训练机任务

- 将 Mac 接入机器人网络，打开「实时机器人」，输入 `用户@主机`、SSH 端口和可选网卡。使用本机 SSH 密钥和已登记的主机密钥。所选连接同时供概览、实时监看、现场命令和 Bag 下载使用，重启训练台后恢复启动时的默认配置。默认连接变量见[机器说明](../machines.md)。 [实时机器人](http://127.0.0.1:8765/#live)
- 概览和实时页的 3D 模型由下位机反馈的 28 个关节角驱动，使用乐聚公开 s45 URDF 的关节树与视觉网格。实时页支持拖动旋转、滚轮或按钮缩放、正视和侧视，能同时查看三路相机和各画面的接收时间。机身原点固定在视图中心，实时页离线时显示参考姿态。关节与相机各自采样。离开概览和实时页后，订阅会自动结束。 [乐聚 s45 URDF](https://github.com/LejuRobotics/kuavo-ros-opensource/blob/d488db0d20d2bc5f1d90118245adaf4033f07da4/src/kuavo_assets/models/biped_s45/urdf/biped_s45.urdf)
- 相机预览默认关闭，可单独或批量打开。关闭时会退出对应的网页监看订阅，关节等遥测继续更新。
- 「连接诊断」分别显示 SSH、ROS 主节点、28 轴反馈和三路相机状态。已启用的相机会区分话题缺失、等待首帧和数据超时。
- 「检查状态」只读查询 Quest 脚本，返回控制器、站立和 Quest/IK 状态。「启动控制器」「站立」「进入 VR」「关闭 VR」各自生成命令，可直接复制或展开「查看命令」。在现场终端运行，启动和站立分别确认。首次使用分步命令前，需要在下位机更新项目自带的 Quest 脚本。 [Quest 操作手册](../docs/kuavo-basic/Quest一键启动与录制.md)
- 按机器说明启动训练机的 SSH 转发，在 Mac 启动本地训练台时设置 `KUAVO_TRAINING_PORT=8876`。打开[任务](http://127.0.0.1:8765/#jobs)，把「任务来源」切到「训练机」，选中任务即可查看进度、loss、学习率、日志和检查点。训练失败时页面显示日志里的错误，缺少指标时显示未记录。GR00T 短训（100 步以内）从第 1 步开始记录 loss。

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

LeRobot 写入使用与[乐聚转换器](https://github.com/LejuRobotics/LeTools-Learning/blob/8647bc58770ef8e79ba9526334d25a2259d505f9/kuavo_data/CvtRosbag2Lerobot.py)相同的 `LeRobotDataset` 接口，由项目已有的 bag 对齐层提供 Kuavo 4 Pro 的三路图像和 26 维向量。导出时用约 0.27 秒的关节变化判断首尾静止段，阈值为手臂 0.03 弧度、手指满量程的 3%。随后按 15 Hz 就近取帧，无平滑处理。试录的复核状态和裁剪结果记录在 `meta/kuavo_source.json`。

GR00T v2.1 由 [NVIDIA 官方转换器](https://github.com/NVIDIA/Isaac-GR00T/tree/3b49067943eb1ab2eb2203b93d461c4390c78da3/scripts/lerobot_conversion)在本地副本上生成，平台补写 `meta/modality.json`，含左右臂、左右手、三路相机和任务文本映射。两个数据集中的手臂动作均为绝对目标角。

也可在项目根目录检查导出的帧数、维度和数值范围。

```bash
.venv/bin/python pipeline/convert/inspect_dataset.py datasets/kuavo-bottle-trial-v3
.venv/bin/python pipeline/convert/inspect_dataset.py datasets/kuavo-bottle-trial-v3-groot-v21
```

导出接口为 `POST /api/datasets/export`。JSON 字段为 `format`、`source`、`name`。格式为 `lerobot-v3` 时来源是录制 ID，为 `groot-v2.1` 时来源是 v3 数据集名称。完成后返回数据集位置和统计。

## 训练模板

| 模板 | 状态 |
| --- | --- |
| 管线自检 | 可用。不训练，输出模拟日志，用来验证任务流程 |
| SmolVLA 微调 | 命令按记忆填写，未核实。需要先安装 lerobot |
| GR00T N1.7 微调 | 已接入 Kuavo modality 和 v2.1 数据校验，需在配好的 NVIDIA 训练机运行 |

第一次真实训练前，先对照模型仓库的文档核对 `commands.json` 里的参数。改完保存即可，不用重启服务。

### GR00T 短训

先在计划书指定的训练机工作目录准备 [Isaac-GR00T](https://github.com/NVIDIA/Isaac-GR00T/tree/3b49067943eb1ab2eb2203b93d461c4390c78da3) 的 GPU 环境和 [N1.7 基座权重](https://huggingface.co/nvidia/GR00T-N1.7-3B)，将导出的 v2.1 目录同步到训练台的 `datasets/`。下载环境和权重前检查磁盘并确认空间计划。使用训练机前先用 `nvidia-smi` 核对显卡占用。机器登录见[机器说明](../machines.md)。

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

## 限制

- 默认只监听本机。要从局域网其它电脑访问，加 `--host 0.0.0.0`；网站没有登录，只应在可信网络里这样做。
- 网页只能按模板启动命令，不能提交任意命令。
- 任务不排队。一张显卡同时只应跑一个训练。
- 服务重启后，之前启动的任务会继续运行，但结束时的退出码无法记录，状态显示为"中断"。
- loss 曲线从日志里的 `step` 和 `loss` 字段解析，日志格式不同的模型可能解析不到。
