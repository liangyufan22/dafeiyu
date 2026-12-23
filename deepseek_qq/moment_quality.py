# -*- coding: utf-8 -*-
"""说说质量辅助：去重、挑发布时间窗、准备素材。

单独放一个文件，是为了能脱离整套系统单独测。
"""

from __future__ import annotations

import random
import re
from datetime import datetime, timedelta
from typing import Any, Iterable

from . import adaptive

STOPWORDS = {"今天", "刚刚", "现在", "然后", "就是", "觉得", "感觉", "有点", "一下", "自己", "我们"}

# 说说里最容易凭空长出来的两类经历：把一遍说成二刷/重看，以及编浏览器/电脑状态。
_REPLAY_RE = re.compile(
    r"(?:二刷|两遍|第[二2]遍|重刷|重看|又看(?:了)?一遍|再看(?:了)?一遍|再放|再听|再播|又放|又听)"
)
_DEVICE_RE = re.compile(
    r"(?:浏览器|网页|页面|没加载|加载着|电脑[^。！？]{0,4}(?:卡|卡住|死机)|卡在[^。！？]{0,8}(?:网页|页面|没加载))"
)


def tokens(text: str) -> set[str]:
    """按二字切分做粗比较，中文够用且不需要分词库。"""
    clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", str(text or ""))
    grams = {clean[i:i + 2] for i in range(len(clean) - 1)}
    return {g for g in grams if g not in STOPWORDS}


def similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def too_similar(content: str, recent: Iterable[str], threshold: float | None = None) -> tuple[bool, float]:
    """和最近任意一条太像就算重复，返回（是否重复, 最高相似度）。"""
    if threshold is None:
        # 没有系统状态就无法判重：阈值 1.0 只拦完全一样的句子，不凭空造 0.45。
        threshold = adaptive._threshold(adaptive.signals(), kind="match") if adaptive.bound() else 1.0
    worst = 0.0
    for old in recent:
        score = similarity(content, old)
        worst = max(worst, score)
        if score >= threshold:
            return True, score
    return False, worst


def unbacked_moment_claim(content: str, material: str = "", viewings: int | None = None) -> list[str]:
    """找出说说里没有素材支撑的经历声明。

    提示词只能“劝”模型别编；这条是输出级闸门。返回命中的词，空列表代表可发。
    素材只看今天真实的学习/心情材料，不拿聊天记录当证据——聊天里可能已经有一句假话，
    不能让它把下一句假话“洗白”。
    """
    text = str(content or "")
    source = str(material or "")
    try:
        views = max(1, int(viewings or 1))
    except (TypeError, ValueError):
        views = 1
    reasons: list[str] = []
    for match in _REPLAY_RE.finditer(text):
        token = match.group(0)
        if token in source:
            continue
        if views > 1 and token in ("二刷", "两遍", "第2遍", "第二遍", "重刷", "重看",
                                   "再放", "再听", "再看", "又看", "又放", "又听"):
            continue
        reasons.append(token)
    for match in _DEVICE_RE.finditer(text):
        token = match.group(0)
        if token in source:
            continue
        reasons.append(token)
    return list(dict.fromkeys(reasons))


def publish_window(now: datetime, daily_at: str = "21:30", window_hours: float | None = None) -> datetime:
    """把固定发布时间摊成一个窗口；同一天算出来的时刻是稳定的。"""
    try:
        hour, minute = [int(x) for x in str(daily_at).split(":")]
    except ValueError:
        hour, minute = 21, 30  # 主人明确偏好：晚上发说说
    if window_hours is None:
        window_hours = (adaptive._minutes(adaptive.signals(), kind="gap") / 60.0
                        if adaptive.bound() else 0.0)
    start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    span = max(0.1, float(window_hours)) * 3600
    rng = random.Random(int(now.strftime("%Y%m%d")))
    return start + timedelta(seconds=rng.uniform(0, span))


def window_due(now: datetime, daily_at: str = "21:30", window_hours: float | None = None) -> bool:
    return now >= publish_window(now, daily_at, window_hours)


def learning_material(state: dict[str, Any], limit: int = 2) -> str:
    """她今天在 B 站学了什么（说说素材）。"""
    log = list((state or {}).get("bili_learn_log") or [])[-int(limit):]
    if not log:
        return ""
    lines = []
    for item in log:
        summary = str(item.get("summary") or "").strip()
        title = str(item.get("title") or "").strip()
        try:
            views = max(1, int(item.get("viewings") or 1))
        except (TypeError, ValueError):
            views = 1
        suffix = f"（第{views}遍）" if views > 1 else ""
        if summary:
            lines.append(f"- 在B站看到《{title[:24]}》{suffix}：{summary[:80]}")
        elif title:
            lines.append(f"- 在B站看了《{title[:30]}》{suffix}")
    return "\n".join(lines)


def day_material(state: dict[str, Any]) -> str:
    """今天的心情、天气、星期——让说说有具体内容。"""
    bits = []
    mood = (state or {}).get("mood") or {}
    if mood.get("label"):
        bits.append(
            f"今天心情：{mood.get('label')}"
            f"（愉快度 {float(mood.get('valence', 0) or 0):.2f}，精力 {float(mood.get('energy', 0.6) or 0.6):.2f}）"
        )
    env = (state or {}).get("environment") or {}
    weather = env.get("weather") if isinstance(env.get("weather"), dict) else {}
    if weather and weather.get("text"):
        bits.append(f"天气：{weather.get('text')} {weather.get('temp', '')}℃")
    if env.get("weekday"):
        bits.append(f"今天是{env.get('weekday')}")
    return "；".join(bits)
