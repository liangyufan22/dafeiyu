# -*- coding: utf-8 -*-
"""只读“电脑世界卡”（2026-11-18，v0.2 第一刀）。

她能知道自己现在住在哪台电脑里：
- 前台窗口是什么（敏感窗口自动脱敏）
- 开了多少个窗口
- 桌面/下载各有多少文件、按大类怎么分
- C 盘还剩多少、内存用了多少

硬边界：
- 只读，不移动、不删除、不打开文件；
- 不读键盘、不读剪贴板、不读文件内容；
- 只统计目录第一层，不递归扫全盘；
- 敏感窗口标题只显示“敏感窗口”，不把银行/密码/私聊标题写进提示词；
- 不调模型，60 秒缓存，失败返回空字段而不是崩。
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

from .moment_quality import too_similar  # noqa: E402  （只用来给开场去重，不参与事实层）

# 世界卡开场轮换：四行卡如果永远“刚瞄了一眼”，第十次就成了模板。
# 只换人格层的开场，前台/桌面/磁盘/内存的事实一个字不动。
_OPENERS = ("刚瞄了一眼", "我又瞅了一眼", "顺手看了下", "刚绕了一圈")
_RECENT_OPENERS: list[str] = []


def _pick_opener() -> str:
    """从四种开场里挑一个最近三条没用过的；都像就退回“刚瞄了一眼”。"""
    recent = _RECENT_OPENERS[-3:]
    chosen = _OPENERS[0]
    for text in _OPENERS:
        try:
            dup, _score = too_similar(text, recent, threshold=0.55)
        except Exception:  # noqa: BLE001
            dup = False
        if not dup:
            chosen = text
            break
    _RECENT_OPENERS.append(chosen)
    del _RECENT_OPENERS[:-3]
    return chosen

try:  # psutil 已在 3.14 环境实测可用；没有也不该把整个机器人拖崩
    import psutil  # type: ignore
except Exception:  # noqa: BLE001
    psutil = None  # type: ignore

SENSITIVE_TITLE = (
    "银行", "支付", "支付宝", "微信支付", "密码", "登录", "验证码",
    "authenticator", "keepass", "1password", "bitwarden", "wallet",
    "私聊", "secret", "incognito", "无痕",
)

CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("图片", (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".svg")),
    ("文档", (".doc", ".docx", ".pdf", ".txt", ".md", ".xls", ".xlsx", ".ppt", ".pptx", ".csv")),
    ("压缩包", (".zip", ".rar", ".7z", ".tar", ".gz", ".xz")),
    ("安装包", (".exe", ".msi", ".dmg", ".pkg", ".apk")),
    ("音视频", (".mp3", ".wav", ".flac", ".mp4", ".mkv", ".avi", ".mov", ".webm")),
)

INSTALLER_EXT = (".exe", ".msi", ".dmg", ".pkg", ".apk")


def _fmt_size(size: int | float | None) -> str:
    try:
        n = float(size or 0)
    except (TypeError, ValueError):
        return "0B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{n:.1f}TB"


_CN_DIGITS = "零一二三四五六七八九"


def _cn_number(n: int) -> str:
    """标准中文读法：105=一百零五，110=一百一十，1002=一千零二。"""
    if n == 0:
        return "零"
    if n < 10:
        return _CN_DIGITS[n]
    if n < 20:
        return "十" + (_CN_DIGITS[n % 10] if n % 10 else "")
    if n >= 10000:
        if n < 100000000:
            high, rest = divmod(n, 10000)
            text = f"{_cn_number(high)}万"
            if rest:
                if rest < 1000:
                    text += "零"
                text += _cn_number(rest)
            return text
        return str(n)
    units = ("", "十", "百", "千")
    text = str(n)
    out = ""
    zero_pending = False
    for index, char in enumerate(text):
        digit = int(char)
        pos = len(text) - index - 1
        if digit == 0:
            if out:
                zero_pending = True
            continue
        if zero_pending:
            out += "零"
            zero_pending = False
        digit_text = "两" if digit == 2 and pos >= 2 else _CN_DIGITS[digit]
        out += digit_text + units[pos]
    return out


def human_count(value: Any) -> str:
    """把数量说成人话；不支持的大数保留阿拉伯数字，避免失真。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return str(value or 0)
    if n < 0:
        return f"负{human_count(-n)}"
    if n == 2:
        return "两"
    return _cn_number(n)


