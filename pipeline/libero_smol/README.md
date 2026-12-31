# LIBERO 与 SmolVLA 单任务实验

本实验让 Panda 夹爪把奶油奶酪盒放进篮子。Mac mini 运行 LIBERO，训练机运行 SmolVLA，工作台电脑负责传文件和转发推理请求。全程使用虚拟机器人。没有连接 ROS、乐聚硬件或自变量机器人。

建议从[完整学习报告](study/README.md)开始。综合版按示范、接管、训练步数、观察周期和采样数量串起七份原始报告。入口为本机 `runs/libero/study-20261229/index.html`，同目录有九页 PDF、逐回合 CSV 和来源核对表。

想从一条失败录像学起，可看[搬运时多久重看一次画面](cadence/README.md)。这项实验固定第二轮、第四轮权重，分别考察动作块的执行长度、推理种子和每次采样的组数，比较首次入篮、持续入篮和放开夹爪。对应目录的 `index.html` 可查看并排录像、五道自测及前四轮报告，`review.pdf` 是两页复习笔记。

## 读懂一次训练

1. **示范**。专家脚本知道物体位置，按接近、下探、夹紧、抬起、搬运、降低、松开、撤离的顺序完成任务。先让仿真稳定 10 步，然后记录 188 步。每步拍照和读状态，决定动作，再让环境执行。每秒仿真时间采集 20 帧，每段示范是 9.4 秒。
2. **样本**。给模型两张 256×256 的 RGB 图、一个 8 维状态和指令 `pick up the cream cheese and place it in the basket`。两张图依次来自场景相机和腕部相机。8 维由末端位置 3、旋转向量 3、左右夹指位置 2 组成。夹爪向下时绕 X 轴接近半圈，旋转向量保持在同一分支。输出是三轴平移、三轴旋转和一个开合指令，按环境的 OSC_POSE 控制器解释。正数闭合，负数张开。
3. **切分**。官方初态 0–31 用于训练，32–35 做验证，36–49 留给独立闭环测试。训练集和验证集按完整回合切分。均值和标准差只从训练集计算。输入包含机械臂状态，不包含物体坐标、脚本阶段、目标位置或时间步数。采集脚本的仿真真值用于制作标签，评测时只用于本地诊断。
4. **优化**。每个样本对应未来 32 步的动作，超出该回合的部分由掩码排除。训练时对动作加入随机强度的噪声，让模型根据图像、指令和手臂状态学习怎样把噪声还原成示范动作。这个过程使用 LeRobot 的 SmolVLA 流匹配实现。冻结视觉语言主干，更新动作专家和投影层。训练损失表示流匹配目标上的误差，没有成功率单位。
5. **开环**。验证集每条取 16 个起点，每隔 10 步一个。并排比较基座和不同训练步数在完全相同输入、相同噪声上的预测。64 个重叠片段来自 4 条示范，不能视为 64 次独立抓取。平移误差是控制器输入的平均绝对误差，不能换算成手臂实际偏离了多少厘米。开合方向一致率按动作最后一维的符号计算。
6. **闭环**。仿真只在收到模型动作后推进。取动作块的前若干步执行，再回传新画面和状态。每步将控制量限于环境规定的 [−1, 1]，不调用示范策略纠偏。首次命中 LIBERO 的成功条件或达到步数上限后停止。视频按仿真时间播放，实际墙钟耗时另记。一次命中不能证明物体长期稳定。固定任务和指令也不能单独证明模型理解语言。

## 复跑条件

本机 `machines.md` 记录登录信息和私有工作目录。按项目要求，在共享训练机上运行占卡命令前要先看 `nvidia-smi` 并取得用户同意。使用项目已有环境和离线缓存，所有临时文件和输出都放在项目专属目录。训练和推理分时运行。不要上传数据或检查点。

