#!/usr/bin/env python3
"""上位机推理节点：采集三路相机和关节状态，请求训练机上的 GR00T 推理服务，按步发布机器人坐标系下的指令。

不直接控制机器人。发布的是中间话题，由下位机 lower_node.py 做安全检查后决定是否下发：
  /groot/cmd/arm        sensor_msgs/JointState      14 维绝对目标角，弧度，[左臂 7, 右臂 7]
  /groot/cmd/dex_hand   std_msgs/Float32MultiArray  12 维，ROS 字段顺序 [left_hand_position 6, right_hand_position 6]，0–100
  /groot/cmd/heartbeat  std_msgs/Header             节点健康时以 20 Hz 发布
订阅：
  profile 里的三路 CompressedImage（JPEG 原样发给推理服务，上位机不解码）
  /groot/state/arm      sensor_msgs/JointState  下位机从 /sensors_data_raw 转发的 14 维手臂角
  /dexhand/state        sensor_msgs/JointState  12 维，0–100

    python3 upper_node.py --profile profiles/foam-box-20261207.json --policy-host 127.0.0.1 --policy-port 5555 \
        --action-hz 5 --execution-horizon 4 --log ~/kuavo_vla/deploy/logs/upper-<时间>.jsonl

同步模式每步发完后等待一个完整周期，末步也等待，再取观测推理。加 --async-inference 改为边执行边推理（见 AsyncPlanner）。
加 --arm-bias profiles/<名>-arm-bias.json（make_arm_bias.py 生成）时，从每步预测手臂目标中减去训练数据的
动作−状态固定偏差，用于诊断 2026-12-14 D01 的单向漂移。默认不扣。日志里的 chunk 仍是模型原始输出。

依赖：rospy、numpy、pyzmq。兼容 Python 3.8。
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import threading
import time

import numpy as np

HERE = Path(__file__).resolve().parent
try:
    from pipeline.deploy.groot import mapping as M
    from pipeline.deploy.groot.client import PolicyClient, PolicyError
except ImportError:  # 在机器人上直接从部署目录运行
    sys.path.insert(0, str(HERE))
    import mapping as M  # type: ignore
    from client import PolicyClient, PolicyError  # type: ignore


class UpperCore:
    """不依赖 ROS 的上位机逻辑：组请求、调推理服务、把动作块换成逐步指令。离线回放和单元测试也用它。"""

    def __init__(self, profile: M.DeployProfile, client, execution_horizon: int, max_obs_age_s: float = 0.5,
                 arm_bias=None):
        if execution_horizon < 1:
            raise ValueError("execution_horizon 至少为 1")
        if arm_bias is not None:
            arm_bias = np.asarray(arm_bias, dtype=np.float64)
            if arm_bias.shape != (14,) or not np.isfinite(arm_bias).all() or np.abs(arm_bias).max() > 0.2:
                raise ValueError("arm_bias 须为 14 个有限值，且每个绝对值不超过 0.2 rad")
        self.arm_bias = arm_bias
        self.profile = profile
        self.client = client
        self.horizon = execution_horizon
        self.max_age = max_obs_age_s

    def check_fresh(self, ages: dict) -> list:
        return ["%s 还没收到" % k if a is None else "%s 已 %.2f s 未更新" % (k, a)
                for k, a in ages.items() if a is None or a > self.max_age]

    def request(self, jpeg_by_topic: dict, arm14, dexhand12) -> dict:
        state26 = M.state_vector_from_arm14(arm14, dexhand12, self.profile)
        data = {"video_jpeg": {self.profile.topic_for(k): bytes(jpeg_by_topic[self.profile.topic_for(k)])
                               for k in M.CAMERA_KEYS},
                "state26": state26, "task": self.profile.task}
        t0 = time.time()
        resp = self.client.call("get_action", data)
        rtt = (time.time() - t0) * 1000
        chunk = M.action_chunk(resp)
        steps = []
        for a in chunk:
            arm, fields = M.robot_command(a, self.profile)
            if self.arm_bias is not None:
                arm = (np.asarray(arm, dtype=np.float64) - self.arm_bias).tolist()
            steps.append((arm, M.hand_command_12(fields)))
        return {"state26": state26, "chunk": chunk, "steps": steps[: self.horizon], "all_steps": steps,
                "rtt_ms": rtt, "server": resp.get("_server", {})}


class AsyncPlanner:
    """边执行边推理。不依赖 ROS；tick() 每个发布周期调一次，返回这一周期该发的一步。

    对齐方式：模型动作块的第 k 步对应“观测之后第 k 步”。取观测之后已经发出 n 步，新块就从第 n 步接着执行。
    按发出的步数而不是按时间算，所以开头、动作块耗尽、心跳中断这些没有发指令的时段不会被误跳过。
    机器人落后于指令（限速、下位机暂停）时这个计数会偏多，偏差由下位机的 max_gap 和限速兜底。

    - 没有请求在途，且动作块已用完或取上次观测后已发出 execution_horizon 步时，取新观测并请求。
    - 异步时一个动作块的 16 步都可以执行，execution_horizon 只决定隔多少步重新推理。
    - 推理失败、观测过期：立即丢弃剩余动作并停心跳，与同步模式一样由下位机切到保持姿态。
    - 距上次推理成功超过 healthy_s：同样丢弃剩余动作。
    """

    def __init__(self, core: UpperCore, submit, healthy_s: float = 2.0):
        """submit(fn, *args) 在后台执行并返回 Future。只能有一个工作线程：ZMQ 套接字不能并发使用。"""
        self.core, self.submit, self.healthy_s = core, submit, healthy_s
        self.future = None
        self.published = 0        # 最近一次取观测之后发出的步数
        self.steps, self.i = [], 0
        self.last_arm = None      # 上一次发出的手臂目标，算接缝用
        self.healthy_until = 0.0

    def drop(self):
        self.steps, self.i, self.last_arm = [], 0, None

    def _stop(self):
        self.drop()
        self.healthy_until = 0.0

    def tick(self, now: float, snapshot) -> dict:
        """snapshot() 返回 (图像, 手臂, 手, 各路观测的时效)，格式同 UpperNode._snapshot。

        返回 {"step": (手臂14, 手12) 或 None, "out": 新到的推理结果或 None, "error", "stale", "starved"}。
        """
        res = {"step": None, "out": None, "error": None, "stale": [], "starved": False}
        if now >= self.healthy_until:
            self.drop()
        if self.future is not None and self.future.done():
            future, self.future = self.future, None
            try:
                out = future.result()
            except (PolicyError, M.MappingError) as e:
                self._stop()
                res["error"] = str(e)
                return res
            self._accept(out)
            self.healthy_until = now + self.healthy_s
            res["out"] = out
        if self.future is None and (self.i >= len(self.steps) or self.published >= self.core.horizon):
            imgs, arm, hand, ages = snapshot()
            res["stale"] = self.core.check_fresh(ages)
            if res["stale"]:
                self._stop()
                return res
            # 在发出本周期的一步之前取观测，所以这一步对应新动作块的第 0 步
            self.future = self.submit(self.core.request, {t: v[1] for t, v in imgs.items()}, arm[1], hand[1])
            self.published = 0
        if self.i < len(self.steps):
            res["step"] = self.steps[self.i]
            self.i += 1
            self.published += 1
            self.last_arm = res["step"][0]
        else:
            res["starved"] = True
        return res

    def _accept(self, out: dict):
        skip = self.published
        fresh = out["all_steps"][skip:]
        out["skip"], out["seam_rad"] = skip, None
        if not fresh:   # 推理太慢，整块都过时了：丢弃，等动作停下后重新取观测
            self.drop()
            return
        if self.last_arm is not None:
            out["seam_rad"] = float(np.abs(np.asarray(fresh[0][0]) - np.asarray(self.last_arm)).max())
        self.steps, self.i = fresh, 0


class UpperNode:
    def __init__(self, args):
        import rospy
        from sensor_msgs.msg import CompressedImage, JointState
        from std_msgs.msg import Float32MultiArray, Header

        self.rospy, self.JointState, self.Float32MultiArray, self.Header = rospy, JointState, Float32MultiArray, Header
        self.args = args
        self.profile = M.DeployProfile.load(args.profile)
        if args.task is not None and args.task != self.profile.task:
            raise SystemExit("任务描述必须与训练数据一致：%r" % self.profile.task)
        self.lock = threading.Lock()
        self.images = {}   # topic -> (接收时刻, JPEG 字节)
        self.arm = None    # (接收时刻, 14 维)
        self.hand = None   # (接收时刻, 12 维)
        self.healthy_until = 0.0
        self.log = open(Path(args.log).expanduser(), "a", encoding="utf-8") if args.log else None

        rospy.init_node("groot_upper_node", anonymous=False)
        for key in M.CAMERA_KEYS:
            topic = self.profile.topic_for(key)
            rospy.Subscriber(topic, CompressedImage, self._on_image, callback_args=topic, queue_size=1, buff_size=2 ** 24)
        rospy.Subscriber("/groot/state/arm", JointState, self._on_arm, queue_size=5, tcp_nodelay=True)
        rospy.Subscriber("/dexhand/state", JointState, self._on_hand, queue_size=5)
        self.pub_arm = rospy.Publisher("/groot/cmd/arm", JointState, queue_size=1)
        self.pub_hand = rospy.Publisher("/groot/cmd/dex_hand", Float32MultiArray, queue_size=1)
        self.pub_hb = rospy.Publisher("/groot/cmd/heartbeat", Header, queue_size=5)

        client = PolicyClient(args.policy_host, args.policy_port, timeout_ms=args.policy_timeout_ms)
        if not client.wait(args.policy_wait_s):
            raise SystemExit("连不上推理服务 %s:%d" % (args.policy_host, args.policy_port))
        info = client.call("info")
        if info.get("profile", {}).get("camera_topics") != self.profile.camera_topics:
            raise SystemExit("推理服务的 profile 与本节点不同")
        rospy.loginfo("推理服务：%s", info.get("model_path"))
        bias = None
        if args.arm_bias:
            bias = json.loads(Path(args.arm_bias).expanduser().read_text(encoding="utf-8"))["arm_bias_rad"]
            rospy.loginfo("扣除手臂固定偏差：%s", bias)
        self.core = UpperCore(self.profile, client, args.execution_horizon, args.max_obs_age, arm_bias=bias)
        self.planner = None
        if args.async_inference:
            pool = ThreadPoolExecutor(max_workers=1)   # 此后只有这个线程使用推理客户端
            rospy.on_shutdown(lambda: pool.shutdown(wait=False))
            self.planner = AsyncPlanner(self.core, pool.submit, args.healthy_s)
        threading.Thread(target=self._heartbeat, daemon=True).start()

    def _on_image(self, msg, topic):
        with self.lock:
            self.images[topic] = (time.time(), bytes(msg.data))

    def _on_arm(self, msg):
        with self.lock:
            self.arm = (time.time(), np.asarray(msg.position, dtype=np.float64))

    def _on_hand(self, msg):
        with self.lock:
            self.hand = (time.time(), np.asarray(msg.position, dtype=np.float64))

    def _heartbeat(self):
        rate = self.rospy.Rate(20)
        while not self.rospy.is_shutdown():
            if time.time() < self.healthy_until:
                hb = self.Header()
                hb.stamp = self.rospy.Time.now()
                hb.frame_id = "groot_upper"
                self.pub_hb.publish(hb)
            rate.sleep()

    def _snapshot(self):
        now = time.time()
        with self.lock:
            imgs = dict(self.images)
            arm, hand = self.arm, self.hand
        ages = {t: (now - imgs[t][0]) if t in imgs else None for t in (self.profile.topic_for(k) for k in M.CAMERA_KEYS)}
        ages["/groot/state/arm"] = None if arm is None else now - arm[0]
        ages["/dexhand/state"] = None if hand is None else now - hand[0]
        return imgs, arm, hand, ages

    def _write(self, rec):
        if self.log:
            self.log.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.log.flush()

    def _record(self, out, ages):
        rec = {"t": time.time(), "ages": ages, "state26": out["state26"].tolist(),
               "chunk": out["chunk"].tolist(), "arm_bias": None if self.core.arm_bias is None else self.core.arm_bias.tolist(),
               "arm_steps": [a for a, _ in out["all_steps"]], "rtt_ms": out["rtt_ms"], "server": out["server"]}
        for k in ("skip", "seam_rad"):
            if k in out:
                rec[k] = out[k]
        self._write(rec)
        self.rospy.loginfo_throttle(2.0, "推理往返 %.0f ms（服务端 %.0f ms）%s" % (
            out["rtt_ms"], out["server"].get("infer_ms", -1),
            "，跳过 %d 步" % out["skip"] if "skip" in out else ""))

    def _publish(self, step):
        arm_cmd, hand_cmd = step
        js = self.JointState()
        js.header.stamp = self.rospy.Time.now()
        js.name = ["left_arm_joint_%d" % k for k in range(1, 8)] + ["right_arm_joint_%d" % k for k in range(1, 8)]
        js.position = list(arm_cmd)
        self.pub_arm.publish(js)
        m = self.Float32MultiArray()
        m.data = list(hand_cmd)
        self.pub_hand.publish(m)

    def run(self):
        if self.planner is None:
            self._run_sync()
        else:
            self._run_async()

    def _run_async(self):
        rospy = self.rospy
        rate = rospy.Rate(self.args.action_hz)
        ages = None

        def snapshot():
            nonlocal ages
            snap = self._snapshot()
            ages = snap[3]
            return snap

        while not rospy.is_shutdown():
            request_ages = ages   # 本周期若有结果返回，它用的是此前那次观测
            r = self.planner.tick(time.time(), snapshot)
            self.healthy_until = self.planner.healthy_until
            if r["out"] is not None:
                self._record(r["out"], request_ages)
            if r["error"]:
                rospy.logerr_throttle(2.0, "推理失败：%s" % r["error"])
            elif r["stale"]:
                rospy.logwarn_throttle(2.0, "观测不全或过期：" + "；".join(r["stale"]))
            elif r["starved"]:
                rospy.logwarn_throttle(2.0, "没有可执行的动作，等待推理")
            if r["step"] is not None:
                self._publish(r["step"])
            rate.sleep()

    def _run_sync(self):
        rospy = self.rospy
        # 同步推理常超过两个动作周期。Rate 会追赶旧时钟，导致连续发布。
        # 每次从本次发布完成后重新计时，慢请求、慢日志和重试均不抵扣等待。
        period = 1.0 / self.args.action_hz
        steps, i = [], 0
        while not rospy.is_shutdown():
            if i >= len(steps):
                imgs, arm, hand, ages = self._snapshot()
                stale = self.core.check_fresh(ages)
                if stale:
                    self.healthy_until = 0.0
                    rospy.logwarn_throttle(2.0, "观测不全或过期：" + "；".join(stale))
                    time.sleep(period)
                    continue
                try:
                    out = self.core.request({t: v[1] for t, v in imgs.items()}, arm[1], hand[1])
                except (PolicyError, M.MappingError) as e:
                    self.healthy_until = 0.0
                    rospy.logerr_throttle(2.0, "推理失败：%s" % e)
                    time.sleep(period)
                    continue
                steps, i = out["steps"], 0
                self.healthy_until = time.time() + self.args.healthy_s
                self._record(out, ages)
            if rospy.is_shutdown():
                return
            if time.time() >= self.healthy_until:
                # 如进程被挂起，丢弃过期动作段，从新观测重新开始。
                steps = []
                self.healthy_until = 0.0
                continue
            self._publish(steps[i])
            i += 1
            time.sleep(period)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True, help="profiles/*.json，必须与推理服务加载的相同")
    ap.add_argument("--task", default=None, help="可省略；给出时必须与 profile 的任务描述一致")
    ap.add_argument("--policy-host", default="127.0.0.1")
    ap.add_argument("--policy-port", type=int, default=5555)
    ap.add_argument("--policy-timeout-ms", type=int, default=3000)
    ap.add_argument("--policy-wait-s", type=float, default=30.0)
    ap.add_argument("--action-hz", type=float, default=5.0,
                    help="逐步发布指令的频率。训练数据是 15 Hz；首次上机按计划书降到 5")
    ap.add_argument("--execution-horizon", type=int, default=4, help="每个 16 步动作块执行几步后重新推理")
    ap.add_argument("--async-inference", action="store_true",
                    help="边执行边推理，新动作块跳过推理期间已执行的步数。默认关闭：执行完一段再停下等推理")
    ap.add_argument("--arm-bias", default=None,
                    help="make_arm_bias.py 生成的 JSON；从预测手臂目标中减去训练数据的固定偏差。默认不扣")
    ap.add_argument("--max-obs-age", type=float, default=0.5, help="观测超过这么久未更新就不推理（秒）")
    ap.add_argument("--healthy-s", type=float, default=2.0, help="一次成功推理后心跳保持多久（秒）")
    ap.add_argument("--log", default=None, help="每次推理追加一行 JSON")
    args = ap.parse_args()
    if not np.isfinite(args.action_hz) or args.action_hz <= 0:
        ap.error("--action-hz 必须是有限正数")
    UpperNode(args).run()


if __name__ == "__main__":
    main()
