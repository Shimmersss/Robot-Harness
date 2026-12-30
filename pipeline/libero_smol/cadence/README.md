# 搬运时多久重看一次画面

先打开本机 `runs/libero/smol-cadence-20261229/index.html`。如果浏览器里还留着旧页面，刷新即可。录像使用相对路径，保留同级四轮实验目录。建议顺序如下。

1. **比较第 41 号的两条轨迹**　先暂停在第 130 步，判断哪边更接近篮心，再看两边各在何时发出松爪指令。橙线是水平距离，绿线是抬升，曲线下方的短竖线是重新预测的时刻。
2. **分清预测、指令与接触**　看第 41 号在第 112 步末做的预测，找第 13 格，对照第 125 步实际执行的指令。再切到第四轮第 38 号原摆位，比较首次入篮和随后一秒。切换表格计分方式时，留意“已入篮”“持续入篮”“已经放开”三个条件的区别。
3. **问变化能否重复**　读两批新摆位的配对结果，再按推理种子复查。最后回到第四轮报告，拆开训练数据的 10% 和推理时执行的 4 步。前者改变训练样本，后者改变已经训练好的模型多久得到一次反馈。
4. **自己判断结论**　第 07 节按第 100 步的状态回看哪些回合受益，第 08 节比较平均 4 组或 12 组动作。最后做五道自测，涵盖训练窗口、预测替换、成功判定、采样数量和归因。每题都能跳回对应证据。

## 先约定怎么比较

问题来自第四轮实验。第二轮、第四轮模型都能在初态 37、46 把盒子抬起来，第四轮却都在第 133 步发出松爪指令。这条指令是在前 128 步执行完后预测出来的。若能更早获得新画面，结果会怎样？

冻结第二轮第 1,200 步和第四轮续训第 400 步的模型与各自归一化统计。继续使用原先的任务指令、两个相机、手臂状态、每次 4 组采样取平均、20 Hz 仿真以及 240 步上限。保持模型每次输出 32 步，改变其中实际执行多少步。学生独立操作，全程不调用老师。物体和篮子位置仅用于构造场景和事后测量。

下表的数字是执行完多少步以后重新预测。以动作序号从 1 开始计，第 128 步结束后的预测覆盖第 129–160 步。第 97–160 步只是预计搬运时间段，难以保证每回合恰好处于同一阶段。区间外仍按原有节奏执行。首次达到仿真器入篮判定即结束。

| 名称 | 常规的 0、32、64、96、128、160、192、224 之外，还在哪些时刻重看 |
| --- | --- |
| h32 | 无，作为同版本对照 |
| h16 | 112、144 |
| h8 | 104、112、120、136、144、152 |
| h4 | 100 至 156 间的 4 的倍数，除去已有的 128 |
| once | 仅在 132 时追加一次，最多执行 28 步，160 时恢复原节奏 |

### 样本与顺序

1. 探索组使用已经看过的官方初态 36–49，原始推理种子为 42。每个模型执行表内全部五种计划，报告所有结果。主问题是改变推理频率能否改善各自的 h32。另列两个启发实验的案例，不能据此替代全组统计。
2. 预留复核组使用新的固定偏移。用两组独立摆位扰动，每组覆盖原来 14 个背景。每个背景，盒子沿两个水平轴的平移范围为 ±15、±8 毫米，篮子为 ±30、±16 毫米。随机种子为 704231 及组号和初态编号。它们是同一任务的合成变化，不能视作新的官方基准或 28 个完全独立的环境。对每个模型保留 h32、once，以及探索组 h16、h8、h4 中成功次数最多的一种，同分取重新观察较少者。在读取复核成绩前锁定选择。两个条件的成功次数相减，另列各自改善、退步的起点。
3. 以 LIBERO 首次入篮为主指标。每条成功轨迹还要在重置后重放，附加 20 步零位姿增量并保持最后一个夹爪指令，记录末 10 步是否持续成功。后续诊断不替换原成绩。列出 10 厘米抬升、松爪时机、推理次数，区分仿真经过的时间与机器实际耗时。
4. 每回合开始时清零 Panda 夹爪累计指令，再执行统一的 10 步稳定动作。新 h32 与前四轮的历史整批成绩分列。在同一模型和同一场景内核对原始图像与 8 维状态、首个不同决策前的动作和轨迹。预测噪声由种子、初态编号和步号决定，重看会同时改变获取的信息、动作块位置和用于采样的噪声，不能把效果全部归因于新图像。

