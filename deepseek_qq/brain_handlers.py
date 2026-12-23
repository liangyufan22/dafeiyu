# -*- coding: utf-8 -*-
"""消息入口与意图分发：批处理、指令、简单动作、技能、电脑操作

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
import random
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import draw, group_context, humanize, web
from .llm import LLMError, parse_json
from . import turn_trace
from .onebot import MessageEvent, OneBotError
from .web import WebError
log = logging.getLogger(__name__)
from .brain_util import (
    HELP_TEXT,
    clean_reply,
    clean_task_reply,
    compact_chat,
    compute_typing_delay,
    human_gap,
    in_quiet_hours,
    parse_iso,
    split_bubbles,
)

# 验证语里出现这些，基本就是卖广告/引流的。命中就一定要人点头，永不自动放行。
_SPAM_WORDS = (
    "广告", "推广", "引流", "加群", "兼职", "代理", "刷单", "返现", "日结",
    "免费领", "福利", "资源", "教程", "课程", "扫码", "二维码", "加微信",
    "加v", "加V", "私聊", "合作", "赚钱", "薅", "低价", "代购", "看头",
    "群主", "拉我", "拉一下", "求拉",
)


def _spam_hint(comment: str) -> str:
    """验证语像不像卖广告的；像就回一句给阿明看的提示，不像回空串。"""
    text = str(comment or "").strip()
    if not text:
        return ""
    low = text.lower()
    hits = [w for w in _SPAM_WORDS if w.lower() in low]
    if not hits and ("http://" in low or "https://" in low or "t.me/" in low):
        hits.append("链接")
    if not hits:
        return ""
    return "看着像卖广告/引流的（" + "、".join(hits[:3]) + "），建议拒绝"


# 2026-11-15：55 个方法按职能拆进 handlers/ 包，这里只留组装。
# 方法体一个字没改；对外名字 `BrainHandlersMixin` 不变，brain.py 不用动。
from .handlers.proxy import ProxyHandlers
from .handlers.outreach import OutreachHandlers
from .handlers.chat import ChatHandlers
from .handlers.requests import RequestHandlers
from .handlers.skills import SkillHandlers


class BrainHandlersMixin(
    ProxyHandlers,
    OutreachHandlers,
    ChatHandlers,
    RequestHandlers,
    SkillHandlers,
):
    """消息入口与意图分发：把 handlers/ 五个包按职能拼起来（纯组装，无逻辑）。"""
