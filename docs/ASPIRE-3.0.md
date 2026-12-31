# ASPIRE 3.0 方块入盒离线实验

这个版本在本机完成一轮从相机观测、抓取、失误恢复，到保存策略和重新评测的实验。对象是 Kuavo 4 Pro 的 MuJoCo 模型、橙色泡棉方块和开放纸盒。相机、碰撞和动作都来自仿真。现场 ASPIRE、机器人控制、工作流和审批规则沿用原有实现。

## 打开实验台

先按 [README](../README.md#aspire-可选依赖) 准备项目 Python、ASPIRE 上游代码和 Kuavo v45、v49 模型。已有环境可直接复用。运行阶段不需要网络、模型密钥、ROS、远端训练服务或机器人连接。

- Mac 双击 [ASPIRE离线实验.command](../ASPIRE离线实验.command)。这个独立服务仅在本机随机端口提供仿真页面，不加载训练台的现场连接配置。页面顶部的「技能记忆」可查历史。
- 已在使用训练台时，进入「自主任务」，点「ASPIRE 3.0 仿真实验」。若已有早期版本的服务在运行，需先重启本机训练台以加载新接口。
- 在项目根目录运行 `.venv/bin/python -B -m web.aspire_lab --open` 也可打开独立页面。Linux 无显示器时，按[离线测试](离线测试.md)准备 Mesa EGL，去掉 `--open` 查看地址。

页面报告缺依赖时仍可查看已有的实验摘要。关闭标签页或在终端按 Control+C 结束独立网页服务，已经启动的后台实验会继续。要停止实验，请点实验卡片的「停止实验」。重新打开同一目录可查看进度或继续已中断的实验。

## 低桌与机身倾斜的离线回放

固定基座的仿真可给 [run_episode](../pipeline/aspire/feedback_v3.py) 传入可选的 [TableFrame](../pipeline/aspire/table_frame.py)。默认实验和网页仍沿用原场景。建模时先核实里程计的地面零点，使用同一时刻的基座姿态、头部外参和深度内参。场景中的基座和桌板也须按该姿态和高度放置。移动桌子后重新定位桌沿、物体和障碍。

```python
from pipeline.aspire.table_frame import TableFrame
from pipeline.aspire.feedback_v3 import run_episode

# odom_from_base 把基座坐标转换到里程计坐标。此例使用实量桌高 760 mm。
table = TableFrame(odom_from_base, height_m=0.760)
check = table.check_depth(
    depth_m, base_from_camera=base_from_camera, depth_info=depth_info,
    surface_mask=visible_table_mask,
)
episode = run_episode(env, table_frame=table, record_dir=output_dir)
```

`surface_mask` 为可选的同尺寸布尔掩膜。建议只取裸露桌面，排除盒底和标定板。`check_depth` 单独报告水平系估高、相对尺量偏差和拟合法向对重力的倾角。深度无效会报错，复核结果不写入标定。`base_z_at(x, y)` 以基座系横纵坐标求局部桌高。前后不同的两个落点不能套用同一个基座 z 值。

选择桌面系后，水平原点在基座竖直投影处，朝前为 x 正向，朝左为 y 正向，上表面为 z 零点。回合的 `planning_frame` 记录变换。观测存档中沿用 `base_from_camera` 键，矩阵的目标系、感知位置、工具位置及动作记录均为该回合规划系。逆运动学入口接收基座系位置和腕姿。闭环在横移前复看掉落，重试重新测中心并保持配置的抓高。普通基座系实验行为不变。

真机实时测高仍区分 `live_measured` 与回退值。`outside_base_height_range` 提示测得的基座 z 超出原适用范围，`drift_rejected` 表示和标定值的偏差超限。离线建系不修改现场标定、桌高范围、L1 或 L2 的执行条件。指尖对捏可能缺少原评分要求的掌心接触，核验时保留原评分，另查连续指尖接触、入盒后各顶点位置和碰撞。

### 真机使用 760 mm 低桌

当前工位配置在本机 `runs/aspire/calibration/worktable.json`，与正式头相机标定同目录。尺量高度指地面至工作面。程序用与图像配对的关节时刻选取机身和头部姿态，按深度流自己的内参反投影裸桌。以重力方向复核倾角，在基座前方 0.50 m、中线处报告桌面高度。该值可为负。只接受单个桌高的旧原语采用工作区高侧值。没有该配置的旧工位沿用原先逻辑。

只读体检允许用测绘外参，页面标注「仅测绘」，不会把它保存为正式标定。重新标定需要带本次机身位姿、深度内参和标定姿态图像的记录。规划会读取对应低桌的正式手眼外参。测绘文件不能直接改名使用。相机安装、头部朝向、桌子或遮挡物改变后要重新核对裸桌区域和排除框，再验证外参、腕架和实际指尖位置。

有上述工位配置且没有点选关键点时，六姿态解算以标定板外参为起点，用头部深度点贴合手臂外壳网格，只微调偏航和水平位置，俯仰、横滚和高度沿用标定板结果，代码见 [arm_surface.py](../pipeline/aspire/arm_surface.py)。解算与回查使用同一段桌面。取样区跟随桌位，可在采集目录的 `cal_meta.json` 旁放当次的 `worktable.json`，解算时优先读取。各项门限没有改变。没有工位配置的旧数据仍用原轮廓解算。

## 第一次实验

1. 在「闭环对照」选择「首帧定位偏移」，左右各一，种子 42。点「开始对照」。每侧在相同初态和扰动下分别运行一次首帧策略和一次闭环策略，共四个物理回合。基线按第一帧定位且只尝试一次。闭环默认最多尝试两次，包含第一次抓取。
2. 打开「回合回放」。用滑杆、上一帧、下一帧或事件按钮定位预抓和纠偏。俯视图向上为基座 X 正方向，向左为 Y 正方向，圆点为手部，橙色方块和绿色盒口来自当帧视觉估计。未能观测到的物体不补画。点「看同组首帧策略」可比较相同摆位下的结果。
3. 点「重算 RGB-D」读回原始图像、深度、内外参和记录摘要，重新计算每帧感知并列出不一致帧。动作不会重发。展开「物理验收与策略参数」检查抓取、盒体倾角和位移、碰撞、逆解失败等信息。某些接触只扣分，入盒成功也可能有接触诊断。
4. 换「首次空抓」或「搬运中掉落」观察撤离和重新选择抓点。选择「全部四种」会加入无扰动对照。计数只包含两侧都跑完的配对，失败样本可直接定位。对照组和闭环组的尝试次数不同，若只想比较视觉修正，请将闭环尝试上限设为 1。
5. 从「查看技能」进入版本库，选择「用此版本做实验」，再切换到「策略进化」。可改动部分参数。页面使用毫米，命令行和落盘 JSON 使用米。双臂均以向外为横向正值。版本只为新实验提供初始参数，既有成绩不会带入新评测。
6. 进化报告分别列出训练选优和留出复测。首个留出回合开始前冻结候选，留出场景只比较初始和入选策略。相同训练条件也可能保留初始策略。进化回合保存轨迹、动作和评价，完整 RGB-D 只随闭环对照存档。

## 五项能力和实现边界

| 能力 | 本机实现 | 深入阅读 |
| --- | --- | --- |
| 视觉闭环 | 头部 RGB-D 分割方块与盒沿，预抓和抬升后复测抓点和释放位置 | [观测与校正](ASPIRE-视觉闭环.md) |
| 抓取恢复 | 识别抬升后空抓、搬运时掉落、释放后落在盒外，按剩余次数撤离、重定位和重抓 | [失败场景与接触记录](ASPIRE-视觉闭环.md#固定场景结果) |
| 长期技能记忆 | SQLite 按任务、场景、臂别和来源归档版本，检索、比较、固定、回退和复用。旧版笔记仅供查阅 | [技能库与旧数据导入](ASPIRE-技能记忆.md) |
| 自动试错 | 随机摆位、四种扰动、同场景配对、后台运行、停止和断点续跑 | [对照执行器](../pipeline/aspire/paired_v3.py) |
| 策略进化 | 根据失败诊断和落点偏差生成候选，搜索十项参数，按训练成绩选优，再独立复测留出场景 | [进化算法与复现命令](ASPIRE-策略进化.md) |

运行中的策略只从公开观测和动作接口获取信息。环境物理真值用于回合结束后的独立验收和后续试验分析。当前感知利用特定物体的颜色、深度和几何特征。参数搜索没有训练模型权重，未覆盖布料、通用物体和真实相机环境。仿真结果不会自动部署。

## 命令行复现

以下在项目根目录运行。可在子命令前加 `--root <目录>`，将实验和技能库放入独立目录。使用同一目录的命令和页面共享数据。

```bash
# 左右两侧，种子 42 和 43，四种条件，每组两种策略，共 32 个回合
.venv/bin/python -m pipeline.aspire.lab_v3 compare --seed 42 --arm both --disturbance all --repeats 2
# 两组都只试一次，单独看视觉纠偏的贡献
.venv/bin/python -m pipeline.aspire.lab_v3 compare --seed 42 --arm both --disturbance offset --repeats 2 --max-attempts 1
.venv/bin/python -m pipeline.aspire.lab_v3 list
.venv/bin/python -m pipeline.aspire.lab_v3 skills

# 两代搜索，26 个留出场景，初始和入选策略独立执行
.venv/bin/python -m pipeline.aspire.lab_v3 evolve --seed 42 --generations 2 --population 2 --train-cases 2 --holdout-cases 26
.venv/bin/python -m pipeline.aspire.lab_v3 evolve --seed 103 --generations 2 --population 1 --train-cases 2 --holdout-cases 26 \
  --params '{"grasp_dx":-0.02,"grasp_dy":0.02,"grasp_dz":0.02}'
```

`compare` 和 `evolve` 可加 `--background`，从输出取得实验编号。替换下方占位符后，按实验状态使用相应命令。

```bash
job='替换成实验编号'
.venv/bin/python -m pipeline.aspire.lab_v3 show "$job"
.venv/bin/python -m pipeline.aspire.lab_v3 cancel "$job"
.venv/bin/python -m pipeline.aspire.lab_v3 resume "$job"
.venv/bin/python -m pipeline.aspire.lab_v3 replay "$job" pair_001_feedback
```

`cancel` 在回合边界生效。`resume` 复核场景、策略、主要源码、两份 XML 与运行库版本，再检查已保存的回合。变更了这些内容时请另建实验，已有的完整回合和失败记录不会被重写。重复入库会合并同一份证据。回退只改变默认版本，后续版本仍可查阅。

## 证据和回归

默认根目录为 `runs/aspire/v3/`，不进入 Git。报告下载包含作业配置、汇总和回合索引。备份原始证据时还需保留实验目录。对照实验每回合有多组图像，先按页面预估的回合数规划空间。本机 32 个回合的对照约占 53 MB，大小随重试次数变化。

| 目录 | 内容 |
| --- | --- |
| `experiments/<编号>/` | `job.json`、`manifest.json`、`summary.json`、进化候选和工作进程日志 |
| `experiments/<编号>/episodes/` | 回合动作、诊断、轨迹与得分，对照回合另含 PNG、NPZ 和相机记录 |
| `memory/` | 本机技能版本和关联来源 |
| `verification/feedback/` | 固定场景验收脚本生成的逐回合记录及分组统计 |

### 2026-12-27 本机结果

使用 MuJoCo 3.3.0。通过数按原环境物理验收计算。基线的含义随实验类型变化。

| 实验 | 初始 | 闭环或入选 | 如何解读 |
| --- | ---: | ---: | --- |
| 固定 14 个场景 × 四种条件 | 13/56 | 54/56 | 默认两次上限。两组未恢复，另有一次成功但接触盒壁 |
| 随机左右摆位，种子 42、43 × 四种条件 | 4/16 | 14/16 | 7 个回合在重试后成功，仍有两次空抓 |
| 相同随机摆位，仅首帧偏移，两组都只试一次 | 0/4 | 3/4 | 种子 43 右侧仍然抓空。允许第二次尝试时该条件通过 4/4 |
| 默认起点，两代搜索，种子 42 | 26/26 | 26/26 | 留出均分 1.05367 → 1.05574，总尝试次数 29 → 30 |
| 有意把抓取中心移偏，种子 103 | 0/26 | 26/26 | 留出均分 0.10683 → 1.05868，仅说明此类偏差可被调整 |

每轮进化只用两个训练场景。26 个留出场景包含同种子初次小试的两个场景及后来增加的 24 个场景，两批不能相加。默认起点的小试留出均分曾略降。固定场景曾在开发中查看，属于回归样本。Mac 渲染后端提示未提供 `ARB_clip_control`，深度精度可能受限。不同模型版本、渲染器或实际设备需要另行验证。

### 运行测试

```bash
export PYTHONPATH="$PWD/.venv/aspire-upstream/src:$PWD"
.venv/bin/python -B -m pytest -q pipeline/aspire/test_*v3.py web/test_aspire_lab.py
.venv/bin/python -B -m pipeline.aspire.verify_feedback_v3 --output "$(mktemp -d)"
node --test web/tests/aspire3.browser.cjs
```

浏览器回归需要 Chrome 和 `playwright-core`，安装方式见[离线测试](离线测试.md#浏览器交互回归)。这条测试启动专用环回服务并在一次性目录实际运行 MuJoCo，覆盖回放、技能版本、进化、文件损坏与页面恢复。

## 实测低桌场景和左侧动态

2026-12-30 的真机测量整理成两份参数，都默认关闭，已有场景和评测不受影响：

| 参数 | 内容 | 启用方式 |
| --- | --- | --- |
| [scene_left_760.json](../pipeline/aspire/scene_left_760.json) | 760 mm 低桌的桌面位置和倾斜、方块和纸盒尺寸、头部和左腕相机外参、9 次抓取的位置和手指读数 | 场景里写 `"profile": "left_760"`，或直接用 `real_cases()` |
| [scene_left_760_cal1231.json](../pipeline/aspire/scene_left_760_cal1231.json) | 同一张桌子，关节零位、相机、手的安装和桌面按 2026-12-31 左臂标定成套换算，新生成的示范默认使用。文件里是真实关节角，读数等于真实角减 `reading_to_true_rad` |
| [real_dynamics_left.json](../pipeline/aspire/real_dynamics_left.json) | 左臂延迟、滞后和摩擦死区，手指角度、连杆和安装偏差，腕手质量，接触参数 | `KuavoBoxEnv(..., real_dynamics=True)` |

启用实测动态后，`move_to_pose` 会等左臂停稳，再按剩余误差补偿最多两次，动作明显变慢。

用真机抓取检验手和接触，结果应为 63 次全部夹住：

```bash
PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.real_grasp_replay --offsets
```

加 `--place` 跑首次入盒的整回合，加 `--plain` 用原手部参数作对照。

使用前要知道：

- 接触参数是用这 9 次抓取反推的，同一批数据不能再当独立验证。摩擦、泡棉软硬、夹持力、方块和纸盒质量都没有实测，场景文件的 `assumed` 列出了所有假设值。
- `set_block_friction` 调低方块摩擦时，会把手、桌面、纸盒等其他表面也压到不高于设定值，因为 MuJoCo 取接触双方中较大的系数。所以手碰桌面、纸盒在桌上滑动也会变滑，做对照实验时不能把差别只归于方块。每次都从模型初始值算起，同一环境可以反复设置。
- 仿真里食指比真机早停约 5 级，中指会碰到方块，真机的中指基本不碰。仿真全部夹住，不等于真机成功率。
- 近桌时，按关节角推算的手比实际高 5.5–17.6 mm，随姿态变化。它只用来摆放回放场景，没有当常数补进模型。
- 默认腕姿不能用于低桌，9 个位置全部失败，请用下面的低桌手姿。
- 右手没有实测，仍是原参数。

### 低桌捏取手姿

[low_table_pinch.py](../pipeline/aspire/low_table_pinch.py) 用真机抓取的手姿：掌心朝下，拇指和手指对捏。手先停在方块后上方，降到桌边，再向前滑 23 mm 套住方块后合拢。视觉定位、掉落判断和重抓沿用原策略。

```bash
PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.low_table_pinch
```

默认跑 9 个真机位置，加 `--random 30` 跑随机位置。在代码里用 `run_case(case)`，或把 `simulation=PinchSimulation` 传给 `run_episode`。

- 只有左手，只在仿真里验证过，不连接机器人。
- 高度最敏感：手偏高 10 mm 开始掉，偏高 15 mm 全部失败，水平偏 10 mm 仍能抓住。真机近桌时推算的手高与实际差 5.5–17.6 mm，上机前必须用腕部相机在近处修正高度。
- 左臂够不到盒子正中，方块放在靠机器人、靠左的位置，离盒壁约 50 mm。
- 实测场景的验收把拇指和手指对捏也算作夹住，原场景仍要求贴住手掌，两边的成绩不能直接比较。

### 真机同款流程

[left_pinch_skill.py](../pipeline/aspire/left_pinch_skill.py) 是真机自主任务使用的左手低桌技能，仿真里可以跑同一份代码。关节反馈会加入固定误差，复现近桌时推算高度偏高的现象，由左腕相机逐段修正。

每段动作开始前会量左臂到机身外壳的距离（[torso_clearance.py](../pipeline/aspire/torso_clearance.py)），不到 20 mm 就不动，规划和执行时都查。起步和最后回垂臂按下位机实测的起点查，起点离机身太近时不接管手臂，直接报错，要先把手臂摆回自然下垂。原厂模型的机身外壳只用于显示，MuJoCo 的碰撞检查看不到它，所以要单独量。到盒口上方时手转约 23°，腕部两个关节一起动，肘部才能让开机身。

```bash
PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.left_pinch_sim
```

常用参数：`--random N` 跑随机位置，`--joint-error high` 加大误差，`--head-error-mm 12` 加入头部定位误差，`--no-correct` 关掉腕部修正作对照。尚未在真机上验证。

### 批量生成训练示范

[sim_demos.py](../pipeline/aspire/sim_demos.py) 在实测低桌场景里自动生成左手抓放示范，导出 GR00T v2.1 和 LeRobot v3 两份数据集，字段、手部顺序和头部画面朝向与真机数据集一致。

```bash
PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.sim_demos --episodes 20 --name kuavo-sim-试跑
```

数据写到 `datasets/`，不进 git。`--seed` 是起始种子，分批生成时用不重叠的种子。`--check` 只检查动作能否完成，不渲染也不写盘。

- 动作全程连续，只在合拢和松手时停。指令按实测的滞后提前量下发，与实测关节角之差不超过下位机的 0.25 rad 上限。
- 每回合随机变化方块、纸盒和站位，两路相机的位置，关节读数误差，摩擦和质量，手臂滞后，以及灯光、颜色、背景和桌上杂物。随机量都写在数据集的 `meta/kuavo_source.json`。
- 站位范围覆盖 12-30 和 12-31 的实测：桌沿 33.5–44 cm，桌子朝向 −6° 到 12°。手臂伸出时机身后移最多约 2 cm，后仰 0–0.4°，由 [body_sway.py](../pipeline/aspire/body_sway.py) 模拟。加宽之前的范围用 `sample_episode(seed, wide_stance=False)` 复现。
- 没入盒、碰到桌面或盒壁、够不到的回合不导出，原因同样写在清单里。
- 右腕相机没有标定，按左腕镜像推出。右臂保持垂下，右腕画面每回合只渲染一次。
- 捏合点、相机和滞后参数重新标定后，已有的仿真数据要重新生成。

### 近桌手高的离线修正

机器人按关节角推算的手高，近桌时比实测高 4.5–17.6 mm，越靠左外侧偏得越多。[near_table_height.py](../pipeline/aspire/near_table_height.py) 用 37 个实测停点比较几种修正公式，每次留出一轮抓取检验：

```bash
PYTHONPATH=.:.venv/aspire-upstream/src .venv/bin/python -m pipeline.aspire.near_table_height --sim
```

| 修正 | 留出误差 RMS / 最大 | 空手段 RMS | 加进仿真后抓取成功 | 擦桌 |
| --- | --- | --- | --- | --- |
| 不修正 | 10.3 / 17.6 mm | 5.6 mm | 8/9 | 9 次 |
| 统一减常数 | 3.7 / 8.8 mm | 6.8 mm | 9/9 | 1 次 |
| 按左右位置 | 2.6 / 4.9 mm | 7.4 mm | 9/9 | 2 次 |
| 肩肘四关节零位 | 1.8 / 4.3 mm | 7.9 mm | 9/9 | 2 次 |

**这些公式还不能写进机器人，也不能据此改关节零位。** 没参与拟合的 8 个空手停点上，三种公式都修过了头。停点对着方块顶面测，空手段对着桌面测，还分不清是公式不通用，还是两种测法相差几毫米。上机时仍要用腕部相机在方块上方复测高度。
