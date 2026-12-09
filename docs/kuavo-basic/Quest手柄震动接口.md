# Kuavo MR Quest 侧接口文档

版本：1.0  
日期：2026-12-03  
Quest 应用：`com.unity.lejukuavohandQuest3`（`Kuavo_Hand_Track_MR`）  
对应改造包：`build/haptic_bridge/Kuavo_Hand_Track_MR_haptic.apk`

本文档面向**机器人侧/下位机侧实现者**，定义机器人侧需要对接的 Quest 侧接口。正文第 1–4 节是本次新增的手柄震动接口；第 5–7 节是现有视频、姿态和发现接口，供联调时参考。

## 0. 角色和连接拓扑

```text
┌─────────────────────┐       USB/ADB        ┌─────────────────────┐
│ 机器人下位机        │◄────────────────────►│ Meta Quest 3        │
│                     │                      │                     │
│ 机器人侧 agent       │  adb forward 18000   │ 修改版 Kuavo MR APK │
│  ├─ 视频 sender      │  adb reverse 17988   │  ├─ libhapticbridge │
│  ├─ pose_bridge      │  adb exec-out        │  ├─ WebRTCCamerView │
│  └─ haptic 发送端     │                      │  └─ UDPServer       │
└─────────────────────┘                      └─────────────────────┘
```

机器人侧需要区分两条 ADB 方向：

| ADB 命令 | 方向 | 用途 |
|---|---|---|
| `adb -d forward tcp:18000 tcp:18000` | 下位机 `127.0.0.1:18000` → Quest `127.0.0.1:18000` | 机器人侧向 Quest 发手柄震动命令 |
| `adb -d reverse tcp:17988 tcp:17988` | Quest `127.0.0.1:17988` → 下位机 `127.0.0.1:17988` | Quest WebRTC 客户端连接下位机视频 sender |
| `adb -d exec-out /data/local/tmp/kuavo_pose_stream` | Quest stdout → 下位机 stdin | Quest 姿态流回传，由 `pose_bridge.py` 调用 |

## 1. 手柄震动接口：传输层

| 项目 | 值 |
|---|---|
| Quest 监听地址 | `127.0.0.1:18000` |
| 协议 | TCP |
| 机器人侧连接地址 | `127.0.0.1:18000`（依赖 `adb forward`） |
| 建链命令 | `adb -d forward tcp:18000 tcp:18000` |
| 拆除命令 | `adb -d forward --remove tcp:18000 || true` |
| 数据包 | 固定 20 字节，little-endian |
| 服务端 ACK | 无；通过手柄实际反馈或 `adb logcat -s KuavoHapticBridge` 判断 |
| 并发连接 | 服务端一次处理一个 TCP 客户端；机器人侧保持单连接，重连前先关闭旧连接 |

启动顺序：

1. 下位机执行 `adb -d forward tcp:18000 tcp:18000`；
2. 启动/确认修改版 APK 已运行；
3. 机器人侧建立 TCP 连接；
4. 发送命令帧；
5. 退出时发送停止帧、关闭连接并移除 forward。

## 2. 手柄震动接口：命令帧

### 2.1 字节布局

总长度固定 **20 字节**：

| 偏移 | 长度 | 类型 | 字段 | 取值/说明 |
|---:|---:|---|---|---|
| 0 | 4 | char[4] | `magic` | 必须为 ASCII `KHPT` |
| 4 | 1 | uint8 | `version` | 当前为 `1` |
| 5 | 1 | uint8 | `controller` | `1` 左手；`2` 右手；`3` 双手 |
| 6 | 1 | uint8 | `mode` | `0` 停止；`1` 连续；`2` 脉冲 |
| 7 | 1 | uint8 | `reserved` | 填 `0` |
| 8 | 4 | float32 | `frequency` | `0.0–1.0`，超出范围服务端截断 |
| 12 | 4 | float32 | `amplitude` | `0.0–1.0`，`<=0` 等价停止 |
| 16 | 2 | uint16 | `duration_ms` | 仅 `mode=2` 使用；0 时按 100 ms 处理 |
| 18 | 2 | uint16 | `sequence` | 发送序号，可循环 0–65535；当前服务端不校验 |

### 2.2 命令语义

| mode | 含义 | 行为 |
|---:|---|---|
| `0` | 停止 | 立即停止双手柄震动 |
| `1` | 连续 | 立即开始震动；超过 **250 ms** 未收到新帧、TCP 断开或进程退出时自动停止 |
| `2` | 脉冲 | 开始震动，保持 `duration_ms` 后自动停止 |

注意：当前 `mode=2` 在 native 服务端是同步等待，脉冲期间不会读取下一帧。机器人侧如果要连续脉冲，建议使用 `mode=1` + 10 Hz 心跳，或每次脉冲后等返回/超时再发下一帧。

### 2.3 推荐发送节奏

