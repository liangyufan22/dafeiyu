"""本地梗图卡片：把一句话画成可以直接发的表情包。"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path


def _font(size: int):
    from PIL import ImageFont

    for path in (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_meme(text: str, out_dir: Path) -> Path | None:
    text = re.sub(r"\s+", " ", (text or "").strip())[:80]
    if not text:
        return None
    try:
        from PIL import Image, ImageDraw
    except Exception:  # noqa: BLE001
        return None

    width, height = 640, 480
    image = Image.new("RGB", (width, height), "#102a43")
    draw = ImageDraw.Draw(image)
    # 简单渐变，不依赖素材
    for y in range(height):
        ratio = y / height
        draw.line(
            (0, y, width, y),
            fill=(
                int(24 + 40 * ratio),
                int(58 + 50 * ratio),
                int(84 + 60 * ratio),
            ),
        )
    draw.rounded_rectangle((50, 64, width - 50, height - 92), radius=28, fill="#f7f3e8")
    font = _font(42)
    small = _font(22)
    # 按宽度手动换行
    lines: list[str] = []
    current = ""
    for char in text:
        trial = current + char
        if draw.textbbox((0, 0), trial, font=font)[2] > width - 150 and current:
            lines.append(current)
            current = char
        else:
            current = trial
    if current:
        lines.append(current)
    lines = lines[:6]
    line_height = 58
    total = len(lines) * line_height
    y = (height - total) / 2 - 8
    for line in lines:
        box = draw.textbbox((0, 0), line, font=font)
        x = (width - (box[2] - box[0])) / 2
        draw.text((x, y), line, font=font, fill="#17212b")
        y += line_height
    draw.text((66, height - 66), "大肥鱼", font=small, fill="#8fd3c7")
    out = Path(out_dir) / "generated"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"meme_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]}.png"
    image.save(path, "PNG")
    return path
