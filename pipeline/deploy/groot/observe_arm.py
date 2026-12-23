"""只转发实测手臂角至联调专用状态话题，无指令订阅、控制服务或执行选项。"""
import math
import time


def arm_positions(q):
    arm = list(q[12:26])
    if len(arm) != 14 or not all(math.isfinite(v) for v in arm):
        raise ValueError("手臂反馈缺失或非有限")
    return arm


def main():
    import rospy
    from kuavo_msgs.msg import sensorsData
    from sensor_msgs.msg import JointState

    rospy.init_node("groot_observe_arm", anonymous=True, disable_rosout=True)
    pub = rospy.Publisher("/groot/observe/arm", JointState, queue_size=1)
    last = 0.0

    def receive(msg):
        nonlocal last
        now = time.monotonic()
        if now - last < 0.02:
            return
        last = now
        try:
            state = JointState()
            state.header.stamp = rospy.Time.now()
            state.position = arm_positions(msg.joint_data.joint_q)
            pub.publish(state)
        except ValueError as exc:
            rospy.signal_shutdown(str(exc))

    rospy.Subscriber("/sensors_data_raw", sensorsData, receive, queue_size=10, tcp_nodelay=True)
    rospy.spin()


if __name__ == "__main__":
    main()
