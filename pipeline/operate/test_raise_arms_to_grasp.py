"""隔离检查举臂采集的故障处理，不加载 ROS，不连接设备。"""

import math
import sys
from types import SimpleNamespace as NS

import pytest

from pipeline.operate import raise_arms_to_grasp as guide

Q = [0.145, 0, 0, -0.387, 0, 0, 0] + [0.147, 0, 0, -0.386, 0, 0, 0]


def run(monkeypatch, fault="", dry=False):
    now = [123.0]
    history = []
    modes = []
    callbacks = {}
    publishers = []

    def sensors(values):
        callbacks["/sensors_data_raw"](
            NS(joint_data=NS(joint_q=[0] * 12 + values + [0, 0]))
        )

    def errors(values):
        callbacks["/sensor_data_motor/motor_error_code"](NS(data=values))

    def subscribe(topic, _kind, callback, **_):
        callbacks[topic] = callback
        if topic == "/sensors_data_raw":
            sensors(Q if fault != "short" else Q[:-1])
        else:
            errors([math.nan] * 28 if fault == "nan" else [0] * 28)

    def advertise(topic, _kind, **_):
        publishers.append(topic)
        assert topic == "/kuavo_arm_traj"
        return NS(
            publish=lambda msg: history.append(list(map(math.radians, msg.position)))
        )

    def pause():
        now[0] += 1 / guide.RATE_HZ
        q = history[-1].copy()
        if fault == "lag" and modes:
            q[10] += 0.2
        if fault == "fault" and modes:
            errors([4] + [0] * 27)
        if fault != "stale" or not modes:
            errors([0] * 28)
        sensors(q)

    def switch(control_mode):
        modes.append(control_mode)
        return NS(result=not (fault == "restore" and control_mode == 1))

    ros = NS(
        init_node=lambda *_a, **_k: None,
        is_shutdown=lambda: False,
        Subscriber=subscribe,
        Publisher=advertise,
        Time=NS(now=lambda: now[0]),
        Rate=lambda _: NS(sleep=pause),
        wait_for_service=lambda *_a, **_k: None,
        ServiceProxy=lambda *_: switch,
    )
    modules = {
        "rospy": ros,
        "kuavo_msgs.msg": NS(robotHandPosition=NS, sensorsData=NS),
        "kuavo_msgs.srv": NS(changeArmCtrlMode=NS),
        "sensor_msgs.msg": NS(JointState=lambda: NS(header=NS())),
        "std_msgs.msg": NS(Float64MultiArray=NS),
    }
    for key, v in modules.items():
        monkeypatch.setitem(sys.modules, key, v)
    monkeypatch.setattr(
        guide,
        "time",
        NS(monotonic=lambda: now[0], time=lambda: now[0], sleep=lambda _: None),
    )
    args = guide.parse_args(
        ["--arm", "right", "--pose", "high", "--keep-hand", "--hold-seconds", "0"]
    )
    args.dry_run = dry
    code = guide.run_ros_flow(args)
    return code, history, modes, publishers


def test_measurement_round_trip(monkeypatch):
    code, history, modes, _ = run(monkeypatch)
    assert code == 0 and modes == [2, 1]
    assert history[-1] == pytest.approx(Q)
    assert all(row[:7] == pytest.approx(Q[:7]) for row in history)
    assert min(row[10] for row in history) == pytest.approx(-2.4)
    assert max(row[10] for row in history) < -0.38


def test_preview_no_publishers(monkeypatch):
    assert run(monkeypatch, dry=True) == (0, [], [], [])


@pytest.mark.parametrize("fault", ["short", "nan"])
def test_invalid_blocks_before_control(monkeypatch, fault):
    assert run(monkeypatch, fault) == (1, [], [], [])


@pytest.mark.parametrize("fault", ["lag", "fault", "stale"])
def test_first_segment_failure_cannot_reach_lift(monkeypatch, fault, capsys):
    code, history, modes, _ = run(monkeypatch, fault)
    assert code == 1 and modes == [2]
    assert all(row[7] >= Q[7] - 1e-7 for row in history)
    captured = capsys.readouterr()
    assert "[READY]" not in captured.out and "[ABORT]" in captured.err


def test_unconfirmed_restore_cannot_be_success(monkeypatch, capsys):
    code, _, modes, _ = run(monkeypatch, "restore")
    assert code == 1 and modes == [2, 1]
    assert "[DONE]" not in capsys.readouterr().out
