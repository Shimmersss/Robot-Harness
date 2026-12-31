"""从归档图片和复算结果生成可缩放图表。"""
from base64 import b64decode
from hashlib import sha256
from html import escape
import re

from .analyze import BG, CELLS, check, read


INK = "#172f3a"
MUTED = "#415965"
EDGE = "#cedbdc"
TEAL = "#006d69"
RUST = "#b04922"
PALE = "#e3f1ed"
BLUE = "#375f92"
LIGHT = "#f0f4f5"
W = 880


class Chart:
    def __init__(self, h):
        self.h = h
        self.parts = []

    def label(self, x, y, message, size=16, color=INK, weight=500, align="middle"):
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
                          f'font-weight="{weight}" text-anchor="{align}">{escape(str(message))}</text>')

    def box(self, x, y, w, h, bg, radius=0):
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{bg}"/>')

    def circle(self, x, y, r, c):
        self.parts.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{c}"/>')

    def line(self, x1, y1, x2, y2, color=EDGE, width=1, dash=""):
        stroke = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(f'<path d="M{x1} {y1} L{x2} {y2}" fill="none" stroke="{color}" stroke-width="{width}"{stroke}/>')

    def path(self, pts, color, width=3.2, dash=""):
        d = " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)
        stroke = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="{width}" '
                          f'stroke-linejoin="round"{stroke}/>')

    def image(self, x, y, w, h, data):
        self.parts.append(f'<image x="{x}" y="{y}" width="{w}" height="{h}" href="data:image/png;base64,{data}"/>')

    def render(self):
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {self.h}" '
                'font-family="Arial, PingFang SC, Microsoft YaHei, sans-serif" aria-hidden="true">'
                + "".join(self.parts)+"</svg>")


def film(images, labels):
    n = len(labels)
    w = (W-(n-1)*10) / n
    h = w if n == 4 else w/2
    g = Chart(h+38)
    for i, (name, label) in enumerate(labels):
        x = i*(w + 10)
        g.image(x, 0, w, h, images[name])
        g.label(x+w/2, h+25, label, 17, INK, 600)
    return g.render()


def system():
    g = Chart(182)
    for x, w, h, detail in [(4, 200, "01　获取观测", "双 RGB · 状态 · 指令"),
                       (237, 192, "02　生成候选", "K 组 × 32 步 × 7 维"),
                       (462, 174, "03　执行前缀", "求均值 · 限幅 · h 步"),
                       (669, 206, "04　物理环境", "更新手臂与物体状态")]:
        g.box(x, 18, w, 86, PALE if x != 669 else LIGHT)
        g.line(x, 16, x+w, 16, TEAL if x != 669 else BLUE, 3)
        g.label(x+w/2, 50, h, 19, TEAL if x != 669 else BLUE, 650)
        g.label(x+w/2, 80, detail, 16)
        if x != 669:
            j = x+w
            g.line(j+5, 60, j+26, 60, MUTED, 2)
            g.path([(j+19, 53), (j+26, 60), (j+19, 67)], MUTED, 2)
    g.path([(771, 107), (771, 144), (104, 144), (104, 108)], TEAL, 2)
    g.path([(97, 116), (104, 108), (111, 116)], TEAL, 2)
    g.box(246, 125, 385, 38, "#ffffff")
    g.label(439, 150, "下一次观察由已执行动作和环境共同决定", 17, TEAL, 600)
    return g.render()


def history(data):
    g = Chart(174)
    for j, i in enumerate(BG):
        g.label(128+52*j, 20, i, 17, MUTED)
    for n, (name, h) in enumerate(data["history"].items()):
        y = 44+n*34
        g.box(0, y-15, W, 31, LIGHT if n % 2 == 0 else "#fff")
        g.label(32, y+6, name, 18, INK, 650)
        for j, v in enumerate(h["hit"]):
            x = 128+52*j
            if v:
                g.circle(x, y, 9, TEAL)
            else:
                g.line(x-6, y, x+6, y, "#879a9e", 1.8)
        g.label(850, y+6, f"{sum(h['hit'])}/14", 17, INK, 650)
    return g.render()