- Mac mini 复用已有的 HF-LIBERO 0.1.6、MuJoCo 3.3.0、robosuite 1.4.0 和 FFmpeg。仿真端用 `collect.py`、`pack.py`、`rollout.py` 和 `verify.py`。
- 训练机复用已有的 LeRobot 0.5.2、PyTorch 2.8.0、Transformers 5.3.0、PyAV 和已缓存的 `lerobot/smolvla_base`、`HuggingFaceTB/SmolVLM2-500M-Video-Instruct`。训练端用 `train.py` 和 `serve.py`。
- 训练数据使用本实验的 NPZ 文件。每条含两个 H.264 视频字节数组、逐帧状态和动作。没有将其注册为 LeRobot 数据集。检查点包含权重和 `stats.json`，推理时由本目录的 `train.py` 处理归一化、分词和动作还原。

### 采集与传输

在 Mac mini 的 LIBERO 目录激活环境，将上述仿真端脚本放在新的实验目录内。将 `EXPERIMENT_DIR` 指向该目录。以下路径均为相对示例。已有结果目录应保留，复跑请另建目录。

```bash
source ./env.sh
cd "$EXPERIMENT_DIR"
python -B collect.py --output data
python -B pack.py --source data --output packed
```

把整个 `packed/` 同步到训练机的实验目录，包含 `summary.json`。原始无损帧留在扩展盘。训练端核对文件摘要、帧时间与数据维度，用临时内存映射文件随机取帧。训练进程退出后可删除本次生成的 `temporary/rgb.u8`。

### 训练与选择

在训练机进入项目指定目录下新建的本次实验目录，放好训练端两个脚本，使用已激活的兼容环境。以下命令将可变缓存放在工作目录，原有 Hugging Face 基座缓存以离线方式读取。

```bash
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export HF_HUB_CACHE="$HOME/.cache/huggingface/hub" HUGGINGFACE_HUB_CACHE="$HOME/.cache/huggingface/hub"
export TMPDIR="$PWD/.tmp" HF_HOME="$PWD/.tmp/hf" XDG_CACHE_HOME="$PWD/.tmp/cache"
export TORCH_HOME="$PWD/.tmp/torch" CUDA_CACHE_PATH="$PWD/.tmp/cuda"
export TRITON_CACHE_DIR="$PWD/.tmp/triton" TORCHINDUCTOR_CACHE_DIR="$PWD/.tmp/inductor"
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=3
mkdir -p "$TMPDIR"
python -B -u train.py --data packed --out v1 --steps 1200 --batch 12 --eval-every 400 --memory-mib 3600
```

训练卡的 PyTorch 分配器上限不包含驱动和其他库的内存。训练进度记录在 `v1/metrics.jsonl`，`v1/eval-*.npz` 是逐窗口动作和示范。比较同一批窗口上的归一化平均绝对误差，分别检查平移、旋转与开合。本轮选择第 1,200 步。模型的特征维度和状态统计与乐聚数据不同，应配套使用本目录的推理脚本。

### 连接闭环

训练结束后在训练机运行下列命令。端口通过 SSH 环回转发映射到 Mac mini，真实地址仅查本机连接说明。服务端只监听环回地址，空闲 180 秒自动退出。每个请求对同一观测并行采样 4 个动作块，逐元素取平均，目标是减小单次随机采样的抖动。回合号和步序号只用于复现随机噪声，不喂给模型。

```bash
python -B -u serve.py --port "$POLICY_PORT" --checkpoint v1/step-1200 --device cuda \
  --samples 4 --seed 42 --memory-mib 2000 --idle-timeout 180
```

工作台电脑开两个终端，分别运行以下两个 SSH 命令并保留会话。将 `TRAIN_HOST`、`SIM_HOST` 设为本机配置的 SSH 别名，`POLICY_PORT` 和 `LOCAL_PORT` 分别与训练机及仿真端命令保持一致，`RELAY_PORT` 是工作台可用的本地端口。结束时关闭两个转发会话和本次模型服务。

