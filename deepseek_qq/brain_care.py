# -*- coding: utf-8 -*-
"""状态与照顾：心情、身体、安慰、睡觉、环境

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
import random
import re
import time
from datetime import date, datetime, timedelta
from typing import Any

from . import affect_dynamics, comfort, comfort_guard, environment
from .llm import LLMError
from .onebot import MessageEvent, OneBotError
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
from .care_parts.sleep import CareSleep
from .care_parts.machine import CareMachine
from .care_parts.human import CareHuman
from .care_parts.mood import CareMood
from .care_parts.comfort import CareComfort


class BrainCareMixin(CareSleep, CareMachine, CareHuman, CareMood, CareComfort):
    """BrainCareMixin：5 块实现见 care_parts/。"""
