"""头像审美判断：换头像前先让视觉模型看合不合适。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from . import vision
from .llm import parse_json
from . import adaptive

log = logging.getLogger(__name__)


def judge_avatar(path: str | Path, llm: Any, min_score: int | None = None) -> tuple[bool, str, int]:
    if min_score is None:
        # 没绑定系统状态就没有审美阈值：101 分表示“全都不通过”，先不换头像。
        min_score = adaptive._score_100(adaptive.signals()) if adaptive.bound() else 101
    prompt = (
        "你要判断这张图适不适合做 QQ 头像。先看画面：主体、清晰度、构图、文字、氛围。\n"
        "适合：清晰的人像/动漫角色/可爱动物，主体明确，干净，有辨识度，适合当头像。\n"
        "不适合：纯风景、截图、聊天记录、海报广告、二维码、模糊、过暗、文字太多、"
        "恐怖血腥、擦边色情、多人杂乱、表情包/梗图、和头像无关的图。\n"
        "只输出 JSON："
        '{"fit":true或false,"score":0到100,"reason":"一句话说明理由"}'
    )
    try:
        raw = vision.describe(path, llm, prompt, max_side=768)
    except Exception as exc:  # noqa: BLE001
        log.warning("头像审美判断失败：%s", exc)
        return False, "审美判断失败，先不换", 0
    data = parse_json(raw)
    if not isinstance(data, dict):
        return False, "看不懂这张图，先不换", 0
    fit = data.get("fit")
    if isinstance(fit, str):
        fit = fit.strip().lower() in ("true", "1", "yes", "适合")
    try:
        score = int(float(data.get("score") or 0))
    except (TypeError, ValueError):
        score = 0
    score = max(0, min(100, score))
    reason = str(data.get("reason") or "这张图不太适合做头像").strip()[:80]
    if not fit:
        return False, reason, score
    if score < min_score:
        return False, f"审美分只有 {score}，{reason}", score
    return True, reason, score
