# -*- coding: utf-8 -*-
"""媒体与文件：语音、图片、表情包、办公文档、查文档、搜索

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import random
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import bili_url
from . import asr, office, video_watch, vision, web
from .llm import LLMError, parse_json
from . import office
from .mcp_client import MCPClient, MCPError
from .onebot import MessageEvent, OneBotError
from .persona import build_system_prompt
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
from .media_parts.bili import MediaBili
from .media_parts.files import MediaFiles
from .media_parts.sticker import MediaSticker
from .media_parts.voice import MediaVoice


class BrainMediaMixin(MediaVoice, MediaFiles, MediaSticker, MediaBili):
    """媒体能力：实现全在 media_parts/（拆包只为单文件行数，行为不变）。"""
