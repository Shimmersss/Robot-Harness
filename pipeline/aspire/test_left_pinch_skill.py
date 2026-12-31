"""左手低桌抓取技能的测试：仿真整回合、异常撤离、大模型工具接入，以及用假 ROS 跑通下位机执行器。"""

import base64
import io
import json
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from pipeline.aspire import left_pinch_ssh
from pipeline.aspire.kuavo_box_env import KuavoBoxEnv, real_cases, scene_spec
from pipeline.aspire.left_pinch_sim import JOINT_ERRORS, SimPort, run_case
from pipeline.aspire.left_pinch_skill import (Block, LeftPinchSkill, MotionFault, PlanPort, SkillStop, Twin,
                                              execute_left_pinch, plan_left_pinch)
from pipeline.aspire.paired_v3 import HAND_XML, ROBOT_XML
from pipeline.aspire.real_code_policy import PINCH_TO_BOX_DOC, GuardedPolicyCompiler, PolicySafetyError, compile_policy_code

SCENE = scene_spec({"profile": "left_760"}).profile
PLANE, BOX = SCENE["table"]["plane_in_base"], SCENE["box"]["center_xy_base_m"]
BLOCK = SCENE["real_grasps"]["items"][0]["block_center_base_m"]
CODE = "def run_policy(robot, scene):\n    robot.pinch_to_box('orange', {block}, {box})\n"
HAS_MODEL = ROBOT_XML.exists() and HAND_XML.exists()


def break_lift(twin):
    """第一次求解提起动作时失败，此时手还没有离开抓取高度。"""
    solve = twin.solve

    def broken(point, yaw, seed, free):
        if skill[0].stage == "提起" and not broken.done:
            broken.done = True
            raise SkillStop("模拟够不到")
        return solve(point, yaw, seed, free)

    broken.done, skill = False, []
    twin.solve = broken
    return skill


def compiler(plane=PLANE):
    robot = object.__new__(GuardedPolicyCompiler)
    robot.table_plane, robot.skill_program, robot.steps, robot.logs = plane, None, [], []
    return robot


def compiled(code, plane=PLANE):
    return compile_policy_code(code, compiler(plane), {})


@unittest.skipUnless(HAS_MODEL, "缺少机器人模型")
class PolicyToolTest(unittest.TestCase):
    def test_model_code_becomes_an_executable_plan(self):
        plan = compiled(CODE.format(block=BLOCK, box=BOX))
        self.assertEqual(plan["program_type"], "left_pinch_v1")
        self.assertEqual(plan["arms_used"], ["left"])
        self.assertEqual(plan["steps"][-1]["tag"], "rest")
        json.dumps(plan)
        self.assertIn("pinch_to_box", PINCH_TO_BOX_DOC["call"])

    def test_rejects_unsafe_calls_before_anything_moves(self):
        call = CODE.format(block=BLOCK, box=BOX)
        cases = {
            "低桌工位": (call, None),
            "只能调用一次": (call + "    robot.pinch_to_box('orange', [0.5, 0.3], [0.6, 0])\n", PLANE),
            "超出左手低桌抓取范围": (CODE.format(block=[0.5, -0.2], box=BOX), PLANE),
            "够不到|碰撞": (CODE.format(block=BLOCK, box=[0.75, -0.30]), PLANE),
            "颜色": (call.replace("orange", "blue"), PLANE),
            "不能和其他运动": (call + "    robot.wait(1)\n", PLANE),
        }
        for reason, (code, plane) in cases.items():
            with self.subTest(reason), self.assertRaisesRegex(PolicySafetyError, reason):
                compiled(code, plane)

    def test_plan_follows_a_changed_standing_position(self):
        plane = list(PLANE)
        plane[3] -= 0.015  # 桌面在机身坐标里高了 15 mm
        slide = [next(s for s in plan_left_pinch("orange", BLOCK, BOX, p)["steps"] if s["tag"] == "slide")["q"]
                 for p in (PLANE, plane)]
        twin = Twin(PLANE, BLOCK, BOX)
        self.addCleanup(twin.close)
        rise = twin.pinch(slide[1])[2] - twin.pinch(slide[0])[2]
        self.assertAlmostEqual(rise, 0.015, delta=0.002)


