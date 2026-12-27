# ASPIRE 3.0 方块入盒视觉闭环

在本机 KuavoBoxEnv 中，策略从头部相机的真实仿真渲染帧估计方块和纸盒位置。预抓后重新瞄准，抬升后检查空抓，搬运后检查掉落，释放后再看一次盒外。重抓前先张手撤离，再用新的 RGB-D 画面选臂和定位。

这个模块仅用于本地 MuJoCo 仿真和离线图像分析。不连接机器人、训练机或在线模型，不调用真机控制接口。以下通过率只描述指定模型、场景和扰动。

## 先跑一组对照

在仓库根目录使用已装好 [ASPIRE 可选依赖](../README.md) 的环境。Linux 无显示器时按[离线测试](离线测试.md)配置 EGL。

```bash
export PYTHONPATH="$PWD/.venv/aspire-upstream/src:$PWD"
.venv/bin/python -m pipeline.aspire.lab_v3 compare --seed 42 --arm both --disturbance all --max-attempts 2
.venv/bin/python -m pipeline.aspire.lab_v3 replay "作业编号" "回合编号"
```

上面的命令使用种子生成随机场景。在同一场景、参数和扰动下，基线与反馈组都采集各阶段画面。基线只用首帧规划，不重试。反馈组用后续观测修正动作。两组均由原环境的 `evaluate_episode()` 在每个回合结束后独立验收一次。

| 扰动 | 仿真中的实施方式 | 反馈组的响应 |
| --- | --- | --- |
| `none` | 不注入故障 | 仍会针对自然发生的偏差或失败调整 |
| `offset` | 首帧相机外参沿基座 X 轴偏移 −75 毫米，后续帧恢复 | 在预抓位更新方块和盒口位置，修正量超过 15 毫米时先重新到达预抓位 |
| `empty_grasp` | 第一次闭合时手指保持张开，继续抬升 | 从抬升后的画面识别仍在桌上的方块，撤离再抓 |
| `drop` | 第一次抬升观测后提前张手，物体按重力和接触自然运动 | 在搬运后的画面中寻找掉落到盒外的方块，重新定位和抓取 |

扰动只施加一次。决策器根据可见位置选择恢复分支，不读取故障标签、场景配置、刚体坐标、碰撞信息、得分或预期手臂。提前张手时若已抓空，日志会保留实际观察到的空抓。

## 固定场景结果

2026-12-27 在本机 MuJoCo、v45 机械臂和 v49 灵巧手模型上运行以下固定场景。4 个开发场景、4 个既有留出场景、6 个困难场景分别做 4 种扰动和 2 种策略，共 56 对、112 个回合。采用默认参数，每回合最多尝试 2 次。开发期间查看过这些固定场景，结果用于回归比较，独立泛化评测应使用未参与调整的新场景。

| 扰动 | 基线通过 | 反馈组通过 |
| --- | ---: | ---: |
| 无扰动 | 13 / 14 | 14 / 14 |
| 首帧偏移 | 0 / 14 | 14 / 14 |
| 首次闭合失效 | 0 / 14 | 13 / 14 |
| 首次抬升后提前松手 | 0 / 14 | 13 / 14 |
| 合计 | 13 / 56 | 54 / 56 |

反馈组 31 个回合进入重试，其中 29 个最终通过。原环境的平均适应度从 0.4383 到 1.0213。该指标包含居中奖励和效率奖励，上限是 1.10，不能当作百分比。

- `held_out-right-2` 首次闭合失效和 `hard-right-1` 提前松手两次尝试后仍抓空。另设三次尝试单独复测这两条，都在第三次通过。上表保留原始两条失败。
- `hard-right-2` 提前松手后成功入盒，但物理验收记录到盒壁接触，`box_wall_hit_steps` 为 870。原环境允许纸盒未明显移位或倾倒时通过，仍会扣分。
- `hard-right-3` 在提前松手实验中第一次抬升就已经抓空。此组结果不能解读成 14 次都观测到实际掉落。
- 本机图形后端提示缺少 `ARB_clip_control`，深度精度可能受限。换渲染器后可见像素和碰撞结果可能变化。

