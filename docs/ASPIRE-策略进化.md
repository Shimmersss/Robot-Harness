# ASPIRE 3.0 方块入盒策略进化

本机的 [搜索器](../pipeline/aspire/evolution_v3.py) 在 MuJoCo 中反复运行 [视觉闭环](../pipeline/aspire/feedback_v3.py)，根据抓空、落点偏差等训练反馈调整十个动作参数。产物是可复用的仿真参数与逐回合证据。整个过程不下载模型、不训练神经网络，也不连接或控制机器人。

## 运行一次实验

在项目根目录使用已配置 ASPIRE、Kuavo v45 机器人和 v49 手部资产的本机环境。先跑一个含左右臂的短实验。

```bash
.venv/bin/python -m pipeline.aspire.lab_v3 evolve \
  --seed 42 --generations 2 --population 2 --train-cases 2 --holdout-cases 2
```

每代产生 `population` 个新候选。总回合数为 `(1 + generations × population) × train_cases + 2 × holdout_cases`。上例运行 14 个回合，每个回合最多尝试抓取两次。默认初始参数见 [feedback_params_v3.py](../pipeline/aspire/feedback_params_v3.py)。长度均以米为单位，横向偏移正值表示向所选手臂外侧移动。

要专门观察抓空后的修正，可用下列**人为偏移的初始参数**。这会改变本次实验的基线。

```bash
.venv/bin/python -m pipeline.aspire.lab_v3 evolve \
  --seed 103 --generations 2 --population 1 --train-cases 2 --holdout-cases 2 \
  --params '{"grasp_dx":-0.02,"grasp_dy":0.02,"grasp_dz":0.02}'
```

命令返回实验编号。可用 `--background` 让作业在后台继续运行。查看、停止与恢复命令如下，替换其中的编号。

```bash
job_id='替换为实验编号'
.venv/bin/python -m pipeline.aspire.lab_v3 show "$job_id"
.venv/bin/python -m pipeline.aspire.lab_v3 cancel "$job_id"
.venv/bin/python -m pipeline.aspire.lab_v3 resume "$job_id"
```

停止在回合边界生效。实验完成且写入技能库后，可在下一次 `evolve` 命令追加 `--skill-id <技能编号> --version <版本号>`。新任务只复用参数，重新仿真并计算基线。可用 `--params` 覆盖部分值，最终基线参数及来源见 `summary.json` 的 `config`。

## 如何选出候选

1. **固定场景。** 两组独立随机序列分别取偶数和奇数种子，训练、留出组内分别左右交替。场景随机化覆盖方块位置与偏航角、纸盒位置与高度、头部俯角和干扰物。训练集所有策略使用同一组场景。每次重新建立 [KuavoBoxEnv](../pipeline/aspire/kuavo_box_env.py)，按照同一闭环规则和尝试预算执行。搜索默认不注入人为故障。
2. **生成候选。** 首代从基线出发，后续各代从迄今训练表现最好的策略出发。空抓或脱手时调整抓取中心与接近高度，碰盒或抬升不足时增加净空。已送达盒口附近的落点用于估计释放偏差，右臂横向符号相反。对多回合建议取中位数，单项反馈最多移动 12 毫米。仿真真值只在回合结束后参与验收和下一代修正。
3. **兼顾探索。** 首个槽位优先试验反馈建议。其余槽位交替从亲代或修正值出发，随机改变一到三个参数，扰动幅度按代数平方根递减。所有结果限制在参数定义范围内。重复候选重采样。
4. **只按训练成绩选优。** 先比较成功次数，其次比较环境适应度均值，再比较尝试总次数，次数较少者优先。完全相同则保留在先策略，最终有可能保留基线。适应度还反映居中度、效率和接触惩罚，取值范围 0 到 1.10。成功率单独按物理验收结果统计。
5. **冻结并对照。** 在首次留出回合之前写入 `candidate.json`。基线与冻结候选分别运行同一批留出场景，即使两者参数相同也独立运行。留出结果不参与变异或排名。若人为根据留出结果反复改参，应更换实验种子做新的独立评估。

