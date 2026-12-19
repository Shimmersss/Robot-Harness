# WORKLOG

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
  - 下位机（`192.168.31.37`）只读状态核查确认：双臂处于安全自然垂臂、`0` 故障码、无残留执行脚本；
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

- **下位机「Kuavo 采集状态」服务修复**：下位机无线 IP 变更为 `192.168.31.37` 后，`/home/lab/kuavo_vla/operate/h12_capture.json` 仍绑定旧地址 `192.168.31.235` 导致 `kuavo-h12-preview.service` 循环重启；已改为 `0.0.0.0` 并重启服务（以后 DHCP 换 IP 不再断连），实测 `GET http://192.168.31.37:8765/` 返回 200（`<title>Kuavo 采集状态</title>`）。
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

- 已验证：经 MeatShell 的 `leju xia` 会话，从下位机无线网卡 `wlo1` 访问 `192.168.2.145:445`，TCP 建连约 59.7 毫秒。复用下位机已有的 NAS 配置，以 `root` 成功认证并列出 `NAS` 共享，协商协议为 SMB 3.1.1，会话加密已启用。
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
- 未验证：没有连机器人和上位机，异步模式没有在 ROS 里运行过，没有用真实模型测过抓放帧。上位机直连 `192.168.2.244` 超时，经 6024 中继在主机密钥校验处失败，未绕过；代码没有同步到上位机。下位机自己暂停时上位机不知道，`skip` 会偏多，靠下位机的 `max_gap` 和限速兜底。

## 2026-12-11 · 交接上位机 N1.7 离线推理优化

- 整理 [上位机 N1.7 离线推理交接](docs/GR00T-N1.7-上位机交接.md)，记录已验收镜像、检查点、断网复测步骤、性能基线和后续动作头优化方向。将实测过的 6024 中继路径补充到 [机器登录命令](machines.md)。对照了本地验收结果与分段计时；00:32 Mac mini 中继可连，上位机转接超时，未启动新实验或改动上位机配置。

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

- 刚开机时上位机 Wi-Fi 地址无 ARP 响应，先经下位机无线入口登录，两端均核对已登记的 SSH 主机密钥。NetworkManager 日志显示约在启动后第 51 秒，`wlan0` 才取得原地址 `192.168.2.244`。之后用该地址直连 SSH 成功，并复查 Docker 镜像数量。实测系统为 JetPack 5.1.4（L4T R35.6.0）、glibc 2.31、CUDA 11.4、TensorRT 8.5.2。根分区剩 17 GiB，`/media/data` 的独立 NVMe 剩 263 GiB。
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

- **直连**：按用户要求，把上位机的 `c518_car.pub` 追加到 5090 的 `authorized_keys`（28 行变 29 行，其余未动）。上位机新建 `~/kuavo_vla/deploy/ssh_5090.conf`，主机密钥单独固定，走自己的无线 `wlan0`；新增 `pipeline/deploy/groot/via_iface.py`。登录 3 次均成功。
- **传输很慢，未解决**：模拟一次推理的数据量（上行 135 KB、下行 7 KB，不含推理），单次耗时：经下位机 0.7–2.9 秒，`wlan0` 限制 MSS 1300 时 0.6–2.4 秒，Mac 到 5090 0.3–2.1 秒。经下位机和不限 MSS 的 `wlan0` 在 15–18 秒内没测满 12 次。5090 有线口为千兆全双工。慢在哪一段没有查出。
- **直连推理没有通过**：从上位机经默认路由（经下位机）跑 30 次推理，80 秒超时，没有得到延迟数据。推理服务和转发已关闭，未发任何机器人指令。
- **本地推理**：上位机为 AGX Orin 64 GB、JetPack 5.1.4、Ubuntu 20.04、CUDA 11.4。GR00T N1.7 官方要求 Orin 用 JetPack 6.2、CUDA 12.6、Python 3.10；官方测得 Orin 单次推理 217–343 ms。没有在上位机实测。
- 模型会把图缩到短边 256，现在传的是 640×480；先缩小再传可减少传输量，未做。

## 2026-12-10 · 部署节点遵守 H12 急停锁；5090 换地址后恢复公网入口