@unittest.skipUnless(HAS_MODEL, "缺少机器人模型")
class SimulatedGraspTest(unittest.TestCase):
    def test_wrist_camera_corrects_height_and_head_errors(self):
        result = run_case(real_cases()[2], joint_error="high", head_error_m=(0.008, -0.008))
        self.assertTrue(result["report"]["ok"], result["report"]["error"])
        self.assertTrue(result["success"])
        self.assertEqual(result["evaluation"]["table_collision_steps"], 0)
        self.assertGreater(result["report"]["views"][0]["above_nominal_mm"], 15)

    def port(self):
        env = KuavoBoxEnv(ROBOT_XML, HAND_XML, real_cases()[0], real_dynamics=True)
        self.addCleanup(env.close)
        return SimPort(env, JOINT_ERRORS["median"])

    def assert_home(self, port):
        q = port.env.data.qpos[port.env.arm_qpos["left"]]
        np.testing.assert_allclose(q, port.rest, atol=0.03)

    def test_wrong_colour_stops_above_the_table_and_returns(self):
        port = self.port()
        report = execute_left_pinch(plan_left_pinch("yellow", BLOCK, BOX, PLANE), port)
        self.assertFalse(report["ok"])
        self.assertIn("看不到方块", report["error"])
        self.assertEqual(port.env.table_collision_steps, 0)
        self.assert_home(port)

    def test_empty_hand_is_noticed_and_the_arm_returns(self):
        port = self.port()
        original = port.hand

        def hand(levels, **options):
            if levels[2] == 30:  # 合拢前方块被人拿走
                joint = port.env.model.body("foam_block").jntadr[0]
                port.env.data.qpos[port.env.model.jnt_qposadr[joint]] += 1.0
            return original(levels, **options)

        port.hand = hand
        report = execute_left_pinch(plan_left_pinch("orange", BLOCK, BOX, PLANE), port)
        self.assertIn("没有受阻", report["error"])
        self.assertEqual(port.env.table_collision_steps, 0)
        self.assert_home(port)


    def test_failed_lift_does_not_press_into_the_table(self):
        port, twin = self.port(), Twin(PLANE, BLOCK, BOX)
        self.addCleanup(twin.close)
        holder = break_lift(twin)
        holder.append(LeftPinchSkill(twin, port, "orange", BLOCK, BOX))
        report = holder[0].run()
        self.assertIn("模拟够不到", report["error"])
        self.assertEqual(port.env.table_collision_steps, 0)
        self.assert_home(port)


class ScriptedPort(PlanPort):
    """在预演接口上插入故障。"""

    def __init__(self, twin, fail):
        super().__init__(twin, Block(np.r_[twin.table_xy(BLOCK), twin.half_height], 0.0, np.array([48.6, 48.6])))
        self.fail, self.stop_after, self.stopped = fail, None, False

    def look(self, name):
        if self.fail == name:
            raise SkillStop("模拟的观察失败")
        seen = super().look(name)
        if self.fail == "sagged" and name in ("lifted", "before_put_down"):
            if name == "lifted":
                raise SkillStop("模拟的观察失败")
            seen.joints = self.grasped  # 指令已提起，实测还在抓取高度
        if name == "closed":
            self.grasped = self.q.copy()
        self.stopped = self.stopped or name == self.stop_after
        return seen

    def hand(self, levels, **options):
        if self.fail == "stuck" and levels == [0, 100, 0, 0, 0, 0]:
            raise MotionFault("手指未到位")
        return super().hand(levels, **options)

    def move(self, name, joints, speed, **options):
        if self.fail == name:
            raise SkillStop("模拟的检查失败")
        super().move(name, joints, speed, **options)

    def stop_requested(self):
        return self.fail == "stop" or self.stopped