def grip(data):
    g = Chart(246)
    g.box(261, 38, 376, 164, LIGHT)
    for n in (0, 2, 4, 6, 8):
        y = 202-n*18.5
        g.line(60, y, 840, y)
        g.label(43, y+5, n, 16, MUTED)
    for i, label in enumerate(("由张开到合拢", "由合拢到张开")):
        g.box(451+i*213, 5, 16, 16, (TEAL, RUST)[i])
        g.label(479+i*213, 19, label, 17, INK, 550, "start")
    g.label(14, 21, "方向错误数 / 12", 17, MUTED, 550, "start")
    for j in range(8):
        x = 120+94*j
        g.label(x, 228, str(j-4).replace("-", "−") if j <= 4 else f"+{j-4}", 18, INK, 650 if j == 4 else 500)
        for i, row in enumerate(data["val"]["R4"]["sides"]):
            v = row[j]
            xx = x + (-16 if i == 0 else 16)
            g.box(xx-13, 202-18.5*v, 26, 18.5*v, (TEAL, RUST)[i])
            g.label(xx, 196-18.5*v, v, 15, (TEAL, RUST)[i], 650)
    g.label(865, 228, "步", 16, MUTED, 500, "end")
    return g.render()


def learning(data):
    g = Chart(183)
    def xx(step):
        return 88+(step-1200)*748/18800
    def yy(v):
        return 145-(v-.038)*8150
    for n in (.04, .045, .05):
        g.line(80, yy(n), 853, yy(n))
        g.label(67, yy(n)+6, f"{n:.3f}", 16, MUTED, 500, "end")
    curve = [(xx(t), yy(v)) for t, v in data["val"]["H"]["learning"] if t >= 1200]
    g.path(curve, TEAL, 3.3)
    for letter, step in zip("EFGH", (1200, 5000, 10000, 20000), strict=True):
        x = xx(step)
        y = yy(data["val"][letter]["error"])
        g.line(x, y, x, 150, MUTED, 1.2, "4 5")
        g.circle(x, y, 6, TEAL)
        g.label(x, y-11, letter, 17, TEAL, 650)
        g.label(x, 174, f"{step:,}", 17, MUTED)
    g.label(640, 27, "开环平移误差随更新步数的变化", 16, MUTED)
    return g.render()


def distance(data):
    g = Chart(288)
    def xx(t):
        return 68+(t-96)*(745/49)
    def yy(v):
        return 242-v*5.6
    g.box(xx(103.5), 48, 15*745/49, 194, "#f8eee2")
    for n in [0, 10, 20, 30]:
        g.line(65, yy(n), 844, yy(n))
        g.label(49, yy(n)+5, n, 16, MUTED, 500, "end")
    g.label(18, 26, "到篮心的水平距离 / cm", 17, MUTED, 550, "start")
    g.label(xx(111), 66, "Y 轴受阻", 16, RUST)
    for step in [96, 104, 112, 118, 128, 138, 145]:
        g.label(xx(step), 267, step, 17, INK)
    g.label(868, 267, "步", 16, MUTED, 500, "end")
    g.line(xx(138), 49, xx(138), 242, INK, 1.4, "5 5")
    g.label(xx(138), 44, "松爪", 17, INK, 600)
    for j, (key, color, label) in enumerate((("shift", TEAL, "未加阻力"), ("lag", RUST, "加阻力"))):
        rows = data["trajectories"][key]
        g.path([(xx(t), yy(v)) for t, v, _ in rows], color, 3.6, "10 6" if j else "")
        g.line(352+160*j, 19, 391+160*j, 19, color, 3.6, "10 6" if j else "")
        g.label(400+160*j, 25, label, 17, color, 650, "start")
        val = next(v for t, v, _ in rows if t == 138)
        g.circle(xx(138), yy(val), 6, color)
        g.label(xx(138)+47, yy(val)-10, f"{val:.1f}", 17, color, 650)
    return g.render()


