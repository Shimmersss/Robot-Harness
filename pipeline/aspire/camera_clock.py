"""通过同机 ROS 节点的只读 getPid 响应测时。不会设置系统时间或相机参数。"""

import math
import threading
import time


class CameraClock:
    """从上位机 HTTP Date 跨秒前后两次读数得到钟差区间。"""

    def __init__(self):
        self.ready = threading.Event()
        self.hints = []
        self.estimate = None
        self.observations = []
        self.failure = "等待测钟"

    @staticmethod
    def bracket(before, after):
        # 远端在请求发出和返回之间的某时生成整秒 Date，差一秒才有交界。
        a, b, first = before
        c, d, second = after
        low, high = second - d, first + 1 - a
        if not (a <= b <= c <= d and second == first + 1 and 0 < high - low <= 0.020):
            return None
        return ((low + high) / 2, (high - low) / 2)

    def measure(self, ros):
        import email.utils
        import urllib.parse
        import xmlrpc.client

        import rosgraph

        class Transport(xmlrpc.client.Transport):
            def make_connection(self, host):
                conn = super().make_connection(host)
                conn.timeout = 0.25
                return conn

            def parse_response(self, response):
                self.date = email.utils.parsedate_to_datetime(
                    response.getheader("Date")
                ).timestamp()
                return super().parse_response(response)

        master = rosgraph.Master(ros.get_name())
        uri = master.lookupNode("/control_center_sensor_preview")
        host = urllib.parse.urlparse(uri).hostname
        camera_nodes = (
            "/head_camera/camera",
            "/left_wrist_camera/realsense2_camera_manager",
            "/right_wrist_camera/realsense2_camera_manager",
        )
        peers = []
        for node in camera_nodes:
            try:
                if (
                    host
                    and urllib.parse.urlparse(master.lookupNode(node)).hostname == host
                ):
                    peers.append(node)
            except rosgraph.MasterError:
                continue
        if not peers or ros.get_param("/use_sim_time", False):
            raise ValueError("相机时钟域未确认")

        # 驱动到达时间仅预测跨秒区间。最终解只依赖两条独立的 HTTP Date。
        hints = [v for t, v in self.hints if 0 <= time.monotonic() - t < 1.0]
        if not hints:
            raise ValueError("没有驱动时钟线索")
        # 最短的传输延迟最接近跨秒时刻，只用于安排查询。
        guess = max(hints)
        target = math.ceil(time.time() + guess + 0.04) - guess
        transport = Transport()
        last = None
        with xmlrpc.client.ServerProxy(uri, transport=transport) as server:
            for delay in (-0.040, -0.030, -0.020, -0.012, -0.005, 0.002, 0.009, 0.016):
                time.sleep(max(0.0, target + delay - time.time()))
                start = time.time()
                if server.getPid(ros.get_name())[0] != 1:
                    raise ValueError("测钟节点未响应")
                sample = (start, time.time(), transport.date)
                if last:
                    interval = self.bracket(last, sample)
                    if interval:
                        offset, half = interval
                        if abs(offset - guess) > 0.050:
                            raise ValueError("独立时钟与驱动时间不一致")
                        return (offset, half, time.monotonic(), sample[1], peers)
                last = sample
        raise ValueError("没有取得 20 ms 内的跨秒区间")

    def start(self, ros, repeat):
        def update():
            time.sleep(0.25)
            while not ros.is_shutdown():
                try:
                    reference = self.measure(ros)
                    offset, half, tick, wall, peers = reference
                    # 只保留三路驱动均与参考节点同机的跨秒测量。复用后台测钟，
                    # 不在控制循环中增加网络读写。记录值均为整数纳秒。
                    if repeat and len(peers) == 3:
                        self.observations.append(
                            {
                                "controller_ns": round(wall * 1e9),
                                "monotonic_ns": round(tick * 1e9),
                                "offset_ns": round(offset * 1e9),
                                "uncertainty_ns": round(half * 1e9),
                            }
                        )
                    self.estimate = reference
                    self.failure = ""
                except Exception as exc:  # noqa: BLE001 可选 ROS 接口只记录失败，绝不猜补偿。
                    self.failure = (
                        str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                    )
                finally:
                    self.ready.set()
                if not repeat:
                    break
                time.sleep(0.2 if self.failure else 1.5)

        threading.Thread(target=update, daemon=True).start()

    def read(self, now, tick, senders):
        value = self.estimate
        if value:
            offset, half, sampled, wall, peers = value
            age = tick - sampled
            if (
                0 <= age <= 5
                and abs(now - wall - age) <= 0.010
                and senders
                and all(n in peers for n in senders)
            ):
                return {
                    "source": "xmlrpc_date",
                    "offset_s": offset,
                    "uncertainty_s": half,
                    "sample_age_s": round(age, 4),
                }
        return {
            "source": "raw",
            "offset_s": 0.0,
            "uncertainty_s": 0.0,
            "reason": self.failure or "参考超时或时钟域发生变化",
        }