### 从历史失手的原状态分支

统一清零会改变历史输入。另取发现问题的 37、46 两个初态，逐步重放各自模型历史批次从第一个初态开始的记录，复现每次重置之前的夹爪累计量。只在所有目标的原始轨迹（动作前手臂读数、逐步状态、物体位置和成败）完全复现时继续。各分支从相同的第 132 步末端出发，实际执行仿真动作，模型从第 160 步末恢复原来的观察节奏。

- 保留原第 128 步末预测的后 28 步。通过重放验证的历史结果是基准。
- 看第 132 步末的最新观测，使用第 132 步对应的噪声，取新预测前 28 步。
- 看第 132 步末的最新观测，沿用第 128 步的噪声，取新预测前 28 步。
- 仍看第 128 步末的观测，换用第 132 步的噪声，取新预测后 28 步，与物理时刻对齐。

“观测”同时包含双视角与手臂状态。重新预测还会使动作窗口的起点向前移动，不能把差异全部解释为画面的作用。历史例子是按第四轮失败挑选的，不并入正式成功率。

### 补充复核，换一组动作采样噪声会怎样

在看到第四轮原摆位和第一批新摆位结果后，追加一项独立列示的实验。此时第二轮的五种周期比较尚未开始。固定两份模型、两个执行周期（32 步、4 步），重新在 28 个新摆位上各测两组推理种子 31415 和 27182。即使第二轮在原摆位上选中了其他周期，这里仍按 4 步和 32 步配对。共 2 × 2 × 28 × 2 = 224 回合，全部列出，不挑种子。设置在开始补测前写入单独的计划文件。

这能回答两个问题。固定权重，缩短执行周期的效果会不会随采样变化？固定周期和采样，换成含 10% 接管窗口的第四轮权重会怎样？同一背景内两次平移和两个种子相关，只能算 14 个背景上的重复观察。训练种子不变，不能由此估计重新训练模型的波动。仍按首次命中计分，另核对命中后保持动作时是否持续入篮及脱离夹爪。补测不改变以上 308 个回合的主表。

### 观察不变时，增加每次采样量

看到第四轮在推理种子 31415 的第一批新摆位上波动较大后，预先固定再做一项探索。只使用第四轮 4 步方案，沿用同一批 A、B 摆位和三个推理种子 42、31415、27182。每次对同一观测取 12 组模型动作的均值，与已测的 4 组均值配对。新增 84 个回合，按种子分列全部结果、动作块执行成本和任务判定。不按补测成绩再选种子或上调显存上限。相同的种子编号并不保证两种采样数量下前四份噪声逐字节一致，第一次动作发生变化之后，后续观测也可能改变。

看到种子 42 的部分成绩后，另拟了第二轮同条件对照，未启动。第二轮没有 12 组采样的成绩，不能判断同一采样数量下两份权重谁更好。只用既有摆位做的探索，不能单独估计续训或接管数据的贡献。

## 复跑与核对

### 分工和输入

沿用[四轮训练实验](../README.md)的环境、离线缓存和 SSH 环回转发。训练机只在指定工作目录运行已获授权的推理服务，一次载入一个模型，先核对显存和空余空间。使用第二轮第 1,200 步或第四轮续训第 400 步目录，连同各自的 `stats.json`。权重文件的 SHA-256 见 [protocol.py](protocol.py)。用同一版本的 `serve.py` 和 `train.py`。在训练机设置 `CHECKPOINT`、`POLICY_PORT`、`SEED`、`LOG`，日志使用新的独立文件。

```bash
sha256sum "$CHECKPOINT/model.safetensors"
python -B -u serve.py --port "$POLICY_PORT" --device cuda --checkpoint "$CHECKPOINT" \
  --samples 4 --seed "$SEED" --memory-mib 2000 --idle-timeout 180 >"$LOG" 2>&1
```