- **急停锁**：`lower_node.py` 每个周期检查下位机的 `~/kuavo_vla/.h12-capture/estop`。上锁即停止下发并锁定故障，解锁后要重启节点；按键监听停止或处于只记录模式时暂停，恢复后自动继续。`--execute` 时不能跳过检查，只记日志时可用 `--ignore-h12-lock`。已同步到上下位机，SHA-256 与仓库一致。
  - 已验证：单元测试 23 项在 Python 3.12 和 3.8 下通过。下位机隔离 ROS（`127.0.0.1:11411`，不加 `--execute`）：读到真实的 12-07 锁后停止放行；在临时目录模拟上锁，约 16 ms 后停止，解锁后仍停止，重启节点后恢复。
  - 未验证：实际长按 D 触发、`--execute` 下的停止效果。真实的锁文件未改动。
- **5090 换地址**：`192.168.31.214` → `172.19.128.169`，主机密钥与原登记一致。上下位机均能直连新地址的 22 端口。
- **公网入口**：5090 换网后主路由表没有默认路由，隧道一直报网络不可达。`/home/c518/lzx/tunnel/run.sh` 改为没有默认路由时绑定 `enp14s0` 的地址（原文件备份为 `run.sh.bak-20261210`），并重启隧道；公网服务器上结束了占着 16016 端口的旧隧道会话，没有改配置。从 Mac 经 `shimmer.help:6016` 登录正常。没有改 5090 的系统网络。
- 5090 上遗留的推理服务（PID 2922622）已关闭。

## 2026-12-10 · 清理下位机磁盘，修复桌面崩溃、重复登录和上位机隧道

按用户要求进行，全程未启动控制器，未发任何运动指令。

- **清理下位机**：删除 VS Code C++ 索引缓存、`~/.ros/coredumps` 内容、废纸篓、pip 缓存，共释放约 81 GB，根分区由 187 GB 降到 111 GB。废纸篓里还有一份此前没清空完的 `kuavo-ros-control` 残留，一并删除。`~/kuavo_vla/bags`（22 个 bag，6.3 GB）和 `~/kuavo-ros-opensource` 未删。
- **Xorg 崩溃（下位机）**：实时内核 5.15.158-rt76 的 i915 不支持本机核显（8086:a7a0），没有 `/dev/dri`，lightdm 每约 4 秒拉起 Xorg 失败一次；控制器启动时打开了核心转储，于是每次都写文件。新增 `/etc/systemd/system/lightdm.service.d/require-gpu.conf`，没有显卡设备时不启动桌面。验证：lightdm 保持未启动，两分多钟内 Xorg 未再启动、无新转储；VNC `:1`、NX、H12 各服务仍在运行。
- **重复登录（下位机登上位机）**：原厂 `upper_computer_service.py` 只用于楼梯识别，`remote-config.json` 里的账号 `kuavo` 在上位机不存在，连不上就无限重试，实际失败约 4.6 万次（此前所说 9 万多次是同一次尝试被记了两行）。在 `load_kuavo_real.launch` 加参数 `upper_computer_service`，默认 `false`；需要时传 `upper_computer_service:=true`。原文件备份在下位机 `~/kuavo_vla/fix-20261210/load_kuavo_real.launch.orig`。验证：`roslaunch --nodes` 前后对比，默认只少这一个节点，传 `true` 与原来一致。楼梯识别服务此前因连不上也从未可用。
- **隧道重连失败（上位机）**：开机约 23 秒无线上线，约 28 秒有线拿到地址并抢走默认路由，此前建好的 SSH 隧道作废；服务器 172.19.128.168 约 2 小时后才释放端口，其间一直报端口被占。历史日志中每段失败最长约 120 分钟，与此相符。受影响的是 `robot-foundation-tunnel` 和 `robot-sensor-tunnel` 两个，均加 `stable-route.conf`：路由稳定 20 秒后才连，重试间隔由 5 秒改为 40 秒；等待脚本为 `/usr/local/bin/wait-stable-route`。
- **未验证**：隧道本次仍在等服务器释放端口，预计 18:15 前后自行恢复，未等到；开机时不再断线要下次开机确认；launch 改动要下次启动控制器确认。机器人突然断电或中途断网仍会占住端口约 2 小时，根治需在 172.19.128.168 的 sshd 设置 `ClientAliveInterval`，没有该机登录权限，未做。`robot-motion-tunnel` 有同样隐患，因涉及运动通道未改。
- **停用运动隧道（上位机，同日 16:44，用户确认）**：`robot-motion-tunnel` 把上位机 8767 端口的动作接口开放给 172.19.128.168，其后的节点会注册 `/cmd_vel` 和步态切换，可能与遥操作或 GR00T 抢控制。确认控制器未运行后执行 `sudo systemctl disable --now robot-motion-tunnel`。8767 只监听本机回环地址，隧道断开后外部无法经它访问。`robot-motion-bridge`、`robot-motion-worker` 未停。恢复：`sudo systemctl enable --now robot-motion-tunnel`。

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

