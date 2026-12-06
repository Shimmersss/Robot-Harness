"""手指碰到物体时让对应 Quest 手柄震动。只读 ROS 话题，只向头显发 TCP，不驱动机器人。

由 session.sh 在 USB VR 启动后以后台进程运行，SIGTERM 时先发停止帧再退出。
环境变量：
  KUAVO_HAPTIC=0            关闭（进程直接退出）
  KUAVO_HAND_PROFILE        swapped_hands（默认，本机现状）或 standard
  KUAVO_HAPTIC_PORT         下位机本地转发端口，默认 18000
  ADB                       连接反复失败时用它重建 adb forward
"""
import os
import signal
import threading
import time

import rospy
from kuavo_msgs.msg import robotHandPosition
from sensor_msgs.msg import JointState
from std_msgs.msg import String

from haptic import DEFAULT_HAND_PROFILE, HandHaptics, PORT, QuestHapticClient

TICK_S = 0.03  # 文档要求连续模式 20–50 ms 重发一次
MODE_TOPIC = "/kuavo_vla/arm_capture_mode"
# 裸手跟随相关模式：操作者手里没有手柄，不发震动。
BARE_HAND_MODES = {"waiting", "align", "switch", "follow"}


def log(text):
    print(time.strftime("%H:%M:%S ") + text, flush=True)


def main():
    if os.environ.get("KUAVO_HAPTIC", "1") == "0":
        log("手柄震动：KUAVO_HAPTIC=0，已关闭")
        return
    profile = os.environ.get("KUAVO_HAND_PROFILE", DEFAULT_HAND_PROFILE)
    port = int(os.environ.get("KUAVO_HAPTIC_PORT", PORT))
    haptics = HandHaptics(profile)
    client = QuestHapticClient(port=port, log=log)
    lock = threading.Lock()
    mode = {"value": None, "at": float("-inf")}
    stop = threading.Event()

    def on_state(msg):
        with lock:
            haptics.on_state(time.monotonic(), msg.position, msg.velocity, msg.effort)

    def on_command(msg):
        with lock:
            haptics.on_command(time.monotonic(), msg.left_hand_position, msg.right_hand_position)

    def on_mode(msg):
        mode["value"], mode["at"] = msg.data, time.monotonic()

    rospy.init_node("kuavo_quest_haptic", anonymous=False, disable_signals=True)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    rospy.Subscriber("/dexhand/state", JointState, on_state, queue_size=1, tcp_nodelay=True)
    rospy.Subscriber("/control_robot_hand_position", robotHandPosition, on_command, queue_size=1)
    rospy.Subscriber(MODE_TOPIC, String, on_mode, queue_size=1)
    log("手柄震动：已启动，手部映射 %s，端口 %d" % (profile, port))

    last_active = None
    last_bare = None
    try:
        while not stop.is_set() and not rospy.is_shutdown():
            now = time.monotonic()
            # 模式消息约 10 Hz；过期（IK 未运行）时按手柄处理。
            bare = now - mode["at"] <= 0.5 and mode["value"] in BARE_HAND_MODES
            if bare != last_bare:
                log("手柄震动：%s" % ("裸手跟随中，暂停" if bare else "按手柄发送"))
                last_bare = bare
            with lock:
                commands = haptics.tick(now, enabled=not bare)
                contacts = haptics.contacts(now)
            active = tuple(sorted(c for c, (a, _s) in (contacts or {}).items() if a))
            if active != last_active:
                names = {1: "左手", 2: "右手"}
                log("手柄震动：接触 %s" % ("、".join(names[c] for c in active) if active else "无"))
                last_active = active
            for controller, cmd_mode, frequency, amplitude in commands:
                client.send(controller, cmd_mode, frequency, amplitude)
            if not client.connected:
                client.connect()
            stop.wait(max(0.0, TICK_S - (time.monotonic() - now)))
    finally:
        client.close()
        rospy.signal_shutdown("exit")
        log("手柄震动：已停止")


if __name__ == "__main__":
    main()