```bash
ssh -NT -o ExitOnForwardFailure=yes -L "localhost:$RELAY_PORT:localhost:$POLICY_PORT" "$TRAIN_HOST"
ssh -NT -o ExitOnForwardFailure=yes -R "localhost:$LOCAL_PORT:localhost:$RELAY_PORT" "$SIM_HOST"
```

在 Mac mini 的实验目录下使用本机环回转发端口。此处示例先用验证摆位，避免在测试集上调参。

```bash
python -B -u rollout.py --port "$LOCAL_PORT" --indices 32 33 --horizon 8 --max-steps 240 --out eval-dev8
```

原始图像先转成 JPEG，以减轻传输开销。每个回合保留 `rollout.mp4` 双视角录像、`trace.json` 动作与时序、`result.json` 物理结果。首帧对应动作前，之后每帧对应一次动作执行后。成功以仿真器的 `check_success()` 为准。连接中断导致未完成的回合单独记录。

本轮在同样两个验证初态上比较执行长度，随后在完整验证集上检查 32 步配置。独立测试固定选择 32 步，覆盖剩余全部初态。复跑时使用空的新目录。

```bash
python -B -u rollout.py --port "$LOCAL_PORT" --indices 32 33 --horizon 24 --max-steps 240 --out eval-dev24
python -B -u rollout.py --port "$LOCAL_PORT" --indices 32 33 34 35 --horizon 32 --max-steps 240 --out eval-dev32
python -B -u rollout.py --port "$LOCAL_PORT" --indices 36 37 38 39 40 41 42 43 44 45 46 47 48 49 \
  --horizon 32 --max-steps 240 --out eval-test32
```

### 重放成功回合

在 Mac mini 上复现全部成功回合，逐步比较夹爪状态、物体位置、篮子位置和成功标记。再追加 20 步零位姿增量，夹爪沿用原末步指令，观察最后 10 步是否连续满足入篮条件。这 1 秒的补充观察不调用模型，不计入原分数，不能验证主动撤手。

```bash
python -B verify.py eval-dev8 eval-dev24 eval-dev32 eval-test32 --out verify.json
```

### 离线回看

本机在 `runs/libero/` 下建一个实验目录，放入 `data/summary.json`、`v1/{settings.json,stats.json,metrics.jsonl,eval-*.npz}`、`verify.json` 和各批次的 `eval-*/`。每个评测目录中补写对应的 `method.json`，本次独立测试如下。验证批次的 `subset` 写作 `验证`。

```json
{"checkpoint": 1200, "samples": 4, "zero_noise": false, "subset": "独立测试"}
```

在项目根目录运行，`REPORT_DIR` 为上述本机实验目录。

```bash
python3 -B pipeline/libero_smol/report.py --root "$REPORT_DIR"
.venv/bin/python -B -m unittest -v pipeline.libero_smol.test_pipeline
```

`report.html` 默认内嵌全部仿真录像，可离线查看。时间条记录的是夹爪指令，物体是否随手抬起还要看轨迹或视频。所有实验数据和模型单独保留，不进版本库。

## 第二轮实验　ASPIRE 示范纠错

### 老师如何控制 Panda

[仿真适配器](aspire_teacher.py) 继承项目现有的 [ASPIRE 3.0 闭环控制器](../aspire/feedback_v3.py)，复用预抓复测、重新对准、空抓判断、撤离重试、搬运和释放逻辑。Panda 使用单臂 OSC_POSE 和物体尺寸对应的抓放高度。仿真老师从 MuJoCo 得到带物体标签的分割图和深度图，通过相机内外参反投影到世界坐标。场景相机定位篮沿和奶酪盒，预抓时优先用腕部复测。这个分割能力来自仿真器。物体真值只作录像诊断与结果验收，不进入纠偏计算或学生输入。