- 经下位机无线地址 `192.168.31.235` 登录（`.237` 拒绝连接），用提交 `1da2568` 的代码在临时目录运行 `test_capture.py`，Python 3.8.10。14 项在独立网络与挂载空间内通过，真实 `~/kuavo_vla` 挂为只读。
- `test_recover_copy` 在该隔离空间内报「无法确认原文件无人使用」：`fuser` 无权查看其他进程，恢复工具按设计拒绝。改以普通 `lab` 用户、ROS 主节点指向无效端口单独重跑后通过。
- 部署核对：仓库 `pipeline/operate`、`pipeline/record` 的 54 个文件中 39 个与下位机一致，13 个未部署（`live_ros.py`、`pose_stream.go`、`replay_haptic.py` 与 `quest_apk/`），2 个 systemd 单元仅 `operate/h12/` 下的副本较旧，`/etc/systemd/system` 中生效的版本与仓库一致。三个服务均 `active`，预览状态页返回 200。
- 只读发现：12-07 17:50 的急停锁定仍在（`estop`、`inhibit` 文件存在，`estop_status` 为 `confirmed`），当时最后一次 `fault-stop` 记录为「未确认实测锁臂反馈」。未改动。预览页现绑定 `192.168.31.235:8765`，H12 若仍存旧地址会打不开。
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

- 环境：在共用 5090 训练机（c518 账号，只写 `/home/c518/lzx/`）部署 GR00T 代码、项目的 `launch_finetune.py` 与 `leju_config.py`。GR00T-N1.7-3B、Cosmos-Reason2-2B 权重经 Mac 从 ModelScope `nv-community` 下载后传过去，逐文件 SHA 校验一致。服务器上 `uv sync` 下载超时，改在 Mac 上按 linux 平台 `uv pip install --target` 装好再同步到 `GR00T/.venv`：torch 2.9.0+cu128、transformers 4.57.3、bitsandbytes 0.49.2，没有装 tensorrt、deepspeed、flash-attn。服务器没有 FFmpeg 4–7，torchcodec 改用 PyAV 15.1 自带的 FFmpeg 7.1 库（`ffmpeg7/lib`，补 soname 软链接，训练脚本里设置 `LD_LIBRARY_PATH`），测试解码 359 帧 H.264 正常。
- 数据：方块入盒左手 9 条 2,665 帧加右手 6 条 1,792 帧，用的是 26 维 GR00T v2.1 导出（`*-left-v3-groot-v21`、`*-right-v3-groot-v21`），74 个文件 SHA 一致。训练方式：冻结视觉与语言骨干，训练动作映射层和动作头，可训练参数 1.62B，占 51.5%。优化器为 8 位 AdamW，bf16，批量 16，数据加载进程 1 个，完全离线运行。启动脚本 `/home/c518/lzx/train_groot.sh`。
- 冒烟测试：20 步，约 2.65 步/秒，显存峰值 21.7 GB，loss 1.45→1.08，checkpoint 能保存。目录已删除。
- 正式训练 `foam-box-lr-8000-b16`：8000 步，18:17–19:08，用时 3,013 秒，2.66 步/秒，平均 loss 0.138。每 10 步记录的 loss 从 1.46 降到 0.1 附近，第 4000 步后在 0.035–0.065 之间，最后一次记录 0.043。显存约 21.7 GB；GPU 利用率约 94%，SM 忙碌 68–100%，显存带宽约 30%。数据加载进程约占 5 个 CPU 核。下次可试 2 个数据加载进程。
- 产物：`/home/c518/lzx/runs/foam-box-lr-8000-b16/checkpoint-8000/`（8.9 GB，含 `statistics.json`、`embodiment_id.json`）。训练结束时顶层另存了一份相同的权重，后来逐字节核对一致后删除。日志在 `/home/c518/lzx/logs/`。
- 公网入口：在 120.27.12.11 新建受限用户 `c518-tunnel`，只能做 `127.0.0.1:16016` 反向转发，不能执行命令。sshd 加了 Match 块，改前备份为 `sshd_config.bak-20261209-163733`。由 systemd socket 把公网 6016 转到 16016，ufw 放行 6016。5090 上 `/home/c518/lzx/tunnel/run.sh` 用独立密钥保持反向隧道。`ssh -p 6016 c518@shimmer.help` 已验证能登录。登录命令写入 `machines.md`。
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
  - 在 `5090-2`（工作目录隔离在 `/data/ljy/kuavo_vla/`，只读复用 `/home/c518/lzx/GR00T/models/Cosmos-Reason2-2B`）对全部 **19 段真实 2026-12-07 Kuavo 头部相机帧（A1–C7）**实测：在红椅、瓦楞纸桌面及机械手半遮挡干扰下，泡棉方块与纸盒定位均为 **`19/19`（100%）**，推导的左右操作臂 **`19/19`（100%）** 与真实记录一致；同时记录 2B 零样本问答验收漏判了 `B5`/`C1`（17/19），真机闭环需以几何核验为主。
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

