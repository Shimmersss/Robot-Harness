"""用假的 ROS 环境运行两个下位机执行器，检查手臂和手指指令是否连续。不需要 ROS 或机器人。"""

import ast
import json
from pathlib import Path
import subprocess
import sys
import unittest

SOURCE = Path(__file__).with_name("real_robot_runner.py")

# 假机器人：手臂立即跟上指令，rate.sleep 推进假时钟。os._exit 前输出全部发布记录。
HARNESS = r'''
import json, math, os, sys, time, types
now = [1000.0]
time.time = time.monotonic = lambda: now[0]
log, subs = [], {}
NS = types.SimpleNamespace
joints = [0.0] * 28

def tick(dt):
    now[0] += dt
    for topic, cb in subs.items():
        if topic == "/sensors_data_raw":
            cb(NS(joint_data=NS(joint_q=list(joints), joint_torque=[0.0] * 28)))
        elif topic.endswith("motor_error_code"):
            cb(NS(data=[0.0] * 28))
        elif topic == "/dexhand/state":
            cb(NS(position=[0.0] * 12))
time.sleep = tick

class Publisher:
    def __init__(self, topic, *a, **k): self.topic = topic
    def publish(self, msg):
        if self.topic == "/kuavo_arm_traj":
            joints[12:26] = [math.radians(v) for v in msg.position]
            log.append([now[0], "arm", list(msg.position)])
        else:
            log.append([now[0], "hand", list(msg.left_hand_position), list(msg.right_hand_position)])

class Msg:
    def __init__(self): self.header = NS(stamp=None)

rospy = types.ModuleType("rospy")
rospy.init_node = rospy.wait_for_service = rospy.signal_shutdown = lambda *a, **k: None
rospy.is_shutdown = lambda: False
rospy.Subscriber = lambda topic, cls, cb, **k: subs.__setitem__(topic, cb)
rospy.Publisher = Publisher
rospy.Rate = lambda hz: NS(sleep=lambda: tick(1.0 / hz))
rospy.ServiceProxy = lambda *a, **k: (lambda control_mode: NS(result=True, message=""))
rospy.Time = NS(now=lambda: now[0])
sys.modules["rospy"] = rospy
for name, classes in {
    "kuavo_msgs.msg": ["robotHandPosition", "sensorsData"], "kuavo_msgs.srv": ["changeArmCtrlMode"],
    "sensor_msgs.msg": ["CompressedImage", "JointState"], "std_msgs.msg": ["Float64MultiArray"],
}.items():
    module = types.ModuleType(name)
    for c in classes: setattr(module, c, type(c, (Msg,), {}))
    sys.modules[name.split(".")[0]] = types.ModuleType(name.split(".")[0])
    sys.modules[name] = module

def finish(code):
    print("LOG " + json.dumps(log), flush=True)
    real_exit(code)
real_exit, os._exit = os._exit, finish
code = open(sys.argv[1]).read()
exec(compile(code, "remote", "exec"), {"__name__": "__main__"})
'''


def scripts(source: str) -> dict[str, str]:
    return {
        node.targets[0].id: node.value.value
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
    }


def run(script: str, plan: dict, folder: Path) -> tuple[dict, list]:
    path = folder / "remote.py"
    path.write_text(script, encoding="utf-8")
    done = subprocess.run([sys.executable, "-c", HARNESS, str(path)], input=json.dumps(plan),
                          capture_output=True, text=True, timeout=60)
    lines = done.stdout.splitlines()
    if done.returncode or not any(x.startswith("LOG ") for x in lines):
        raise AssertionError(done.stderr[-2000:])
    report = next(json.loads(x.split("__ASPIRE_JSON__", 1)[1]) for x in lines if "__ASPIRE_JSON__" in x)
    return report, next(json.loads(x[4:]) for x in lines if x.startswith("LOG "))


REACH = [-0.5, -0.2, 0.1, -1.6, 0.3, 0.0, 0.0]
PINCH = [100] * 6
PROGRAM = {"arms_used": ["right"], "steps": [
    {"type": "move", "arm": "right", "q": REACH, "tag": "reach", "speed_rad_s": 0.16},
    {"type": "hand", "arm": "right", "fingers": PINCH, "tag": "close"},
    {"type": "wait", "duration_s": 3.0},
    {"type": "move_both", "q_left": [-0.3, 0.1, 0, -0.8, 0, 0, 0], "q_right": [0.0] * 7, "tag": "both"},
    {"type": "hand_both", "fingers_left": [0] * 6, "fingers_right": [0] * 6, "tag": "open"},
    {"type": "move", "arm": "left", "q": [0.0] * 7, "tag": "rest"},
]}
PRIMITIVE = {"arm": "right", "keyframes": [
    ["rest", [0.0] * 7], ["pre_grasp", REACH], ["grasp", [-0.4, *REACH[1:]]],
    ["lift_post_grasp", REACH], ["drop_in_box", [-0.6, *REACH[1:]]], ["rest", [0.0] * 7],
]}


class ExecutorCommandTest(unittest.TestCase):
    def check(self, name, plan):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            report, log = run(scripts(SOURCE.read_text(encoding="utf-8"))[name], plan, Path(tmp))
        self.assertTrue(report["ok"], report.get("error"))
        arms = [x[0] for x in log if x[1] == "arm"]
        hands = [x[0] for x in log if x[1] == "hand"]
        self.assertGreater(arms[-1] - arms[0], 20)  # 确实跑过几段长动作
        self.assertEqual(arms, hands)  # 每拍两种指令都有
        self.assertLess(max(b - a for a, b in zip(hands, hands[1:])), 0.1)  # 导入时的匹配容差
        return log

    def test_l2_keeps_sending_hand_targets(self):
        log = self.check("REMOTE_EXECUTE_PROGRAM_SCRIPT", PROGRAM)
        # 物理右手走左路通道。闭合后到张开前，搬运途中始终是闭合目标。
        right = [x[2] for x in log if x[1] == "hand"]
        first = right.index(PINCH)
        last = len(right) - 1 - right[::-1].index(PINCH)
        self.assertTrue(all(h == PINCH for h in right[first:last + 1]))
        self.assertGreater((last - first) / 20, 10)
        self.assertTrue(all(x[3] == [0] * 6 for x in log if x[1] == "hand"))

    def test_l1_keeps_sending_hand_targets(self):
        log = self.check("REMOTE_EXECUTE_SCRIPT", PRIMITIVE)
        self.assertIn(PINCH, [x[2] for x in log if x[1] == "hand"])


if __name__ == "__main__":
    unittest.main()