def intervals(data):
    g = Chart(243)
    def xx(delta):
        return 207+(delta+20)*6.96
    for i in (-20, -10, 0, 10, 20, 30, 40, 50):
        g.line(xx(i), 32, xx(i), 210, INK if i == 0 else EDGE, 1.5 if i == 0 else 1)
        g.label(xx(i), 233, str(i).replace("-", "−"), 16, MUTED)
    g.label(18, 18, "配对条件", 16, MUTED, 500, "start")
    g.label(448, 18, "入篮率差 / 百分点", 16, MUTED)
    g.label(775, 18, "估计值及区间", 16, MUTED)
    for i, (p, label) in enumerate([("0-1", "R2　32 步 → 4 步"), ("2-3", "R4　32 步 → 4 步"),
                                    ("1-3", "4 步　R2 → R4"), ("3-4", "R4　4 组 → 12 组")]):
        rec = data["pairs"][p]["hit"]
        lo, hi = rec["interval"]
        e = rec["estimate"]
        color = RUST if e < 0 else TEAL
        y = 55+i*43
        g.label(12, y+6, label, 17, INK, 600, "start")
        g.line(xx(lo), y, xx(hi), y, color, 3)
        for x in (lo, hi):
            g.line(xx(x), y-7, xx(x), y+7, color, 2.2)
        g.circle(xx(e), y, 7, color)
        g.label(872, y+6, f"{e:+.1f}  [{lo:.1f}, {hi:.1f}]".replace("-", "−"), 16, color, 600, "end")
    return g.render()


def background(data):
    g = Chart(168)
    shades = ["#eff2f3", "#d6ece6", "#b6dcd3", "#86bfaf", "#4e9d8f", "#248075", "#00615b"]
    for i, bg in enumerate(BG):
        g.label(134+54*i, 22, bg, 17, MUTED)
    for i, (label, row) in enumerate([("K = 4", data["cells"][CELLS[3]]["hit"]["by_bg"]),
                                     ("K = 12", data["cells"][CELLS[4]]["hit"]["by_bg"]),
                                     ("净增", data["pairs"]["3-4"]["hit"]["by_bg"])]):
        y = 51+42*i
        g.label(13, y+6, label, 18, INK, 600, "start")
        for j, n in enumerate(row):
            x = 134+54*j
            if i < 2:
                g.box(x-25, y-18, 50, 36, shades[n])
                g.label(x, y+6, n, 18, INK if n < 4 else "#fff", 650)
            else:
                g.label(x, y+6, f"{n:+}".replace("-", "−"), 18, TEAL if n > 0 else RUST, 650)
    return g.render()


def cost(data):
    g = Chart(163)
    for i, name in enumerate(CELLS[2:]):
        y = i*48+27
        v = data["cells"][name]["time"]["blocks"]/84
        _, h, k = name.split("/")
        g.label(12, y+6, f"h = {h}，K = {k}", 18, INK, 550, "start")
        g.box(177, y-11, 614, 22, LIGHT)
        g.box(177, y-11, 614*v/250, 22, (BLUE, "#368f8a", TEAL)[i])
        g.label(856, y+6, f"{v:.1f}", 18, INK, 650, "end")
    g.label(177, 158, 0, 15, MUTED)
    g.label(791, 158, 250, 15, MUTED)
    return g.render()


def figures(out, data):
    metadata = read(out/"evidence.json")["frames"]
    images = re.findall(r'<img src="data:image/png;base64,([^"]+)"', (out/"index.html").read_text(encoding="utf-8"))
    bank = {sha256(b64decode(encoded)).hexdigest(): encoded for encoded in images}
    check(len(images) == 13, "原录像取帧不完整")
    frames = {k: bank[v["png_sha256"]] for k, v in metadata.items()}
    return {
        "sequence": film(frames, [("seq0", "0　定位目标"), ("seq65", "65　合拢夹爪"),
                                  ("seq105", "105　抓取抬升"), ("seq164", "164　送至篮边")]),
        "system": system(),
        "teacher": film(frames, [("aspoff", "关闭反馈　·　第 100 帧"), ("aspon", "开启反馈　·　第 100 帧")]),
        "history": history(data),
        "switch": grip(data),
        "learning": learning(data),
        "shock": film(frames, [("shift", "变化 40　·　5.0 厘米"), ("lag", "受阻 40　·　10.6 厘米")]),
        "distance": distance(data),
        "decision": film(frames, [("plan", "执行旧计划　·　抬高不足 0.1 厘米"), ("acted", "每 4 步重看　·　抬高 16.7 厘米")]),
        "intervals": intervals(data),
        "background": background(data),
        "contact": film(frames, [("hold", "立即保持　·　夹爪仍与盒子接触"), ("carry", "再执行 17 步并保持　·　已放开")]),
        "cost": cost(data),
    }