- **下位机部署（`192.168.31.235`，`~/kuavo_vla/operate/quest_usb_video/`）**：
  - 确认当前无 VR 会话和录制进程运行；原文件备份至 `/home/lab/kuavo_vla/operate/quest_usb_video-bak-20261209-154250`。
  - 经暂存目录原子同步 8 个文件（`composite.py`、`announce.py`、`preview_frame.py`、`test_composite.py`、`session.sh`、`haptic.py`、`haptic_node.py`、`test_haptic.py`，与仓库 `main` SHA-256 逐一核对一致）；未动 `~/kuavo-ros-opensource/` 与原厂控制器。
  - 重启只读预览服务 `kuavo-h12-preview.service`（此前 2026-12-07 已将下位机 `~/kuavo_vla/operate/h12_capture.json` 的 `preview_address` 从 `192.168.31.237` 更新为 `192.168.31.235`，备份为 `h12_capture.json.bak-20261207-170042`）。
- **已验证**：
  - 下位机 Python 3.8.10 运行 `test_composite.py` + `test_haptic.py` 共 **24/24 通过**，`py_compile` 与 `bash -n session.sh` 通过；系统 Python 3.8 与 `quest_video/env/bin/python` 均可导入新布局（`960×800`），`announce.camera_event(17988, 960, 800)` 正常生成 16 字节 protobuf 载荷。
  - 实机三路 ROS 相机实时预览验证：`kuavo-h12-preview.service` 为 `active`，`GET http://192.168.31.235:8765/` 返回 HTTP 200，`GET /frame.jpg` 返回 HTTP 200、`X-Fresh-Cameras: head,right_wrist,left_wrist`，解码尺寸为 **`480×400`**（对应 `960×800` 新布局的 0.5× 等比缩放）。
- **尚未验证**：
  - 尚未在连接下位机 USB 的 Quest 3 上走完整 `session.sh start` / 「进入 VR」并现场核对实机三路画面与手柄震动。

## 2026-12-09 · 方块入盒清洗片段上传 NAS

- NAS 新建 `kuravo_bags/clean/20261207-put-foam-block-in-box/`，放入 19 段第二版清洗 bag（含复核失败的 B5、C1）、`清洗清单.json` 和 `质检与清洗.md`，共 21 个文件。原包目录 `kuravo_bags/demonstration/` 未改动。
- 12-08 经外网入口 `nas.shimmer.help:6023` 传完 A1–A6 后暂停（约 0.2 MB/s）。今天改走局域网 `192.168.2.145` 续传，其余 15 个文件约 40 秒传完。脚本先写 `.part` 再改名，NAS 上无残留。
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

