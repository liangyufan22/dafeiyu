# -*- coding: utf-8 -*-
"""定时任务：学习、好奇、提醒、惊喜、找书、阅读、好友、群社交

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
import random
import re
from datetime import date, datetime, timedelta
from typing import Any

from . import calendar_utils, humanize, owner_lens, people_care, turn_trace
from . import health_watch
from .llm import LLMError, parse_json
from .bili_voice import make_share
from .onebot import MessageEvent, OneBotError, OneBotNotFriend
from .persona import build_system_prompt, effective_interests
log = logging.getLogger(__name__)

# 她偶尔会把「（发一条消息）」这种提示当指令，只回一个确认词——那不是话，别发给好友。
# 真事：11-06 19:58 她用 share 由头找李雨菡，发出去的是「OK」。
_ACK_ONLY = {
    "ok",
    "okay",
    "okey",
    "好的",
    "好",
    "收到",
    "收到啦",
    "明白",
    "明白了",
    "了解",
    "嗯",
    "嗯嗯",
    "行",
    "可以",
    "知道了",
}


_OWNER_TERMS = ("爸爸", "老爸", "爸", "主人", "爹爹")

_VOCATIVE_RE = re.compile(r"^\s*(?:爸爸|老爸|爹爹|主人|爸)[，,、:：—～~!！\s]*")


def _strip_guest_terms(text: str, name: str = "") -> str:
    """把"爸，""爸爸"这种对阿明的称呼从给好友的话里剥掉，保留后半句。"""
    value = str(text or "")
    value = _VOCATIVE_RE.sub("", value)
    for word in ("爸爸", "老爸", "主人", "爹爹"):
        value = value.replace(word, "他")
    return value.strip()


def _guest_terms_in(text: str) -> bool:
    """给好友的话里不该出现她叫阿明的称呼（爸爸/爸/主人）——那是主人专属的。

    真事：11-06 她给好友发「爸，鱼刚刷到老蒋采访…」——人设里"私下叫爸爸"，模型把这个
    称呼带到了所有私聊对象身上。
    """
    value = str(text or "").strip()
    if not value:
        return False
    if "爸爸" in value or "主人" in value or "老爸" in value:
        return True
    # 开头的称谓语：「爸，」「爸——」
    head = value[:2]
    if value.startswith("爸") and (len(value) == 1 or value[1] in "，,、— -～~！!：:"):
        return True
    return head in ("老爸", "主人")


def _is_ack_only(text: str) -> bool:
    """整句就是个应答词（去标点空白后 ≤6 字且命中白名单）。"""
    value = str(text or "").strip().strip("。.!！~～ ")
    if not value or len(value) > 6:
        return False
    return value.lower() in _ACK_ONLY



def _parse_three_lines(raw: Any) -> dict[str, str]:
    """从"要点/想法/改进"三行里抠字段；模型爱加格式也没关系。"""
    text = str(raw or "")
    out = {"summary": "", "insight": "", "idea": ""}
    keys = {"要点": "summary", "想法": "insight", "改进": "idea", "idea": "idea"}
    for line in text.splitlines():
        line = line.strip().lstrip("-*· ").strip()
        if not line:
            continue
        for label, field in keys.items():
            if line.startswith(label):
                value = line[len(label):].lstrip("：: ").strip()
                if field == "idea" and value in ("无", "没有", "none", "None", ""):
                    value = ""
                if value and not out[field]:
                    out[field] = value[:400]
                break
    if not out["summary"]:
        # 没按格式来：把前两行当要点
        head = [ln.strip() for ln in text.splitlines() if ln.strip()][:2]
        out["summary"] = " ".join(head)[:300]
    return out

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


class BrainTicksCore:



    # ---------- 群聊机器味自检（2026-11-14 C-3） ----------







    # ------------------------------------------------------------------ 去B站学习














































    CATCH_UP_SPAM = ("代过", "刷单", "兼职", "刷单日结", "加微信", "加我微信", "网赚",
                     "返利", "广告", "扫码", "投资", "贷款", "博彩", "带赚")



    # ── 日记与约定 ────────────────────────────────────────────



    # ---------------------------------------------------------------- 追更










def _int_or(value: Any, default: int) -> int:
    """配置里可能写着"很多"/None/""，一律退回默认值，别让一个错配置把调度打挂。"""
    try:
        got = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default
    return got if got > 0 else default

# ---- 2026-11-15 第 4 批：把按域拆出去的 tick 拼回来 ----
from .ticks.house import TicksHouse  # noqa: E402
from .ticks.life import TicksLife  # noqa: E402
from .ticks.media import TicksMedia  # noqa: E402
from .ticks.mind import TicksMind  # noqa: E402
from .ticks.social import TicksSocial  # noqa: E402


class BrainTicksMixin(TicksHouse, TicksLife, TicksMedia, TicksMind, TicksSocial, BrainTicksCore):
    """她的所有定时任务（BrainTicksCore + 五个按域拆出去的 Mixin）。"""