| 场景 | 推荐参数 |
|---|---|
| 单次抓握提示 | `controller=3, mode=2, frequency=0.5, amplitude=0.6, duration_ms=120` |
| 左/右独立提示 | `controller=1` 或 `2`，其余同上 |
| 持续跟随/接触反馈 | `controller=3, mode=1, frequency` 和 `amplitude` 按事件计算，20–50 ms 重发一次 |
| 松开/结束 | `controller=3, mode=0, amplitude=0` |
| 故障或 TCP 断开 | 关闭 socket；服务端 250 ms 内自动停止 |

### 2.4 Python 参考实现

```python
import socket
import struct
import time

MAGIC = b"KHPT"
PACKET = struct.Struct("<4sBBBBffHH")  # 20 bytes

class QuestHapticClient:
    def __init__(self, host="127.0.0.1", port=18000, timeout=2.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.seq = 0

    def send(self, controller=3, mode=2, frequency=0.5,
             amplitude=0.6, duration_ms=120):
        self.seq = (self.seq + 1) & 0xFFFF
        packet = PACKET.pack(
            MAGIC, 1, controller, mode, 0,
            float(frequency), float(amplitude), int(duration_ms), self.seq
        )
        self.sock.sendall(packet)

    def stop(self):
        self.send(controller=3, mode=0, frequency=0.0,
                  amplitude=0.0, duration_ms=0)

    def close(self):
        try:
            self.stop()
        finally:
            self.sock.close()

if __name__ == "__main__":
    h = QuestHapticClient()
    h.send(3, 2, 0.5, 0.6, 120)
    time.sleep(0.15)
    h.close()
```

### 2.5 验收用例

| 编号 | 操作 | 预期 |
|---:|---|---|
| H1 | 连接 18000，发送左 `mode=2` 脉冲 | 左手柄震动，约 120 ms 后停止 |
| H2 | 发送右 `mode=2` 脉冲 | 右手柄震动 |
| H3 | 发送双手 `mode=2` | 双手同步震动 |
| H4 | 以 20 ms 周期发送 `mode=1`，持续 1 s 后发 `mode=0` | 期间持续震动，停止帧后立刻停 |
| H5 | 发送 `mode=1` 后直接断开 TCP | 250 ms 内自动停止 |
| H6 | 发送错误 magic 或 `version!=1` | 无震动，服务端忽略该帧 |
| H7 | 重启 App 后重新 forward | 新连接可正常震动 |

## 3. 日志与健康检查

Quest 侧：

```bash
adb -d logcat -s KuavoHapticBridge
```

正常：

```text
JNI_OnLoad
haptic TCP server listening on 127.0.0.1:18000
haptic client connected
haptic client disconnected
```

下位机侧：

```bash
adb -d forward --list
# 应包含 tcp:18000 tcp:18000
```

TCP 端口自检：

```bash
python3 - <<'PY'
import socket
s = socket.create_connection(("127.0.0.1", 18000), timeout=2)
print("connected")
s.close()
PY
```

## 4. 异常与重连约定

- 连接失败：先检查 `adb devices -l` 是否有 `device`，再检查 `adb forward --list`。
- App 重启：forward 仍然存在；重新连接 18000 即可。
- USB 重新插拔：重新执行 `adb -d forward tcp:18000 tcp:18000`。
- 手柄无反馈：先确认手柄已连接且被 App 识别；再检查 `KuavoHapticBridge` 日志中 `ovrp_SetControllerVibration` 是否解析成功。
- 建议等 `mode=2` 脉冲结束后再发下一帧；需要高频反馈时使用 `mode=1`。

## 5. 现有姿态接口（Quest → 机器人）

这个接口由原版 App 和 `kuavo_pose_stream`/`pose_bridge.py` 提供，机器人侧通常通过现有 `monitor_quest3.py` 使用。

```text
Quest App UDPServer 127.0.0.1:10019
        ▲  "hi"
        │
kuavo_pose_stream（Quest 内，127.0.0.1:10019）
        │ stdout: 2 字节大端长度 + LejuHandPoseEvent
        ▼
adb -d exec-out
        ▼
pose_bridge.py（下位机 127.0.0.1:10019 UDP）
        ▼
机器人侧 ROS 接收器
```

### 5.1 握手

| 方向 | 数据 |
|---|---|
| 机器人侧 → Quest | ASCII `hi` |
| Quest → 机器人侧 | ASCII `Message received` |

### 5.2 `LejuHandPoseEvent` protobuf

完整 schema 见 [`hand_pose.proto`](../../pipeline/operate/quest_usb_video/quest_apk/proto/hand_pose.proto)。

关键字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `timestamp` | int64 | Unix 毫秒 |
| `poses` | repeated Pose | 姿态数组 |
| `IsDataHighConfidence` | bool | 数据置信度 |
| `IsHandTracking` | bool | 手部追踪状态 |
| `left_joystick` / `right_joystick` | Joystick | 摇杆、扳机、握持、按键 |

