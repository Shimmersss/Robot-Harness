# Kuavo 基础调用

[控制方法速查](控制方法.md)汇总实机首次站立、H12、Quest 3、键盘、ROS1、Python 和 5-W 控制，并记录《机器人站立.docx》中的启动配置。

这份索引配套 15 页乐聚 Beta 手册的离线副本和 5 个官方 Python 示例。示例来自官方仓库的 `master` 提交 `4d7b0ee8441ed6588ac0134daae05e8a5c78a4e7`。运行前按机器人下位机版本选择配套的 SDK。 [官方示例目录](https://gitee.com/leju-robot/kuavo-ros-opensource/tree/4d7b0ee8441ed6588ac0134daae05e8a5c78a4e7/src/kuavo_humanoid_websocket_sdk/examples/atomic_skills)

## 按操作查找

| 操作 | Python WebSocket SDK | ROS1 或操作说明 |
| --- | --- | --- |
| 启动、连接 | [SDK 版本与安装](official/python-sdk.html)、[WebSocket 接入](official/python-connect.html) | [实机调试](official/debugging.html)、[MuJoCo 仿真](official/simulation.html)、[ROS1 SDK 构建](official/ros1-examples.html) |
| 读取型号、关节和传感器 | `KuavoRobotInfo`、`KuavoRobotState`。[接口](official/python-state.html) · [读取机器人信息示例](examples/robot_info_example.py) | `/sensors_data_raw`、相机和雷达话题。[ROS1 接口](official/ros1-api.html) |
| 站立、行走和转向 | `stance()`、`walk()`、`stop()`。[移动与步态](official/python-motion.html) · [移动示例](examples/motion_example.py) | `/humanoid_controller/real_initial_start` 服务、`/cmd_vel` 和 `/cmd_pose` 话题。[速度控制](official/ros1-api.html#cmd_vel-速度控制) |
| 转头 | `control_head(yaw, pitch)`，角度单位为弧度。[接口](official/python-upper-body.html) · [头部示例](examples/ctrl_head_example.py) | `/robot_head_motion_data` 话题。[ROS1 接口](official/ros1-api.html) |
| 控制手臂 | 先切到外部手臂控制模式，再调用 `control_arm_joint_positions()` 或 `control_arm_joint_trajectory()`。[接口](official/python-upper-body.html) · [手臂示例](examples/ctrl_arm_example.py) | `/arm_traj_change_mode` 服务、`/kuavo_arm_traj` 和 `/kuavo_arm_target_poses` 话题。[ROS1 接口](official/ros1-api.html) · [防碰撞](official/arm-collision.html) |
| 控制夹爪、灵巧手 | 按实际末端型号选接口。[手部接口](official/python-upper-body.html) · [二指夹爪示例](examples/lejuclaw_example.py) | `/control_robot_leju_claw`、`/control_robot_hand_position`、`/dexhand/command`。[ROS1 接口](official/ros1-api.html) |
| 播放音频 | `KuavoRobotAudio`。[Python 音频接口与示例](official/python-audio.html) | `/play_music`、`/play_music_immediate` 和 `/stop_music` 服务。[ROS1 接口](official/ros1-api.html) |
| H12、VR 操作 | [开箱、H12 与 VR 快速开始](official/quick-start.html) | [H12 部署、状态机和按键映射](official/h12-example.html) |
| Quest 手柄震动 | [Quest 手柄震动接口](Quest手柄震动接口.md) | [APK 构建与部署](Quest手柄震动APK.md)、[Quest 一键启动与录制](Quest一键启动与录制.md) |
| Kuavo 5-W 轮式底盘 | 按机型查看专用接口。[Kuavo 5-W 接口](official/5w-api.html) | 包含本体与世界坐标系的速度指令、底盘、升降、上肢接口和状态反馈。[Kuavo 5-W 接口](official/5w-api.html) |

## 连接后先读取信息

按 [接入说明](official/python-connect.html) 启动上位机的 WebSocket 服务，并在运行脚本的电脑上安装与下位机匹配的 `kuavo-humanoid-sdk-ws`。在本目录执行以下命令，把 `ROBOT_IP` 换成上位机地址，端口以实际部署为准。

```bash
python3 examples/robot_info_example.py --host ROBOT_IP --port 9090
```

移动、头部和夹爪示例也接受 `--host`、`--port`。手臂示例在文件顶部配置连接地址，原始值为 `127.0.0.1`。移动、手臂、头部和夹爪脚本会发送动作指令。实机运行前请按对应机型的操作说明完成准备。

[官方手册入口的离线副本](official/product.html)。网页正文、内嵌代码和站内插图已保存。原视频和未收录的章节通过在线链接访问。
