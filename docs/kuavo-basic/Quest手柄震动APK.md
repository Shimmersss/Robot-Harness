# Quest 手柄震动 APK 构建与部署

本文说明如何从原版 `com.unity.lejukuavohandQuest3` APK 生成带手柄震动桥的测试 APK。接口契约见[Quest 手柄震动接口](Quest手柄震动接口.md)。

## 1. 修改内容

修改版 APK 只增加三处：

| 修改 | 作用 |
|---|---|
| `lib/arm64-v8a/libhapticbridge.so` | TCP 18000 服务，调用 `ovrp_SetControllerVibration` |
| `AndroidManifest.xml` 增加 `android.permission.VIBRATE` | 声明震动权限 |
| `UnityPlayerActivity.onCreate()` 增加 `System.loadLibrary("hapticbridge")` | App 启动时加载 native 桥 |

不修改：

- `libil2cpp.so`
- `global-metadata.dat`
- Unity 场景、AssetBundle、原有 UDP/WebRTC 代码

原版 APK 已包含 `OVRInput.SetControllerVibration` 和 `libOVRPlugin.so` 的 `ovrp_SetControllerVibration` 导出，因此可以直接调用 native API。

## 2. 构建 native 库

需要 Android NDK r27c（或兼容版本）：

```bash
export ANDROID_NDK_HOME=/path/to/android-ndk-r27c
cd pipeline/operate/quest_usb_video/quest_apk
$ANDROID_NDK_HOME/ndk-build \
  NDK_PROJECT_PATH=. \
  APP_BUILD_SCRIPT=Android.mk \
  NDK_APPLICATION_MK=Application.mk
```

输出：

```text
libs/arm64-v8a/libhapticbridge.so
```

仓库已附带编译好的同一文件，正常构建可复现。

## 3. 重打包 APK

需要 `apktool`、`zipalign`、`apksigner` 和 JDK：

```bash
cd pipeline/operate/quest_usb_video/quest_apk
APKTOOL=apktool \
ZIPALIGN=zipalign \
APKSIGNER=apksigner \
./patch_apk.sh \
  /path/to/com.unity.lejukuavohandQuest3.apk \
  /path/to/Kuavo_Hand_Track_MR_haptic.apk
```

脚本会：

1. `apktool d` 解包；
2. 放入 `lib/arm64-v8a/libhapticbridge.so`；
3. 追加 `android.permission.VIBRATE`；
4. 在 `UnityPlayerActivity.onCreate()` 的 `requestFocus()` 后插入 `System.loadLibrary("hapticbridge")`；
5. `apktool b`、`zipalign`、`apksigner` 生成签名 APK。

## 4. 安装

```bash
adb -d uninstall com.unity.lejukuavohandQuest3
adb -d install --no-incremental /path/to/Kuavo_Hand_Track_MR_haptic.apk
```

同一包名签名变化后需要先卸载原包；原包的 `PlayerPrefs` 会清空。

## 5. 验证

```bash
adb -d forward tcp:18000 tcp:18000
adb -d shell am start -n \
  com.unity.lejukuavohandQuest3/com.unity3d.player.UnityPlayerActivity
adb -d logcat -s KuavoHapticBridge
```

正常日志：

```text
JNI_OnLoad
haptic TCP server listening on 127.0.0.1:18000
haptic client connected
OVRPlugin vibration API resolved
```

测试：

```bash
python3 pipeline/operate/quest_usb_video/quest_apk/haptic_send.py \
  --controller 3 --mode 2 --frequency 0.3 --amplitude 0.6 --duration-ms 120
```

## 6. 版本

- 目标 APK：`com.unity.lejukuavohandQuest3` versionCode `299` / versionName `0.0.1`
- 修改包 SHA-256（2026-12-03 构建）：`b50353e79ecca387992f80532c89d9d75c82a98f0547f5e0154e674e625ce893`
- native 库 SHA-256：`2cb5ed771db5afdd22b8245ffc46706a3cb3ed5a0ff1d9e0b3d17438b56e62b4`
- 构建工具：Android NDK r27c、apktool 3.0.3、build-tools 35.0.0、Java 25

## 7. 2026-12-03 部署验证

已在 Quest 3 `2G97C5ZH4202N6` 安装并启动修改包：

- 设备 APK SHA-256：`b50353e79ecca387992f80532c89d9d75c82a98f0547f5e0154e674e625ce893`
- `adb -d forward --list`：`2G97C5ZH4202N6 tcp:18000 tcp:18000`
- `KuavoHapticBridge` 日志：`JNI_OnLoad`、`haptic TCP server listening on 127.0.0.1:18000`、`OVRPlugin vibration API resolved`
- 停止帧与低强度脉冲测试通过；实际手柄体感需现场佩戴确认。

部署时原包被卸载，`PlayerPrefs`（上次机器人 IP/名称）会清空。