@unittest.skipUnless(HAS_MODEL, "缺少机器人模型")
class FailureTest(unittest.TestCase):
    def run_with(self, fail):
        twin = Twin(PLANE, BLOCK, BOX)
        self.addCleanup(twin.close)
        port = ScriptedPort(twin, fail)
        plan = {"skill": {"color": "orange", "block_xy": BLOCK[:2], "box_xy": BOX, "plane_in_base": PLANE}}
        return port, lambda: execute_left_pinch(plan, port)

    def test_never_returns_while_the_hand_may_hold_the_block(self):
        for fail in ("carry_0.50", "stuck"):
            port, run = self.run_with(fail)
            with self.subTest(fail), self.assertRaises(MotionFault):
                run()
            self.assertNotIn("rest", [s["tag"] for s in port.steps])

    def test_stop_request_returns_before_touching(self):
        port, run = self.run_with("stop")
        self.assertIn("停止请求", run()["error"])
        tags = [s["tag"] for s in port.steps]
        self.assertNotIn("slide", tags)
        self.assertEqual(tags[-1], "rest")

    def test_stop_is_honoured_until_the_hand_starts_closing(self):
        for name in ("hover", "near", "low", "slide"):
            port, run = self.run_with(None)
            port.stop_after = name
            with self.subTest(name):
                self.assertIn("停止请求", run()["error"])
                self.assertLess(max(s["fingers"][2] for s in port.steps if s["type"] == "hand"), 30)
                self.assertEqual("slide" in [s["tag"] for s in port.steps], name == "slide")
                self.assertEqual(port.steps[-1]["tag"], "rest")

    def test_stop_after_closing_finishes_the_current_block(self):
        port, run = self.run_with(None)
        port.stop_after = "closed"
        self.assertTrue(run()["ok"])

    def test_failed_lift_opens_without_going_down(self):
        twin = Twin(PLANE, BLOCK, BOX)
        self.addCleanup(twin.close)
        port, holder = ScriptedPort(twin, None), break_lift(twin)
        holder.append(LeftPinchSkill(twin, port, "orange", BLOCK, BOX))
        self.assertIn("模拟够不到", holder[0].run()["error"])
        tags = [s["tag"] for s in port.steps]
        self.assertNotIn("put_down", tags)
        self.assertEqual(tags[-1], "rest")
        height = {s["tag"]: twin.pinch(s["q"])[2] for s in port.steps if s["type"] == "move"}
        self.assertGreater(height["back"], height["slide"] + 0.01)
        self.assertGreater(height["rise"], height["back"])

    def test_block_is_put_back_at_the_grasp_height_after_a_failed_check(self):
        port, run = self.run_with("lifted")
        self.assertIn("观察失败", run()["error"])
        height = {s["tag"]: port.twin.pinch(s["q"])[2] for s in port.steps if s["type"] == "move"}
        self.assertAlmostEqual(height["put_down"], height["slide"] + 0.003, delta=0.002)
        self.assertEqual(port.steps[-1]["tag"], "rest")

    def test_stays_put_when_the_measured_lift_is_wrong(self):
        port, run = self.run_with("sagged")
        with self.assertRaisesRegex(MotionFault, "实测提起"):
            run()
        self.assertEqual([s["tag"] for s in port.steps if s["type"] == "move"][-1], "lift")


@unittest.skipUnless(HAS_MODEL, "缺少机器人模型")
class HarnessLoopTest(unittest.TestCase):
    """大模型一轮决策到执行的整条路。相机测桌高用固定值代替，模型和真机都是替身。"""

    def loop(self, arm):
        from pipeline.aspire import real_code_policy
        from pipeline.aspire.kuavo_real_aspire import KuavoKinematicsSolver
        from pipeline.aspire.test_real_agent_loop import FakeRealBackend, _make_fake_table_rgbd

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        _make_fake_table_rgbd(root, cam_cal_path=root / "cam.json")
        backend, prompts = FakeRealBackend(root / "cam.json"), []

        def execute(plan, out_dir):
            backend.exec_calls.append(plan)
            return {"ok": False, "stage": "接近", "error": "接近：腕部相机看不到方块", "views": [], "hand_events": []}

        def model(payload, _images):
            prompts.append(json.loads(json.dumps(payload)))
            if payload["round"] == 2 or arm == "right":
                return {"action": "done", "stop_reason": "测试结束"}
            return {"action": "run_code", "policy_code": CODE.format(block=BLOCK, box=BOX)}

        backend.execute_grasp_plan = execute
        table = (-0.03, {"live_measured": True, "table_z_m": -0.048, "base_plane": PLANE})
        with mock.patch.object(real_code_policy, "planning_table", return_value=table):
            summary = real_code_policy.run_code_as_policies_loop(
                backend, KuavoKinematicsSolver(ROBOT_XML, HAND_XML), task_prompt="把橙色方块放进纸盒", run_dir=root / "run",
                camera_cal_path=root / "cam.json", hand_cal_path=root / "hand.json", memory_path=root / "memory.json",
                max_rounds=2, arm_preference=arm, model_fn=model)
        return backend, prompts, summary

    def test_model_sees_the_skill_and_the_reason_it_failed(self):
        backend, prompts, summary = self.loop("auto")
        self.assertIn("pinch_to_box", prompts[0]["scene_context"]["skills"])
        self.assertEqual([p["program_type"] for p in backend.exec_calls], ["left_pinch_v1"])
        self.assertIn("看不到方块", prompts[1]["previous_rounds"][0]["skill_report"]["error"])
        self.assertEqual(summary["status"], "done_verified_by_model")

    def test_skill_is_hidden_when_the_right_arm_is_requested(self):
        _, prompts, _ = self.loop("right")
        self.assertNotIn("skills", prompts[0]["scene_context"])


