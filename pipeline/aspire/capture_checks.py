"""静态体检共用的 ROS 消息检查，兼容下位机 Python 3.8。"""

import inspect


def valid_depth(depth):
    """现有解码器只接受逐行连续的、小端的毫米深度。"""
    return (
        depth is not None
        and depth.encoding in ("16UC1", "mono16")
        and not depth.is_bigendian
        and depth.width > 0
        and depth.height > 0
        and depth.step == 2 * depth.width
        and len(depth.data) == depth.step * depth.height
    )


def sensor_summary(packets, timing):
    """只记录来自本次配对的有效量。缺项和无效项都不能当作零反馈。"""
    import math

    sd, err, dh = (packets.get(k) for k in ("joints", "errors", "hand"))
    rgb, dep = packets.get("head"), packets.get("depth")
    faults = []
    problems = []
    out = {
        "camera_timing": timing,
        "has_sensors": False,
        "has_error_code": False,
        "has_dexhand": False,
        "has_rgb": rgb is not None and len(rgb.data) > 0,
        "has_depth": valid_depth(dep),
        "motor_faults": faults,
        "sensor_errors": problems,
    }
    if dep is not None and not out["has_depth"]:
        problems.append("深度编码、字节序、行宽或数据长度不符，未计算桌高")
    if sd is not None:
        q = [float(v) for v in sd.joint_data.joint_q]
        out["n_joints"] = len(q)
        if len(q) < 26 or not all(math.isfinite(v) for v in q[12:28]):
            problems.append("手臂或头部关节反馈无效")
        else:
            out["has_sensors"] = True
            for name, values in (
                ("left_arm_q", q[12:19]),
                ("right_arm_q", q[19:26]),
                ("head_q", q[26:28]),
            ):
                out[name] = [round(v, 4) for v in values]
    if err is not None:
        codes = [float(v) for v in err.data]
        if not codes or not all(math.isfinite(v) for v in codes):
            problems.append("电机故障码为空或含无效值")
        else:
            out["has_error_code"] = True
            faults.extend((i, round(v)) for i, v in enumerate(codes) if abs(v) > 0.5)
    if dh is not None:
        pos = [float(x) for x in dh.position[:12]]
        if len(pos) != 12 or not all(0 <= x <= 100 for x in pos):
            problems.append("手指反馈不完整或不在 0–100 范围")
        else:
            out["dexhand_pos"] = [round(x, 1) for x in pos]
            out["has_dexhand"] = True
    out["ok"] = not faults and all(
        out[k] for k in ("has_sensors", "has_error_code", "has_rgb", "has_depth")
    )
    return out


DEPTH_CHECK_SOURCE = inspect.getsource(valid_depth) + "\n"
SENSOR_SOURCE = DEPTH_CHECK_SOURCE + inspect.getsource(sensor_summary) + "\n"
