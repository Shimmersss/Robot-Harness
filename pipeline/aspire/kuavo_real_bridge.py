"""ASPIRE Kuavo 真机执行桥（离线可验证、默认只读互锁、带观测时效与左右手映射）。

安全设计（对齐上游 NVlabs/ASPIRE yam_real 与项目审查意见 06）：
1. 默认 `allow_physical_motion=False`：所有只读观测、状态读取、新鲜度核对、限幅预检均允许，
   但任何手臂/灵巧手下发在构造总线消息之前即被拒绝，`command_publish_count` 严格只计实际下发次数。
2. 强观测时效闸门：每路必需流（关节反馈、灵巧手反馈、可选相机与电机故障码）单独记时；
   执行多步轨迹时每一步下发前均重新校验新鲜度、急停与电机故障，任一异常立即中止并丢弃剩余轨迹。
3. 显式物理 ↔ ROS 通道映射：复用 `qiangnao_mapping` 统一处理 `swapped_hands` 与 0–100 换算，
   手臂目标统一在弧度域限幅、单步限速，仅在 `/kuavo_arm_traj` 出口按原厂约定转为角度（度）。
4. 仅作为软件层防护，不能替代实体急停、吊架与现场人工监护。
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import threading
import time
from typing import Any, Callable, Protocol, Sequence

from pipeline.aspire.qiangnao_mapping import (
    normalized_open_to_qiangnao_6,
    physical_to_ros_hands,
    qiangnao_6_to_normalized_open,
    ros_to_physical_hands,
)
from pipeline.convert.bag_episode import (
    DEFAULT_CAMERA_PROFILE,
    DEFAULT_HAND_PROFILE,
    resolve_camera_profile,
    resolve_hand_profile,
)

# Kuavo v45 双臂 14 关节保守安全限位（弧度：左臂 7 + 右臂 7），对应 biped_s45.xml 关节范围
ARM_JOINT_LIMITS_RAD: tuple[tuple[float, float], ...] = (
    (-3.14, 1.57), (-0.35, 2.35), (-1.57, 1.57), (-2.61, 0.0), (-1.57, 1.57), (-1.30, 1.30), (-0.69, 0.69),
    (-3.14, 1.57), (-2.35, 0.35), (-1.57, 1.57), (-2.61, 0.0), (-1.57, 1.57), (-1.30, 1.30), (-0.69, 0.69),
)


@dataclass(frozen=True)
class StreamSample:
    """带时间戳的单路只读观测样本。"""

    stamp_s: float
    value: object


@dataclass(frozen=True)
class KuavoLiveSnapshot:
    """单次汇总的上下位机观测快照。"""

    now_s: float
    arm_state: StreamSample | None = None          # 14 维弧度（左 7 + 右 7，来自 /sensors_data_raw[12:26]）
    dexhand_state: StreamSample | None = None      # 12 维 0–100（ROS 原始顺序，来自 /dexhand/state）
    motor_error_code: StreamSample | None = None   # 28 维故障码（来自 /sensor_data_motor/motor_error_code）
    head_rgb: StreamSample | None = None
    head_depth: StreamSample | None = None


@dataclass(frozen=True)
class KuavoBridgeConfig:
    """执行桥参数配置。默认关闭物理运动授权。"""

    allow_physical_motion: bool = False
    camera_profile: str = DEFAULT_CAMERA_PROFILE
    hand_profile: str = DEFAULT_HAND_PROFILE
    max_state_age_s: float = 0.25
    max_camera_age_s: float = 0.50
    max_rgbd_skew_s: float = 0.10
    max_joint_step_rad: float = 0.05  # 单步最大跳变（约 2.86°）
    control_hz: float = 15.0


@dataclass(frozen=True)
class BridgeCommandResult:
    """执行桥统一返回结构。"""

    ok: bool
    code: str
    message: str
    steps_published: int = 0
    details: dict | None = None


class KuavoTransport(Protocol):
    """底层读写传输协议（离线测试使用替身，真机人工关卡可接入 ROS1 节点）。"""

    def read_snapshot(self) -> KuavoLiveSnapshot:
        ...

    def publish_arm_deg(self, joints_14_deg: list[float]) -> None:
        ...

    def publish_hand_u8(self, ros_left_6: list[int], ros_right_6: list[int]) -> None:
        ...


class KuavoRealBridge:
    """面向 ASPIRE 的 Kuavo 安全执行桥。"""

    def __init__(
        self,
        transport: KuavoTransport,
        config: KuavoBridgeConfig | None = None,
        *,
        estop_check: Callable[[], bool] | None = None,
    ) -> None:
        cfg = config or KuavoBridgeConfig()
        resolve_camera_profile(cfg.camera_profile)
        resolve_hand_profile(cfg.hand_profile)
        limits = (cfg.max_state_age_s, cfg.max_camera_age_s, cfg.max_joint_step_rad, cfg.control_hz)
        if any(not math.isfinite(value) or value <= 0 for value in limits):
            raise ValueError("时效阈值、单步限幅和控制频率必须为有限正数")
        if not math.isfinite(cfg.max_rgbd_skew_s) or cfg.max_rgbd_skew_s < 0:
            raise ValueError("RGB 与深度时间差阈值必须为有限非负数")
        if not math.isfinite(1.0 / cfg.control_hz):
            raise ValueError("控制周期必须为有限值")
        self.transport = transport
        self.config = cfg
        self._estop_check = estop_check or (lambda: False)
        self._command_publish_count = 0

    @property
    def command_publish_count(self) -> int:
        """实际到达传输层的控制指令次数（被拦截的不计入）。"""
        return self._command_publish_count

    def check_freshness(
        self,
        snapshot: KuavoLiveSnapshot,
        *,
        require_camera: bool = False,
    ) -> BridgeCommandResult:
        """校验关节、灵巧手、电机故障及可选头部 RGB-D 的新鲜度与一致性。"""
        now = float(snapshot.now_s)
        if not math.isfinite(now):
            return BridgeCommandResult(False, "invalid_clock", "当前时间戳无效")

        for name, sample, limit in (
            ("arm_state", snapshot.arm_state, self.config.max_state_age_s),
            ("dexhand_state", snapshot.dexhand_state, self.config.max_state_age_s),
        ):
            if sample is None:
                return BridgeCommandResult(False, "missing_observation", f"缺少必需观测：{name}")
            age = now - float(sample.stamp_s)
            if not math.isfinite(age) or age < -0.05 or age > limit:
                return BridgeCommandResult(
                    False,
                    "stale_observation",
                    f"{name} 观测过期或时间戳异常（龄期 {age:.3f}s，上限 {limit:.3f}s）",
                    details={"stream": name, "age_s": round(age, 4), "limit_s": limit},
                )

        if snapshot.motor_error_code is not None:
            m_age = now - float(snapshot.motor_error_code.stamp_s)
            if not math.isfinite(m_age) or m_age < -0.05 or m_age > self.config.max_state_age_s:
                return BridgeCommandResult(
                    False,
                    "stale_motor_status",
                    f"电机故障码话题过期或时间戳异常（龄期 {m_age:.3f}s）",
                )
            codes = list(snapshot.motor_error_code.value)
            faults = [(i + 1, int(c)) for i, c in enumerate(codes) if c]
            if faults:
                return BridgeCommandResult(
                    False,
                    "motor_fault",
                    f"检测到电机非零故障码：{faults[:5]}",
                    details={"faults": faults},
                )

        if require_camera:
            for name, sample in (("head_rgb", snapshot.head_rgb), ("head_depth", snapshot.head_depth)):
                if sample is None:
                    return BridgeCommandResult(False, "missing_camera", f"缺少相机观测：{name}")
                age = now - float(sample.stamp_s)
                if not math.isfinite(age) or age < -0.05 or age > self.config.max_camera_age_s:
                    return BridgeCommandResult(
                        False,
                        "stale_camera",
                        f"{name} 画面过期或时间戳异常（龄期 {age:.3f}s，上限 {self.config.max_camera_age_s:.3f}s）",
                    )
            skew = abs(float(snapshot.head_rgb.stamp_s) - float(snapshot.head_depth.stamp_s))
            if skew > self.config.max_rgbd_skew_s:
                return BridgeCommandResult(
                    False,
                    "rgbd_desync",
                    f"RGB 与深度时间差过大（{skew:.3f}s > {self.config.max_rgbd_skew_s:.3f}s）",
                )

        return BridgeCommandResult(True, "ok", "观测新鲜度与状态检查通过")

    def read_physical_state(self) -> dict:
        """只读读取物理语义的 26 维状态（左臂 7、物理左手 6、右臂 7、物理右手 6）。"""
        snap = self.transport.read_snapshot()
        gate = self.check_freshness(snap, require_camera=False)
        if not gate.ok:
            raise RuntimeError(f"{gate.code}: {gate.message}")
        arms = [float(v) for v in snap.arm_state.value]
        if len(arms) != 14 or any(not math.isfinite(v) for v in arms):
            raise ValueError("arm_state 必须为 14 维有限弧度")
        phys_l, phys_r = ros_to_physical_hands(
            snap.dexhand_state.value,
            hand_profile=self.config.hand_profile,
        )
        return {
            "timestamp_s": snap.now_s,
            "left_arm_rad": arms[0:7],
            "right_arm_rad": arms[7:14],
            "left_hand_u8": phys_l,
            "right_hand_u8": phys_r,
            "left_gripper_open": qiangnao_6_to_normalized_open(phys_l),
            "right_gripper_open": qiangnao_6_to_normalized_open(phys_r),
            "hand_profile": self.config.hand_profile,
            "camera_profile": self.config.camera_profile,
        }

    def _motion_gate(self, *, require_camera: bool = False) -> tuple[KuavoLiveSnapshot | None, BridgeCommandResult]:
        if not self.config.allow_physical_motion:
            return None, BridgeCommandResult(
                False,
                "safety_interlock",
                "未授权真机运动（allow_physical_motion=False），已拦截下发",
            )
        if self._estop_check():
            return None, BridgeCommandResult(
                False,
                "estop_active",
                "急停锁定中，拒绝下发任何运动指令",
            )
        snap = self.transport.read_snapshot()
        fresh = self.check_freshness(snap, require_camera=require_camera)
        if not fresh.ok:
            return None, fresh
        return snap, BridgeCommandResult(True, "ok", "放行")

    @staticmethod
    def _validate_arm_target(target_14_rad: Sequence[float]) -> list[float]:
        if len(target_14_rad) != 14:
            raise ValueError(f"双臂目标必须为 14 维，收到 {len(target_14_rad)} 维")
        out = []
        for idx, (val, (lo, hi)) in enumerate(zip(target_14_rad, ARM_JOINT_LIMITS_RAD)):
            fv = float(val)
            if not math.isfinite(fv):
                raise ValueError(f"关节 {idx} 目标为非有限值")
            if not (lo <= fv <= hi):
                raise ValueError(f"关节 {idx} 目标 {fv:.3f} rad 超出安全范围 [{lo}, {hi}]")
            out.append(fv)
        return out

    def publish_arm_step(
        self,
        target_14_rad: Sequence[float],
        *,
        require_camera: bool = False,
    ) -> BridgeCommandResult:
        """单步安全下发双臂 14 维目标（弧度域限幅与单步限速，出口转为度）。"""
        snap, gate = self._motion_gate(require_camera=require_camera)
        if not gate.ok or snap is None:
            return gate
        try:
            target = self._validate_arm_target(target_14_rad)
        except ValueError as exc:
            return BridgeCommandResult(False, "invalid_target", str(exc))
        current = [float(v) for v in snap.arm_state.value]
        if len(current) != 14 or any(not math.isfinite(v) for v in current):
            return BridgeCommandResult(False, "invalid_state", "当前双臂反馈必须为 14 维有限弧度")
        max_delta = max(abs(t - c) for t, c in zip(target, current))
        if max_delta > self.config.max_joint_step_rad:
            return BridgeCommandResult(
                False,
                "step_limit_exceeded",
                f"单步关节跳变 {max_delta:.4f} rad 超过上限 {self.config.max_joint_step_rad:.4f} rad",
                details={"max_delta_rad": round(max_delta, 5), "limit_rad": self.config.max_joint_step_rad},
            )
        deg = [math.degrees(v) for v in target]
        self.transport.publish_arm_deg(deg)
        self._command_publish_count += 1
        return BridgeCommandResult(True, "ok", "已下发单步双臂目标", steps_published=1)

    def execute_arm_trajectory(
        self,
        waypoints_14_rad: Sequence[Sequence[float]],
        *,
        require_camera: bool = False,
    ) -> BridgeCommandResult:
        """按控制频率间隔执行双臂轨迹；等待结束后重新核验每一步。"""
        if not waypoints_14_rad:
            return BridgeCommandResult(False, "empty_trajectory", "轨迹为空")
        sent = 0
        period_s = 1.0 / self.config.control_hz
        for step_idx, wp in enumerate(waypoints_14_rad):
            if step_idx:
                time.sleep(period_s)
            res = self.publish_arm_step(wp, require_camera=require_camera)
            if not res.ok:
                return BridgeCommandResult(
                    False,
                    res.code,
                    f"第 {step_idx} 步中止（已丢弃剩余 {len(waypoints_14_rad) - step_idx} 步）：{res.message}",
                    steps_published=sent,
                    details=res.details,
                )
            sent += 1
        return BridgeCommandResult(True, "ok", f"轨迹执行完成（{sent} 步）", steps_published=sent)

    def set_physical_hands(
        self,
        physical_left_6: Sequence[float],
        physical_right_6: Sequence[float],
        *,
        require_camera: bool = False,
    ) -> BridgeCommandResult:
        """按物理左右手下发 6 路强脑手指令（0–100），内部依据 hand_profile 映射至 ROS 通道。"""
        _snap, gate = self._motion_gate(require_camera=require_camera)
        if not gate.ok:
            return gate
        try:
            ros_left, ros_right = physical_to_ros_hands(
                physical_left_6,
                physical_right_6,
                hand_profile=self.config.hand_profile,
            )
        except ValueError as exc:
            return BridgeCommandResult(False, "invalid_hand_target", str(exc))
        self.transport.publish_hand_u8(ros_left, ros_right)
        self._command_publish_count += 1
        return BridgeCommandResult(
            True,
            "ok",
            "已按物理映射下发灵巧手指令",
            steps_published=1,
            details={"ros_left_6": ros_left, "ros_right_6": ros_right, "hand_profile": self.config.hand_profile},
        )

    def set_gripper_open(
        self,
        side: str,
        open_level: float,
        *,
        preset: str = "cube_grasp",
        require_camera: bool = False,
    ) -> BridgeCommandResult:
        """ASPIRE 风格单手开合入口（1.0=张开, 0.0=闭合），另一侧保持当前物理反馈不变。"""
        if side not in ("left", "right"):
            return BridgeCommandResult(False, "invalid_side", f"side 必须为 left 或 right，收到 {side}")
        snap, gate = self._motion_gate(require_camera=require_camera)
        if not gate.ok or snap is None:
            return gate
        phys_l, phys_r = ros_to_physical_hands(
            snap.dexhand_state.value,
            hand_profile=self.config.hand_profile,
        )
        cmd_6 = normalized_open_to_qiangnao_6(open_level, preset=preset)
        if side == "left":
            return self.set_physical_hands(cmd_6, phys_r, require_camera=require_camera)
        return self.set_physical_hands(phys_l, cmd_6, require_camera=require_camera)


class ROS1KuavoTransport:
    """Kuavo 4 Pro ROS1 传输适配器（惰性加载 rospy，默认只读互锁 `read_only=True`）。

    订阅话题：
    - `/sensors_data_raw` -> `joint_data.joint_q[12:26]` (14 维双臂弧度)
    - `/dexhand/state` -> `position[:12]` (12 维 0–100，ROS 原始顺序)
    - `/sensor_data_motor/motor_error_code` -> `data` (28 维电机故障码)
    - `/head_camera/color/image_raw/compressed` & `/head_camera/aligned_depth_to_color/image_raw`

    发布话题（仅在 `read_only=False` 且上层 `KuavoRealBridge` 放行时才创建和发送）：
    - `/kuavo_arm_traj` (`sensor_msgs/JointState`, position 单位为度)
    - `/control_robot_hand_position` (`kuavo_msgs/robotHandPosition`, uint8[6] × 2)
    """

    DEFAULT_TOPICS = {
        "sensors": "/sensors_data_raw",
        "dexhand_state": "/dexhand/state",
        "motor_error": "/sensor_data_motor/motor_error_code",
        "head_rgb": "/head_camera/color/image_raw/compressed",
        "head_depth": "/head_camera/depth/image_raw",
        "left_wrist_rgb": "/left_wrist_camera/color/image_raw/compressed",
        "right_wrist_rgb": "/right_wrist_camera/color/image_raw/compressed",
        "arm_cmd": "/kuavo_arm_traj",
        "hand_cmd": "/control_robot_hand_position",
    }

    def __init__(
        self,
        *,
        read_only: bool = True,
        topics: dict[str, str] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.read_only = bool(read_only)
        self.topics = {**self.DEFAULT_TOPICS, **(topics or {})}
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._arm_state: StreamSample | None = None
        self._dexhand_state: StreamSample | None = None
        self._motor_error: StreamSample | None = None
        self._head_rgb: StreamSample | None = None
        self._head_depth: StreamSample | None = None
        self._arm_pub: Any = None
        self._hand_pub: Any = None
        self._arm_msg_cls: Any = None
        self._hand_msg_cls: Any = None
        self._subscribers: list[Any] = []

    def _msg_stamp(self, msg: Any) -> float:
        header = getattr(msg, "header", None)
        stamp = getattr(header, "stamp", None)
        if stamp is not None and hasattr(stamp, "to_sec"):
            sec = float(stamp.to_sec())
            if math.isfinite(sec) and sec > 0.0:
                return sec
        return float(self._clock())

    def on_sensors_msg(self, msg: Any) -> None:
        q = list(msg.joint_data.joint_q[12:26])
        if len(q) != 14:
            return
        with self._lock:
            self._arm_state = StreamSample(self._msg_stamp(msg), [float(v) for v in q])

    def on_dexhand_msg(self, msg: Any) -> None:
        pos = list(msg.position[:12])
        if len(pos) != 12:
            return
        with self._lock:
            self._dexhand_state = StreamSample(self._msg_stamp(msg), [float(v) for v in pos])

    def on_motor_error_msg(self, msg: Any) -> None:
        codes = list(getattr(msg, "data", msg))
        with self._lock:
            self._motor_error = StreamSample(self._msg_stamp(msg), [float(v) for v in codes])

    def on_head_rgb_msg(self, msg: Any) -> None:
        with self._lock:
            self._head_rgb = StreamSample(self._msg_stamp(msg), msg)

    def on_head_depth_msg(self, msg: Any) -> None:
        with self._lock:
            self._head_depth = StreamSample(self._msg_stamp(msg), msg)

    def connect_ros1(self, *, subscribe_camera: bool = True) -> None:
        """连接到本地 ROS1 Master；未安装 rospy 时抛出清晰的 RuntimeError。"""
        try:
            import rospy
            from kuavo_msgs.msg import robotHandPosition, sensorsData
            from sensor_msgs.msg import CompressedImage, Image, JointState
            from std_msgs.msg import Float64MultiArray
        except ImportError as exc:
            raise RuntimeError(f"当前环境未安装 ROS1/kuavo_msgs，无法连接真机总线：{exc}") from exc

        self._subscribers = [
            rospy.Subscriber(self.topics["sensors"], sensorsData, self.on_sensors_msg, queue_size=1),
            rospy.Subscriber(self.topics["dexhand_state"], JointState, self.on_dexhand_msg, queue_size=1),
            rospy.Subscriber(self.topics["motor_error"], Float64MultiArray, self.on_motor_error_msg, queue_size=1),
        ]
        if subscribe_camera:
            self._subscribers.extend(
                [
                    rospy.Subscriber(self.topics["head_rgb"], CompressedImage, self.on_head_rgb_msg, queue_size=1),
                    rospy.Subscriber(self.topics["head_depth"], Image, self.on_head_depth_msg, queue_size=1),
                ]
            )
        if not self.read_only:
            self._arm_msg_cls = JointState
            self._hand_msg_cls = robotHandPosition
            self._arm_pub = rospy.Publisher(self.topics["arm_cmd"], JointState, queue_size=1)
            self._hand_pub = rospy.Publisher(self.topics["hand_cmd"], robotHandPosition, queue_size=1)

    def read_snapshot(self) -> KuavoLiveSnapshot:
        with self._lock:
            return KuavoLiveSnapshot(
                now_s=float(self._clock()),
                arm_state=self._arm_state,
                dexhand_state=self._dexhand_state,
                motor_error_code=self._motor_error,
                head_rgb=self._head_rgb,
                head_depth=self._head_depth,
            )

    def publish_arm_deg(self, joints_14_deg: list[float]) -> None:
        if self.read_only:
            raise PermissionError("ROS1KuavoTransport 处于只读模式（read_only=True），禁止下发手臂指令")
        if self._arm_pub is None or self._arm_msg_cls is None:
            raise RuntimeError("手臂发布器尚未初始化，请先调用 connect_ros1()")
        msg = self._arm_msg_cls()
        msg.name = [f"arm_joint_{i + 1}" for i in range(14)]
        msg.position = [float(v) for v in joints_14_deg]
        self._arm_pub.publish(msg)

    def publish_hand_u8(self, ros_left_6: list[int], ros_right_6: list[int]) -> None:
        if self.read_only:
            raise PermissionError("ROS1KuavoTransport 处于只读模式（read_only=True），禁止下发灵巧手指令")
        if self._hand_pub is None or self._hand_msg_cls is None:
            raise RuntimeError("灵巧手发布器尚未初始化，请先调用 connect_ros1()")
        msg = self._hand_msg_cls()
        msg.left_hand_position = [int(v) for v in ros_left_6]
        msg.right_hand_position = [int(v) for v in ros_right_6]
        self._hand_pub.publish(msg)