用 [verify_feedback_v3.py](../pipeline/aspire/verify_feedback_v3.py) 复测固定场景。此命令使用上面设置的 `PYTHONPATH`。

```bash
.venv/bin/python -m pipeline.aspire.verify_feedback_v3 --output "$(mktemp -d)"
```

脚本输出每回合一行的 `episodes.jsonl`、分组统计和版本摘要 `summary.json`、失败及通过但有诊断的清单 `diagnostics.json`，以及复现说明 `reproduce.md`。不传 `--output` 时使用 `runs/aspire/v3/verification/feedback`，已有结果不会覆盖。固定场景统计不写入图像。

## 程序接口和回放

[feedback_v3.py](../pipeline/aspire/feedback_v3.py) 提供单次回合接口。调用方负责创建环境、在重复使用前重置并最终关闭。`seed` 记录场景来源，具体场景由调用方生成。

```python
from tempfile import TemporaryDirectory
from pipeline.aspire.feedback_v3 import run_episode, replay_episode
from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, SCENES
from pipeline.aspire.paired_v3 import ROBOT_XML, HAND_XML

env = KuavoBoxEnv(ROBOT_XML, HAND_XML, SCENES["development"][0])
try:
    with TemporaryDirectory() as folder:
        run = run_episode(env, {"grasp_dz": 0.0}, disturbance="drop", record_dir=folder)
        print(run["success"], run["attempts"], run["events"])
        replay = replay_episode(folder)
        print(replay["ok"], replay["frame_count"], replay["mismatches"])
finally:
    env.close()
```

- [feedback_params_v3.py](../pipeline/aspire/feedback_params_v3.py) 定义 10 个参数及范围。各项均为米，`grasp_dy`、`release_dy` 和 `approach_side` 的正方向朝所选手臂外侧。重试时抓点比配置高 5 毫米，受原参数上限约束，便于减少指尖推走方块。
- `success` 与 `fitness_score` 直接取自 `evaluation`。成功时 `failure_reason` 为空。物理验收仍保留盒壁接触等诊断。`recovered` 仅在首次尝试之后获得成功时为真。一次尝试中完成的对准由 `correction` 事件标记。
- `actions` 按执行顺序记录动作、目标和完成情况。`events` 中的 `frame_index` 从 0 开始，对应 `trace` 的观测帧。`trace` 包含尝试序号、仿真时间、阶段、手臂、末端位置、方块与盒中心、盒沿高度、像素计数、动作目标和修正量，位置均在基座坐标系下。不可见的坐标写成 `null`。
- `record_dir` 为每个回合独立的目录，写入 `episode.json`、`frame_001.png` 等无损彩色图和 `frame_001.npz` 等米制深度与相机标定。帧文件从 1 开始编号。已有帧不会被覆盖。
- `replay_episode(folder)` 只读图像和标定，重新分割和反投影，比较帧摘要与感知字段。`mismatches` 是从 0 开始的不一致帧号。重算通过仅表示感知可复现，不会重新运行物理仿真或验证历史动作记录。

## 视觉方法的边界

[feedback_rgbd_v3.py](../pipeline/aspire/feedback_rgbd_v3.py) 中的 `analyze_rgbd(rgb, depth_m, intrinsics, base_from_camera)` 也可独立分析已对齐的彩色图和深度图。需要 RGB 顺序的 uint8 数组、以米为单位的光轴深度、3×3 内参和光学坐标系到基座的 4×4 齐次矩阵。无效深度不参与反投影。

当前分割针对仿真中的橙色泡棉块和棕色开放纸盒，借助三维点云顶部及盒沿分位数估计几何。初次定位或重新抓取需要至少 100 个方块有效点，并看到两个方向跨度均不小于 12 厘米的盒沿。预抓位遮挡严重时保留原目标。只有看到至少 60 个有效方块点、估计中心低于盒沿 3 厘米以上，且中心离盒中心超过 11.5 厘米，才将其归为盒外低位。手指遮挡、落在盒沿附近、同色干扰和遮挡盒口都可能导致漏判。最终物理验收可以发现其中部分失败。

本轮验证只用了本机仿真渲染图。对现场光照、不同材质、相机时序与标定误差的适应能力尚未验证。
