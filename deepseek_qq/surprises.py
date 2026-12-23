"""她的小惊喜：会生成一张手写感的小卡片。"""

from __future__ import annotations

import random
import textwrap
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = Path("C:/Windows/Fonts/msyh.ttc")
FONT_BOLD = Path("C:/Windows/Fonts/msyhbd.ttc")

PALETTES = [
    ((255, 236, 242), (255, 214, 228), (214, 92, 130)),
    ((238, 244, 255), (213, 228, 250), (72, 104, 160)),
    ((243, 238, 255), (224, 214, 250), (108, 88, 168)),
    ((236, 250, 244), (210, 240, 224), (52, 130, 100)),
    ((255, 246, 230), (250, 230, 200), (170, 112, 45)),
]


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = FONT_BOLD if bold else FONT
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        try:
            return ImageFont.truetype("C:/Windows/Fonts/arial.ttf", size)
        except OSError:
            return ImageFont.load_default()


class Surprises:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "surprises"
        self.dir.mkdir(parents=True, exist_ok=True)

    def card(self, text: str, footer: str = "—— 大肥鱼") -> Path:
        light, mid, accent = random.choice(PALETTES)
        width, height = 640, 420
        image = Image.new("RGB", (width, height), light)
        draw = ImageDraw.Draw(image)

        # 纵向渐变
        for y in range(height):
            ratio = y / height
            color = tuple(int(light[i] * (1 - ratio) + mid[i] * ratio) for i in range(3))
            draw.line((0, y, width, y), fill=color)

        # 圆角白卡
        draw.rounded_rectangle((28, 28, width - 28, height - 28), radius=26, fill=(255, 255, 255))
        draw.rounded_rectangle(
            (28, 28, width - 28, height - 28), radius=26, outline=accent, width=2
        )

        # 小装饰
        for _ in range(10):
            x = random.randint(45, width - 45)
            y = random.randint(45, height - 45)
            r = random.randint(3, 7)
            draw.ellipse((x, y, x + r, y + r), fill=accent)
        draw.ellipse((60, 60, 78, 78), fill=accent)
        draw.ellipse((68, 52, 86, 70), fill=accent)
        draw.ellipse((width - 90, height - 90, width - 72, height - 72), fill=accent)
        draw.ellipse((width - 82, height - 98, width - 64, height - 80), fill=accent)

        body_font = _font(30, bold=True)
        footer_font = _font(18)
        lines = []
        for paragraph in text.splitlines() or [text]:
            lines.extend(textwrap.wrap(paragraph, width=15) or [paragraph])
        line_height = 48
        total = len(lines) * line_height
        start_y = (height - total) // 2 - 18
        for i, line in enumerate(lines):
            box = draw.textbbox((0, 0), line, font=body_font)
            x = (width - (box[2] - box[0])) // 2
            draw.text((x, start_y + i * line_height), line, font=body_font, fill=(48, 58, 68))

        box = draw.textbbox((0, 0), footer, font=footer_font)
        draw.text(
            ((width - (box[2] - box[0])) // 2, height - 70),
            footer,
            font=footer_font,
            fill=accent,
        )
        path = self.dir / f"card_{datetime.now():%Y%m%d_%H%M%S}.png"
        image.save(path, "PNG")
        return path
