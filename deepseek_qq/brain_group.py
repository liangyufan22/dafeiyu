# -*- coding: utf-8 -*-
"""群聊：频率闸、认人、防机器人话、群社交、群记忆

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

from . import humanize
from .llm import LLMError, parse_json
from .memory_bank import MemoryBank
from .onebot import MessageEvent, OneBotError
from .persona import build_system_prompt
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
from .group_parts.memory import GroupMemory
from .group_parts.botfilter import GroupBotFilter
from .group_parts.pace import GroupPace
from .group_parts.social import GroupSocial
from .group_parts.greet import GroupGreet


class BrainGroupMixin(GroupMemory, GroupBotFilter, GroupPace, GroupSocial, GroupGreet):
    """BrainGroupMixin：5 块实现见 group_parts/。"""
