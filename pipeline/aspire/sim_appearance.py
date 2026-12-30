"""仿真画面的随机外观：灯光、颜色、背景、桌上杂物和相机成像。只改画面，不改物理。

基准颜色照 2026-12-30 的真机画面取：白桌、灰墙、黑色机械手、银灰手臂，再向四周随机。
"""

import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image, ImageFilter
from scipy.spatial.transform import Rotation

_NOISE = np.random.default_rng(0).normal(size=(600, 700)).astype(np.float32)  # 每帧取不同的一块
VISUAL = {"contype": "0", "conaffinity": "0"}


def _text(values):
    return " ".join(f"{float(v):.5g}" for v in values)


def _gray(rng, low, high, tint=0.03):
    return np.clip(rng.uniform(low, high) + rng.uniform(-tint, tint, 3), 0, 1).tolist()


def _prop_color(rng):
    """避开红橙黄，否则指令里的方块会有歧义。"""
    while True:
        rgb = rng.uniform(0.05, 0.95, 3)
        if rgb[0] < rgb[2] + 0.15:
            return rgb.tolist()


def sample_look(rng) -> dict:
    """一回合的外观参数，全部可写进 JSON，便于复现。"""
    wood = rng.random() < 0.25
    table = (np.array([0.72, 0.55, 0.36]) * rng.uniform(0.7, 1.2)).tolist() if wood else _gray(rng, 0.45, 0.95)
    lights = [{"dir": [*rng.uniform(-0.7, 0.7, 2).tolist(), -1.0], "diffuse": _gray(rng, 0.15, 0.55),
               "shadow": bool(i == 0 and rng.random() < 0.7)} for i in range(int(rng.integers(1, 4)))]
    props = []
    for _ in range(int(rng.integers(0, 4))):  # 摆在抓取和搬运路线之外
        props.append({"xy": [float(rng.uniform(0.40, 0.80)), float(rng.uniform(-0.45, -0.28))],
                      "size": rng.uniform(0.015, 0.045, 3).tolist(), "round": bool(rng.random() < 0.5),
                      "rgb": _prop_color(rng)})
    mat = None
    if rng.random() < 0.3:  # 标定板之类的平面图案
        mat = {"xy": [float(rng.uniform(0.45, 0.62)), float(rng.uniform(0.15, 0.40))],
               "half": rng.uniform(0.08, 0.16, 2).tolist(), "yaw_deg": float(rng.uniform(-30, 30)),
               "cells": int(rng.integers(4, 12)), "dark": _gray(rng, 0.02, 0.35), "light": _gray(rng, 0.6, 1.0)}
    return {
        "table": table, "block": [float(rng.uniform(0.80, 1.0)), float(rng.uniform(0.27, 0.42)), float(rng.uniform(0.04, 0.16))],
        "box": (np.array([0.62, 0.46, 0.27]) * rng.uniform(0.7, 1.35)).clip(0, 1).tolist(),
        "red_wall": int(rng.integers(0, 4)) if rng.random() < 0.4 else -1,
        "arm": _gray(rng, 0.35, 0.75), "hand": _gray(rng, 0.03, 0.22), "leg": _gray(rng, 0.05, 0.4),
        "pad": bool(rng.random() < 0.3),
        "floor": _gray(rng, 0.25, 0.75), "floor_speckle": float(rng.uniform(0.0, 0.3)),
        "wall": _gray(rng, 0.4, 0.95), "wall_x_m": float(rng.uniform(1.1, 2.2)), "wall_y_m": float(rng.uniform(0.8, 1.8)),
        "ambient": float(rng.uniform(0.25, 0.5)), "headlight": float(rng.uniform(0.0, 0.25)),
        "lights": lights, "props": props, "mat": mat,
        "image": {cam: {"gain": float(rng.uniform(0.75, 1.3)), "gamma": float(rng.uniform(0.8, 1.25)),
                        "balance": rng.uniform(0.93, 1.07, 3).tolist(), "blur": float(rng.uniform(0.0, 0.9)),
                        "noise": float(rng.uniform(0.5, 3.5))} for cam in ("head_cam_h", "wrist_cam_l", "wrist_cam_r")},
    }


