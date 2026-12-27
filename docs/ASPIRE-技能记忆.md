# ASPIRE 3.0 本地技能记忆

技能库保存方块入盒仿真的参数、来源和评测结果。每次试验都能追溯初始参数来自哪一版，回退后仍能查阅后续结果。库本身不启动仿真、不调用模型、不接入机器人。

## 从一次实验开始

在项目根目录运行。对照实验只把闭环一侧的完整回合写入技能库。演化实验保存训练集上选出的候选和独立留出结果。两类实验正常完成后自动入库。

```bash
.venv/bin/python -m pipeline.aspire.lab_v3 compare --arm left --seed 43 --disturbance empty_grasp
.venv/bin/python -m pipeline.aspire.lab_v3 skills
```

从结果中复制 `skill_id` 和 `version`，指定要复用的版本。以下命令中的占位符需要换成实际值。

```bash
.venv/bin/python -m pipeline.aspire.lab_v3 evolve --skill-id '<技能编号>' --version 1 --seed 41
.venv/bin/python -m pipeline.aspire.lab_v3 save '<实验编号>'
```

`save` 可以在入库失败后重试。重复保存相同证据会返回 `duplicate=true`，不会增加版本或成功次数。省略 `--version` 时使用当前版本。指定的技能和版本写入 `initial_source`，实际生效的初始参数保存在实验的 `job.json` 中。新实验会重新评测初始参数。

默认目录如下。

| 位置 | 内容 |
| --- | --- |
| `runs/aspire/v3/memory/skills.sqlite3` | 技能版本、当前指针、关联的实验编号 |
| `runs/aspire/v3/experiments/<实验编号>/` | 任务、场景、完整回合、汇总及可用的图像证据 |

如需隔离实验，在子命令前传 `--root <独立目录>`。实验和记忆都放在该目录下。只读检索空库返回空列表，不创建目录。备份时先等本地写入结束，再一并保存数据库和需要复核的实验目录。数据库仅存摘要，无法单独还原原始图像。

## 检索、比较与固定

```python
from pipeline.aspire.skill_memory_v3 import SkillMemory

memory = SkillMemory("runs/aspire/v3/memory")
hits = memory.search(task="box", scene="randomized", arm="left",
                     query="retry", reusable_only=True)
for row in hits:
    print(row["skill_id"], row["version"], row["recoveries"], row["failures"])
```

任务、场景按名称匹配，忽略大小写。左臂或右臂查询包含双臂技能，先显示精确匹配。发生选错手时，按场景预期手臂归类，回合中同时保存实际手臂。两个字段分别为 `expected_arm` 与 `arm`。未知手臂单独归入 `unknown`。

关键词可匹配事件、阶段、失败原因、旧笔记及运行编号。默认每项技能只显示当前版，最多返回 50 项。传 `include_history=True` 可查旧版本，`limit` 可调整条数。排序依次考虑手臂匹配、人工固定、是否可复用、来源状态及训练成功率的 Wilson 95% 下界。样本很少时下界会较低。留出成功率不参与排序。

```python
# 先从上面的检索结果选择一项，再查看完整历史。
if hits:
    key = hits[0]["skill_id"]
    versions = memory.history(key)  # 最近写入的排在前面
    if len(versions) >= 2:
        old, new = versions[1]["version"], versions[0]["version"]
        diff = memory.compare(key, old, new)
        print(diff["changes"], diff["train_delta"], diff["holdout_delta"])
        print(diff["train_same_cases"], diff["holdout_same_cases"])
```

| 操作 | 效果 |
| --- | --- |
| `memory.get(key)` | 读取当前版，指定第二个参数可读历史版本 |
| `memory.pin(key, version)` | 将指定版设为当前版并固定。此后新结果继续入库，当前指针保持不变 |
| `memory.rollback(key, version)` | 回到选定版本并固定，保留后面的所有版本 |
| `memory.pin(key, None)` | 解除固定，立即切换到最新版本，后续自动跟随 |
| `memory.seed(key, version)` | 只返回经闭环控制器参数规则校验的十项数值，单位为米 |

差值按后一版减前一版计算，成功率使用 0 到 1 的比例，缺评测时为 `null`。先检查 `*_same_cases`。值为 `false` 时，场景编号、种子、预期手臂、扰动或尝试上限有差异。值为 `null` 时缺少足够信息。即使标识相同，仍应核对仿真版本、评测协议与样本量。看过留出结果再调参时，需另取独立场景复验。

## 怎样解读证据

- `record_feedback(result)` 接收 [视觉闭环](ASPIRE-视觉闭环.md) 的单条结果或同参数的闭环列表。这里的 `train` 只代表本批观测，`holdout` 为空。阶段和事件保留到回合级，能通过 `run_id`、回合 `id` 和事件 `frame_index` 回查原实验。
- `record_evolution(summary)` 接收已完成的演化汇总。只关联最佳候选的回合。若基线就是胜者，留出集只统计以 `best` 角色复测的结果。保留冻结候选版本、实验清单摘要、随机种子和上代来源。
- `train`、`holdout` 分别保存成功数、总数、成功率、恢复次数及各自的失败计数。总览 `failures` 合并两组最终失败原因，`recoveries` 汇总重试后成功的回合。空抓后重试成功只算一次成功。闭环的 `recovery_events` 另列空抓、重试、修正等过程事件次数。
- `trust=holdout` 表示有留出证据，`simulation` 表示仅有仿真来源，`reviewed` 表示旧反思标有人工作者或已核验，`unverified` 表示待核查。任何一种都不能证明现场成功。`reusable` 只表示有可供下一次仿真初始化的参数，失败回合也可用于复现。

同一种来源、任务、场景和手臂组合形成一条版本历史。旧笔记和反思另按原记录身份区分。每版按规范化内容计算 SHA-256，排除入库时间和实验编号。相同证据来自多次运行时保留全部 `run_ids`。SQLite 写事务一次提交版本、指针和来源，并发写入按事务顺序分配版本号。读回时核对内容摘要，遇到损坏或不兼容的库会报错，原文件保留。

## 导入旧版

```bash
.venv/bin/python -m pipeline.aspire.lab_v3 import-legacy runs/aspire
```

| 旧版来源 | 能查到的内容 |
| --- | --- |
| `skills.json` | 标题、复核笔记、原运行和明确记载的结果，保留待验证状态 |
| `reflection_memory.json` | 当前反思、触发条件、原因、来源、修订号和原验证状态。重复导入有改动的条目会产生新版本 |
| 原版 ASPIRE 运行目录 | 已结束的仿真及回放摘要。区分程序是否完成和任务是否成功，能识别的抓瓶、叠块、入盒分组分别保留计数 |
| `real_loop/<运行编号>/` | 摘取 `run_summary.json` 中的状态和逐轮诊断。早期只有 `round_*` 目录时只取决策动作。预演完成、动作结束、手指受阻均保留任务结果未知 |

导入器只读取已知的 JSON 文件。单文件上限 16 MiB，跳过符号链接、未完成或损坏的记录。返回的 `imported`、`duplicates`、`skipped` 和 `warnings` 分别列出新增、重复、跳过数和原因。不会修改旧记录、执行代码、读取模型程序文件或复制图像。旧条目只供查阅，不能直接用作仿真种子。库内的笔记与诊断仍可能含私有信息，留在本机，勿提交到公开仓库。

运行专项测试可检查跨进程去重、固定与回退、评测分组、旧记录兼容和异常处理。

```bash
.venv/bin/python -m pytest -q pipeline/aspire/test_skill_memory_v3.py
```