当前 APK 的 `poses` 静态循环为 12 个索引；机器人侧如果依赖 pose 数量，先按实际抓包确认。

## 6. 现有视频/WebRTC 接口（机器人 → Quest）

Quest 侧已经内置：

- `MultiPortUdpListener`：监听 UDP `10030–10040`；
- 解析 `KuavoVrEvents`；
- `SharedDataManager.WebRtcSignalingUrl = "ws://" + evt.webrtc_signaling_url`；
- `WebRTCCamerView.Update()` 初始化 WebRTC，连接 `ws://`，接收 SDP/ICE 和视频轨。

### 6.1 `KuavoVrEvents` protobuf

完整 schema 见 [`kuavo_vr_events.proto`](../../pipeline/operate/quest_usb_video/quest_apk/proto/kuavo_vr_events.proto)。

```proto
message KuavoVrEvents {
  string webrtc_signaling_url = 1;
  message CameraInfo {
    int32 width = 1;
    int32 height = 2;
  }
  CameraInfo camera_info = 2;
}
```

### 6.2 三路相机约定

Quest 只接收**一路合成视频**，不是三路独立流。机器人侧 `sender.py`/`composite.py` 负责把三路 ROS 图像拼成 `960×720` 画布：

| 画面 | ROS 话题（当前现场） | 位置 | 尺寸 |
|---|---|---|---:|
| 头部主画面 | `/head_camera/color/image_raw/compressed` | `(32,48)` | `896×672` |
| 左腕画中画 | `/right_wrist_camera/color/image_raw/compressed` | `(40,477)` | `312×234` |
| 右腕画中画 | `/left_wrist_camera/color/image_raw/compressed` | `(608,477)` | `312×234` |

机器人侧发送示例：

```python
KuavoVrEvents(
    webrtc_signaling_url=":17988",
    camera_info=CameraInfo(width=960, height=720),
)
```

通过 ADB 发到 Quest 本机 `127.0.0.1:10030–10040`，或按现有 `announce.py` 的方式发送。

### 6.3 WebRTC 信令

| 项目 | 值 |
|---|---|
| Quest 侧连接 | `ws://<host>:17988` |
| 下位机 sender | `127.0.0.1:17988` |
| ADB 映射 | `adb -d reverse tcp:17988 tcp:17988` |
| SDP | JSON `{"sdp":"...","type":"offer"}` / `{"sdp":"...","type":"answer"}` |
| ICE | JSON `{"candidate":"...","sdpMid":"0","sdpMLineIndex":0}` |

## 7. 现有发现接口（机器人 ↔ Quest）

| 端口 | 方向 | 消息 |
|---:|---|---|
| `11050–11060/UDP` | 机器人 → Quest | `RobotDescription`：`robot_name` 字符串、`robot_version` int32 |
| `11000–11010/UDP` | Quest → 局域网 | 选中机器人后的本机 IP 广播，机器人侧据此连接 Quest 的 `10019` |
| `10019/UDP` | 机器人 → Quest | 发送 `hi` 后接收 `LejuHandPoseEvent`，或经 pose bridge 使用 |

## 8. 机器人侧实现清单

机器人侧 agent 需要交付：

1. `quest_haptic.py`：上述 TCP 18000 客户端，封装 `send()`/`stop()`/`close()`；
2. 机器人事件到震动参数的映射层：
   - 接触/抓取 → `mode=2` 脉冲；
   - 持续接触 → `mode=1` 20–50 ms 心跳；
   - 松开/故障 → `mode=0`；
3. 启动/停止脚本：
   - `adb -d forward tcp:18000 tcp:18000`
   - 启动修改版 APK；
   - 退出时停止震动、关闭 socket、移除 forward；
4. 断连重试：`adb devices`、`adb forward --list`、重连 18000；
5. 联调日志：`adb -d logcat -s KuavoHapticBridge` 与 `sender.log`。

## 9. 版本与产物

| 产物 | 路径 |
|---|---|
| 修改版 APK | `build/haptic_bridge/Kuavo_Hand_Track_MR_haptic.apk`（由 `quest_apk/` 生成，仓库不提交 281MB APK） |
| native 桥源码 | [`haptic_bridge.c`](../../pipeline/operate/quest_usb_video/quest_apk/haptic_bridge.c) |
| 机器人侧测试客户端 | [`haptic_send.py`](../../pipeline/operate/quest_usb_video/quest_apk/haptic_send.py) |
| 完整改造说明 | [`Quest手柄震动APK.md`](Quest手柄震动APK.md) |

APK：

```text
SHA-256: b50353e79ecca387992f80532c89d9d75c82a98f0547f5e0154e674e625ce893
```

native 库：

```text
SHA-256: 2cb5ed771db5afdd22b8245ffc46706a3cb3ed5a0ff1d9e0b3d17438b56e62b4
```
