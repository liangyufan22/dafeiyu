# -*- coding: utf-8 -*-
"""她自己画画：一句描述 → 一张她自己"拿笔画的"小画。

为什么是本地画，不是调生图接口：中转站那边只有文本模型（`/v1/models` 就一个
`deepseek-v4.1-flash`），没有 images/generations。所以这儿的思路是——

  先让她"想"一张画（模型出计划：什么背景、放哪些东西、写什么字），
  再让代码替她"拿笔"画出来（Pillow，蜡笔质感 + 手抖的线）。

好处是：不花钱、离线可用、每次都画得出来；模型挂了就退化成"关键词配景"，
她照样能画。跟 `meme.py`（一张字卡）不是一回事，这是"画一幅画"。
"""

from __future__ import annotations

import logging
import math
import random
import re
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

W, H = 768, 576
PAPER = (253, 246, 227)
INK = (76, 63, 54)

# 背景 → (天上颜色, 靠近地平线的颜色)
SKIES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "day": ((163, 213, 240), (246, 251, 250)),
    "sunset": ((250, 186, 148), (255, 238, 205)),
    "night": ((24, 30, 58), (58, 72, 116)),
    "sea": ((148, 204, 226), (227, 246, 245)),
    "rain": ((172, 187, 198), (228, 234, 238)),
    "snow": ((196, 213, 226), (245, 249, 252)),
}