def human_size(value: Any) -> str:
    """23.4GB -> 二十三点四个 G；不把单位写成仪表盘代码。"""
    raw = _fmt_size(value)
    number_text = raw.rstrip("BKMGTPEZYbkmgtpezy")
    unit = raw[len(number_text):]
    try:
        number = float(number_text)
    except ValueError:
        return raw
    whole = int(number)
    frac = int(round((number - whole) * 10))
    spoken = human_count(whole)
    if frac:
        spoken += "点" + _CN_DIGITS[frac]
    unit_text = {
        "B": "字节", "KB": "个 K", "MB": "个兆", "GB": "个 G",
        "TB": "个 T", "PB": "个 P",
    }.get(unit, unit)
    return f"{spoken}{unit_text}"


def human_percent(value: Any) -> str:
    """87.3 -> 八成七；保留一位以内的口语精度，不做小数仪表盘。"""
    try:
        p = max(0.0, min(100.0, float(value)))
    except (TypeError, ValueError):
        return "不知道多少"
    if p >= 99.5:
        return "满了"
    if p < 1:
        return "几乎没有"
    tenths = int(p // 10)
    rest = int(round(p - tenths * 10))
    if rest >= 10:
        tenths += 1
        rest = 0
    if tenths >= 10:
        return "满了"
    if tenths == 0:
        return f"不到一成"
    return _CN_DIGITS[tenths] + "成" + (_CN_DIGITS[rest] if rest else "")


def human_app(text: Any) -> str:
    """把“在用 workbuddy.exe（普通）”收成“workbuddy”；读不到就返回空。"""
    raw = str(text or "").strip()
    if not raw or raw == "敏感窗口" or "没抓到" in raw or raw in ("未知", "unknown"):
        return "" if raw != "敏感窗口" else "敏感窗口"
    raw = raw.replace("在用", "", 1).strip()
    for mark in ("（", "("):
        if mark in raw:
            raw = raw.split(mark, 1)[0].strip()
    if raw.lower().endswith(".exe"):
        raw = raw[:-4]
    return raw or ""


def friendly_drive(root: Any) -> str:
    raw = str(root or "").strip().rstrip("\\/")
    if len(raw) >= 2 and raw[1] == ":":
        return f"{raw[0].upper()} 盘"
    return "磁盘"


def friendly_error(text: Any) -> str:
    """错误里不再甩绝对路径；保留原因，别把隐私带到 QQ。"""
    raw = str(text or "不知道哪儿出了岔子").strip()
    raw = re.sub(r"[A-Za-z]:\\[^\s，。；;]+", "那个位置", raw)
    raw = raw.replace("\\", "/")
    return raw[:120]


def _category_of(suffix: str) -> str:
    suffix = suffix.lower()
    for name, exts in CATEGORIES:
        if suffix in exts:
            return name
    return "其他"


class PcWorld:
    """只读世界卡。依赖注入 pc_sense / computer，测试可替换。"""

    def __init__(
        self,
        cfg: Any,
        data_dir: str | Path,
        pc_sense: Any = None,
        computer: Any = None,
        home: str | Path | None = None,
        cache_seconds: float = 60.0,
    ):
        self.cfg = cfg
        self.data_dir = Path(data_dir)
        self.pc_sense = pc_sense
        self.computer = computer
        self.home = Path(home).expanduser() if home else Path.home()
        self.cache_seconds = max(1.0, float(cache_seconds))
        self._cache: dict[str, Any] | None = None
        self._cache_at = 0.0

    def _config(self) -> dict[str, Any]:
        node = self.cfg.get("bot.pc", {}) or {}
        return node if isinstance(node, dict) else {}

    def enabled(self) -> bool:
        return bool(self._config().get("enabled", True))

    def _known_folder(self, name: str) -> Path:
        """优先用户目录下的标准文件夹；OneDrive 重定向时退回 OneDrive 那份。"""
        for candidate in (self.home / name, self.home / "OneDrive" / name):
            if candidate.exists():
                return candidate
        return self.home / name

    def _active(self) -> dict[str, Any]:
        info: dict[str, Any] = {}
        try:
            if self.pc_sense is not None:
                info = self.pc_sense.observe() or {}
            elif self.computer is not None:
                got = self.computer.active_window() or {}
                info = {"title": got.get("title", ""), "text": got.get("title", ""), "kind": "other"}
        except Exception as exc:  # noqa: BLE001
            log.debug("读前台窗口失败：%s", exc)
            info = {}
        title = str(info.get("title") or "")
        text = str(info.get("text") or "")
        exe = str(info.get("exe") or "")
        sensitive = any(word.lower() in (title + " " + text).lower() for word in SENSITIVE_TITLE)
        if sensitive:
            return {"text": "敏感窗口", "title": "敏感窗口", "exe": exe, "kind": "sensitive", "sensitive": True}
        return {
            "text": text or (f"在用 {exe}" if exe else "没抓到前台窗口"),
            "title": title,
            "exe": exe,
            "kind": str(info.get("kind") or "unknown"),
            "sensitive": False,
        }

    def _windows(self) -> dict[str, Any]:
        if self.computer is None:
            return {"count": 0, "ok": False}
        try:
            got = self.computer.list_windows(limit=60) or {}
        except Exception as exc:  # noqa: BLE001
            log.debug("列窗口失败：%s", exc)
            return {"count": 0, "ok": False}
        return {"count": int(got.get("count") or 0), "ok": bool(got.get("ok"))}

    def _dir_stats(self, folder: Path) -> dict[str, Any]:
        """只数第一层；不递归，避免在 QQ 文件/项目目录里扫到卡死。"""
        out: dict[str, Any] = {
            "path": str(folder), "exists": folder.exists(),
            "files": 0, "folders": 0, "size": 0, "by_cat": {}, "installers": 0,
        }
        if not folder.exists() or not folder.is_dir():
            return out
        by_cat: dict[str, int] = {}
        try:
            entries = list(os.scandir(folder))
        except OSError as exc:
            log.debug("扫目录失败 %s：%s", folder, exc)
            return out
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    out["folders"] += 1
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                stat = entry.stat(follow_symlinks=False)
                out["files"] += 1
                out["size"] += int(stat.st_size)
                suffix = Path(entry.name).suffix.lower()
                cat = _category_of(suffix)
                by_cat[cat] = by_cat.get(cat, 0) + 1
                if suffix in INSTALLER_EXT:
                    out["installers"] += 1
            except OSError:
                continue
        out["by_cat"] = by_cat
        return out

    def _downloads_old(self, folder: Path, days: int = 30) -> int:
        cutoff = time.time() - days * 86400
        count = 0
        if not folder.exists():
            return 0
        try:
            for entry in os.scandir(folder):
                try:
                    if entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                        count += 1
                except OSError:
                    continue
        except OSError:
            return 0
        return count

    def _disk(self) -> dict[str, Any]:
        if psutil is None:
            return {"ok": False}
        try:
            root = self.home.anchor or "C:\\"
            got = psutil.disk_usage(root)
            return {
                "ok": True, "root": root,
                "total": int(got.total), "used": int(got.used), "free": int(got.free),
                "percent": round(float(got.percent), 1),
            }
        except Exception as exc:  # noqa: BLE001
            log.debug("读磁盘失败：%s", exc)
            return {"ok": False}

    def _memory(self) -> dict[str, Any]:
        if psutil is None:
            return {"ok": False}
        try:
            got = psutil.virtual_memory()
            return {
                "ok": True, "total": int(got.total), "used": int(got.used),
                "available": int(got.available), "percent": round(float(got.percent), 1),
            }
        except Exception as exc:  # noqa: BLE001
            log.debug("读内存失败：%s", exc)
            return {"ok": False}

    def snapshot(self, force: bool = False) -> dict[str, Any]:
        if not self.enabled():
            return {"enabled": False, "as_of": datetime.now().isoformat(timespec="seconds")}
        now = time.time()
        if not force and self._cache and (now - self._cache_at) < self.cache_seconds:
            return self._cache
        active = self._active()
        windows = self._windows()
        desktop = self._dir_stats(self._known_folder("Desktop"))
        downloads = self._dir_stats(self._known_folder("Downloads"))
        downloads["old_30d"] = self._downloads_old(self._known_folder("Downloads"), 30)
        disk = self._disk()
        memory = self._memory()
        snap = {
            "enabled": True,
            "as_of": datetime.now().isoformat(timespec="seconds"),
            "active": active,
            "windows": windows,
            "desktop": desktop,
            "downloads": downloads,
            "disk": disk,
            "memory": memory,
        }
        self._cache = snap
        self._cache_at = now
        return snap

    @staticmethod
    def _mode_text(kind: str) -> str:
        return {
            "game": "游戏模式", "work": "工作模式", "browse": "浏览",
            "media": "看视频/听歌", "chat": "聊天", "system": "翻文件",
            "sensitive": "敏感窗口（已脱敏）",
        }.get(str(kind or ""), "普通")

    def render(self, snap: dict[str, Any] | None = None) -> str:
        snap = snap if isinstance(snap, dict) else self.snapshot()
        if not snap.get("enabled"):
            return "电脑感知关着（bot.pc.enabled=false）。"
        active = snap.get("active") or {}
        win = snap.get("windows") or {}
        desk = snap.get("desktop") or {}
        down = snap.get("downloads") or {}
        disk = snap.get("disk") or {}
        mem = snap.get("memory") or {}

        app = human_app(active.get("text"))
        window_count = win.get("count")
        if win.get("ok") is False:
            window_phrase = "，窗口数我没数清"
        elif window_count is None:
            window_phrase = ""
        else:
            window_phrase = f"，窗口开了{human_count(window_count)}个"
        desk_files = human_count(desk.get("files", 0))
        desk_folders = human_count(desk.get("folders", 0))
        down_files = human_count(down.get("files", 0))
        old_files = human_count(down.get("old_30d", 0))
        opener = _pick_opener()
        if app == "敏感窗口":
            first_line = f"{opener}——前台是个敏感窗口，我就不细看了{window_phrase}。"
        elif app:
            first_line = f"{opener}——你在用 {app}{window_phrase}。"
        else:
            first_line = f"{opener}，屏幕那边有点糊——我没看清你在用啥。"
        lines = [
            first_line,
            f"桌面堆了{desk_files}个文件、{desk_folders}个文件夹，"
            f"下载里还有{down_files}个没动，{old_files}个放了一个多月。",
        ]
        if disk.get("ok"):
            free = human_size(disk.get("free"))
            free_pct = 100 - float(disk.get("percent", 0) or 0)
            if free_pct < 8:
                disk_note = "快满了"
            elif free_pct < 20:
                disk_note = "有点紧"
            elif free_pct < 35:
                disk_note = "还撑得住"
            else:
                disk_note = "挺宽裕"
            drive = friendly_drive(disk.get("root"))
            disk_line = f"{drive}还剩{free}，{disk_note}"
        else:
            disk_line = "磁盘我读不出来"
        if mem.get("ok"):
            mem_line = f"内存用了{human_percent(mem.get('percent'))}"
            try:
                mem_pct = float(mem.get("percent", 0) or 0)
            except (TypeError, ValueError):
                mem_pct = 0
            if mem_pct >= 85:
                mem_line += "，有点喘"
            elif mem_pct >= 70:
                mem_line += "，有点满"
            else:
                mem_line += "，还行"
            lines.append(f"{disk_line}；{mem_line}。")
        else:
            lines.append(f"{disk_line}；内存我读不出来。")
        lines.append("要我收拾哪块？")
        return "\n".join(lines)

    def prompt_block(self, snap: dict[str, Any] | None = None) -> str:
        """进提示词的短卡：最多 4 行，不把整份世界卡塞进去。"""
        snap = snap if isinstance(snap, dict) else self.snapshot()
        if not snap.get("enabled"):
            return ""
        active = snap.get("active") or {}
        desk = snap.get("desktop") or {}
        down = snap.get("downloads") or {}
        disk = snap.get("disk") or {}
        mem = snap.get("memory") or {}
        lines = [
            f"【电脑】前台：{active.get('text') or '没抓到'}；窗口 {((snap.get('windows') or {}).get('count', 0))} 个。",
            f"桌面 {desk.get('files', 0)} 个文件，下载 {down.get('files', 0)} 个（{down.get('old_30d', 0)} 个超 30 天）。",
        ]
        if disk.get("ok"):
            lines.append(f"C 盘剩 {100 - float(disk.get('percent', 0)):.1f}%；内存 {float(mem.get('percent', 0)):.1f}%。")
        lines.append("这是只读感知，不用主动汇报；他问再答。")
        return "\n".join(lines)

    def alerts(self, snap: dict[str, Any] | None = None) -> list[str]:
        """只返回值得她记一笔的信号；不主动发消息。"""
        snap = snap if isinstance(snap, dict) else self.snapshot()
        if not snap.get("enabled"):
            return []
        out: list[str] = []
        disk = snap.get("disk") or {}
        if disk.get("ok") and float(disk.get("percent", 0)) >= 90:
            out.append(f"磁盘只剩 {100 - float(disk.get('percent', 0)):.1f}%")
        down = snap.get("downloads") or {}
        if int(down.get("old_30d", 0)) >= 20:
            out.append(f"下载有 {down.get('old_30d')} 个超过 30 天的文件")
        desk = snap.get("desktop") or {}
        if int(desk.get("files", 0)) >= 60:
            out.append(f"桌面堆了 {desk.get('files')} 个文件")
        return out
