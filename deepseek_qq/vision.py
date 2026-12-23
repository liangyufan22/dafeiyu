"""图片预处理与视觉描述。"""

from __future__ import annotations

import io
import logging
from pathlib import Path

log = logging.getLogger(__name__)


def prepare(path: str | Path, max_side: int = 1024) -> tuple[bytes, str]:
    """压缩成适合模型输入的图片，返回 (bytes, mime)。"""
    raw = Path(path).read_bytes()
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(raw))
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        image.thumbnail((max_side, max_side), Image.LANCZOS)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=86, optimize=True)
        return out.getvalue(), "image/jpeg"
    except Exception as exc:  # noqa: BLE001
        log.debug("图片压缩失败，使用原图：%s", exc)
        return raw, "image/jpeg"


def describe(path: str | Path, llm, prompt: str, max_side: int = 1024) -> str:
    data, mime = prepare(path, max_side=max_side)
    return llm.describe_image(data, prompt, mime=mime).strip()


OCR_PROMPT = (
    "把这张图里的字【逐行照抄】出来：按原文顺序，保留换行和符号，"
    "不要解释、不要总结、不要补字、不要改错别字。"
    "看不清的字写 □。如果整张图没有文字，只回两个字：没字。"
)


def read_text(path: str | Path, llm, max_side: int = 1400, max_chars: int = 1500) -> str:
    """读图上的字（截图/菜单/题目）。没字或失败回空串。"""
    data, mime = prepare(path, max_side=max_side)
    text = llm.describe_image(data, OCR_PROMPT, mime=mime).strip()
    if text in ("没字", "没有字", "（没字）"):
        return ""
    if text.startswith("没字"):
        return ""
    if len(text) > max_chars:
        text = text[:max_chars] + "……"
    return text