FAKE_ROS = {
    "rospy.py": '''
        import json, os, threading, time
        SPEED = float(os.environ["FAKE_SPEED"])
        class Bag:
            def __init__(self, **k): self.__dict__.update(k)
        class Time:
            now = staticmethod(lambda: 0)
        START = json.loads(os.environ.get("FAKE_START", "[0, 0, 0, 0, 0, 0, 0]")) + [0.0] * 7
        arm, goal, hand, handlers = list(START), list(START), [0.0] * 12, {}
        def init_node(*a, **k): threading.Thread(target=world, daemon=True).start()
        class Subscriber:
            def __init__(self, topic, kind, callback, **k):
                self.topic, handlers[topic] = topic, callback
                self.note("+")
            def unregister(self):
                handlers.pop(self.topic)
                self.note("-")
            def note(self, sign):
                with open(os.environ["FAKE_IMAGE"] + ".subs", "a") as log: log.write(sign + self.topic + "\\n")
        def wait_for_service(*a): pass
        def ServiceProxy(*a): return lambda control_mode: Bag(result=True)
        class Publisher:
            def __init__(self, topic, *a, **k): self.topic = topic
            def publish(self, m):
                import math
                if "arm_traj" in self.topic: goal[:] = [math.radians(v) for v in m.position]
                else: hand[:] = m.left_hand_position + m.right_hand_position
                with open(os.environ["FAKE_IMAGE"] + ".log", "a") as log: log.write("%s %s\\n" % (goal[0], hand[8]))
        def world():
            image = json.load(open(os.environ["FAKE_IMAGE"]))
            import base64
            jpg, depth = Bag(data=base64.b64decode(image["jpg"])), base64.b64decode(image["depth"])
            while True:
                stuck = os.environ.get("FAKE_STUCK") and max(abs(v) for v in arm) > 0.3
                if not stuck:
                    arm[:] = [a + 0.15 * (g - a) for a, g in zip(arm, goal)]
                send = {
                    "/sensors_data_raw": Bag(joint_data=Bag(joint_q=[0.0] * 12 + arm + [0.0] * 2)),
                    "/sensor_data_motor/motor_error_code": Bag(data=[0.0] * 28),
                    "/state_estimate/estimate/is_stance": Bag(data=1.0),
                    "/dexhand/state": Bag(position=[0.0] * 6 + [min(v, 48) for v in hand[6:]] if max(hand[8:]) > 50 else list(hand)),
                    "/head_camera/color/image_raw/compressed": jpg,
                    "/right_wrist_camera/color/image_raw/compressed": jpg,
                    "/right_wrist_camera/depth/image_rect_raw": Bag(data=depth, height=48, width=64, encoding="16UC1"),
                    "/right_wrist_camera/depth/camera_info": Bag(K=[40, 0, 32, 0, 40, 24, 0, 0, 1], height=48, width=64),
                }
                for topic, message in send.items():
                    callback = handlers.get(topic)
                    if callback: callback(message)
                time.sleep(0.02 / SPEED)
        ''',
    "fast_time.py": '''
        import os, time
        SPEED = float(os.environ["FAKE_SPEED"])
        monotonic = lambda: time.monotonic() * SPEED
        sleep = lambda s: time.sleep(s / SPEED)
        ''',
    "kuavo_msgs/msg.py": "from fake import *", "kuavo_msgs/srv.py": "from fake import *",
    "sensor_msgs/msg.py": "from fake import *", "std_msgs/msg.py": "from fake import *",
    "fake.py": '''
        class M:
            def __init__(self): self.header = type("H", (), {})()
        robotHandPosition = sensorsData = changeArmCtrlMode = CameraInfo = CompressedImage = M
        Image = JointState = Float64 = Float64MultiArray = M
        ''',
}