- 将下位机 `~/kuavo_vla/bags/demonstration/` 中 12 月 7 日 17:25–17:49 的 5 个 bag（共 3.25 GB）经有线拉取，写入 NAS `kuravo_bags/demonstration/`（Mac 挂载的 `smb://192.168.2.145/NAS`）。未覆盖已有文件，下位机原件保留。
- 5 个文件的 SHA-256 与下位机原件逐一核对一致，无 `.part` 残留。未做 `check_bag.py`、导入训练台或画面复核，任务内容和成败尚未确认。

## 2026-12-07 · 下位机有线直连改为固定地址

- Mac 的 USB 网卡直插的是下位机备用 USB 网卡 `enxec1ac3115e07`，不是 `192.168.26.1` 所在的内网网卡。该口原为 DHCP，取不到地址时反复停用，只能间歇用 IPv6 链路本地地址登录。
- 经用户同意，经 Wi‑Fi 登录下位机，将 NetworkManager 连接 `Wired connection 1` 改为固定 `192.168.27.1/24`、不设默认路由，并已写入配置文件。原配置为 `ipv4.method auto`，恢复命令为 `sudo nmcli con mod "Wired connection 1" ipv4.method auto ipv4.addresses ""`。Mac `USB 10/100 LAN` 改为手动 `192.168.27.2/255.255.255.0`。
- 验证：ping 无丢包；`ssh lab@192.168.27.1` 带或不带 `-B en5` 都能登录，主机密钥与已登记的下位机一致；经下位机跳转登录上位机成功。下位机默认路由和 `192.168.26.0/24` 内网路由未变。未验证重启后配置是否保持，训练台实时页仍按 `192.168.26.1` 找有线下位机，未改。`machines.md` 已更新。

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
  - 本机 Quest 3（`2G97C5ZH4202N6`）USB 实时推流验证：通过 Gnirehtet + WebRTC 循环播放 `datasets/aspire/demonstration_20261202-151737-190199242.bag` 真实抓方块三路帧，头显日志确认收到对应 `CameraInfo` 与视频帧（0 丢包）；用户佩戴 Quest 3 现场对比了 `tiled`、`side_by_side`、`960×896` 与 `960×800`，确认定稿为 `tiled`（`960×800`，主 `616×462` + 双腕 `384×288` + 右手腕 180° 旋转）。测试完成后已清理本机临时推流与 `adb reverse`。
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
- 已在 Quest 3 `2G97C5ZH4202N6` 安装并启动验证：设备 APK SHA-256 `b50353e79ecca387992f80532c89d9d75c82a98f0547f5e0154e674e625ce893`；日志出现 `JNI_OnLoad`、`haptic TCP server listening on 127.0.0.1:18000`、`OVRPlugin vibration API resolved`；`adb -d forward tcp:18000 tcp:18000` 已建立。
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

