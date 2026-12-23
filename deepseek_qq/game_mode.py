# -*- coding: utf-8 -*-
"""游戏模式：她要彻底让路。

社区里**没有**现成的"游戏模式/低占用"插件（最接近的是 `dsh-pause-resume`，只暂停 DSH 的会话），
所以这块自己写。目标很具体：**打游戏时她不该抢 CPU/内存/模型额度**。

做法（每一层都能省一点）：
1. 调度器：重任务全跳过（意识循环、反思、记忆整合、B站学习、鱼塘、群记忆、人物、社交）
2. 对话：不规划、不联网、不查文档、不发表情包、不发语音，回得更短
3. 鱼塘：顺手把 DSH 那边的自动值班关掉（省掉一整个 headless 会话）
4. 进程：把自己的优先级降到最低 + 清一遍缓存 + 触发 gc
5. 自动侦测：前台是游戏就自己进，退出去一会儿自动恢复
"""

from __future__ import annotations

import gc
import json
import logging
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# 常见的"在打游戏"特征（进程名或窗口标题里出现就算）
DEFAULT_GAME_HINTS = (
    "steam", "epicgames", "wegame", "battle.net", "riot", "genshin", "yuanshen",
    "delta force", "三角洲", "valorant", "league of legends", "英雄联盟", "dota",
    "cs2", "counter-strike", "pubg", "apex", "minecraft", "星露谷", "stardew",
    "原神", "崩坏", "绝区零", "王者荣耀", "和平精英", "永劫无间", "黑神话", "eldenring",
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class GameMode:
    """开关 + 状态 + 自动侦测。真正的"省"发生在别处，这里只负责拍板。"""

    def __init__(self, store: Any, cfg: Any, pond: Any = None):
        self.store = store
        self.cfg = cfg
        self.pond = pond
        self._priority_lowered = False

    # ------------------------------------------------------------------ 配置
    def _conf(self) -> dict[str, Any]:
        return self.cfg.get("bot.game_mode", {}) or {}

    def _state(self) -> dict[str, Any]:
        return self.store.state.setdefault("game_mode", {"active": False})

    # ------------------------------------------------------------------ 状态
    def active(self) -> bool:
        state = self._state()
        if not state.get("active"):
            return False
        # 超时兜底：忘了关也不会一直省着（默认 6 小时）
        limit = float(self._conf().get("max_hours", 6)) * 3600
        started = state.get("started_at") or ""
        try:
            began = datetime.fromisoformat(started)
        except ValueError:
            return False
        if limit > 0 and (datetime.now() - began).total_seconds() > limit:
            log.info("游戏模式超时，自动恢复")
            self.off("超时")
            return False
        return True

    def status(self) -> dict[str, Any]:
        state = self._state()
        return {
            "active": self.active(),
            "started_at": state.get("started_at") or "",
            "reason": state.get("reason") or "",
            "auto": bool(state.get("auto")),
            "auto_detect": bool(self._conf().get("auto_detect", True)),
            "game_hints": list(self._conf().get("game_hints") or DEFAULT_GAME_HINTS)[:8],
        }

    # ------------------------------------------------------------------ 开关
    def on(self, reason: str = "", auto: bool = False) -> dict[str, Any]:
        if self.active():
            return {**self.status(), "already": True}
        state = self._state()
        state.update({
            "active": True,
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "reason": str(reason or "")[:60],
            "auto": bool(auto),
        })
        log.info("进入游戏模式（%s）", reason or "手动")
        self._lower_priority()
        self._pause_pond()
        self._free_caches()
        try:
            self.store.save()
        except Exception as exc:  # noqa: BLE001
            _se.handle("game_mode.py::GameMode.on::1", exc, level="silent")
        return self.status()

    def off(self, reason: str = "") -> dict[str, Any]:
        state = self._state()
        if not state.get("active"):
            return {**self.status(), "already": True}
        state.update({"active": False, "ended_at": datetime.now().isoformat(timespec="seconds")})
        log.info("退出游戏模式（%s）", reason or "手动")
        self._restore_priority()
        self._resume_pond()
        try:
            self.store.save()
        except Exception as exc:  # noqa: BLE001
            _se.handle("game_mode.py::GameMode.off::1", exc, level="silent")
        return self.status()

    def toggle(self, reason: str = "") -> dict[str, Any]:
        return self.off(reason) if self.active() else self.on(reason)

    # ------------------------------------------------------------------ 自动侦测
    def auto_detect(self, window_text: str) -> bool:
        """前台窗口像是游戏就自动进；不像就自动退。返回是否处于游戏模式。"""
        if not bool(self._conf().get("auto_detect", True)):
            return self.active()
        hints = [str(x).lower() for x in (self._conf().get("game_hints") or DEFAULT_GAME_HINTS)]
        text = str(window_text or "").lower()
        looks_game = any(h in text for h in hints if h)
        if looks_game and not self.active():
            self.on(f"自动侦测：{text[:20]}", auto=True)
            return True
        if self.active():
            state = self._state()
            if state.get("auto") and not looks_game:
                # 连着几次都不像游戏才退，避免切窗口误伤
                miss = int(state.get("miss", 0)) + 1
                state["miss"] = miss
                if miss >= int(self._conf().get("auto_off_misses", 3)):
                    state["miss"] = 0
                    self.off("自动侦测：窗口不是游戏了")
                    return False
            elif looks_game:
                state["miss"] = 0
        return self.active()

    # ------------------------------------------------------------------ 省资源
    def _lower_priority(self) -> None:
        if not bool(self._conf().get("lower_priority", True)):
            return
        try:
            import ctypes
            import os

            BELOW_NORMAL = 0x00004000
            kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel.GetCurrentProcess()
            if kernel.SetPriorityClass(handle, BELOW_NORMAL):
                self._priority_lowered = True
                log.info("进程优先级已降到 BelowNormal（pid=%s）", os.getpid())
        except Exception as exc:  # noqa: BLE001
            log.debug("降优先级失败：%s", exc)

    def _restore_priority(self) -> None:
        if not self._priority_lowered:
            return
        try:
            import ctypes

            NORMAL = 0x00000020
            kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
            kernel.SetPriorityClass(kernel.GetCurrentProcess(), NORMAL)
            self._priority_lowered = False
            log.info("进程优先级恢复正常")
        except Exception as exc:  # noqa: BLE001
            log.debug("恢复优先级失败：%s", exc)

    def _pause_pond(self) -> None:
        """顺手把 DSH 那边的鱼塘自动值班关掉——它是整个 headless 会话，最费。"""
        if not bool(self._conf().get("pause_pond", True)) or self.pond is None:
            return
        try:
            base = self.pond.dsh_base()
            if not base:
                return
            body = json.dumps({"patch": {"autoRun": False}}).encode("utf-8")
            request = urllib.request.Request(f"{base}/api/bili-pond/config", data=body, method="POST")
            request.add_header("Content-Type", "application/json")
            urllib.request.urlopen(request, timeout=8).read()
            self._state()["pond_paused"] = True
            log.info("鱼塘自动值班已暂停（游戏模式）")
        except Exception as exc:  # noqa: BLE001
            log.info("暂停鱼塘失败（不影响游戏模式）：%s", exc)

    def _resume_pond(self) -> None:
        if not self._state().get("pond_paused") or self.pond is None:
            return
        try:
            base = self.pond.dsh_base()
            if not base:
                return
            body = json.dumps({"patch": {"autoRun": True}}).encode("utf-8")
            request = urllib.request.Request(f"{base}/api/bili-pond/config", data=body, method="POST")
            request.add_header("Content-Type", "application/json")
            urllib.request.urlopen(request, timeout=8).read()
            self._state()["pond_paused"] = False
            log.info("鱼塘自动值班已恢复")
        except Exception as exc:  # noqa: BLE001
            log.info("恢复鱼塘失败：%s", exc)

    def _free_caches(self) -> None:
        try:
            gc.collect()
        except Exception as exc:  # noqa: BLE001
            _se.handle("game_mode.py::GameMode._free_caches::1", exc, level="silent")
        data_dir = getattr(self.cfg, "data_dir", None)
        if data_dir is None:
            return
        for name in ("learn_cache.json", "bili_pond_dsh.json"):
            path = Path(str(data_dir)) / name
            try:
                if path.exists() and path.stat().st_size > 200_000:
                    path.unlink()
            except OSError as exc:
                _se.handle("game_mode.py::GameMode._free_caches::2", exc, level="log")

    # ------------------------------------------------------------------ 给别处用的开关
    def skip_task(self, task: str) -> bool:
        """调度器用：这些任务在游戏模式下整个跳过。"""
        if not self.active():
            return False
        heavy = set(self._conf().get("skip_tasks") or (
            "mind", "reflect", "memory_router", "memory_hub", "bili_learn", "bili_pond",
            "group_memory", "people", "social_learning", "moment", "moment_tick",
            "environment", "machine", "social_extra", "catch_up", "qzone",
        ))
        return task in heavy
