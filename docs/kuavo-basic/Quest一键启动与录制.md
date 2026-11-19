# Quest 3 一键启动与录制

适用于本项目的 Kuavo 4 Pro 和 Quest 3。启动、站立和 VR 启停可在网页现场确认后执行，也可在下位机终端操作。录制使用下位机终端，手臂跟随和抓取使用 Quest 手柄。

## 1. 上电和启动

按机身上电步骤给机器人上电，保持吊挂，确认驱动供电和实体急停。然后以 `lab` 用户登录下位机。 [机身上电](控制方法.md#机身上电) · [机器登录说明](../../machines.md)

下列地址是本次试录所用的 Quest Wi-Fi IPv4。若地址变了，换成头显 Wi-Fi 设置中显示的当前地址。省略地址时使用自动发现。

```bash
quest=~/kuavo_vla/operate/quest_session.sh
"$quest" start 192.168.31.104
```

按提示在现场分别确认启动和站立。脚本会检查电机反馈、`stance` 步态和 MPC 观测，再启动带本机 Drake 环境的 Quest 接收端。控制器与 Quest 日志分别保存在下位机的 `humanoid_robot` 和 `vr_remote_control` 会话。已有且匹配的实例会复用。若电机报错或控制器退出，先保持吊架承重并查日志。

也可以在网页的「实时机器人」依次点击「启动控制器」「站立」「进入 VR」，核对下位机并勾选现场确认后执行，等待当前步骤完成再进入下一步。执行日志会显示在面板中，关闭 VR 前先锁定手臂并结束录制。直接执行需要下位机使用项目最新的 [quest_session.sh](../../pipeline/operate/quest_session.sh)。新启动的 VR 会话默认关闭头部跟随，操作者转头时 Quest 不再给机器人头部发送跟随指令。已运行的会话沿用启动时的配置。下面三条命令也可在终端分别运行。

```bash
"$quest" start-controller
"$quest" stand
"$quest" start-vr 192.168.31.104
```

每一步成功后再运行下一步。关闭 VR 前先锁定手臂并结束录制。异常恢复前先用 `status` 检查现场状态。

## 裸手遥操：双手 OK 跟随，停止手势锁住双臂

新启动的项目 VR 会话使用此功能。站稳、吊挂并安排现场人员掌握实体急停后，打开 MR，放下手柄，让头显看清两只手。收到裸手骨骼后，双臂等待双手 OK。原厂 IK 首次启动还需要收到双腕目标并完成自己的手势确认。

| 要做什么 | 双手操作 | 结果 |
| --- | --- | --- |
| 开始或恢复 | 两手同时做 OK，弯曲食指，中指与无名指伸直，保持约 1–2 秒 | 接管后双臂跟随双腕，恢复时从实测关节角限速过渡 |
| 暂停 | 两手同时伸直食指，弯曲中指与无名指，保持约 1–2 秒 | 识别时读取左右臂各 7 个关节的反馈角，持续保持这一组目标。VR 和手指更新继续运行 |
| 确认状态 | 在 VR 控制台查看「停止手势：锁住双臂反馈角」或「双手 OK：开始跟随」 | 确认锁定之后再调整站位；异常运动使用实体急停 |

裸手跟随期间若骨骼中断超过 0.25 秒、追踪置信度下降或切离裸手模式，进入保持状态。请恢复可见的双手，再做 OK。普通暂停可以保留 VR 会话；结束采集时仍按原流程停止录制、关闭 VR。

**抓握左右校正**：针对这台机器现场报告的左右反接，项目 IK 在发布灵巧手指令前一次性交换左右六维通道，手柄扳机和裸手手指共用该修正。双腕 IK 与关节反馈的左右顺序保持原约定。首次现场核验时保持站稳，在净空范围内分别轻合左手、右手，确认同侧机械手响应后再录制。采集时 Bag 会记录校正后的 ROS 指令字段；比较新旧录制时应同时核对实际左右手反馈、视频与指令字段。

## 站立采集的右手 B 实体长按（已通过隔离输入验证并部署）

2026-11-19 已用真实手柄在隔离接收器验证输入并同步到下位机。下次启动 VR 时请等网页确认手柄路由，再使用下列操作。实机头部跟随和锁角仍待现场验收。

- 进入新版 VR 后默认关闭头部跟随。松开其他面键、扳机和握把，摇杆回中，**按下右手 B 并保持 1.5 秒**，开启跟随。电容触摸 A、B 的状态不参与长按判断。
- 完全松开 B，再单独长按 1.5 秒，锁住此刻反馈的头部角度。保持按住只切换一次。单独短按 B 不切换头部，也不会向原控制节点发送 B 按下信号。
- 组合键按原用法先按住 X 或 Y，再按 B；系统只在该修饰键持续按住时透传 B。先按 B 再补 X 或 Y 不会补发 B。X+A 及其它非 B 按键继续传递。项目的一键 VR 入口采用此站立采集映射；单独 B 切换行走的旧用法在这个入口停用。

**复测方法。** 先在与实机运动控制订阅者隔离的 ROS 环境接收真实手柄帧，用 `head_gesture.py --observe` 只读观察短按、两次长按和先 X/Y 后 B 的序列。不得在旧版控制器仍接收按键时按 B 做测试。通过后同时部署项目脚本和同级 `kuavo_quest_head/` 完整目录。启动新会话后，核对原始话题 `/kuavo_capture/raw_joystick` 的唯一发布者为 Quest 接收端、唯一订阅者为项目过滤节点；控制器与 IK 应订阅 `/quest_joystick_data`，该话题的唯一发布者应为 `/quest_head_gesture`。在现场确认条件下核验实际头部切换及步态保持。

## 2. 连接 Quest 和录制

在 Quest 3 上打开 `KUAVO_HAND_TRACK_MR`，若出现「继续」就点击。MR 使用透视画面。终端显示「Quest 已连通」表示下位机已收到骨骼帧且 IK 在线。 [乐聚 MR 遥操教程](https://www.lejugym.com/manual/docs/训练场管理/机器人遥操教程/)

### 手动开始录制

VR 启动后会等待你手动开录。另开一个下位机终端，以 `lab` 用户运行以下命令，确认输出「站立反馈正常」和「Quest 骨骼帧和 IK 正常」。

```bash
quest=~/kuavo_vla/operate/quest_session.sh
"$quest" status
```

准备好演示后，在同一个录制终端运行：

```bash
"$quest" record pick_up_the_water_bottle_trial 45
```

看到 `Recording to` 后，双臂自然下垂，按 Quest **左 `X` + 右 `A`**启用手臂跟随。缓慢移动手柄，左右前扳机分别控制对应灵巧手开合。抓取时保持摇杆居中，双脚原地站立。

### 设置录制时长

`record` 命令最后的数字是最长录制时长，单位为秒，填正整数。到达设定时长会自动停止并保存。比如把 `45` 改成 `60`，这一条就最多录 60 秒。

```bash
"$quest" record pick_up_the_water_bottle_trial 60
```

省略最后的数字时，`quest_session.sh record` 默认最多录 30 秒。

```bash
"$quest" record pick_up_the_water_bottle_trial
```

### 一直录到手动停止

在下位机录制终端以 `lab` 用户运行以下命令。一键脚本会检查站立反馈、电机错误码和 Quest 连接。

```bash
"$quest" record pick_up_the_water_bottle_trial --unlimited
```

看到 `Recording to` 后开始演示。录完按下节的步骤，在录制终端按 `Ctrl+C` 停止并保存。

用 `"$quest" --help` 可查看下位机上的一键脚本是否支持 `--unlimited`。旧版也能不限时录制：按上面的步骤确认站立反馈和 Quest 连接正常，然后直接运行录制脚本，只传任务名。

```bash
"$HOME/kuavo_vla/record/record_episode.sh" pick_up_the_water_bottle_trial
```

### 手动停止并查看文件

演示完成后，按 Quest **左 `X` + 右 `B`**锁定手臂。如果录制还在进行，在录制终端按一次 `Ctrl+C`，等命令保存文件并返回提示符。停止录制后 VR 继续运行，准备好下一条时可以再次执行所选的录制命令。

终端的「录制文件」一行会打印完整路径。文件保存在下位机的 `/home/lab/kuavo_vla/bags/<任务名>/`，每次生成一个 `<任务名>_<时间戳>.bag`。录制期间文件带 `.bag.active` 后缀，正常保存后变为 `.bag`。可用下面的命令查看这个任务已保存的文件。

```bash
find /home/lab/kuavo_vla/bags/pick_up_the_water_bottle_trial -maxdepth 1 -type f -name '*.bag' -print
```

## 3. 验收和退出

在录制窗口粘贴终端打印的 bag 路径。

```bash
read -r -p '粘贴 bag 路径：' bag
"$quest" check "$bag"
```

`check` 检查三路图像、关节和灵巧手反馈的连续性。还需现场确认是否完成抓取。两路动作指令的消息数用于分析遥操链路。电机故障、动作中断或未完成抓取的 bag 保留作试录证据，排除出成功演示。

确认手臂已锁定、录制已保存后，关闭 Quest 会话。

```bash
"$quest" stop-vr
```

运动控制器继续维持站立。需要整机关机时先让吊架承重，再按现场停机规程处理。

## 4. 把 bag 拷到 Mac

也可以在本机训练台完成。打开「实时机器人」并设置下位机 SSH，再到「录制与回放」点「下载最新 Bag」，或先读取录制列表再选文件下载。文件默认保存在 Mac 的 `~/Downloads/kuavo-bags/robot/` 下，页面显示完整路径并选中该文件供导入。 [训练台操作说明](../../web/README.md)

等录制终端返回提示符，确认文件后缀是 `.bag`。在 **Mac 自己的终端**运行下面的准备命令，输入机器登录说明里下位机的 `lab@IP`，例如从登录命令末尾复制。文件会存到 Mac 的「下载」文件夹。 [机器登录说明](../../machines.md)

```bash
printf '粘贴下位机的 lab@IP：'
read -r kuavo_host
mkdir -p "$HOME/Downloads/kuavo-bags"
```

**复制单个 bag**。粘贴下位机录制终端「录制文件」一行里的完整路径。

```bash
printf '粘贴下位机上的 .bag 完整路径：'
read -r bag_path
scp -o BindInterface=en0 "${kuavo_host}:${bag_path}" "$HOME/Downloads/kuavo-bags/"
```

**批量复制同一任务已保存的 bag**。如果录制时用了别的任务名，把第一行改成对应的名字。

```bash
task=pick_up_the_water_bottle_trial
mkdir -p "$HOME/Downloads/kuavo-bags/$task"
scp -o BindInterface=en0 "${kuavo_host}:/home/lab/kuavo_vla/bags/${task}/*.bag" \
    "$HOME/Downloads/kuavo-bags/$task/"
```

复制成功后，运行 `open "$HOME/Downloads/kuavo-bags"` 在访达里查看文件。

## 实测状态

下位机已部署 [一键脚本](../../pipeline/operate/quest_session.sh)。已验证 Quest 指定 IP 直连、状态查询和 bag 验收。静止预检通过。遥操试录在约第 17 秒因严重电机错误触发软件急停，关节和灵巧手反馈中断，验收拒绝该 bag。故障原因和一键启动到成功抓取的完整流程仍待复测。若故障尚未排查，请保持吊架承重并暂停实机启动。 [工作记录](../../WORKLOG.md)
