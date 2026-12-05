# Quest 手柄震动 APK 侧

本目录只放 **Quest APK 构建/重打包**相关文件，不放机器人侧 `haptic.py`/`haptic_node.py`。

| 文件 | 用途 |
|---|---|
| `haptic_bridge.c` | native TCP 18000 服务，调用 `ovrp_SetControllerVibration` |
| `Android.mk` / `Application.mk` | NDK arm64-v8a 构建 |
| `patch_apk.sh` | 解包、注入 `System.loadLibrary`、重打包、签名 |
| `haptic_send.py` | 协议手测客户端 |
| `libs/arm64-v8a/libhapticbridge.so` | 已编译的 arm64 native 库 |
| `proto/` | Quest 相关 protobuf schema（姿态、WebRTC 配置、机器人发现） |

接口说明见 [`docs/kuavo-basic/Quest手柄震动接口.md`](../../../../docs/kuavo-basic/Quest手柄震动接口.md)。

## 编译 native 库

```bash
export ANDROID_NDK_HOME=/path/to/android-ndk-r27c
cd pipeline/operate/quest_usb_video/quest_apk
$ANDROID_NDK_HOME/ndk-build \
  NDK_PROJECT_PATH=. \
  APP_BUILD_SCRIPT=Android.mk \
  NDK_APPLICATION_MK=Application.mk
```

## 重打包 APK

```bash
APKTOOL=apktool \
ZIPALIGN=zipalign \
APKSIGNER=apksigner \
./patch_apk.sh \
  /path/to/com.unity.lejukuavohandQuest3.apk \
  /path/to/Kuavo_Hand_Track_MR_haptic.apk
```

安装需要先卸载原包：

```bash
adb -d uninstall com.unity.lejukuavohandQuest3
adb -d install --no-incremental /path/to/Kuavo_Hand_Track_MR_haptic.apk
```

详细步骤见 [`docs/kuavo-basic/Quest手柄震动APK.md`](../../../../docs/kuavo-basic/Quest手柄震动APK.md)。

## 与机器人侧的关系

机器人侧 `haptic.py`/`haptic_node.py` 通过：

```bash
adb -d forward tcp:18000 tcp:18000
```

连接 Quest 的 `127.0.0.1:18000`。`session.sh` 已包含该 forward 和可选 `haptic_node.py` 启动逻辑，`KUAVO_HAPTIC=0` 可关闭。
