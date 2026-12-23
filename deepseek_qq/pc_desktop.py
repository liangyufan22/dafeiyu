# -*- coding: utf-8 -*-
"""桌面与整机控制（2026-11-19，v0.3/L4）。

这一层把已有的 `Computer`（pyautogui 手脚）和系统级动作接进 `PcPolicy`：
- L0：看窗口、看前台、截图；
- L1：从常见应用白名单启动；
- L2：切窗口、移动/点击/双击/右键/拖拽鼠标、输入、快捷键、滚动、关应用；
- L3：服务、HKCU 注册表、电源；
- L4：执行主人明确给出的命令（带黑名单、超时、审计）。

所有动作先过 `PcPolicy.can()` 再写 `PcJournal`，失败也写。
不可逆动作（关应用、服务、注册表、电源、shell）走 `pending_pc` 二次确认，确认绑动作载荷。
安全边界：不读密码框、不碰登录凭据、不永久删除、不支付、不绕过权限。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .pc_policy import PcPolicy
from .pc_world import friendly_error

log = logging.getLogger(__name__)

# 常见应用别名 → 启动目标。只用白名单，不接受任意路径/参数。
APP_ALIASES: dict[str, str] = {
    "记事本": "notepad.exe", "notepad": "notepad.exe",
    "计算器": "calc.exe", "calc": "calc.exe",
    "画图": "mspaint.exe", "mspaint": "mspaint.exe",
    "资源管理器": "explorer.exe", "explorer": "explorer.exe",
    "浏览器": "https://www.bing.com", "browser": "https://www.bing.com",
    "edge": "msedge.exe", "msedge": "msedge.exe",
    "chrome": "chrome.exe", "谷歌": "chrome.exe",
    "firefox": "firefox.exe", "火狐": "firefox.exe",
    "vscode": "code.exe", "code": "code.exe", "vs code": "code.exe",
    "终端": "wt.exe", "windows terminal": "wt.exe", "wt": "wt.exe",
    "powershell": "powershell.exe", "cmd": "cmd.exe",
    "wps": "wps.exe", "word": "winword.exe", "excel": "excel.exe",
    "powerpoint": "powerpnt.exe", "ppt": "powerpnt.exe",
    "qq": "QQ.exe", "微信": "WeChat.exe", "wechat": "WeChat.exe",
    "企业微信": "WXWork.exe", "钉钉": "DingTalk.exe",
    "网易云音乐": "cloudmusic.exe", "QQ音乐": "QQMusic.exe",
    "哔哩哔哩": "bilibili.exe", "b站": "bilibili.exe",
}

PROCESS_BLOCK = {
    "python", "pythonw", "python3", "python3.14", "python314",
    "svchost", "csrss", "winlogon", "lsass", "services", "smss", "dwm",
    "system", "registry", "memory compression", "explorer",
}

SHELL_BLOCK_DEFAULT = (
    "format", "diskpart", "bcdedit", "cipher /w", "vssadmin delete",
    "del /s", "rmdir /s", "remove-item -recurse", "rm -rf /",
)

# 不可逆或可能丢数据的动作：必须二次确认，确认绑载荷。其余可逆动作不打扰。
IRREVERSIBLE = {"sys.power", "sys.shell", "sys.service", "sys.registry", "app.close"}
PENDING_MINUTES = 5

REG_HKCU = re.compile(r"^(?:hkcu|hkey_current_user)\\", re.I)
SERVICE_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")


def payload_hash(cap: str, args: dict[str, Any] | None) -> str:
    """绑定动作载荷：参数一变，旧确认就失效。"""
    body = json.dumps({"cap": cap, "args": args or {}}, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _clip(text: Any, limit: int = 4000) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit] + f"\n……（截断，原文 {len(text)} 字）"


def redact_url(url: str) -> str:
    """去掉 URL 里的凭据和敏感 query，只留可验收的 scheme/host/path。"""
    raw = str(url or "").strip()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https"):
        return ""
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if any(word in key.lower() for word in
               ("token", "auth", "session", "password", "passwd", "ticket", "code", "key")):
            query.append((key, "***"))
        else:
            query.append((key, value[:120]))
    return urlunsplit((parts.scheme, parts.netloc, parts.path[:500],
                       urlencode(query), ""))


class PcDesktop:
    """电脑手脚 + 权限 + 审计。一个 Brain 一个实例。"""

    def __init__(self, policy: PcPolicy, journal: Any, computer: Any, data_dir: str | Path,
                 llm: Any = None):
        self.policy = policy
        self.journal = journal
        self.computer = computer
        self.data_dir = Path(data_dir)
        self.llm = llm
        self._scene: dict[str, Any] = {}

    # ---------- 配置与审计 ----------

    def _cfg(self) -> dict[str, Any]:
        node = self.policy.cfg.get("bot.pc.desktop", {})
        return node if isinstance(node, dict) else {}

    def _shell_cfg(self) -> dict[str, Any]:
        node = self.policy.cfg.get("bot.pc.shell", {})
        return node if isinstance(node, dict) else {}

    def enabled(self) -> bool:
        return bool(self._cfg().get("enabled", True))

    def _cap(self, cap: str) -> str:
        return str(cap or "").strip()

    def _record(self, cap: str, level: str, result: str, summary: str,
                args: dict[str, Any] | None = None) -> None:
        try:
            self.journal.record(
                cap=cap, level=level, result=result, summary=summary,
                args=args or {}, caller="dialog", evidence="pc_desktop",
            )
        except Exception:  # noqa: BLE001
            log.debug("桌面审计写入失败", exc_info=True)

    def _gate(self, cap: str, need_confirm: bool = False) -> tuple[bool, str, str]:
        level = self.policy.level_of(cap)
        if not self.policy.enabled():
            self._record(cap, level, "denied", "电脑能力总开关关着")
            return False, "电脑能力关着（bot.pc.enabled）", level
        if not self.enabled():
            self._record(cap, level, "denied", "桌面控制开关关着")
            return False, "桌面控制关着（bot.pc.desktop.enabled）", level
        ok, msg = self.policy.can(cap, need_confirm=need_confirm)
        if not ok:
            self._record(cap, level, "denied", msg)
            return False, msg, level
        return True, "允许", level

    def _confirm_required(self, cap: str, confirmed: bool, args: dict[str, Any],
                          desc: str) -> dict[str, Any] | None:
        """不可逆动作先落待确认；确认时带 confirmed=True 才真正执行。"""
        if cap not in IRREVERSIBLE or confirmed:
            return None
        ok, _ = self.policy.can(cap, need_confirm=False)
        if not ok:
            return None
        level = self.policy.level_of(cap)
        self._record(cap, level, "waiting", f"等主人确认：{desc}", args)
        return {
            "ok": False,
            "need_confirm": True,
            "cap": cap,
            "args": args,
            "desc": desc,
            "error": "需要你点头",
        }

    # ---------- L0 观察 ----------

    def inspect(self) -> dict[str, Any]:
        ok, msg, level = self._gate("ui.inspect")
        if not ok:
            return {"ok": False, "error": msg}
        try:
            active = self.computer.active_window()
            windows = self.computer.list_windows(limit=60)
            result = {
                "ok": True,
                "active": active.get("title") or "",
                "count": int(windows.get("count") or 0),
                "windows": windows.get("windows") or [],
                "text": windows.get("text") or "",
            }
            self._record("ui.inspect", level, "ok", "查看前台和窗口列表",
                         {"active": result["active"], "count": result["count"]})
            return result
        except Exception as exc:  # noqa: BLE001
            self._record("ui.inspect", level, "error", f"{type(exc).__name__}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def screenshot(self) -> dict[str, Any]:
        ok, msg, level = self._gate("ui.screenshot")
        if not ok:
            return {"ok": False, "error": msg}
        if not bool(self._cfg().get("screenshot", True)):
            self._record("ui.screenshot", level, "denied", "截图开关关着")
            return {"ok": False, "error": "截图开关关着（bot.pc.desktop.screenshot）"}
        try:
            result = self.computer.screenshot()
            if result.get("ok"):
                self._record("ui.screenshot", level, "ok", "截了一张屏幕", {"path": result.get("path")})
            else:
                self._record("ui.screenshot", level, "error", str(result.get("message") or "截图失败"))
            return result
        except Exception as exc:  # noqa: BLE001
            self._record("ui.screenshot", level, "error", f"{type(exc).__name__}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    # ---------- L1 启动应用 ----------

    def open_app(self, name: str) -> dict[str, Any]:
        raw = str(name or "").strip()
        key = raw.lower()
        target = APP_ALIASES.get(raw) or APP_ALIASES.get(key)
        ok, msg, level = self._gate("app.launch")
        if not ok:
            return {"ok": False, "error": msg}
        if not target:
            self._record("app.launch", level, "denied", f"应用不在白名单：{raw[:60]}")
            return {"ok": False, "error": "这个应用不在白名单里"}
        try:
            if target.startswith(("http://", "https://")):
                import webbrowser
                webbrowser.open(target)
            else:
                # 白名单目标才走 cmd start；不接受用户直接给命令。
                subprocess.Popen(
                    ["cmd", "/c", "start", "", target],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            self._record("app.launch", level, "ok", f"打开应用：{raw}", {"target": target})
            return {"ok": True, "message": f"开了{raw}", "target": target}
        except Exception as exc:  # noqa: BLE001
            self._record("app.launch", level, "error", f"{raw}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def open_url(self, url: str) -> dict[str, Any]:
        """显式打开 http/https 网页；只走默认浏览器，不碰 file/javascript。"""
        raw = str(url or "").strip()
        safe = redact_url(raw)
        ok, msg, level = self._gate("browser.open")
        if not ok:
            return {"ok": False, "error": msg}
        if not safe:
            self._record("browser.open", level, "denied", "不是 http/https 网址")
            return {"ok": False, "error": "只接 http/https 网址"}
        try:
            parts = urlsplit(raw)
            if parts.username or parts.password:
                self._record("browser.open", level, "denied", "网址里带账号密码，拒绝")
                return {"ok": False, "error": "网址里不要带账号密码"}
            import webbrowser
            opened = bool(webbrowser.open(raw))
            self._record("browser.open", level, "ok" if opened else "error",
                         f"打开网页：{safe[:100]}", {"url": safe[:300]})
            if not opened:
                return {"ok": False, "error": "浏览器没接住这个网址"}
            return {"ok": True, "message": f"开了网页：{safe[:100]}", "url": safe}
        except Exception as exc:  # noqa: BLE001
            self._record("browser.open", level, "error", f"{safe[:80]}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    # ---------- L2 桌面输入 ----------

    def focus(self, title: str) -> dict[str, Any]:
        ok, msg, level = self._gate("app.focus")
        if not ok:
            return {"ok": False, "error": msg}
        result = self.computer.focus_window(title)
        self._record("app.focus", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or title), {"title": str(title or "")[:80]})
        return result

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        ok, msg, level = self._gate("ui.click")
        if not ok:
            return {"ok": False, "error": msg}
        button = str(button or "left").lower()
        try:
            clicks = int(clicks)
        except (TypeError, ValueError):
            return {"ok": False, "error": "点击次数只能是 1 或 2"}
        args = {"x": int(x), "y": int(y), "button": button, "clicks": clicks}
        if button == "left" and clicks == 1:
            result = self.computer.click(int(x), int(y))
        else:
            result = self.computer.click(int(x), int(y), button=button, clicks=clicks)
        self._record("ui.click", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or f"点击 {x},{y}"), args)
        return result

    def move(self, x: int, y: int, duration: float = 0.15) -> dict[str, Any]:
        ok, msg, level = self._gate("ui.move")
        if not ok:
            return {"ok": False, "error": msg}
        result = self.computer.move(int(x), int(y), duration=duration)
        self._record("ui.move", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or f"移动鼠标 {x},{y}"), {"x": int(x), "y": int(y)})
        return result

    def drag(self, x1: int, y1: int, x2: int, y2: int,
             duration: float = 0.35, button: str = "left") -> dict[str, Any]:
        ok, msg, level = self._gate("ui.drag")
        if not ok:
            return {"ok": False, "error": msg}
        args = {"x1": int(x1), "y1": int(y1), "x2": int(x2), "y2": int(y2),
                "button": str(button or "left").lower()}
        result = self.computer.drag(int(x1), int(y1), int(x2), int(y2),
                                    duration=duration, button=args["button"])
        self._record("ui.drag", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or f"拖拽 {x1},{y1} -> {x2},{y2}"), args)
        return result

    def type_text(self, text: str) -> dict[str, Any]:
        ok, msg, level = self._gate("ui.type")
        if not ok:
            return {"ok": False, "error": msg}
        limit = int(self._cfg().get("max_type_chars", 2000) or 2000)
        text = str(text or "")
        if len(text) > limit:
            self._record("ui.type", level, "denied", f"输入过长：{len(text)} 字")
            return {"ok": False, "error": f"一次最多输入 {limit} 字"}
        result = self.computer.type_text(text)
        self._record("ui.type", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or f"输入 {len(text)} 字"), {"chars": len(text)})
        return result

    def hotkey(self, keys: list[str]) -> dict[str, Any]:
        ok, msg, level = self._gate("ui.hotkey")
        if not ok:
            return {"ok": False, "error": msg}
        result = self.computer.hotkey(list(keys or []))
        self._record("ui.hotkey", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or "按键"), {"keys": list(keys or [])})
        return result

    def scroll(self, amount: int) -> dict[str, Any]:
        ok, msg, level = self._gate("ui.scroll")
        if not ok:
            return {"ok": False, "error": msg}
        amount = max(-10, min(10, int(amount or 3)))
        result = self.computer.scroll(amount)
        self._record("ui.scroll", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or "滚动"), {"amount": amount})
        return result

    def window(self, action: str, title: str = "") -> dict[str, Any]:
        """摆窗口：左半/右半/最大化/最小化/还原/居中。可逆，不关窗。"""
        ok, msg, level = self._gate("ui.window")
        if not ok:
            return {"ok": False, "error": msg}
        act = str(action or "left").strip()
        raw_title = str(title or "").strip()
        try:
            result = self.computer.window_layout(act, raw_title)
        except Exception as exc:  # noqa: BLE001
            self._record("ui.window", level, "error", f"{act}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}
        self._record("ui.window", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or f"窗口 {act}"),
                     {"action": act, "title": raw_title[:80]})
        if not result.get("ok"):
            result["error"] = result.get("message") or "窗口动作失败"
        return result

    def clipboard_context_enabled(self) -> bool:
        """剪贴板内容能否进模型上下文；默认 false，防止被动采集。"""
        return bool(self._cfg().get("clipboard_context", False))

    def clipboard(self, action: str, text: str = "") -> dict[str, Any]:
        """读/写剪贴板；只接文本，读的时候限长，不把内容写审计。"""
        ok, msg, level = self._gate("ui.clipboard")
        if not ok:
            return {"ok": False, "error": msg}
        act = str(action or "read").strip().lower()
        act = {"读": "read", "看": "read", "写": "write", "放": "write"}.get(act, act)
        if act == "read":
            try:
                result = self.computer.clipboard_read(max_chars=4000)
            except Exception as exc:  # noqa: BLE001
                self._record("ui.clipboard", level, "error", f"read: {exc}")
                return {"ok": False, "error": friendly_error(str(exc))}
            result = dict(result)
            result["explicit"] = True
            result["context_enabled"] = self.clipboard_context_enabled()
            result["note"] = ("只回给本次显式命令，不进记忆/主动上下文"
                              if not result["context_enabled"] else
                              "主人已打开 clipboard_context，可进入显式上下文")
            self._record("ui.clipboard", level, "ok" if result.get("ok") else "error",
                         "读剪贴板（显式）", {"chars": int(result.get("chars") or 0)}
                         if result.get("ok") else {"error": str(result.get("message") or "")})
            return result
        if act == "write":
            body = str(text or "")
            try:
                result = self.computer.clipboard_write(body, max_chars=4000)
            except Exception as exc:  # noqa: BLE001
                self._record("ui.clipboard", level, "error", f"write: {exc}")
                return {"ok": False, "error": friendly_error(str(exc))}
            self._record("ui.clipboard", level, "ok" if result.get("ok") else "error",
                         "写剪贴板", {"chars": len(body)})
            return result
        return {"ok": False, "error": "剪贴板只支持 读/写"}

    def snapshot(self, title: str = "", max_depth: int = 6,
                 max_nodes: int = 150) -> dict[str, Any]:
        """读 UIA 界面树；只读，不点、不输入、不抢焦点。"""
        ok, msg, level = self._gate("ui.snapshot")
        if not ok:
            return {"ok": False, "error": msg}
        try:
            result = self.computer.uia_snapshot(
                title=str(title or "").strip(), max_depth=max_depth, max_nodes=max_nodes)
        except Exception as exc:  # noqa: BLE001
            self._record("ui.snapshot", level, "error", f"{type(exc).__name__}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}
        self._record("ui.snapshot", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or "读界面树"),
                     {"window": str(result.get("window") or "")[:80],
                      "count": int(result.get("count") or 0)})
        if not result.get("ok"):
            result["error"] = result.get("message") or "读界面树失败"
        return result

    def see(self, title: str = "", *, ocr: bool = False, max_nodes: int = 120) -> dict[str, Any]:
        """P11 场景图：UIA + 可选 OCR，返回带编号/ref 的元素表。"""
        from .scene_graph import build_scene
        ok, msg, level = self._gate("ui.snapshot")
        if not ok:
            return {"ok": False, "error": msg}
        try:
            snap = self.computer.uia_snapshot(
                title=str(title or "").strip(), max_depth=7, max_nodes=max(20, int(max_nodes or 120)))
        except Exception as exc:  # noqa: BLE001
            self._record("ui.see", level, "error", f"{type(exc).__name__}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}
        if not snap.get("ok"):
            return {"ok": False, "error": snap.get("error") or "读场景失败"}
        ocr_text = ""
        shot = ""
        if ocr and self.llm is not None:
            try:
                image = self.screenshot()
                if image.get("ok"):
                    shot = str(image.get("path") or "")
                    from .vision import read_text
                    ocr_text = read_text(shot, self.llm, max_side=1400, max_chars=1600).strip()
            except Exception as exc:  # noqa: BLE001
                log.debug("场景 OCR 失败：%s", exc)
        scene = build_scene(snap, ocr_text=ocr_text, screenshot=shot,
                            limit=max(20, int(max_nodes or 120)))
        scene["window"] = str(snap.get("window") or "")
        if scene.get("ok"):
            self._scene = scene
        self._record("ui.see", level, "ok" if scene.get("ok") else "error",
                     "读场景图", {"window": str(scene.get("window") or "")[:80],
                                  "count": int(scene.get("count") or 0), "ocr": bool(ocr_text)})
        return scene

    def click_ref(self, ref: str, action: str = "click", text: str = "",
                  title: str = "", snapshot_id: str = "") -> dict[str, Any]:
        """按场景图/快照 ref 操作；不把屏幕坐标作为常规路径。"""
        scene = self._scene if isinstance(self._scene, dict) else {}
        if title and scene.get("window") and str(title) not in str(scene.get("window")):
            scene = {}
        element = None
        for item in (scene.get("elements") or []):
            if str(item.get("ref") or "") == str(ref):
                element = item
                break
        if element is None:
            return {"ok": False, "error": "STALE_REF：先发 /电脑 场景 读带编号的元素表"}
        if element.get("password"):
            return {"ok": False, "error": "密码框不碰"}
        if element.get("source") == "ocr":
            return {"ok": False, "error": "OCR 文本没有可靠点击目标，先用 UIA 元素"}
        result = self.element(str(ref), action, text, snapshot_id or str(scene.get("snapshot_id") or ""))
        if result.get("ok"):
            self._scene = {}
        return result

    def page_info(self, title: str = "") -> dict[str, Any]:
        """读当前网页的标题/地址栏/可见文字；只读 UIA，不点、不输入。"""
        ok, msg, level = self._gate("ui.page")
        if not ok:
            return {"ok": False, "error": msg}
        try:
            snap = self.computer.uia_snapshot(
                title=str(title or "").strip(), max_depth=8, max_nodes=400)
            if not snap.get("ok"):
                self._record("ui.page", level, "error", str(snap.get("error") or "读页面失败"))
                return {"ok": False, "error": snap.get("error") or "读页面失败"}
            nodes = snap.get("nodes") or []
            address = ""
            for node in nodes:
                if node.get("password"):
                    continue
                key = " ".join(str(node.get(k) or "") for k in
                               ("automation_id", "name", "class")).casefold()
                value = str(node.get("value") or "").strip()
                if value and any(word in key for word in
                                 ("address", "omnibox", "url", "地址", "网址", "search bar")):
                    if value.lower().startswith(("http://", "https://")):
                        address = value
                        break
            if not address:
                # 有些浏览器把地址栏值挂在窗口节点上；只认短的 http(s) 值。
                for node in nodes:
                    if node.get("password"):
                        continue
                    value = str(node.get("value") or "").strip()
                    if value.lower().startswith(("http://", "https://")) and len(value) < 600:
                        address = value
                        break
            page_text = "\n".join(
                str(node.get("name") or "") for node in nodes
                if not node.get("password") and str(node.get("name") or "")
            )[:4000]
            safe = redact_url(address) if address else ""
            result = {
                "ok": True,
                "title": str(snap.get("window") or ""),
                "url": safe,
                "text": page_text,
                "count": len(nodes),
            }
            self._record("ui.page", level, "ok", "读网页页面",
                         {"title": result["title"][:80], "host": urlsplit(safe).netloc
                          if safe else "", "count": len(nodes)})
            return result
        except Exception as exc:  # noqa: BLE001
            self._record("ui.page", level, "error", f"{type(exc).__name__}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def page_click(self, text: str, title: str = "", exact: bool = False) -> dict[str, Any]:
        """在当前页面按可见文字找唯一元素并点击；不认坐标，不点密码框。"""
        needle = str(text or "").strip()
        if not needle:
            return {"ok": False, "error": "要点页面上的什么字"}
        snap = self.snapshot(str(title or ""), max_depth=8, max_nodes=400)
        if not snap.get("ok"):
            return snap
        nodes = snap.get("nodes") or []
        usable = [n for n in nodes
                  if not n.get("password") and not n.get("offscreen")
                  and str(n.get("name") or "").strip()]
        exact_hits = [n for n in usable
                      if str(n.get("name") or "").strip().casefold() == needle.casefold()]
        loose_hits = [n for n in usable
                      if needle.casefold() in str(n.get("name") or "").casefold()]
        picked = exact_hits if exact_hits else ([] if exact else loose_hits)
        if not picked:
            return {"ok": False, "error": f"页面上没找到「{needle}」"}
        if len(picked) > 1:
            names = [str(n.get("name") or "")[:40] for n in picked[:6]]
            return {"ok": False, "error": f"「{needle}」匹配到 {len(picked)} 个元素，不唯一：{names}"}
        return self.element(str(picked[0].get("ref") or ""), "click",
                            snapshot_id=str(snap.get("snapshot_id") or ""))

    def page_type(self, label: str, text: str, title: str = "") -> dict[str, Any]:
        """在当前页面按标签找唯一输入框并填值；密码框/多匹配都拒绝。"""
        want = str(label or "").strip()
        body = str(text or "")
        if not body:
            return {"ok": False, "error": "要填什么"}
        snap = self.snapshot(str(title or ""), max_depth=8, max_nodes=400)
        if not snap.get("ok"):
            return snap
        nodes = snap.get("nodes") or []
        edits = [n for n in nodes
                 if not n.get("password") and not n.get("offscreen")
                 and ("edit" in str(n.get("type") or "").casefold()
                      or "document" in str(n.get("type") or "").casefold())]
        if want:
            edits = [n for n in edits
                     if want.casefold() in " ".join(
                         str(n.get(k) or "") for k in ("name", "automation_id", "class")
                     ).casefold()]
        if not edits:
            return {"ok": False, "error": f"页面上没找到输入框「{want or '唯一输入框'}」"}
        if len(edits) > 1:
            return {"ok": False, "error": f"输入框不唯一（{len(edits)} 个），请给更具体的标签"}
        return self.element(str(edits[0].get("ref") or ""), "set_value", body,
                            snapshot_id=str(snap.get("snapshot_id") or ""))

    # ---------- P6 浏览器协议（CDP） ----------

    def cdp_status(self) -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        result = CDPClient().status()
        self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                     "查浏览器调试口", {"port": result.get("port")})
        return result

    def cdp_start(self) -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import start_browser
        profile = Path(self.data_dir) / "pc" / "cdp_profile"
        result = start_browser(profile)
        self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                     "启动隔离浏览器", {"profile": str(profile)})
        return result

    def cdp_ensure(self, wait_seconds: float = 4.0) -> dict[str, Any]:
        """任务前保障 CDP：已开就用；没开就尝试拉隔离浏览器，再复查一次。

        只负责“调试口可用”，不自动登录、不碰验证码、不猜账号。
        """
        status = self.cdp_status()
        if isinstance(status, dict) and status.get("ok"):
            return dict(status, ensured=True, started=False)
        started = self.cdp_start()
        if not isinstance(started, dict) or not started.get("ok"):
            return {
                "ok": False,
                "error": str((started or {}).get("error") or
                             (status or {}).get("error") or "浏览器调试口没开，自动启动失败"),
                "ensured": True,
                "started": False,
            }
        deadline = time.monotonic() + max(1.0, min(10.0, float(wait_seconds or 4.0)))
        last: dict[str, Any] = {}
        while time.monotonic() < deadline:
            time.sleep(0.5)
            last = self.cdp_status()
            if isinstance(last, dict) and last.get("ok"):
                return dict(last, ensured=True, started=True)
        return {
            "ok": False,
            "error": str((last or {}).get("error") or "隔离浏览器启动了，但调试口没就绪"),
            "ensured": True,
            "started": True,
        }

    def cdp_info(self, title: str = "") -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().page_info(title)
            self._record("browser.cdp", level, "ok", "读 CDP 页面",
                         {"title": str(result.get("title") or "")[:80]})
            return result
        except Exception as exc:  # noqa: BLE001
            self._record("browser.cdp", level, "error", f"读页面：{exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_open(self, url: str) -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().navigate(url)
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "CDP 导航", {"url": str(url)[:120]})
            return result
        except Exception as exc:  # noqa: BLE001
            self._record("browser.cdp", level, "error", f"导航：{exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_click(self, text: str, title: str = "") -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().click_text(text, title)
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "CDP 点页面", {"text": str(text)[:80]})
            return result
        except Exception as exc:  # noqa: BLE001
            self._record("browser.cdp", level, "error", f"点页面：{exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_type(self, label: str, text: str, title: str = "") -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().type_text(label, text, title)
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "CDP 填页面", {"label": str(label)[:80]})
            return result
        except Exception as exc:  # noqa: BLE001
            self._record("browser.cdp", level, "error", f"填页面：{exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_tabs(self) -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().tabs()
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "列浏览器标签页", {"count": result.get("count")})
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_new_tab(self, url: str = "about:blank") -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().new_tab(url)
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "新标签页", {"url": str(url)[:120]})
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_close_tab(self, tab_id: str) -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().close_tab(tab_id)
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "关标签页", {"tab": str(tab_id)[:40]})
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_activate_tab(self, tab_id: str) -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().activate_tab(tab_id)
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "切标签页", {"tab": str(tab_id)[:40]})
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_download(self, directory: str = "") -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        target = Path(directory).expanduser() if directory else Path(self.data_dir) / "pc" / "downloads"
        allowed, why = self.policy.check_path(target)
        if not allowed:
            return {"ok": False, "error": why}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().set_download_dir(target)
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "设置下载目录", {"path": str(target)})
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_upload(self, selector: str, file_path: str) -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        path = Path(file_path).expanduser()
        allowed, why = self.policy.check_path(path)
        if not allowed:
            return {"ok": False, "error": why}
        if not path.is_file():
            return {"ok": False, "error": "上传文件不存在"}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().upload_file(selector or "input[type=file]", path)
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "选择上传文件", {"path": str(path), "selector": selector[:80]})
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_observe(self, query: str = "") -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().observe(query)
            self._record("browser.cdp", level, "ok", "观察页面候选",
                         {"query": str(query)[:80], "count": result.get("count")})
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_click_index(self, index: int) -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().click_index(index)
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "按候选编号点击", {"index": index})
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_extract(self) -> dict[str, Any]:
        ok, msg, level = self._gate("browser.cdp")
        if not ok:
            return {"ok": False, "error": msg}
        from .browser_cdp import CDPClient
        try:
            result = CDPClient().extract()
            self._record("browser.cdp", level, "ok" if result.get("ok") else "error",
                         "结构化抽取页面", {"inputs": len(result.get("inputs") or [])})
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": friendly_error(str(exc))}

    def cdp_read(self, title: str = "") -> dict[str, Any]:
        """读当前 CDP 页面并落一份结构化文本，不生成答案。"""
        info = self.cdp_info(title)
        if not info.get("ok"):
            return info
        from .page_digest import digest_page, render_digest
        result = digest_page(info)
        if not result.get("ok"):
            return result
        try:
            folder = Path(self.data_dir) / "pc" / "page_reads"
            folder.mkdir(parents=True, exist_ok=True)
            name = f"page-{datetime.now():%Y%m%d-%H%M%S}.md"
            path = folder / name
            path.write_text(render_digest(result) + "\n\n--- 正文 ---\n" +
                            str(result.get("text") or ""), encoding="utf-8")
            result["path"] = str(path)
            self._record("browser.cdp", "L2", "ok", "保存页面读取",
                         {"path": str(path), "questions": result.get("question_count")})
        except OSError as exc:
            log.warning("页面读取落盘失败：%s", exc)
            result["path"] = ""
            result["save_error"] = friendly_error(str(exc))
        return result

    def element(self, ref: str, action: str, text: str = "",
                snapshot_id: str = "") -> dict[str, Any]:
        """按快照 ref 做元素动作；不接收屏幕坐标。"""
        ok, msg, level = self._gate("ui.act")
        if not ok:
            return {"ok": False, "error": msg}
        try:
            result = self.computer.uia_action(
                str(ref or "").strip(), str(action or "click").strip(),
                str(text or ""), str(snapshot_id or "").strip())
        except Exception as exc:  # noqa: BLE001
            self._record("ui.act", level, "error", f"{type(exc).__name__}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}
        self._record("ui.act", level, "ok" if result.get("ok") else "error",
                     str(result.get("message") or result.get("error") or "元素动作"),
                     {"ref": str(ref or "")[:80], "action": str(action or "")[:30],
                      "chars": len(str(text or ""))})
        if not result.get("ok"):
            result["error"] = result.get("message") or result.get("error") or "元素动作失败"
        return result

    def close_app(self, name: str, confirmed: bool = False) -> dict[str, Any]:
        ok, msg, level = self._gate("app.close")
        if not ok:
            return {"ok": False, "error": msg}
        raw = str(name or "").strip()
        target = APP_ALIASES.get(raw) or APP_ALIASES.get(raw.lower())
        if target and not str(target).startswith(("http://", "https://")):
            key = Path(str(target)).stem.lower()
        else:
            key = re.sub(r"[^a-z0-9._-]", "", raw.lower())
        if not key:
            return {"ok": False, "error": "要关哪个应用"}
        if key in PROCESS_BLOCK or key.replace(".exe", "") in PROCESS_BLOCK:
            self._record("app.close", level, "denied", f"拒绝关闭受保护进程：{name}")
            return {"ok": False, "error": "这个进程不能动（保护名单）"}
        pending = self._confirm_required(
            "app.close", confirmed, {"name": raw}, f"关闭应用「{raw}」")
        if pending:
            return pending
        try:
            import psutil
        except Exception as exc:  # noqa: BLE001
            self._record("app.close", level, "error", f"psutil 不可用：{exc}")
            return {"ok": False, "error": "本机没有 psutil，关不了应用"}
        closed = 0
        for proc in psutil.process_iter(["name", "pid"]):
            try:
                pname = str(proc.info.get("name") or "").lower()
                stem = pname[:-4] if pname.endswith(".exe") else pname
                if stem == key or pname == key:
                    proc.terminate()
                    closed += 1
            except Exception:  # noqa: BLE001
                continue
        if closed:
            self._record("app.close", level, "ok", f"关闭应用：{name}", {"matched": closed})
            return {"ok": True, "message": f"关了{closed}个 {name}", "count": closed}
        self._record("app.close", level, "error", f"没找到进程：{name}")
        return {"ok": False, "error": f"没找到叫「{name}」的进程"}

    # ---------- L3 系统 ----------

    def service(self, action: str, name: str, confirmed: bool = False) -> dict[str, Any]:
        ok, msg, level = self._gate("sys.service")
        if not ok:
            return {"ok": False, "error": msg}
        act = str(action or "status").strip().lower()
        act = {"状态": "status", "查看": "status", "开": "start", "启动": "start",
               "关": "stop", "停止": "stop", "重开": "restart"}.get(act, act)
        name = str(name or "").strip()
        if act not in ("status", "start", "stop", "restart"):
            return {"ok": False, "error": "服务动作只支持 status/start/stop/restart"}
        if not SERVICE_NAME.fullmatch(name):
            self._record("sys.service", level, "denied", f"服务名不合法：{name[:80]}")
            return {"ok": False, "error": "服务名不合法"}
        pending = self._confirm_required(
            "sys.service", confirmed, {"action": act, "name": name},
            f"{act} 服务「{name}」")
        if pending:
            return pending
        cmd = {
            "status": f"Get-Service -Name '{name}' | Format-List Name,Status,DisplayName",
            "start": f"Start-Service -Name '{name}'",
            "stop": f"Stop-Service -Name '{name}' -Force",
            "restart": f"Restart-Service -Name '{name}' -Force",
        }[act]
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                capture_output=True, text=True, timeout=45,
            )
            text = _clip((out.stdout or "") + (out.stderr or ""), 3000)
            result = {"ok": out.returncode == 0, "message": text.strip() or "没有输出",
                      "returncode": out.returncode}
            self._record("sys.service", level, "ok" if result["ok"] else "error",
                         f"服务 {act}：{name}", {"action": act, "name": name, "returncode": out.returncode})
            return result
        except Exception as exc:  # noqa: BLE001
            self._record("sys.service", level, "error", f"{name}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def registry(self, action: str, key: str, value: str = "", data: str = "",
                 confirmed: bool = False) -> dict[str, Any]:
        ok, msg, level = self._gate("sys.registry")
        if not ok:
            return {"ok": False, "error": msg}
        raw = str(key or "").strip()
        act = str(action or "read").strip().lower()
        act = {"读": "read", "查看": "read", "写": "write", "改": "write"}.get(act, act)
        if act not in ("read", "write"):
            return {"ok": False, "error": "只支持 read/write"}
        if not REG_HKCU.match(raw):
            self._record("sys.registry", level, "denied", f"只允许 HKCU：{raw[:80]}")
            return {"ok": False, "error": "注册表只接 HKCU，不碰 HKLM"}
        parts = re.split(r"\s*\\\s*", raw, maxsplit=1)
        if len(parts) != 2 or not parts[1]:
            return {"ok": False, "error": "用法：HKCU\\Software\\... [值名]"}
        subkey = parts[1].strip()
        if sys.platform != "win32":
            return {"ok": False, "error": "只有 Windows 上能读注册表"}
        pending = self._confirm_required(
            "sys.registry", confirmed,
            {"action": act, "key": raw, "value": value, "data": data},
            f"{'写' if act == 'write' else '读'}注册表「{raw}」")
        if pending:
            return pending
        try:
            import winreg
            if act == "read":
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as h:
                    try:
                        val = winreg.QueryValueEx(h, value)[0] if value else ""
                    except FileNotFoundError:
                        val = "(默认值不存在)"
                self._record("sys.registry", level, "ok", f"读注册表：{raw}", {"value": value})
                return {"ok": True, "message": f"{value or '(默认)'} = {val}", "value": val}
            if act == "write":
                with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_WRITE) as h:
                    winreg.SetValueEx(h, value, 0, winreg.REG_SZ, str(data))
                self._record("sys.registry", level, "ok", f"写注册表：{raw}", {"value": value})
                return {"ok": True, "message": f"写好了：{value} = {data}"}
            return {"ok": False, "error": "只支持 read/write"}
        except Exception as exc:  # noqa: BLE001
            self._record("sys.registry", level, "error", f"{raw}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def power(self, action: str, confirmed: bool = False) -> dict[str, Any]:
        ok, msg, level = self._gate("sys.power")
        if not ok:
            return {"ok": False, "error": msg}
        act = str(action or "").strip().lower()
        if act in ("锁屏", "lock"):
            cmd = ["rundll32.exe", "user32.dll,LockWorkStation"]
        elif act in ("睡眠", "sleep"):
            cmd = ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]
        elif act in ("重启", "restart"):
            cmd = ["shutdown", "/r", "/t", "30"]
        elif act in ("关机", "shutdown"):
            cmd = ["shutdown", "/s", "/t", "30"]
        elif act in ("取消", "cancel"):
            cmd = ["shutdown", "/a"]
        else:
            return {"ok": False, "error": "电源动作只支持 锁屏/睡眠/重启/关机/取消"}
        if act not in ("取消", "cancel"):
            pending = self._confirm_required(
                "sys.power", confirmed, {"action": act}, f"电源动作「{act}」")
            if pending:
                return pending
        try:
            subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            note = "（30 秒后执行，/电脑 电源 取消 可撤回）" if act in ("重启", "关机") else ""
            self._record("sys.power", level, "ok", f"电源动作：{act}{note}")
            return {"ok": True, "message": f"{act}{note}"}
        except Exception as exc:  # noqa: BLE001
            self._record("sys.power", level, "error", f"{act}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    # ---------- L4 命令 ----------

    def shell(self, command: str, confirmed: bool = False) -> dict[str, Any]:
        ok, msg, level = self._gate("sys.shell")
        if not ok:
            return {"ok": False, "error": msg}
        cfg = self._shell_cfg()
        if not bool(cfg.get("enabled", True)):
            self._record("sys.shell", level, "denied", "shell 开关关着")
            return {"ok": False, "error": "命令执行开关关着（bot.pc.shell.enabled）"}
        cmd = str(command or "").strip()
        if not cmd:
            return {"ok": False, "error": "要执行什么命令"}
        low = cmd.lower()
        blocked = [str(x).lower() for x in (cfg.get("blocked") or SHELL_BLOCK_DEFAULT)]
        if any(token in low for token in blocked):
            self._record("sys.shell", level, "denied", "命中灾难命令黑名单", {"cmd": cmd})
            return {"ok": False, "error": "这条命令在灾难黑名单里，不执行"}
        pending = self._confirm_required(
            "sys.shell", confirmed, {"command": cmd}, f"执行命令：{cmd[:80]}")
        if pending:
            return pending
        timeout = int(cfg.get("timeout_seconds", 60) or 60)
        max_chars = int(cfg.get("max_output_chars", 4000) or 4000)
        try:
            out = subprocess.run(
                cmd, shell=True, capture_output=True, text=True, timeout=timeout,
                cwd=str(Path.home()),
            )
            text = _clip((out.stdout or "") + (out.stderr or ""), max_chars)
            result = {"ok": out.returncode == 0, "message": text.strip() or "命令没有输出",
                      "returncode": out.returncode}
            self._record("sys.shell", level, "ok" if result["ok"] else "error",
                         f"执行命令：{cmd[:120]}", {"cmd": cmd[:240], "returncode": out.returncode})
            return result
        except subprocess.TimeoutExpired:
            self._record("sys.shell", level, "error", f"命令超时：{cmd[:120]}")
            return {"ok": False, "error": f"命令超过 {timeout} 秒，被我停了"}
        except Exception as exc:  # noqa: BLE001
            self._record("sys.shell", level, "error", f"{cmd[:120]}: {exc}")
            return {"ok": False, "error": friendly_error(str(exc))}

    def execute_pending(self, pending: dict[str, Any]) -> dict[str, Any]:
        """执行待确认的桌面动作；校验过期、能力和载荷哈希。"""
        if str(pending.get("kind") or "") != "desktop":
            return {"ok": False, "error": "不是桌面待确认动作"}
        try:
            expires = datetime.fromisoformat(str(pending.get("expires_at") or ""))
        except ValueError:
            return {"ok": False, "error": "确认时间不对，重新发一次"}
        if datetime.now() > expires:
            return {"ok": False, "error": "这个确认过期了，重新发一次"}
        cap = str(pending.get("cap") or "")
        args = pending.get("args") if isinstance(pending.get("args"), dict) else {}
        if cap not in IRREVERSIBLE:
            return {"ok": False, "error": "这个动作不需要确认，直接说命令就行"}
        if str(pending.get("hash") or "") != payload_hash(cap, args):
            return {"ok": False, "error": "动作参数变了，旧确认失效，重新发一次"}
        if cap == "sys.shell":
            return self.shell(str(args.get("command") or ""), confirmed=True)
        if cap == "sys.service":
            return self.service(str(args.get("action") or "status"),
                                str(args.get("name") or ""), confirmed=True)
        if cap == "sys.registry":
            return self.registry(str(args.get("action") or "read"),
                                 str(args.get("key") or ""),
                                 str(args.get("value") or ""),
                                 str(args.get("data") or ""), confirmed=True)
        if cap == "sys.power":
            return self.power(str(args.get("action") or ""), confirmed=True)
        if cap == "app.close":
            return self.close_app(str(args.get("name") or ""), confirmed=True)
        return {"ok": False, "error": "这个动作没有执行入口"}

    # ---------- 汇总 ----------

    def capabilities(self) -> str:
        levels = self.policy.allowed_levels()
        lines = [f"桌面控制：{'开' if self.enabled() else '关'}｜允许层级：{' / '.join(sorted(levels))}"]
        lines.append("可用：开应用、切窗口、截图、移动/点击/双击/右键/拖拽鼠标、输入、快捷键、滚动、窗口布局、剪贴板、界面树快照、元素动作、关应用、服务、注册表、电源、命令")
        lines.append("不做：密码/支付/永久删除/绕过权限；L4 命令带黑名单、60 秒超时和审计")
        lines.append("不可逆动作（关应用/服务/注册表/电源/命令）要先回「整」确认，参数一变旧确认失效")
        lines.append("")
        lines.append(self.policy.describe())
        return "\n".join(lines)