Mac mini 在扩展盘实验目录里保留模块层级。需要 `pipeline/libero_smol/` 下的 `collect.py`、`rollout.py`、`verify.py` 和 `cadence/` 下的仿真脚本。历史回合分别取自相邻的 `smol-aspire/eval-test32/` 和 `smol-continue/eval-test32/`。所有仿真命令从实验目录运行。`LOCAL_PORT` 是转发到训练机的环回端口，`MODEL` 依次为 `r4`、`r2`。模型名称和种子在客户端只作记录，真正的权重和采样由训练机加载，换模型或种子时须对应重启推理服务。

### 主实验

1. 使用推理种子 42。以下是顺序运行的命令。若要分摊仿真进程，可对 `run`、`contact` 或 `replay` 各开多个互不重复的 `--worker`，配合同一个 `--jobs`，编号从 0 开始。同一组的不同周期在同一进程里按顺序执行，完全相同的输入在内存中复用。分支不分片。

```bash
python -B -m pipeline.libero_smol.cadence.run --out score --model "$MODEL" --port "$LOCAL_PORT"
python -B -m pipeline.libero_smol.cadence.history --model "$MODEL" --prepare
python -B -m pipeline.libero_smol.cadence.history --model "$MODEL" --port "$LOCAL_PORT"
python -B -m pipeline.libero_smol.cadence.grasp --model "$MODEL"
```

2. 工作台电脑的 `STUDY` 设为本次本地归档目录，按 `smol-cadence-年月日` 命名，与前四轮同日期归档放在同一父目录。把 `score/$MODEL/original/` 和 `historic/$MODEL/` 同步到同名相对路径。工作台从项目根目录执行下列命令。先生成计划，再读取新摆位的成绩。把计划也复制到扩展盘的实验目录。

```bash
python3 -B -m pipeline.libero_smol.cadence.audit "$STUDY" --lock "$MODEL"
```

3. 在 Mac mini 读出计划的最后一种周期，用同一模型和种子完成两批新摆位。然后可以释放推理服务。`contact` 和 `replay` 只需要仿真器。

```bash
PERIOD=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["modes"][-1])' "plan-$MODEL.json")
python -B -m pipeline.libero_smol.cadence.run --out score --model "$MODEL" --port "$LOCAL_PORT" \
  --layouts new1 new2 --modes h32 once "$PERIOD"
python -B -m pipeline.libero_smol.cadence.contact --model "$MODEL" --layouts original new1 new2
python -B -m pipeline.libero_smol.cadence.replay --model "$MODEL"
```

4. 事后又从第 41 号的旧计划提出一个问题。假如把当时没用到的动作交给同一个仿真器，短期轨迹会怎样？在第四轮 4 步计划的 42 个主测摆位全部完成后，在 Mac mini 运行 `python -B -m pipeline.libero_smol.cadence.block`。从初态重放至第 112 步末，核对原始输入，再完整执行当时预测的 32 步。每条分支前 116 步必须与对应的 4 步轨迹相同。只比较到第 144 步或提前终止，不能当作一个完整回合，也不能替代从头到尾都按 32 步执行的正式对照。

### 更换推理种子

工作台在补测之前运行 `python3 -B -m pipeline.libero_smol.cadence.repeat "$STUDY" --prepare`。把生成的 `repeat/plan.json` 同步给 Mac mini。在训练机分别使用补测种子和对应模型，等服务就绪再运行。两份模型在两个种子下都测，输出与主实验隔离。

```bash
OUT="repeat/$SEED"
python -B -m pipeline.libero_smol.cadence.run --out "$OUT/score" --port "$LOCAL_PORT" \
  --model "$MODEL" --seed "$SEED" --layouts new1 new2 --modes h32 h4
python -B -m pipeline.libero_smol.cadence.contact --root "$OUT" --model "$MODEL" --layouts new1 new2
python -B -m pipeline.libero_smol.cadence.replay --root "$OUT" --model "$MODEL" --layouts new1 new2
```

### 把每次预测从 4 组改为 12 组

工作台用 `python3 -B -m pipeline.libero_smol.cadence.repeat "$STUDY" --samples12 --prepare` 生成第四轮的 `samples12/plan.json`，将计划复制到扩展盘对应目录。本次只运行了第四轮，设 `MODEL=r4` 和 `GROUP=samples12`。每轮用三个种子 42、31415、27182 依次启动相应的推理服务，把服务端参数改为 `--samples 12`。仿真端使用相同的种子、独立目录和以下命令。显存分配器上限保持不变。