- 训练初态 0–31 各做一次受扰示范。24 个初态给首次定位加入平面偏差。其余 8 个让第一次闭爪失效，老师抬手后看到盒子还在桌面才决定重抓。最多两次尝试。
- 每次搬运前 15 步只在仿真执行端缩小 Y 方向控制量，比例在 0.42–0.86 之间由初态和固定种子产生。老师逐步读取手臂位置并继续对准。完整记录同时保存老师的指令 `command` 和实际传给环境的 `applied`。
- 对照条件在相同摆位和相同扰动下关闭纠偏与重试，保留录像和轨迹，不送进训练。这个对照同时改变了尝试次数，无法单独量出腕部复测的影响。
- 只纳入有纠偏或重试记录、抬高超过 10 厘米、末 10 步持续入篮的回合。保留全程双视角录像和动作，训练从末尾取连续 188 步。偏移回合的前 16 个保留步用 `action_valid` 排除，避免学习错误接近动作。空抓回合从发现失败后的撤离开始，包含重抓，故意失效的闭合动作已在截取范围外。搬运阻滞时标签为老师给出的指令。
- 新增 24 × 172 + 8 × 188 = 5,632 个有效动作，与第一轮的 6,016 个动作混合。按有效起点均匀抽样，统计量也只用有效训练帧。融合数组的第 36 行起是新增示范，初态看 `stats.json` 的 `extra[].source_index`。原验证初态 32–35 保持不变，复测 36–49 均未参加训练。

### 复跑老师与学生

在 Mac mini 激活扩展盘的 LIBERO 环境。新实验目录下保留项目目录层级，放入 `pipeline/aspire/feedback{,_params,_rgbd}_v3.py` 以及 `pipeline/libero_smol/` 下的 `aspire_teacher.py`、`collect.py`、`pack.py`、`rollout.py` 和 `verify.py`。进入该目录后执行。

```bash
python -B -u -m pipeline.libero_smol.aspire_teacher --out extra
python -B -u -m pipeline.libero_smol.aspire_teacher --out no-feedback --no-feedback
```

将 `extra/summary.json` 和 `extra/ep_*.npz` 同步至训练机新实验目录。沿用上面的训练端环境变量，`BASE_PACKED` 指向第一轮原有的 36 份示范。复用相同基座与随机种子，从头微调，保持批量、步数和评测间隔不变。每份视频逐帧检查，训练端核对摘要后解码。临时像素缓存约 4.7 GiB，训练结束后清理。

```bash
python -B -u train.py --data "$BASE_PACKED" --extra extra --out v1 \
  --steps 1200 --batch 12 --eval-every 400 --memory-mib 3600
```

训练结束后按上文在新目录加载第 1,200 步权重并建立转发。学生独立控制，测试不额外注入干扰，不使用老师视觉、夹爪修正或重试。

```bash
python -B -u -m pipeline.libero_smol.rollout --port "$LOCAL_PORT" \
  --indices 36 37 38 39 40 41 42 43 44 45 46 47 48 49 --horizon 32 --max-steps 240 --out eval-test32
python -B -m pipeline.libero_smol.verify eval-test32 --out verify.json
```

把本轮 `extra/`、`no-feedback/` 的回合记录、上述测试与复验输出和训练日志下载到本机的独立实验目录。按前述格式添加 `method.json`，将 `subset` 写作 `同初态复测`。在项目根目录执行下面的命令生成可离线打开的 `compare.html`。报告按原始初态配对，统计新增成功、退步和两次都成功的回合。实验同时改变了示范来源、数据量和动作分布，只有一次微调和 14 个重复摆位，不能单独估计纠偏本身的因果效果。

```bash
python3 -B pipeline/libero_smol/compare.py --baseline "$FIRST_RUN" --root "$SECOND_RUN"
```

## 第三轮实验　从 SmolVLA 的实际状态接管

本轮使用干预式 DAgger。学生先用第二轮的第 1,200 步模型控制 LIBERO。老师在学生实际访问的状态上判断风险，接管时拒绝尚未执行的学生动作，立即从同一物理状态示范恢复。每回合最多交接一次，接管后由老师完成余下任务。没有标注所有学生状态，没有重置到理想抓点，也没有再注入首帧偏差、空抓或阻滞。接管逻辑只在这个仿真采集器中运行。

### 接管与数据