class RobotServerTest(unittest.TestCase):
    """假 ROS 里手臂按一阶滞后跟随指令，执行器源码只把时钟换成加速的。"""

    def connect(self, speed=8, stuck=False, start=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for name, text in FAKE_ROS.items():
            path = root / "ros" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text))
        raw = io.BytesIO()
        Image.new("RGB", (64, 48), (90, 90, 90)).save(raw, "JPEG")
        self.depth = np.arange(48 * 64, dtype="<u2").reshape(48, 64)
        (root / "image.json").write_text(json.dumps({
            "jpg": base64.b64encode(raw.getvalue()).decode(), "depth": base64.b64encode(self.depth.tobytes()).decode()}))
        server = root / "server.py"
        server.write_text(left_pinch_ssh.SERVER.read_text(encoding="utf-8").replace("import time\n", "import fast_time as time\n"),
                          encoding="utf-8")
        setup = (f"export PYTHONPATH={root}/ros FAKE_IMAGE={root}/image.json FAKE_SPEED={speed}"
                 + (" FAKE_STUCK=1" if stuck else "") + (f" FAKE_START='{json.dumps(start)}'" if start else ""))
        with mock.patch.object(left_pinch_ssh, "SERVER", server):
            port = left_pinch_ssh.SshPort(["bash", "-c"], setup, root / "out")
        self.addCleanup(port.close)
        return port

    def test_pictures_and_feedback_survive_the_trip(self):
        port = self.connect()
        port.begin()
        self.assertEqual(port.hand([5, 100, 15, 15, 15, 15], must=6), [5, 100, 15, 15, 15, 15])
        look = port.look("hover")
        np.testing.assert_allclose(look.depth_m, self.depth * 0.001)
        self.assertEqual(look.rgb.shape, (48, 64, 3))
        self.assertEqual(port.snaps()["step_frames"][0]["tag"], "hover")
        port.finish()

    def test_depth_is_only_received_while_looking(self):
        port = self.connect()
        log = port.out.parent / "image.json.subs"
        depth = lambda: [line[0] for line in log.read_text().split() if "/depth/image" in line]  # noqa: E731
        port.begin()
        self.assertEqual(depth(), ["+", "-"])
        port.look("hover")
        port.look("again")
        self.assertEqual(depth(), ["+", "-"] * 3)
        port.finish()

    def test_fault_holds_position_and_refuses_more_commands(self):
        port = self.connect(stuck=True)
        port.begin()
        options = dict(tol=0.05, limit=[0.12] * 7, trim=False, wait=1.0)
        with self.assertRaisesRegex(MotionFault, "跟踪误差超限"):
            port.move("far", [1.0, 0, 0, 0, 0, 0, 0], 0.15, **options)
        with self.assertRaisesRegex(MotionFault, "跟踪误差超限"):
            port.move("back", [0.0] * 7, 0.15, **options)

    def test_lost_connection_stops_a_motion_halfway(self):
        arm = dict(op="arm", name="x", q=[0.4, 0, 0, 0, 0, 0, 0], speed=0.1, tol=0.05, limit=[0.12] * 7, trim=False, wait=1.0)
        hand = dict(op="hand", levels=[80] * 6, rate=20, wait=1.0)
        for command, column, begun, most in ((arm, 0, 0.05, 0.25), (hand, 1, 10, 50)):
            for ending in ("close", "garbage"):
                with self.subTest(command["op"], ending=ending):
                    port = self.connect(speed=4)
                    port.begin()
                    log = port.out.parent / "image.json.log"

                    def sent():
                        return float(log.read_text().splitlines()[-1].split()[column])

                    pipe = port.process.stdin
                    pipe.write(json.dumps(command).encode() + b"\n")
                    pipe.flush()
                    until = time.monotonic() + 10
                    while sent() < begun and time.monotonic() < until:
                        time.sleep(0.005)
                    self.assertGreaterEqual(sent(), begun)
                    if ending == "close":
                        pipe.close()
                    else:
                        pipe.write(b"{broken\n")
                        pipe.flush()
                    port.process.wait(10)
                    self.assertLess(sent(), most)

    @unittest.skipUnless(HAS_MODEL, "缺少机器人模型")
    def test_whole_skill_runs_through_the_robot_server(self):
        start = [0.155, 0.01, -0.025, -0.418, 0.001, 0.002, -0.002]  # 真机站立时的实测读数
        port = self.connect(speed=20, start=start)
        np.testing.assert_allclose(port.start, start)
        twin = Twin(PLANE, BLOCK, BOX)
        self.addCleanup(twin.close)
        helper = ScriptedPort(twin, None)
        look = port.look

        def see(name):  # 画面照常走一遍传输，方块位置由几何给出
            seen = look(name)
            helper.q, helper.hand_level = seen.joints, port.levels
            seen.block = helper.look(name).block
            return seen

        port.look = see
        report = execute_left_pinch(plan_left_pinch("orange", BLOCK, BOX, PLANE), port)
        self.assertTrue(report["ok"], report["error"])
        self.assertGreater(len(port.shots), 8)
        np.testing.assert_allclose(port.goal, start)


if __name__ == "__main__":
    unittest.main()