```bash
OUT="$GROUP/$SEED"
python -B -m pipeline.libero_smol.cadence.run --out "$OUT/score" --port "$LOCAL_PORT" \
  --model "$MODEL" --seed "$SEED" --samples 12 --layouts new1 new2 --modes h4
python -B -m pipeline.libero_smol.cadence.contact --root "$OUT" --model "$MODEL" --layouts new1 new2
python -B -m pipeline.libero_smol.cadence.replay --root "$OUT" --model "$MODEL" --layouts new1 new2
```

同步每个种子的仿真证据与训练端的 `$GROUP/$SEED/service/$MODEL.jsonl`。独立核对实际采样组数、每条推理请求和所有配对的起始状态。

### 工作台检查

同步 `score`、`contact`、`historic`、`replay`、`block` 和补测目录内的对应证据，排除 `*.work-*`。把每次独立服务日志中以左花括号开头的 JSON 事件保存为 `service/$MODEL.jsonl` 或 `repeat/$SEED/service/$MODEL.jsonl`。历史分支与该模型主实验共用原服务记录。使用带 NumPy 的 Python 3.10 以上环境，并确保能运行 `ffprobe`。

```bash
python3 -B -m pipeline.libero_smol.cadence.audit "$STUDY" --final
python3 -B -m pipeline.libero_smol.cadence.repeat "$STUDY" --final
python3 -B -m pipeline.libero_smol.cadence.repeat "$STUDY" --samples12 --final
python3 -B -m pipeline.libero_smol.cadence.report "$STUDY"
.venv/bin/python -B -m unittest pipeline.libero_smol.cadence.test_cadence
```

- 单元测试还使用 SciPy 等仿真依赖。本机复用项目的 `.venv`，不需要连接设备。
- 逐步核对预测块的截取与限幅、动作请求时刻、双视角及 8 维状态摘要、成功标记、同一模型首次计划变化前的共同轨迹。JPEG 编码前的原始输入逐字节计算摘要。服务端按回合、噪声步号、请求字节数和两项实际耗时核对。复用的预测不会多计为服务调用。
- 成功轨迹在首次命中处派生两段复盘。立即保持，或先用完到下一次计划观察前的动作，再保持。二者都不调用模型，检查最后 10 步的入篮与有效接触。只有 MuJoCo 约束系统中有效的接触计入，无法证明放置后长期稳定。
- `replay` 从初态重新执行包括失败在内的每一条轨迹，核对相机、手臂读数、物体位置和终止标记。第 100 步是否抬高且接触夹爪是事后诊断。报告中按背景合并的符号检验用于教学，依赖方向等可能、背景独立的假设。

`report` 同时输出 UTF-8 格式的逐回合数据 `trials.csv`。每行只记录一个独立执行的主测或补测回合，不含重放和分支。支持中文列名，二元结果用 0、1 记录。对同一模型和种子，用摆位和初态对齐不同计划。先用 32 步、4 步各自“首次入篮”列的平均值算成功率，再数两侧结果改变的起点。

只想用 Python 练习读表，可以在实验全部完成后运行 [compare_csv.py](compare_csv.py)。它只用标准库，先从完整数据中移除选周期用的原摆位和“多看一次”，再按种子、摆位及初态对齐。试着把第二条命令的 `hold` 换成 `carry`，看相同一批回合下两种放置标准的差别。

```bash
python3 -B pipeline/libero_smol/cadence/compare_csv.py "$STUDY/trials.csv"
python3 -B pipeline/libero_smol/cadence/compare_csv.py "$STUDY/trials.csv" --seed 42 --criterion hold
```

生成两页复习笔记时，运行 `python3 -B -m pipeline.libero_smol.cadence.review "$STUDY"`。它用 FFmpeg 从已核验录像提取 4 个指定帧并内嵌到 `review.html`。使用 Chrome 按 A4、100% 比例、开启背景图形、关闭页眉页脚打印至同目录 `review.pdf`。再生成一次主报告即可显示 PDF 入口。