[采集脚本](dagger.py) 在每个 32 步动作块开始和夹爪转换附近使用 ASPIRE 的视觉定位。首次观测记录篮沿和篮心。连续四次正夹爪指令表明已经尝试抓取，是否仍夹住还要依据夹指间距和视觉观测判断。

- 下探时检查夹爪与盒子的水平偏差。已尝试抓取后检查空抓、脱手、横向搬运时抬升不足等信号。若学生打算松手，估计盒子与篮心的水平距离超过 6 厘米也会触发复核。阈值只用于这个任务的仿真采样。接管代表发现风险，不能直接算作学生失败。
- ASPIRE 使用分割深度图定位。抓点偏离或脱手时撤离、重新定位和抓放。高度不足或可能过早松手时维持夹持，抬高、估计盒子相对夹爪的偏移、对准并送入篮子。学生仍然只看双路彩色图、手臂状态和指令。
- 轨迹里的 `teacher_start=N` 表示学生已执行 N 步，第 N+1 步开始由老师执行。未接管为 `null`。保存学生的原始预测、接管前观测、待执行动作及老师的实际命令。学生自主回合遇到首次入篮即结束，接管后则要求末 10 步持续入篮。
- 新增训练包从老师第一个动作前的观测开始，最多连续 188 步。更长片段只截取前 188 步，更短片段重复末帧以便编码，用 `action_valid` 排除填充。学生动作、未接管回合和接管失败回合都不作为新增监督标签。训练统计和采样只使用有效帧。
- [动作分支回放](dagger_branch.py) 只用于复盘。按采集分组的顺序复现此前回合，随后执行该起点的学生前缀和被替换的剩余动作块。最后一块结束或首次命中后停止，不调用模型补足余下回合，也不计入自主复测。

### 复跑顺序

1. 在训练机用第二轮实验目录的 `serve.py` 加载第二轮模型，使用上文的 4 次采样、种子 42 及 SSH 环回转发。Mac mini 复用第二轮目录结构，另建第三轮目录，补充 `dagger.py`、`dagger_merge.py` 以及 `dagger_branch.py`。在新目录的两个终端分别执行前两条采集命令。两组都完成后关闭第二轮模型服务，运行合并与复盘。

```bash
python -B -u -m pipeline.libero_smol.dagger --out part-a --port "$LOCAL_PORT" --indices $(seq 0 15)
python -B -u -m pipeline.libero_smol.dagger --out part-b --port "$LOCAL_PORT" --indices $(seq 16 31)
python -B -m pipeline.libero_smol.dagger_merge part-a part-b --out dagger
python -B -m pipeline.libero_smol.dagger_branch part-a part-b --out branch --replay-history
```

2. [合并工具](dagger_merge.py) 复核学生前缀是否来自对应模型预测、被替换命令、交接时刻、状态、老师命令、掩码和摘要。将 `dagger/summary.json` 与 `dagger/ep_*.npz` 放到训练机第三轮实验目录。复用之前的离线环境变量，指定第一轮的 `BASE_PACKED` 和第二轮的 `ASPIRE_EXTRA`。重新从同一基座训练，固定超参数，不延长步数。

```bash
python -B -u train.py --data "$BASE_PACKED" --extra "$ASPIRE_EXTRA" --dagger dagger \
  --out v1 --steps 1200 --batch 12 --eval-every 400 --memory-mib 3600
```

3. 加载第三轮第 1,200 步权重。按第二轮同样的 `rollout`、`verify` 命令独立复测 36–49。仅 0–31 用于采集，32–35 的验证示范不变。学生测试过程中没有老师，接管、恢复和短分支重放均不计入自主成功率。
4. 仿真器复用同一环境，切换初态后可能还有前一个回合留下的夹指位置差异。用 [起点复查](paired_recheck.py) 比较两轮第一个预测所见的 8 维读数。对读数不同的全部初态，先在新环境内重放第二轮的前一个回合，再按原协议独立运行第三轮模型。若仍无法复现，另用新目录和 `--full-history`。主评测原样保留，补充结果中每个初态仍只计一次。完成后关闭模型服务和转发。