- 现场确认 H12 浏览器打开 `http://192.168.31.237:8765` 正常显示三路相机画面与采集状态。按原厂流程屈腿准备后，只读核查 `/joy_node/capture_state=stance`、28 轴电机故障码全 `0.0`、`/humanoid_controller/real_initial_start` 就绪；经用户当场确认安全站立，22:06 调用一次 `/humanoid_controller/real_initial_start` 成功，复查 `/hardware/is_ready=1`、`/state_estimate/estimate/is_stance=1.0`、MPC 约 499 Hz、`/status` 显示 `eligible=true`。
- 经现场确认站稳与三路画面后，将下位机 `h12_capture.json` 设为 `enable_actions=true` 并仅重启 `kuavo-h12-capture.service`；随后在实机调试中定位并修复 4 项问题（代码已同步仓库与下位机，未改动原厂服务）：
  1. 冷启后 `adb` 对 Quest 3 (`2833`) 报 `no permissions`：在下位机新增 `/etc/udev/rules.d/51-meta-quest.rules`（`MODE="0666", GROUP="plugdev"`）并重载，实测 `adb devices` 立即识别为 `Quest_3 (device)`。
  2. H12 浏览器三路画面卡帧：`pipeline/operate/h12/preview.html` 去掉 `XHR blob + createObjectURL`，改为原生 `<img>` 单请求直接刷新（`node --check` 通过）。
  3. 机身提示音 `aplay` 报 `Device or resource busy`（`lab` 用户 `pulseaudio` 占用 USB 声卡）：为 `kuavo-h12-capture.service` 添加 `Environment=XDG_RUNTIME_DIR=/run/user/1000`，下位机 `h12_capture.json` 的 `audio_device` 设为 `"default"`，重启后零 `aplay` 报错。
  4. `pipeline/operate/quest_session.sh` 的 `verify_vr_stopped()` 误将原厂常驻节点 `/humanoid_quest_control_with_arm` 判为项目 VR 命令源残留：已修正为仅检查 `^/(quest_filtered_monitor|ik_ros_uni)$`。
- 22:18:35 实测由 H12 实体键 `E中F左 + B` 触发无 Mac `start-vr --usb`：门控放行、Gnirehtet 与 USB 三路视频就绪、IK 与手柄路由建立并收到手柄帧；因 Quest 3 电量耗尽追踪数据断续，20 秒输入检查主动中止并干净清理所有 VR 进程（无 `verify_vr_stopped` 误报、无残留进程、无 `.bag.active`）。因 Quest 需充电，联调暂告一段落。
- 尚未验证：Quest 充满电后的完整无 Mac 4 步闭环（进 VR → 开录 → 保存 → 退出 + `check_bag.py`）、录制中直接退出与 Mac 并发、Wi-Fi 断网隐藏/恢复、机身音频现场听感、H12/Quest 断流锁臂、负载采样 `benchmark.py` 及回退。回退备份目录仍为 `/home/lab/kuavo_vla/h12-backup-tx5jFZpH`。

## 2026-11-28 · 修复 H12 预览页面旧浏览器兼容与冷启 `/dev/shm` 目录缺失

- 整机冷重启后核查：原厂服务与两个项目 systemd 单元均正常自启，上位机三路相机话题恢复在线，`/joy_node/capture_state` 返回 `initial`。现场在 H12 浏览器打开 `http://192.168.31.237:8765` 持续停在静态“正在连接”，且实测 `/frame.jpg` 返回 204。
- 定位三处原因并在仓库修复后同步下位机（保留最初备份 `/home/lab/kuavo_vla/h12-backup-tx5jFZpH`，未改动原厂服务）：
  1. `pipeline/operate/h12/preview.html` 使用 ES2019 无参数 `catch {}` 及 `AbortController`，H12 旧版安卓浏览器报语法错误导致脚本未运行；已改写为 ES5 + `XMLHttpRequest` 兼容实现，本地 `node --check` 通过。
  2. `pipeline/operate/h12/preview.py` 与 `pipeline/operate/quest_usb_video/preview_frame.py` 仅在启动时建 `/dev/shm/kuavo-h12-1000`，冷启后目录被清理导致 `local()` 报 `Errno 2`；已改为每次写入前 `mkdir(mode=0o700, parents=True, exist_ok=True)`。
  3. `kuavo-h12-capture.service` 与 `kuavo-h12-preview.service` 将 `ROS_IP=kuavo_master` 改为 `ROS_HOSTNAME=kuavo_master`，消除 `invalid ROS_IP` 告警。
- 重启两个项目服务后实测：`/frame.jpg` 返回 HTTP 200（`X-Fresh-Cameras: head,left_wrist,right_wrist`，`480x360` JPEG，24.8 KB，帧龄 0.05s），`/status` 返回完整状态且三路相机在线，服务日志零告警，`test_capture.py` 9/9 通过。
- 尚未验证：H12 浏览器刷新后的现场画面显示与三路遮挡、重新站立后启用 `enable_actions=true` 的无 Mac 功能联调、断网/断流、负载与回退。

## 2026-11-28 · 下位机安装 H12 采集与预览服务并验证 9/9 隔离测试