## 读取证据

命令行默认在 `runs/aspire/v3/experiments/<实验编号>/` 下保存本地文件。直接调用 Python 时使用传入的输出目录。

| 文件 | 用途 |
| --- | --- |
| `manifest.json` | 参数、控制器设置、每个场景的种子与几何、主要源码和两份 XML 的 SHA-256、运行库版本 |
| `episodes/<回合编号>.json` | 候选与场景、关键阶段观测 `trace`、纠偏和恢复事件 `events`、动作、物理验收 `evaluation`、得分与校验和。搜索不保存逐帧 RGB-D 图像，需重算图像时使用成对对照实验 |
| `candidate.json` | 入选参数、训练指标、各代入选编号、初始技能来源与版本摘要。此文件可能早于留出评估完成 |
| `summary.json` | 进度、回合索引、基线、入选策略、各代反馈与变异、训练和留出配对比较 |

先看 `status` 是否为 `completed`。再看 `comparison.holdout` 的场景对数、从失败变成功的 `improved`、从成功变失败的 `regressed` 和两个差值。差值按入选策略减基线计算。`recovered` 是经过多次尝试最终成功的回合数。未跑完的整组指标可能是空值。顶层 `arm=both` 表示策略可选左右臂，实际测试覆盖取决于场景数量，只有一个场景时只覆盖一侧。

每回合原子保存。恢复时按照相同配置重建场景与变异序列，检查清单、逐回合元数据、校验和和已冻结的候选，再复用已完成回合。更改参数、主要源码或记录的环境版本后需另开实验。种子可固定场景和变异，但不同渲染器或物理引擎版本仍可能影响数值。

## Python 接口

在项目根目录先把 `.venv/aspire-upstream/src` 与项目根目录加入 `PYTHONPATH`，再用项目 Python 运行。

```python
from pathlib import Path
from threading import Event
from pipeline.aspire.evolution_v3 import run_search

stop = Event()
result = run_search(
    Path("runs/aspire/example-evolution"),
    seed=42, generations=2, population=2, train_cases=2, holdout_cases=2,
    progress=lambda s: print(s["phase"], s["done"], s["total"]),
    cancelled=stop.is_set,
)
print(result["status"], result["comparison"])
```

由调用方在需要停止时调用 `stop.set()`。恢复时清除停止信号，传入原目录和配置并添加 `resume=True`。返回值与写出的 `summary.json` 一致。可传 `initial_params` 字典指定初始值，从已有技能复用时另传含 `skill_id` 和整数 `version` 的 `initial_source`。Python 函数仅写实验结果，命令行和训练台另负责技能记忆。

## 本机验证

用上述两组命令对应的配置在 Mac 上运行，Python 3.12.13，MuJoCo 3.3.0。每组留出只有两个场景，以下结果仅用于验证搜索、独立评估和故障修正流程。

| 实验 | 入选编号 | 训练均分，基线 → 候选 | 留出成功数，基线 → 候选 | 留出均分，基线 → 候选 |
| --- | --- | --- | --- | --- |
| 默认参数，种子 42 | `g002_p002` | 1.0569 → 1.0713 | 2/2 → 2/2 | 1.0551 → 1.0528 |
| 人为偏移，种子 103 | `g002_p001` | 0.10695 → 1.05865 | 0/2 → 2/2 | 0.10385 → 1.0685 |

默认参数组的训练均分提高，留出均分下降 0.0023，留出成功率持平。人为偏移组第一代根据两次抓空，把抓取偏移从 `(-20, 20, 20)` 毫米修正至 `(-8, 8, 9)` 毫米，第二代根据落点调整释放位置。不能从偏移组推断默认策略或真机的成功率会提高。该机渲染器报告缺少 `ARB_clip_control`，深度精度可能受限。

专项测试可用 `.venv/bin/python -m unittest pipeline.aspire.test_evolution_v3` 运行。测试包含真实仿真中断和续跑、修改留出数量后独立重跑训练、已完成记录损坏检测与参数边界检查。
