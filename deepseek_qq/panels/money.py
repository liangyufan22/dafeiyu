"""控制台 money 接口（2026-11-15 第 6 批：从 console_panels.py 按域再切一刀）。

由 `console_panels.ConsolePanelsMixin` 组合，`Handler` 只认那一个名字。
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import mimetypes
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import safe_errors
from .. import curriculum, vision, web_routes
from ..web_io import DOCS_DIR, WEB_DIR, _maybe_gzip, _read_static, _usage_stats, deepseek_qq_video_panel

log = logging.getLogger(__name__)


class PanelMoney:
    def _token_guard_panel(self, _query=None) -> None:
        """token 闸的当前状态（老链内联 json，2026-11-15 收进表里）。"""
        self._json(self.app.brain.token_monitor.status())

    def _cost_panel(self, query: dict) -> None:
        """成本面板：今天的 token、按用途拆分、缓存命中率、最近几天的走势。"""
        from .. import turn_trace

        try:
            days = int((query.get("days") or ["7"])[0] or 7)
        except (TypeError, ValueError) as exc:
            safe_errors.handle("money._cost_panel", exc)
            days = 7
        monitor = getattr(self.app.brain, "token_monitor", None)
        guard = monitor.status() if monitor is not None and hasattr(monitor, "status") else {}
        span = max(1, min(30, days))
        rows = turn_trace.stats(days=span) or {}
        # 账一律以 usage.jsonl 为准（每一次模型调用都写一行）；
        # 回合追踪只覆盖"回话"的那部分，拿它当总账会少算群聊判定、意识循环这些杂项。
        data_dir = getattr(getattr(self.app, "cfg", None), "data_dir", None)
        usage = _usage_stats(data_dir, span, 10)
        self._json({
            "ok": True,
            "days": span,
            "cache_hit_tokens": usage["cache_hit"],
            "cache_rate": round(usage["cache_hit"] / usage["prompt"] * 100, 1) if usage["prompt"] else 0.0,
            "daily_total": usage["today_total"],
            "window_tokens": usage["window_tokens"],
            "window_calls": usage["window_calls"],
            "breakdown": guard.get("system_breakdown") or {},
            "hard_threshold": guard.get("hard_threshold") or 0,
            "will_trip": bool(guard.get("will_trip")),
            "by_day": usage["by_day"],
            "by_purpose": usage["by_purpose"],
            # 分用途的缓存命中（哪个用途在白发 prompt）与本小时一次都没命中的
            "cache_by_purpose": usage.get("cache_by_purpose") or [],
            "cold_purposes": usage.get("cold_purposes") or [],
            "traces": rows,
            "recent_cached": usage["window_cache"],
            "recent_calls": usage["window_calls"],
        })