- 经现场确认停控（21:50:15 原厂日志 `Trigger: stop From stance to initial`，核对控制器、MPC、VR 与录制均已退出），将仓库 `pipeline/operate` 与 `pipeline/record` 打包校验 SHA-256（`8eb21884e708555049616ba89e5e7488da1d1c4bca67a1b156e40d13ca62a72c`）上传至下位机独立暂存目录 `~/kuavo_vla/h12-stage-20261128`，以 `lab` 执行 `operate/h12/install.sh` 完成安装。回退备份目录：`/home/lab/kuavo_vla/h12-backup-tx5jFZpH`。
- 写入 `~/kuavo_vla/operate/h12_capture.json`：保持 `enable_actions=false`，填入 1b 核准的 `approved_joy_subscribers`（`["/humanoid_sqp_mpc", "/humanoid_joy_control_auto_gait_with_vel", "/nodelet_manager"]`）与 `approved_channel_subscribers`（`["/nodelet_manager"]`），确认无线地址 `192.168.31.237:8765`、USB 音频设备 `plughw:CARD=Device,DEV=0`、可用磁盘 251 GiB。
- 在维护窗口重启 `ocs2_h12pro_monitor.service` 后 3 秒就绪，实测 `/joy_node/capture_state` 返回 `success: True, message: "initial"`，`/h12pro_channel` 保持 `sbus_state=1`。启用并启动 `kuavo-h12-capture.service` 与 `kuavo-h12-preview.service`，三个服务均为 `active` 且两个项目服务为 `enabled`。
- 实测预览服务 `http://192.168.31.237:8765/status` 返回 HTTP 200（`factory=initial`、`h12=true`、`route_approved=true`、`enabled=false`、`free_gib=250.7`）；只读边界检查 `POST /status` 返回 HTTP 501、`GET /api/start-vr` 返回 HTTP 404。在下位机运行 `python3 ~/kuavo_vla/operate/h12/test_capture.py`，9/9 项隔离回归全部通过（含只读 HTTP、锁臂近期反馈、相机过期与最新帧、中断 bag 副本恢复与连续性检查）。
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

- 获得本次共享显卡和许可确认后，在 4090-2 的 `/home/chase/LZX/kuavo_vla/aspire_isaac/bottle-grasp.VXaVXz/record-development-1.F9iALA/` 录制开发瓶位。Isaac Sim 侧视相机输出 47 帧，编码为 640×480、12 fps、3.92 秒的 H.264 MP4。运行耗时 108 秒、退出码 0，复查显卡 63 MiB、无计算进程。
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

- 经 MeatShell 部署到 `/home/chase/LZX/kuavo_vla/aspire_isaac/bottle-grasp.VXaVXz/`，复用 `x2real` 现有 Isaac Sim 6.0.1 环境。在固定底座的 Kuavo v45 左腕装入 v49 灵巧手，打包桌面、45 克圆柱瓶、五个瓶位和探测轨迹，并复用 ASPIRE 上游 `fa00f0e` 的记录器。回放使用已知仿真瓶位。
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

- C518 恢复后确认下位机已重启，控制器及 VR 未运行。旧日志记录两次识别 OK，缺少现场逐项误差。在隔离网络、独立 ROS master、现场 IK 适配器及 S45 模型上，用姿势差约 46°、桥接目标匹配的输入复现旧版绝对 IK 对齐门槛阻塞。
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

- 通过 USB 从 Quest 3 导出 [Kuavo_Hand_Track_MR](apk_work/KUAVO_HAND_TRACK_MR/KUAVO_HAND_TRACK_MR-299.apk)，包名 `com.unity.lejukuavohandQuest3`，版本 0.0.1（299）。包管理器仅列出 base.apk，应用 OBB 目录为空。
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

- 使用 SSH 密钥连到当前训练机，按用户确认的 `/home/chase/LZX/kuavo_vla` 部署训练台和 v2.1 数据。同步后 11 个数据文件 SHA-256 一致，训练机现有 GR00T 环境通过 CLI 和双臂相对统计检查。训练台只监听回环地址，通过 SSH 转发查看。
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