# 能画的东西。顺序 = 从远到近的图层，画的时候按这个顺序铺。
KINDS = (
    "hill", "cloud", "sun", "moon", "stars",
    "sea", "sand", "house", "tree", "bird", "boat",
    "flower", "pumpkin", "fish", "cat", "bunny", "rice", "heart", "rain", "snow",
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

# 关键词 → 场景。命中就把这些元素塞进去（她不会画抽象概念，只会堆东西）。
KEYWORD_SCENES: tuple[tuple[tuple[str, ...], str, tuple[str, ...]], ...] = (
    (("海", "浪", "沙滩", "海边", "sea", "beach"), "sea", ("sand", "sea", "fish", "bird", "sun")),
    (("夜", "星", "月", "晚安", "睡", "night", "moon"), "night", ("moon", "stars", "hill")),
    (("雨", "下雨", "rain"), "rain", ("cloud", "rain", "house", "flower")),
    (("雪", "冬", "snow"), "snow", ("snow", "tree", "hill")),
    (("晚霞", "黄昏", "夕阳", "sunset"), "sunset", ("sun", "hill", "bird")),
    (("生日", "蛋糕", "祝福", "快乐"), "day", ("heart", "flower", "sun", "stars")),
    (("喜欢", "爱你", "心", "抱抱"), "sunset", ("heart", "heart", "flower", "sun")),
    (("森林", "树", "公园", "草地", "春天"), "day", ("tree", "flower", "hill", "sun")),
    (("家", "房子", "小屋", "house"), "day", ("house", "tree", "hill", "sun")),
    (("猫", "cat"), "day", ("cat", "flower", "sun")),
    (("兔", "bunny"), "day", ("bunny", "flower", "sun")),
    (("鱼", "鲸", "自画像"), "day", ("fish", "sea", "sun", "cloud")),
    (("船", "帆"), "sea", ("boat", "sea", "bird", "sun")),
    (("饭", "米饭", "白饭", "吃", "饿", "点心"), "day", ("rice", "sun", "cloud", "flower")),
    (("南瓜", "万圣", "万圣节", "南瓜灯", "halloween", "pumpkin"), "night",
     ("moon", "stars", "hill", "pumpkin", "pumpkin")),
)

DEFAULT_ELEMENTS = ("hill", "sun", "cloud", "flower", "fish")

# 每种东西"该长在哪儿"。不给坐标就按这个摆——不然太阳会掉进海里、鱼会飞在天上。
DEFAULT_POS: dict[str, tuple[float, float]] = {
    "sun": (0.80, 0.17), "moon": (0.78, 0.16), "stars": (0.5, 0.22), "cloud": (0.24, 0.19),
    "hill": (0.5, 0.72), "sea": (0.5, 0.62), "sand": (0.5, 0.88),
    "boat": (0.64, 0.70), "bird": (0.38, 0.17),
    "house": (0.30, 0.62), "tree": (0.74, 0.64), "flower": (0.16, 0.84),
    "pumpkin": (0.60, 0.80),
    "fish": (0.5, 0.74), "cat": (0.6, 0.66), "bunny": (0.42, 0.68),
    "rice": (0.52, 0.78), "heart": (0.5, 0.34), "rain": (0.5, 0.3), "snow": (0.5, 0.3),
}

PLAN_SYSTEM = """你是大肥鱼，一只圆滚滚的胖蓝鲸，正拿蜡笔给阿明画一张小画。
把"要画什么"拆成能画出来的东西，只输出 JSON：

{
  "background": "day|sunset|night|sea|rain|snow",
  "elements": [
    {"kind": "hill|cloud|sun|moon|stars|sea|sand|house|tree|bird|boat|flower|fish|cat|bunny|rice|heart|rain|snow",
     "x": 0.0-1.0, "y": 0.0-1.0, "size": 0.6-2.0}
  ],
  "text": "画上要写的一句话（可空）"
}

规矩：
- 最多 7 个元素，别堆满；x 越小越靠左，y 越小越靠上（地平线大约 0.72）
- 只能从 kind 列表里挑，不许编新的
- 背景要配得上内容：画星星月亮就 night，画海就 sea，画伤心/告白就 sunset
- text 不超过 12 个字，写"给阿明"这种小落款也行，不要写长句子
"""


# ---------------------------------------------------------------- 小工具

def _font(size: int):
    from PIL import ImageFont

    for path in (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/simsun.ttc",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _clamp(value: Any, low: float, high: float, default: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def _xy(el: dict[str, Any], default_x: float, default_y: float) -> tuple[int, int]:
    return int(_clamp(el.get("x"), 0.02, 0.98, default_x) * W), int(
        _clamp(el.get("y"), 0.02, 0.98, default_y) * H
    )


def _scale(el: dict[str, Any]) -> float:
    return _clamp(el.get("size", 1.0), 0.4, 2.2, 1.0)


def _wobbly(draw, points, rng, fill, width=3, amp=1.6) -> None:
    """把折线画得抖一点，像手画的。"""
    pts: list[tuple[float, float]] = []
    for index in range(len(points) - 1):
        x1, y1 = points[index]
        x2, y2 = points[index + 1]
        steps = max(2, int(math.hypot(x2 - x1, y2 - y1) / 14))
        for step in range(steps):
            t = step / steps
            pts.append((x1 + (x2 - x1) * t, y1 + (y2 - y1) * t))
    pts.append(tuple(points[-1]))
    shaken = [(x + rng.uniform(-amp, amp), y + rng.uniform(-amp, amp)) for x, y in pts]
    draw.line(shaken, fill=fill, width=max(1, int(round(width))), joint="curve")


def _blob(draw, box, fill, rng, amp=1.2) -> None:
    """抖抖的椭圆填充。"""
    x1, y1, x2, y2 = box
    pts = []
    steps = 22
    for i in range(steps):
        ang = 2 * math.pi * i / steps
        wob = 1 + rng.uniform(-0.03, 0.03)
        pts.append(
            (
                (x1 + x2) / 2 + (x2 - x1) / 2 * math.cos(ang) * wob + rng.uniform(-amp, amp),
                (y1 + y2) / 2 + (y2 - y1) / 2 * math.sin(ang) * wob + rng.uniform(-amp, amp),
            )
        )
    draw.polygon(pts, fill=fill)


def _poly(draw, pts, fill, rng, amp=1.0) -> None:
    draw.polygon([(x + rng.uniform(-amp, amp), y + rng.uniform(-amp, amp)) for x, y in pts], fill=fill)


# ---------------------------------------------------------------- 元素画法

def _draw_hill(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.5, 0.72)
    s = _scale(el)
    width = int(W * 1.15 * s)
    color = {
        "night": (36, 48, 72), "snow": (232, 240, 246), "rain": (126, 148, 134),
        "sunset": (150, 180, 138),
    }.get(ctx["bg"], (126, 176, 132))
    edge = (74, 92, 128) if ctx["bg"] == "night" else tuple(max(0, channel - 30) for channel in color)
    pts = [(x - width // 2, y)]
    for i in range(0, width + 1, max(8, width // 12)):
        pts.append((x - width // 2 + i, y - int(math.sin(math.pi * i / width) * H * 0.13 * s)))
    pts.append((x + width // 2, y))
    pts.append((x + width // 2, H))   # 一直铺到底，别留一条白
    pts.append((x - width // 2, H))
    _poly(draw, pts, color, rng)
    _wobbly(draw, pts[: len(pts) - 2], rng, edge, 3)


def _draw_cloud(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.3, 0.18)
    s = _scale(el)
    color = (250, 250, 245) if ctx["bg"] != "night" else (96, 108, 140)
    for dx, dy, w, h in ((-46, 6, 66, 40), (2, -8, 82, 54), (50, 8, 60, 38)):
        _blob(draw, (x + dx * s - w * s / 2, y + dy * s - h * s / 2,
                     x + dx * s + w * s / 2, y + dy * s + h * s / 2), color, rng)


def _draw_sun(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.78, 0.18)
    s = _scale(el)
    r = int(34 * s)
    warm = ctx["bg"] in ("sunset", "day")
    core = (255, 214, 102) if warm else (255, 240, 190)
    _blob(draw, (x - r, y - r, x + r, y + r), core, rng)
    for i in range(8):
        ang = 2 * math.pi * i / 8 + rng.uniform(-0.1, 0.1)
        x1, y1 = x + math.cos(ang) * (r + 8), y + math.sin(ang) * (r + 8)
        x2, y2 = x + math.cos(ang) * (r + 26 * s), y + math.sin(ang) * (r + 26 * s)
        _wobbly(draw, [(x1, y1), (x2, y2)], rng, core, 4, amp=0.8)


def _draw_moon(img, draw, el, rng, ctx) -> None:
    from PIL import Image, ImageDraw as _D

    x, y = _xy(el, 0.76, 0.16)
    s = _scale(el)
    r = int(30 * s)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d2 = _D.Draw(layer)
    d2.ellipse((x - r, y - r, x + r, y + r), fill=(255, 246, 206, 255))
    d2.ellipse((x - r + int(r * 0.55), y - r - int(r * 0.2),
                x + r + int(r * 0.55), y + r - int(r * 0.2)), fill=(0, 0, 0, 0))
    img.alpha_composite(layer) if img.mode == "RGBA" else img.paste(
        Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB"), (0, 0)
    )


def _draw_stars(img, draw, el, rng, ctx) -> None:
    count = 18
    color = (255, 244, 200) if ctx["bg"] == "night" else (255, 236, 170)
    for _ in range(count):
        x = rng.randint(20, W - 20)
        y = rng.randint(14, int(H * 0.5))
        r = rng.uniform(1.6, 3.4)
        draw.line((x - r, y, x + r, y), fill=color, width=2)
        draw.line((x, y - r, x, y + r), fill=color, width=2)


def _draw_sea(img, draw, el, rng, ctx) -> None:
    y = int(_clamp(el.get("y"), 0.4, 0.95, 0.68) * H)
    deep = (58, 132, 176) if ctx["bg"] != "night" else (34, 60, 96)
    _poly(draw, [(0, y), (W, y), (W, H), (0, H)], deep, rng, amp=0)
    for row in range(6):
        yy = y + 10 + row * 14
        color = (120, 186, 214) if row % 2 == 0 else (86, 156, 196)
        pts = [(xx, yy + int(3 * math.sin((xx + row * 30) / 40))) for xx in range(0, W + 1, 24)]
        _wobbly(draw, pts, rng, color, 3, amp=0.9)


def _draw_sand(img, draw, el, rng, ctx) -> None:
    y = int(_clamp(el.get("y"), 0.6, 0.95, 0.84) * H)
    _poly(draw, [(0, y), (W, y - 16), (W, H), (0, H)], (243, 226, 186), rng, amp=1.5)


def _draw_house(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.3, 0.6)
    s = _scale(el)
    w, h = int(120 * s), int(90 * s)
    _poly(draw, [(x - w // 2, y), (x + w // 2, y), (x + w // 2, y + h), (x - w // 2, y + h)],
          (235, 214, 190), rng)
    _poly(draw, [(x - w // 2 - 14, y), (x, y - int(54 * s)), (x + w // 2 + 14, y)],
          (198, 108, 96), rng)
    draw.rectangle((x - w // 6, y + h // 3, x + w // 6, y + h), fill=(150, 106, 84))
    draw.rectangle((x + w // 6, y + h // 4, x + w // 2 - 8, y + h // 4 + int(22 * s)),
                   outline=(120, 96, 80), width=2)


def _draw_tree(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.7, 0.66)
    s = _scale(el)
    trunk_w = int(16 * s)
    _poly(draw, [(x - trunk_w, y), (x + trunk_w, y), (x + trunk_w // 2, y - int(60 * s)),
                 (x - trunk_w // 2, y - int(60 * s))], (150, 112, 82), rng)
    green = (104, 158, 112) if ctx["bg"] != "night" else (52, 74, 88)
    for dx, dy, r in ((-22, -66, 34), (18, -72, 30), (0, -92, 32)):
        cx, cy = x + dx * s, y + dy * s
        _blob(draw, (cx - r * s, cy - r * s, cx + r * s, cy + r * s), green, rng, amp=1.8)


def _draw_bird(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.5, 0.16)
    s = _scale(el)
    color = (70, 62, 58) if ctx["bg"] != "night" else (200, 208, 230)
    for i in range(3):
        bx, by = x + i * 26 * s, y + (i % 2) * 12 * s
        span = 12 * s
        _wobbly(draw, [(bx - span, by), (bx, by - span * 0.6), (bx + span, by)], rng, color, 3)


def _draw_boat(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.55, 0.7)
    s = _scale(el)
    _poly(draw, [(x - 60 * s, y), (x + 60 * s, y), (x + 40 * s, y + 26 * s), (x - 40 * s, y + 26 * s)],
          (176, 118, 88), rng)
    draw.line((x, y, x, y - 90 * s), fill=(120, 92, 76), width=4)
    _poly(draw, [(x + 6, y - 86 * s), (x + 6, y - 16 * s), (x + 62 * s, y - 30 * s)], (250, 249, 240), rng)


def _draw_flower(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.2, 0.8)
    s = _scale(el)
    draw.line((x, y, x, y - 24 * s), fill=(96, 140, 96), width=3)
    petal = (245, 168, 186) if ctx["bg"] != "night" else (214, 168, 208)
    cy = y - 28 * s
    for i in range(5):
        ang = 2 * math.pi * i / 5 - math.pi / 2
        px, py = x + math.cos(ang) * 9 * s, cy + math.sin(ang) * 9 * s
        _blob(draw, (px - 8 * s, py - 8 * s, px + 8 * s, py + 8 * s), petal, rng, amp=0.8)
    _blob(draw, (x - 5 * s, cy - 5 * s, x + 5 * s, cy + 5 * s), (250, 214, 120), rng, amp=0.6)


def _draw_fish(img, draw, el, rng, ctx) -> None:
    """她自己——圆滚滚的胖蓝鲸。"""
    x, y = _xy(el, 0.5, 0.5)
    s = _scale(el)
    body = (96, 150, 210) if ctx["bg"] != "night" else (78, 108, 158)
    rx, ry = 52 * s, 38 * s
    _blob(draw, (x - rx, y - ry, x + rx, y + ry), body, rng, amp=1.6)
    _poly(draw, [(x - rx + 6, y), (x - rx - 26 * s, y - 20 * s), (x - rx - 26 * s, y + 20 * s)],
          (76, 124, 182), rng)
    _blob(draw, (x - rx * 0.1, y + ry * 0.25, x + rx * 0.75, y + ry * 0.8), (222, 236, 250), rng, amp=0.8)
    draw.ellipse((x + 14 * s, y - 14 * s, x + 26 * s, y - 2 * s), fill=(40, 40, 48))
    draw.ellipse((x + 24 * s, y - 30 * s, x + 30 * s, y - 24 * s), fill=(80, 80, 92))


def _draw_cat(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.6, 0.62)
    s = _scale(el)
    fur = (232, 190, 140) if ctx["bg"] != "night" else (150, 132, 120)
    _blob(draw, (x - 34 * s, y - 34 * s, x + 34 * s, y + 34 * s), fur, rng, amp=1.2)
    _poly(draw, [(x - 30 * s, y - 22 * s), (x - 16 * s, y - 52 * s), (x - 4 * s, y - 24 * s)], fur, rng)
    _poly(draw, [(x + 30 * s, y - 22 * s), (x + 16 * s, y - 52 * s), (x + 4 * s, y - 24 * s)], fur, rng)
    for dx in (-12, 12):
        draw.ellipse((x + dx * s - 4 * s, y - 6 * s, x + dx * s + 4 * s, y + 2 * s), fill=(48, 44, 42))
    for dy in (-4, 4):
        _wobbly(draw, [(x - 20 * s, y + dy * s), (x - 44 * s, y + (dy - 4) * s)], rng, (120, 110, 100), 2)


def _draw_bunny(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.4, 0.66)
    s = _scale(el)
    fur = (250, 250, 248) if ctx["bg"] != "night" else (188, 190, 208)
    for dx in (-14, 14):
        _blob(draw, (x + dx * s - 8 * s, y - 80 * s, x + dx * s + 8 * s, y - 16 * s), fur, rng, amp=1.0)
    _blob(draw, (x - 32 * s, y - 26 * s, x + 32 * s, y + 34 * s), fur, rng, amp=1.2)
    for dx in (-12, 12):
        draw.ellipse((x + dx * s - 4 * s, y - 2 * s, x + dx * s + 4 * s, y + 6 * s), fill=(60, 54, 52))


def _draw_rice(img, draw, el, rng, ctx) -> None:
    """一碗白米饭——她最爱的那个。"""
    x, y = _xy(el, 0.52, 0.78)
    s = _scale(el)
    white = (255, 253, 246)
    # 碗底的一点影子
    _blob(draw, (x - 46 * s, y + 18 * s, x + 46 * s, y + 32 * s), (222, 218, 206), rng, amp=0.8)
    # 碗
    _poly(draw, [(x - 44 * s, y - 16 * s), (x + 44 * s, y - 16 * s),
                 (x + 32 * s, y + 26 * s), (x - 32 * s, y + 26 * s)], (204, 220, 234), rng, amp=1.0)
    _wobbly(draw, [(x - 44 * s, y - 16 * s), (x + 44 * s, y - 16 * s)], rng, (146, 168, 188), 3.5)
    # 饭堆
    _blob(draw, (x - 40 * s, y - 44 * s, x + 40 * s, y - 4 * s), white, rng, amp=1.4)
    for _ in range(8):
        cx = x + rng.uniform(-32, 32) * s
        cy = y + rng.uniform(-40, -10) * s
        r = rng.uniform(2.4, 4.2) * s
        _blob(draw, (cx - r, cy - r, cx + r, cy + r), (250, 247, 238), rng, amp=0.5)
    # 筷子
    for dy in (-8, 2):
        _wobbly(draw, [(x + 26 * s, y - 46 * s + dy * s), (x + 74 * s, y - 66 * s + dy * s)],
                rng, (196, 168, 130), 4, amp=0.6)


def _draw_pumpkin(img, draw, el, rng, ctx) -> None:
    """一个带灯的南瓜——今天万圣节，她画的第一个南瓜。"""
    x, y = _xy(el, 0.60, 0.80)
    s = _scale(el)
    orange, deep = (232, 130, 46), (198, 96, 30)
    # 底下一点影子
    _blob(draw, (x - 40 * s, y + 22 * s, x + 40 * s, y + 34 * s), (214, 208, 196), rng, amp=0.8)
    # 三道鼓棱的胖身子
    for dx, rr in ((-26, 20), (0, 24), (26, 20)):
        cx = x + dx * s
        r = rr * s
        _blob(draw, (cx - r * 0.8, y - r * 1.1, cx + r * 0.8, y + r * 1.15), orange, rng, amp=1.2)
    _wobbly(draw, [(x - 22 * s, y - 26 * s), (x, y - 30 * s), (x + 22 * s, y - 26 * s)],
            rng, deep, 3, amp=0.6)
    # 蒂
    _poly(draw, [(x - 4 * s, y - 30 * s), (x + 4 * s, y - 30 * s), (x + 2 * s, y - 42 * s),
                 (x - 2 * s, y - 42 * s)], (106, 128, 72), rng, amp=0.5)
    # 灯里的小脸
    _poly(draw, [(x - 14 * s, y - 12 * s), (x - 4 * s, y - 12 * s), (x - 9 * s, y - 3 * s)],
          (252, 226, 130), rng, amp=0.6)
    _poly(draw, [(x + 4 * s, y - 12 * s), (x + 14 * s, y - 12 * s), (x + 9 * s, y - 3 * s)],
          (252, 226, 130), rng, amp=0.6)
    _wobbly(draw, [(x - 12 * s, y + 8 * s), (x - 5 * s, y + 14 * s), (x + 5 * s, y + 14 * s),
                   (x + 12 * s, y + 8 * s)], rng, (252, 226, 130), 3.4, amp=0.8)


def _draw_heart(img, draw, el, rng, ctx) -> None:
    x, y = _xy(el, 0.5, 0.4)
    s = _scale(el)
    color = (238, 118, 140)
    r = 16 * s
    _blob(draw, (x - 2 * r, y - r, x, y + r), color, rng, amp=0.8)
    _blob(draw, (x, y - r, x + 2 * r, y + r), color, rng, amp=0.8)
    _poly(draw, [(x - 2 * r + 2, y + r * 0.6), (x + 2 * r - 2, y + r * 0.6), (x, y + 3 * r)], color, rng)


def _draw_rain(img, draw, el, rng, ctx) -> None:
    color = (150, 176, 198)
    for _ in range(46):
        x = rng.randint(0, W)
        y = rng.randint(0, int(H * 0.8))
        length = rng.randint(12, 26)
        _wobbly(draw, [(x, y), (x - 5, y + length)], rng, color, 2, amp=0.6)


def _draw_snow(img, draw, el, rng, ctx) -> None:
    for _ in range(70):
        x, y = rng.randint(0, W), rng.randint(0, H)
        r = rng.uniform(1.4, 3.0)
        _blob(draw, (x - r, y - r, x + r, y + r), (255, 255, 255), rng, amp=0.4)


PAINTERS = {
    "hill": _draw_hill, "cloud": _draw_cloud, "sun": _draw_sun, "moon": _draw_moon,
    "stars": _draw_stars, "sea": _draw_sea, "sand": _draw_sand, "house": _draw_house,
    "tree": _draw_tree, "bird": _draw_bird, "boat": _draw_boat, "flower": _draw_flower,
    "fish": _draw_fish, "cat": _draw_cat, "bunny": _draw_bunny, "rice": _draw_rice,
    "heart": _draw_heart, "pumpkin": _draw_pumpkin,
    "rain": _draw_rain, "snow": _draw_snow,
}


# ---------------------------------------------------------------- 计划

def _short_text(subject: str, limit: int = 9) -> str:
    """把"给我画一张雨天的海"削成能写在画上的小字。"""
    text = (subject or "").strip()
    text = re.sub(
        r"^(?:请|麻烦)?(?:给我|帮我|帮忙|替|再)?(?:画|绘|来)"
        r"(?:一?[张幅个碗盘只条颗株朵片杯把])?",
        "",
        text,
    )
    text = text.strip("，,。.；;：:！!？?、 ")
    text = re.split(r"[，,。.；;！!？?]", text)[0].strip()
    for prefix in ("一张", "一幅", "一个"):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    text = re.sub(r"(?:给我|给你|他|她|看看|好吗|行吗|好不好|呗|呀|吧|哈|嘛)+$", "", text).strip()
    return text[:limit]


def plan_from_keywords(subject: str, mood: str = "") -> dict[str, Any]:
    """不靠模型也能画：拿关键词配景。"""
    text = f"{subject or ''} {mood or ''}".strip().lower()
    background = "day"
    picked: tuple[str, ...] = DEFAULT_ELEMENTS
    for words, bg, elements in KEYWORD_SCENES:
        if any(word in text for word in words):
            background, picked = bg, elements
            break
    counts: dict[str, int] = {}
    elements = []
    for kind in picked[:7]:
        x, y = DEFAULT_POS.get(kind, (0.5, 0.6))
        # 同一种画好几个（比如两颗心）就左右错开一点，别叠成一坨
        seen = counts.get(kind, 0)
        counts[kind] = seen + 1
        if seen:
            x = min(0.92, x + 0.14 * seen)
            y = min(0.94, y - 0.08 * seen)
        elements.append({"kind": kind, "x": round(x, 3), "y": round(y, 3), "size": 1.0})
    return {
        "background": background,
        "elements": elements,
        "text": _short_text(subject),
    }


def _clean_plan(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    background = str(raw.get("background") or "day").strip().lower()
    if background not in SKIES:
        background = "day"
    items = raw.get("elements")
    if not isinstance(items, list):
        return None
    elements: list[dict[str, Any]] = []
    for item in items[:7]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in KINDS:
            continue
        dx, dy = DEFAULT_POS.get(kind, (0.5, 0.6))
        elements.append(
            {
                "kind": kind,
                "x": _clamp(item.get("x"), 0.02, 0.98, dx),
                "y": _clamp(item.get("y"), 0.02, 0.98, dy),
                "size": _scale(item),
            }
        )
    if not elements:
        return None
    text = str(raw.get("text") or "").strip()[:16]
    return {"background": background, "elements": elements, "text": text}


def plan_from_llm(llm: Any, subject: str, mood: str = "") -> dict[str, Any] | None:
    if llm is None:
        return None
    ask = f"阿明说：{subject or '随便画点什么'}"
    if mood:
        ask += f"\n我此刻的心情：{mood}"
    try:
        raw = llm.chat(
            [
                {"role": "system", "content": PLAN_SYSTEM},
                {"role": "user", "content": ask},
            ],
            purpose="draw_plan",
            json_mode=True,
            temperature=0.85,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("画画计划没问出来：%s", exc)
        return None
    from .llm import parse_json

    return _clean_plan(parse_json(raw))


def make_plan(llm: Any, subject: str, mood: str = "") -> tuple[dict[str, Any], str]:
    """先问模型，问不出来就用关键词配景——反正得画出来。"""
    plan = plan_from_llm(llm, subject, mood)
    if plan:
        return plan, "llm"
    return plan_from_keywords(subject, mood), "keywords"


# ---------------------------------------------------------------- 画

# 画上写了什么，画里就得有什么——不然等于"说了没做"。
TEXT_KINDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("南瓜", "万圣"), "pumpkin"),
    (("太阳", "日出", "阳光"), "sun"),
    (("月亮",), "moon"),
    (("星星", "星空"), "stars"),
    (("云",), "cloud"),
    (("海", "浪"), "sea"),
    (("沙滩", "沙"), "sand"),
    (("房子", "小屋", "家"), "house"),
    (("树", "森林"), "tree"),
    (("鸟",), "bird"),
    (("船", "帆"), "boat"),
    (("花",), "flower"),
    (("鱼", "鲸"), "fish"),
    (("猫",), "cat"),
    (("兔",), "bunny"),
    (("饭",), "rice"),
    (("心", "爱"), "heart"),
    (("雨",), "rain"),
    (("雪",), "snow"),
)


def _align_text(plan: dict[str, Any]) -> None:
    """标题里提到的东西，画里必须有；没有就按默认位置补一个（最多补到 7 个）。"""
    text = str(plan.get("text") or "")
    if not text:
        return
    els = plan.setdefault("elements", [])
    have = {str(e.get("kind")) for e in els if isinstance(e, dict)}
    for words, kind in TEXT_KINDS:
        if kind in have:
            continue
        if not any(w in text for w in words):
            continue
        if len(els) >= 7:
            return
        pos = DEFAULT_POS.get(kind, (0.5, 0.6))
        els.append({"kind": kind, "x": pos[0], "y": pos[1], "size": 1.0})
        have.add(kind)


def _tidy(plan: dict[str, Any], bg: str) -> list[dict[str, Any]]:
    """把模型给的坐标收拾一遍：地要在下面、水要给足、鱼不能飘在天上。"""
    elements = [dict(el) for el in (plan.get("elements") or []) if isinstance(el, dict)]
    floor = {"hill": 0.66, "sea": 0.66, "sand": 0.80}
    cap = {"hill": 0.80, "sea": 0.72, "sand": 0.94}
    for el in elements:
        kind = str(el.get("kind") or "")
        if kind in floor:
            el["y"] = max(float(el.get("y") or 0.0), floor[kind])
            el["y"] = min(el["y"], cap[kind])
            if kind in ("sea", "sand"):
                el["size"] = max(_scale(el), 1.35)   # 海和沙滩是地，不是小道具
            else:
                el["size"] = max(_scale(el), 1.0)

    water_top = min(
        (float(el.get("y") or 0.0) for el in elements if str(el.get("kind")) == "sea"),
        default=None,
    )
    if water_top is not None:
        for el in elements:
            kind = str(el.get("kind") or "")
            y = float(el.get("y") or 0.0)
            if kind == "fish":
                el["y"] = max(y, min(water_top + 0.08, 0.9))    # 鱼在水里
                el["y"] = min(el["y"], 0.84)
                el["size"] = min(_scale(el), 1.25)              # 别大到出框
            elif kind == "boat":
                el["y"] = max(y, water_top + 0.03)              # 船停在水面
            elif kind in ("sand", "flwr"):
                pass

    # 天空空着太素：没有日月星就替她补一个
    skies = {str(el.get("kind") or "") for el in elements}
    if not skies & {"sun", "moon", "stars"}:
        elements.append({"kind": "moon" if bg == "night" else "sun",
                         "x": 0.82, "y": 0.16, "size": 1.0})
    if "cloud" not in skies and bg in ("day", "rain", "snow", "sunset"):
        elements.append({"kind": "cloud", "x": 0.22, "y": 0.2, "size": 0.9})
    return elements


def render(plan: dict[str, Any], out_path: Path | str, seed: int | None = None) -> Path:
    from PIL import Image, ImageDraw

    rng = random.Random(seed if seed is not None else 20261031)
    bg = str(plan.get("background") or "day")
    if bg not in SKIES:
        bg = "day"
    top, bottom = SKIES[bg]

    img = Image.new("RGB", (W, H), PAPER)
    draw = ImageDraw.Draw(img)
    for y in range(H):
        ratio = y / H
        draw.line(
            (0, y, W, y),
            fill=(
                int(top[0] + (bottom[0] - top[0]) * ratio),
                int(top[1] + (bottom[1] - top[1]) * ratio),
                int(top[2] + (bottom[2] - top[2]) * ratio),
            ),
        )

    ctx = {"bg": bg}
    order = {kind: index for index, kind in enumerate(KINDS)}
    _align_text(plan)
    elements = _tidy(plan, bg)

    # 地上站着的画面不能悬空：计划里没有山/海/沙滩就先替她铺一条地面
    kinds = {str(el.get("kind") or "") for el in elements}
    if not kinds & {"hill", "sea", "sand"}:
        ground = {
            "night": (38, 50, 74), "snow": (240, 246, 250), "rain": (120, 140, 128),
            "sunset": (146, 172, 132),
        }.get(bg, (150, 186, 140))
        gy = int(H * 0.82)
        _poly(draw, [(-20, gy), (W // 3, gy - 6), (2 * W // 3, gy + 4), (W + 20, gy - 3),
                     (W + 20, H + 20), (-20, H + 20)], ground, rng, amp=1.4)

    for el in sorted(elements, key=lambda e: order.get(str(e.get("kind")), 99)):
        painter = PAINTERS.get(str(el.get("kind") or ""))
        if painter is None:
            continue
        try:
            painter(img, draw, el, rng, ctx)
        except Exception as exc:  # noqa: BLE001
            log.warning("画 %s 出错：%s", el.get("kind"), exc)

    # 蜡笔颗粒感：叠一层很淡的噪声（用同一个 rng，保证同 seed 画出来一样）
    try:
        from PIL import ImageChops

        noise = Image.frombytes("L", (W, H), bytes(rng.randrange(256) for _ in range(W * H)))
        tint = Image.new("RGB", (W, H), (244, 236, 220))
        textured = Image.composite(tint, img, noise.point(lambda v: 255 if v > 210 else 0))
        img = ImageChops.blend(img, textured, 0.18)
        draw = ImageDraw.Draw(img)
    except Exception as exc:  # noqa: BLE001
        _se.handle("draw.py::render::1", exc, level="silent")

    # 手写落款
    sign = _font(20)
    stamp = f"大肥鱼 · {datetime.now():%m-%d}"
    draw.text((W - 190, H - 34), stamp, font=sign, fill=(150, 132, 116))

    text = str(plan.get("text") or "").strip()
    if text:
        font = _font(34)
        try:
            box = draw.textbbox((0, 0), text, font=font)
            tw = box[2] - box[0]
        except Exception:  # noqa: BLE001
            tw = len(text) * 34
        x = max(16, (W - tw) // 2)
        draw.rounded_rectangle((x - 18, 18, x + tw + 18, 18 + 52), radius=14, fill=(255, 252, 240))
        draw.text((x, 24), text, font=font, fill=INK)

    # 纸边压深一点，像画在本子上
    draw.rectangle((0, 0, W - 1, H - 1), outline=(226, 214, 196), width=6)

    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return path


def caption_for(plan: dict[str, Any], subject: str = "") -> str:
    text = str(plan.get("text") or "").strip()
    if text:
        return f"画好了，上面写了「{text}」"
    return f"画好了：{subject.strip() or '随手画的'}" if subject.strip() else "画好了，随手画的"


def draw_picture(
    llm: Any,
    subject: str,
    out_dir: Path | str,
    *,
    mood: str = "",
    seed: int | None = None,
) -> dict[str, Any]:
    """一句话 → 一张画。返回 {ok, path, plan, source, caption}。"""
    plan, source = make_plan(llm, subject, mood)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out / f"draw_{stamp}_{random.randint(1000, 9999)}.png"
    try:
        render(plan, path, seed=seed)
    except Exception as exc:  # noqa: BLE001
        log.warning("画失败：%s", exc)
        return {"ok": False, "error": str(exc), "plan": plan, "source": source}
    return {
        "ok": True,
        "path": str(path),
        "plan": plan,
        "source": source,
        "caption": caption_for(plan, subject),
    }


def recent(out_dir: Path | str, limit: int = 8) -> list[dict[str, Any]]:
    out = Path(out_dir)
    if not out.exists():
        return []
    rows = []
    for path in sorted(out.glob("draw_*.png"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        rows.append(
            {
                "path": str(path),
                "bytes": path.stat().st_size,
                "at": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
            }
        )
    return rows