```bash
python -B -u -m pipeline.libero_smol.paired_recheck --baseline "$SECOND_RUN/eval-test32" \
  --candidate eval-test32 --port "$LOCAL_PORT" --out matched
python -B -m pipeline.libero_smol.verify matched --out verified-matched.json
```

5. 本机第三轮目录保存 `dagger/`、`branch/`、`v1/` 日志与统计、`eval-test32/`（含与前轮同设置的 `method.json`）、`verify.json`、`matched/` 和 `verified-matched.json`。从项目根目录运行下列命令。网页内嵌双路录像、接管时刻、起点复查及被替换动作的短回放。

```bash
python3 -B pipeline/libero_smol/dagger_report.py --baseline "$SECOND_RUN" --root "$THIRD_RUN"
```

## 第四轮 · 在第二轮权重上用 10% 接管窗口续训

本轮问题是用较小的学习率和较低的接管数据占比继续训练，独立入篮能否超过第二轮的 7/14。运行前固定取续训第 400 步模型。第 200 步只做验证，避免根据这 14 个起点反复挑权重。

1. 训练机复用原始打包示范、第二轮受扰纠偏和第三轮接管示范。新建独立实验目录，放入当前的 `train.py`、`serve.py`。沿用原来的离线环境和共享显存安排，设置 `BASE_PACKED`、`ASPIRE_EXTRA`、`DAGGER_PACKED` 及第二轮实验目录 `SECOND_RUN`。验证第 1,200 步的模型来源后启动。

```bash
python -B -u train.py --data "$BASE_PACKED" --extra "$ASPIRE_EXTRA" --dagger "$DAGGER_PACKED" \
  --init "$SECOND_RUN/v1/step-1200" --dagger-fraction 0.10 --lr 1e-5 \
  --out v1 --steps 400 --batch 12 --eval-every 200 --save-final-only --memory-mib 3600
```

2. `--init` 加载权重，沿用第二轮状态和动作的归一化统计，重建 AdamW 优化器。验证时固定输入与噪声。先比对续训第 0 步和第二轮末次的 64 段预测，再读第 200、400 步误差。完整窗口清单保存在 `v1/sampling.npy`，每行是拼接后的示范序号和片段内起点。每 5 批共 60 个窗口，接管配额依次为 1、1、1、1、2，其余从原来两类示范的有效起点等概率抽取。批内洗牌。掩码会排除无效标签，所以有效动作位置的比例和窗口比例可能略有不同。
3. 只启动第 400 步检查点的推理服务。与前轮一致，每次 4 组预测取平均，种子 42。Mac mini 在新目录按原协议跑 `rollout`，初态 36–49，各 240 步上限，每次执行 32 步。对照第二轮的首个 8 维状态，用上一节的 `paired_recheck` 对全部不同的起点复查。使用 `verify` 单独重放主批次和复查中的成功轨迹。正式成绩仍为原批次，另列对齐读数后的结果。
4. 本机保留第三轮所列对应评测目录、验证结果和第四轮 `v1/` 内的统计、设置、抽样、指标与预测文件。第四轮的 `eval-test32/method.json` 记录 `checkpoint=400`、`seed=42`、`samples=4` 和 `zero_noise=false`。以下命令用带 NumPy 的 Python 生成自包含学习报告，视频、曲线与实际抽样窗口均可在本机离线查看。

```bash
python3 -B pipeline/libero_smol/continue_report.py --first "$FIRST_RUN" --baseline "$SECOND_RUN" \
  --previous "$THIRD_RUN" --root "$FOURTH_RUN"
```

打开第四轮目录里的 `continue.html`。建议先看四轮逐起点对照，再看并排录像中的抬升和松爪时刻。最后拆开训练批次，区分示范条数、窗口次数和实际参与监督的动作数量。四轮训练条件同时改变，无法单独估计某一项调整带来的增益。