def apply_look(robot, look: dict, scene) -> None:
    """把外观写进 MJCF。新增的物体都不参与碰撞。"""
    world, asset = robot.find("worldbody"), robot.find("asset")
    rgba = lambda rgb: _text([*rgb, 1])

    visual = robot.find("visual")
    visual = ET.SubElement(robot, "visual") if visual is None else visual
    for old in visual.findall("headlight"):
        visual.remove(old)
    ET.SubElement(visual, "headlight", ambient=_text([look["ambient"]] * 3), diffuse=_text([look["headlight"]] * 3),
                  specular="0 0 0")
    for old in world.findall("light"):
        world.remove(old)
    for light in look["lights"]:
        ET.SubElement(world, "light", pos=_text(np.array([0.6, 0.0, 1.0]) - 2.0 * np.array(light["dir"])),
                      dir=_text(light["dir"]), directional="true", diffuse=_text(light["diffuse"]), specular="0.1 0.1 0.1",
                      castshadow=str(light["shadow"]).lower())

    for body in robot.find(".//body[@name='base_link']").iter("body"):
        name = body.get("name").lower()
        # 腕部连杆的外壳和手掌重叠，同色才不会闪烁。
        kind = "hand" if name in ("zarm_l7_link", "zarm_r7_link") else "arm" if name.startswith("zarm") else "leg" if name.startswith("leg") else (
            "hand" if name.startswith(("l_", "r_")) else "arm")
        for geom in body.findall("geom"):
            if (geom.get("name") or "").endswith("_contact"):
                geom.set("group", "3")  # 与外观网格重合，只画一层
            elif geom.get("group") != "3":
                geom.attrib.pop("material", None)
                geom.set("rgba", rgba(look[kind]))

    def geom(name):
        return world.find(f".//geom[@name='{name}']")

    geom("table").set("rgba", rgba(look["table"]))
    geom("foam_block").set("rgba", rgba(look["block"]))
    for i, wall in enumerate(("box_wall_near", "box_wall_far", "box_wall_left", "box_wall_right")):
        geom(wall).set("rgba", rgba([0.72, 0.16, 0.18] if i == look["red_wall"] else look["box"]))
    geom("box_floor").set("rgba", rgba(look["box"]))
    if not look["pad"]:
        world.remove(geom("box_paper_pad"))

    ET.SubElement(asset, "texture", name="look_floor", type="2d", builtin="flat", width="512", height="512",
                  rgb1=_text(look["floor"]), mark="random", markrgb=_text(1 - np.array(look["floor"])),
                  random=f"{look['floor_speckle']:.3f}")
    ET.SubElement(asset, "material", name="look_floor", texture="look_floor", texrepeat="4 4", specular="0")
    ET.SubElement(world, "geom", name="look_floor", type="plane", size="4 4 0.1", material="look_floor", **VISUAL)
    for name, pos, size in (("look_wall_x", (look["wall_x_m"], 0, 1.5), (0.02, 4, 1.5)),
                            ("look_wall_y", (0, look["wall_y_m"], 1.5), (4, 0.02, 1.5))):
        ET.SubElement(world, "geom", name=name, type="box", pos=_text(pos), size=_text(size), rgba=rgba(look["wall"]), **VISUAL)

    top = scene.table_height
    for i, item in enumerate(look["props"]):
        x, y = scene.world_xy(*item["xy"])
        size = item["size"]
        ET.SubElement(world, "geom", name=f"look_prop_{i}", type="cylinder" if item["round"] else "box",
                      pos=_text([x, y, top + size[1 if item["round"] else 2]]),
                      size=_text(size[:2] if item["round"] else size), rgba=rgba(item["rgb"]), **VISUAL)
    if look["mat"]:
        mat = look["mat"]
        x, y = scene.world_xy(*mat["xy"])
        quat = Rotation.from_euler("z", mat["yaw_deg"], degrees=True).as_quat(scalar_first=True)
        ET.SubElement(asset, "texture", name="look_mat", type="2d", builtin="checker", width="256", height="256",
                      rgb1=_text(mat["dark"]), rgb2=_text(mat["light"]))
        ET.SubElement(asset, "material", name="look_mat", texture="look_mat", texrepeat=_text([mat["cells"] / 2] * 2),
                      specular="0")
        ET.SubElement(world, "geom", name="look_mat", type="box", pos=_text([x, y, top + 0.0004]), quat=_text(quat),
                      size=_text([*mat["half"], 0.0004]), material="look_mat", **VISUAL)


def set_clip(model) -> None:
    """腕部相机离方块只有几厘米，近裁剪面要跟着缩小，阴影范围也收到桌面附近。"""
    model.vis.map.znear = 0.008 / model.stat.extent
    model.vis.map.shadowclip = 0.9 / model.stat.extent
    model.vis.quality.shadowsize = 2048


def hide_unseen(model) -> None:
    """头部和左腕相机拍不到右臂和腿，它们和头部外壳占了一多半面数，藏起来渲染更快。

    头部外壳在相机随机偏移后会露进画面，真机没有这种情况。藏掉后桌上也没有这些部件的影子。
    """
    for g in range(model.ngeom):
        if model.body(model.geom_bodyid[g]).name.startswith(("zarm_r", "r_", "leg_", "zhead")):
            model.geom_group[g] = 4


def camera_effects(rgb: np.ndarray, p: dict, rng) -> np.ndarray:
    """曝光、白平衡、伽马、轻微失焦和传感器噪声。"""
    level = np.arange(256) / 255.0
    table = np.concatenate([np.clip(level ** p["gamma"] * p["gain"] * b, 0, 1) * 255 for b in p["balance"]])
    image = Image.fromarray(rgb).point(table.astype(np.uint8).tolist())
    if p["blur"] > 0.3:
        image = image.filter(ImageFilter.GaussianBlur(p["blur"]))
    rows, cols = rng.integers(0, 256, 2)
    noise = np.rint(_NOISE[rows:rows + rgb.shape[0] // 2, cols:cols + rgb.shape[1] // 2] * p["noise"]).astype(np.int16)
    out = np.asarray(image, dtype=np.int16) + noise.repeat(2, 0).repeat(2, 1)[..., None]
    return np.clip(out, 0, 255, out=out).astype(np.uint8)
