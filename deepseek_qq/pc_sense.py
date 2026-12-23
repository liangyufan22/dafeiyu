# -*- coding: utf-8 -*-
"""电脑感知：她"住在这台电脑里"的第一件事——知道你在干嘛。

只读前台窗口标题 + 进程名（不读键盘、不读剪贴板、不偷看文件），
可选截图交给视觉模型看一眼（默认关闭，配置里开）。

用途：
- 意识循环里她知道自己"在电脑上的哪一刻"（你在打游戏 / 写代码 / 看视频 / 挂着不管）
- 你从 A 切到 B 这种"场景变化"，可以作为她开口的由头（而不是靠随机数）
"""

from __future__ import annotations

import ctypes
import json
import logging
import re
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_ISSUE_RE = re.compile(
    r"(?:无法访问|未加载|加载中|加载失败|连接失败|网页无法|ERR_|崩溃|无响应|"
    r"Not Responding|页面错误|出错了|断网|网络错误)",
    re.IGNORECASE,
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

# 进程名 → (人话, 类别)
APP_MAP: dict[str, tuple[str, str]] = {
    "deltaforce": ("在打三角洲", "game"),
    "deltaforceclient": ("在打三角洲", "game"),
    "valorant": ("在打瓦", "game"),
    "league of legends": ("在打英雄联盟", "game"),
    "leagueclient": ("在打英雄联盟", "game"),
    "steam": ("在逛 Steam", "game"),
    "cs2": ("在打 CS2", "game"),
    "yuanmeng": ("在玩元梦", "game"),
    "code": ("在用 VS Code 写代码", "work"),
    "code - insiders": ("在写代码", "work"),
    "devenv": ("在写代码", "work"),
    "pycharm64": ("在写代码", "work"),
    "idea64": ("在写代码", "work"),
    "windowsterminal": ("在敲命令行", "work"),
    "powershell": ("在敲命令行", "work"),
    "cmd": ("在敲命令行", "work"),
    "deepseek harness": ("在折腾 DSH", "work"),
    "chrome": ("在用浏览器", "browse"),
    "msedge": ("在用浏览器", "browse"),
    "firefox": ("在用浏览器", "browse"),
    "qq": ("在 QQ 上", "chat"),
    "wechat": ("在微信", "chat"),
    "telegram": ("在刷 Telegram", "chat"),
    "cloudmusic": ("在听歌", "media"),
    "qqmusic": ("在听歌", "media"),
    "potplayermini64": ("在看视频", "media"),
    "vlc": ("在看视频", "media"),
    "bilibili": ("在刷 B 站", "media"),
    "explorer": ("在翻文件", "system"),
    "notepad": ("在记事本上写东西", "work"),
    "wps": ("在用 WPS", "work"),
    "excel": ("在做表格", "work"),
    "winword": ("在写文档", "work"),
}

# 浏览器标题里能看出内容的关键词（平台优先，其次再猜内容）
TITLE_HINTS: tuple[tuple[str, str, str], ...] = (
    ("bilibili", "在刷 B 站", "media"),
    ("哔哩哔哩", "在刷 B 站", "media"),
    ("youtube", "在看 YouTube", "media"),
    ("抖音", "在刷抖音", "media"),
    ("知乎", "在刷知乎", "browse"),
    ("微博", "在刷微博", "browse"),
    ("Steam", "在逛 Steam", "game"),
    ("GitHub", "在看 GitHub", "work"),
    ("掘金", "在看技术文章", "work"),
    ("DeepSeek", "在看 DeepSeek", "work"),
    ("三角洲", "在看三角洲相关", "game"),
    ("王者", "在看王者相关", "game"),
)

_QUIET_APPS = {"game": "在打游戏", "media": "在看视频/听歌"}


def _win_api():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    return user32, kernel32


def active_window() -> dict[str, Any]:
    """前台窗口：标题 + 进程名 + pid。取不到就返回空字典。"""
    try:
        user32, kernel32 = _win_api()
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return {}
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = ""
        handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            try:
                size = wintypes.DWORD(1024)
                path_buf = ctypes.create_unicode_buffer(1024)
                if kernel32.QueryFullProcessImageNameW(handle, 0, path_buf, ctypes.byref(size)):
                    exe = path_buf.value.split("\\")[-1]
            finally:
                kernel32.CloseHandle(handle)
        return {"title": title, "exe": exe, "pid": int(pid.value)}
    except Exception as exc:  # noqa: BLE001
        log.debug("读前台窗口失败：%s", exc)
        return {}


_TITLE_APPS = {
    "chrome", "msedge", "firefox", "code", "code - insiders", "devenv", "pycharm64", "idea64",
    "notepad", "windowsterminal", "powershell", "cmd",
}


def describe(win: dict[str, Any] | None = None) -> dict[str, str]:
    """把窗口翻译成一句人话 + 类别。"""
    win = win if win is not None else active_window()
    if not win:
        return {"text": "", "kind": "unknown", "title": "", "exe": ""}
    exe = str(win.get("exe") or "").lower()
    title = str(win.get("title") or "")
    stem = exe.rsplit(".", 1)[0] if "." in exe else exe
    if stem in APP_MAP:
        text, kind = APP_MAP[stem]
        # 只有浏览器/编辑器/终端才按标题细化；别的地方（比如 DSH 自己）以进程为准
        if stem in _TITLE_APPS:
            for needle, hint, hint_kind in TITLE_HINTS:
                if needle.lower() in title.lower():
                    text, kind = hint, hint_kind
                    break
        return {"text": text, "kind": kind, "title": title, "exe": exe}
    for needle, hint, hint_kind in TITLE_HINTS:
        if needle.lower() in title.lower():
            return {"text": hint, "kind": hint_kind, "title": title, "exe": exe}
    if not title:
        return {"text": "对着一个没标题的窗口", "kind": "unknown", "title": "", "exe": exe}
    return {"text": f"在用 {exe or '某个程序'}", "kind": "other", "title": title, "exe": exe}


class PcSense:
    """带缓存的电脑感知：别每次都去问系统，也别把日志刷爆。"""

    def __init__(self, cfg: Any, cache_seconds: float = 30.0):
        self.cfg = cfg
        self.cache_seconds = float(cache_seconds)
        self._last: dict[str, Any] = {}
        self._last_at = 0.0
        self._previous: dict[str, Any] = {}
        self._changed_at = 0.0
        try:
            self.log_path = Path(cfg.data_dir) / "pc_sense.jsonl"
        except Exception:  # noqa: BLE001
            self.log_path = Path("data") / "pc_sense.jsonl"
        self._logged_text = ""
        self._logged_at = 0.0
        self._log_min_seconds = 300.0

    def _cfg(self) -> dict[str, Any]:
        return self.cfg.get("bot.pc_sense", {}) or {}

    def enabled(self) -> bool:
        return bool(self._cfg().get("enabled", True))

    def observe(self, now: datetime | None = None, force: bool = False) -> dict[str, Any]:
        now = now or datetime.now()
        if not self.enabled():
            return {}
        if not force and self._last and (time.time() - self._last_at) < self.cache_seconds:
            return self._last
        info = describe()
        info["at"] = now.isoformat(timespec="seconds")
        if self._last and info.get("kind") != self._last.get("kind"):
            self._previous = dict(self._last)
            self._changed_at = time.time()
        self._last = info
        self._last_at = time.time()
        self._record(info, now)
        return info

    def _record(self, info: dict[str, Any], now: datetime) -> None:
        """把前台窗口落成历史证据；只在变化/每 5 分钟写一条，不刷爆。"""
        text = str(info.get("text") or "").strip()
        if not text:
            return
        title = str(info.get("title") or "")
        issue = bool(_ISSUE_RE.search(title)) or (
            str(info.get("exe") or "").lower() in {"chrome", "msedge", "firefox"}
            and bool(_ISSUE_RE.search(title))
        )
        changed = text != self._logged_text
        if not changed and (time.time() - self._logged_at) < self._log_min_seconds:
            return
        row = {
            "at": now.isoformat(timespec="seconds"),
            "text": text[:120],
            "kind": str(info.get("kind") or ""),
            "title": title[:200],
            "exe": str(info.get("exe") or ""),
            "issue": issue,
        }
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            self._logged_text = text
            self._logged_at = time.time()
            self._trim()
        except OSError as exc:
            log.debug("写 pc_sense 历史失败：%s", exc)

    def _trim(self) -> None:
        try:
            if not self.log_path.exists() or self.log_path.stat().st_size < 2_000_000:
                return
            rows = self.log_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-5000:]
            self.log_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        except OSError as exc:
            _se.handle("pc_sense.py::PcSense._trim::1", exc, level="silent")

    def just_switched(self, within_seconds: float = 300) -> dict[str, Any] | None:
        """刚换了场景（比如从写代码切到打游戏）——她可以用这个当开口的由头。"""
        if not self._previous:
            return None
        if time.time() - self._changed_at > within_seconds:
            return None
        return {"from": self._previous.get("text", ""), "to": self._last.get("text", "")}

    def prompt_block(self, now: datetime | None = None) -> str:
        if not self.enabled():
            return ""
        info = self.observe(now)
        if not info:
            return ""
        text = str(info.get("text") or "").strip()
        if not text:
            return ""
        line = f"\n【他在电脑上】{text}"
        switched = self.just_switched()
        if switched:
            line += f"（刚才是「{switched['from']}」）"
        line += "。你知道就行，别当成话题硬聊，也别每条都提。"
        return line

    def snapshot(self) -> dict[str, Any]:
        info = self.observe(force=True)
        return {
            "enabled": self.enabled(),
            "now": info,
            "previous": self._previous or None,
            "switched": self.just_switched(),
        }
