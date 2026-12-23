"""她的电脑手脚：截图、移动/点击/拖拽鼠标、在当前窗口打字、按快捷键、滚动、切窗口。

安全边界：
- 只允许主人私聊里明确要求
- 所有鼠标/键盘动作走 `pc_desktop` 的 pc_policy 与 pc_journal 审计
- 点击/输入/按快捷键/滚动不绕过 `ui.*` 权限；系统级动作仍单独确认
- 不执行任意系统命令、不删文件、不改系统设置
- 鼠标移到屏幕左上角会触发 pyautogui 的 failsafe，直接中断
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

ALLOWED_HOTKEYS = {
    ("ctrl", "a"), ("ctrl", "c"), ("ctrl", "v"), ("ctrl", "x"), ("ctrl", "z"),
    ("ctrl", "y"), ("ctrl", "s"), ("ctrl", "f"), ("ctrl", "tab"),
    ("ctrl", "shift", "s"), ("ctrl", "shift", "tab"),
    ("alt", "tab"), ("alt", "shift", "tab"),
    ("win", "d"), ("win", "e"),
    ("shift", "tab"),
    ("enter",), ("tab",), ("escape",), ("backspace",), ("delete",),
    ("space",), ("home",), ("end",), ("pageup",), ("pagedown",),
    ("up",), ("down",), ("left",), ("right",),
}


def _pyautogui():
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.15
    return pyautogui


def frame_is_black(image: Any) -> bool:
    """判断截到的是不是整屏黑（锁屏/显示器休眠时 Windows 会给黑帧）。

    只看平均亮度不够：锁屏画面有时会残留极小的一行白字，
    均值仍很低、方差却被抬高，结果把黑图当正常画面发出去。
    这里再加一层“暗像素占比”，只拦几乎全黑、没有实际画面的帧。
    """
    try:
        from PIL import ImageStat

        rgb = image.convert("RGB")
        small = rgb.resize((64, 64))
        colors = small.getcolors(64 * 64)
        dark_ratio = 0.0
        if colors:
            dark = sum(count for count, color in colors if max(color) < 24)
            dark_ratio = dark / float(64 * 64)
        stat = ImageStat.Stat(rgb)
        mean = sum(stat.mean) / 3.0
        stddev = sum(stat.stddev) / 3.0
        if mean < 5.0 and stddev < 12.0:
            return True
        # 黑屏上残留一小行白字：均值仍很低，但暗像素占比接近 99%。
        return mean < 6.0 and dark_ratio >= 0.985
    except Exception:  # noqa: BLE001
        return False


class Computer:
    def __init__(self, data_dir: Path, uia_factory: Any = None):
        self.dir = Path(data_dir) / "computer"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log = self.dir / "actions.jsonl"
        self._uia_factory = uia_factory
        self._uia_lock = threading.RLock()
        self._uia_snapshot: dict[str, Any] | None = None

    def _ok(self, message: str, **extra: Any) -> dict[str, Any]:
        self._record("ok", message)
        return {"ok": True, "message": message, **extra}

    def _err(self, message: str) -> dict[str, Any]:
        self._record("error", message)
        return {"ok": False, "message": message}

    def _record(self, status: str, message: str) -> None:
        try:
            with self.log.open("a", encoding="utf-8") as fh:
                import json
                fh.write(json.dumps(
                    {"ts": datetime.now().isoformat(timespec="seconds"),
                     "status": status, "message": message[:300]},
                    ensure_ascii=False,
                ) + "\n")
        except OSError as exc:
            _se.handle("computer.py::Computer._record::1", exc, level="log")

    def screenshot(self) -> dict[str, Any]:
        try:
            gui = _pyautogui()
            path = self.dir / f"screen_{datetime.now():%Y%m%d_%H%M%S}.png"
            image = gui.screenshot()
            if frame_is_black(image):
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    _se.handle("computer.py::Computer.screenshot::unlink", exc, level="log")
                return self._err(
                    "截到的是黑屏（电脑可能锁屏或显示器休眠）。"
                    "先在电脑上解锁/唤醒，再试 /截图。"
                )
            image.save(path)
            return {"ok": True, "message": "截好了", "path": str(path)}
        except Exception as exc:  # noqa: BLE001
            return self._err(f"截图失败：{exc}")

    def type_text(self, text: str) -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            return self._err("要输入什么")
        if len(text) > 2000:
            return self._err("一次最多输入 2000 字")
        try:
            import pyperclip

            gui = _pyautogui()
            old = ""
            try:
                old = pyperclip.paste()
            except Exception as exc:  # noqa: BLE001
                _se.handle("computer.py::Computer.type_text::1", exc, level="silent")
            pyperclip.copy(text)
            time.sleep(0.15)
            gui.hotkey("ctrl", "v")
            time.sleep(0.35)
            if old:
                try:
                    pyperclip.copy(old)
                except Exception as exc:  # noqa: BLE001
                    _se.handle("computer.py::Computer.type_text::2", exc, level="silent")
            return self._ok(f"在当前窗口输入了 {len(text)} 个字")
        except Exception as exc:  # noqa: BLE001
            return self._err(f"输入失败：{exc}")

    def hotkey(self, keys: list[str]) -> dict[str, Any]:
        keys = [str(k).lower().strip() for k in keys if str(k).strip()]
        if not keys:
            return self._err("按什么键")
        combo = tuple(keys)
        if combo not in ALLOWED_HOTKEYS:
            return self._err("这个快捷键不在安全白名单里：" + "+".join(keys))
        try:
            gui = _pyautogui()
            gui.hotkey(*keys)
            return self._ok("按了 +".join(keys))
        except Exception as exc:  # noqa: BLE001
            return self._err(f"按键失败：{exc}")

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        button = str(button or "left").lower()
        if button not in ("left", "right", "middle"):
            return self._err("鼠标键只支持左键/右键/中键")
        try:
            clicks = int(clicks)
        except (TypeError, ValueError):
            return self._err("点击次数只能是 1 或 2")
        if clicks not in (1, 2):
            return self._err("点击次数只能是 1 或 2")
        try:
            gui = _pyautogui()
            width, height = gui.size()
            if not (0 <= x < width and 0 <= y < height):
                return self._err(f"坐标超出屏幕：{x},{y}")
            gui.click(x=x, y=y, button=button, clicks=clicks)
            if clicks == 2:
                return self._ok(f"双击了 {x},{y}")
            if button == "right":
                return self._ok(f"右键点了 {x},{y}")
            if button == "middle":
                return self._ok(f"中键点了 {x},{y}")
            return self._ok(f"点了 {x},{y}")
        except Exception as exc:  # noqa: BLE001
            return self._err(f"点击失败：{exc}")

    def move(self, x: int, y: int, duration: float = 0.15) -> dict[str, Any]:
        try:
            gui = _pyautogui()
            width, height = gui.size()
            if not (0 <= x < width and 0 <= y < height):
                return self._err(f"坐标超出屏幕：{x},{y}")
            gui.moveTo(x=x, y=y, duration=max(0.0, min(1.0, float(duration))))
            return self._ok(f"鼠标移到了 {x},{y}")
        except Exception as exc:  # noqa: BLE001
            return self._err(f"移动鼠标失败：{exc}")

    def drag(self, x1: int, y1: int, x2: int, y2: int,
             duration: float = 0.35, button: str = "left") -> dict[str, Any]:
        button = str(button or "left").lower()
        if button not in ("left", "right", "middle"):
            return self._err("鼠标键只支持左键/右键/中键")
        try:
            gui = _pyautogui()
            width, height = gui.size()
            for x, y in ((x1, y1), (x2, y2)):
                if not (0 <= x < width and 0 <= y < height):
                    return self._err(f"坐标超出屏幕：{x},{y}")
            gui.moveTo(x=x1, y=y1, duration=0.15)
            gui.dragTo(x=x2, y=y2, duration=max(0.0, min(1.0, float(duration))), button=button)
            return self._ok(f"从 {x1},{y1} 拖到 {x2},{y2}")
        except Exception as exc:  # noqa: BLE001
            return self._err(f"拖拽失败：{exc}")

    def scroll(self, amount: int) -> dict[str, Any]:
        try:
            gui = _pyautogui()
            gui.scroll(int(amount))
            return self._ok("滚了一下" if amount > 0 else "往回滚了一下")
        except Exception as exc:  # noqa: BLE001
            return self._err(f"滚动失败：{exc}")

    def _enum_windows(self) -> list[dict[str, Any]]:
        """用 ctypes 枚举可见的顶层窗口（Windows 标准库，不引额外依赖）。"""
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        items: list[dict[str, Any]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                if not title:
                    return True
                rect = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                items.append(
                    {
                        "hwnd": int(hwnd),
                        "title": title,
                        "minimized": bool(user32.IsIconic(hwnd)),
                        "width": int(rect.right - rect.left),
                        "height": int(rect.bottom - rect.top),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                _se.handle("computer.py::Computer._enum_windows._cb::1", exc, level="silent")
            return True

        user32.EnumWindows(_cb, 0)
        return items

    def window_layout(self, action: str, title: str = "") -> dict[str, Any]:
        """窗口布局：左/右半屏、最大/最小/还原、居中；按标题找窗口。"""
        if not sys.platform.startswith("win"):
            return {"ok": False, "message": "只有 Windows 上能摆窗口"}
        act = str(action or "").strip().lower()
        aliases = {
            "左": "left", "左半": "left", "左半屏": "left", "左边": "left",
            "右": "right", "右半": "right", "右半屏": "right", "右边": "right",
            "上": "top", "上半": "top", "上半屏": "top",
            "下": "bottom", "下半": "bottom", "下半屏": "bottom",
            "最大": "maximize", "最大化": "maximize", "max": "maximize",
            "最小": "minimize", "最小化": "minimize", "min": "minimize",
            "还原": "restore", "恢复": "restore",
            "居中": "center", "中间": "center",
        }
        act = aliases.get(act, act)
        if act not in ("left", "right", "top", "bottom", "maximize", "minimize", "restore", "center"):
            return {"ok": False, "message": "布局只支持 左半/右半/上半/下半/最大化/最小化/还原/居中"}
        try:
            import ctypes
            import pygetwindow as gw
            query = str(title or "").strip().casefold()
            windows = [w for w in gw.getAllWindows() if (w.title or "").strip()]
            if query:
                windows = [w for w in windows if query in (w.title or "").casefold()]
            if not windows:
                return {"ok": False, "message": f"没找到标题含「{title}」的窗口" if title else "没找到可摆的窗口"}
            target = windows[0]
            if act == "maximize":
                target.maximize()
                return self._ok(f"最大化了：{target.title[:60]}")
            if act == "minimize":
                target.minimize()
                return self._ok(f"最小化了：{target.title[:60]}")
            if act == "restore":
                target.restore()
                return self._ok(f"还原了：{target.title[:60]}")
            screen_w = int(ctypes.windll.user32.GetSystemMetrics(0))
            screen_h = int(ctypes.windll.user32.GetSystemMetrics(1))
            if act == "left":
                rect = (0, 0, screen_w // 2, screen_h)
            elif act == "right":
                rect = (screen_w // 2, 0, screen_w // 2, screen_h)
            elif act == "top":
                rect = (0, 0, screen_w, screen_h // 2)
            elif act == "bottom":
                rect = (0, screen_h // 2, screen_w, screen_h // 2)
            else:
                w, h = int(screen_w * 0.7), int(screen_h * 0.7)
                rect = ((screen_w - w) // 2, (screen_h - h) // 2, w, h)
            if target.isMinimized:
                target.restore()
            x, y, w, h = rect
            target.moveTo(x, y)
            target.resizeTo(w, h)
            target.activate()
            return self._ok(f"{act}：{target.title[:60]}", rect=rect)
        except Exception as exc:  # noqa: BLE001
            return self._err(f"摆窗口失败：{exc}")

    def clipboard_read(self, max_chars: int = 4000) -> dict[str, Any]:
        """读剪贴板文本；限长，不写盘。"""
        try:
            import pyperclip
            text = str(pyperclip.paste() or "")
            clipped = text[:max(0, int(max_chars))]
            return {"ok": True, "text": clipped, "chars": len(text),
                    "truncated": len(text) > len(clipped)}
        except Exception as exc:  # noqa: BLE001
            return self._err(f"读剪贴板失败：{exc}")

    def clipboard_write(self, text: str, max_chars: int = 4000) -> dict[str, Any]:
        """写剪贴板文本；只接文本。"""
        text = str(text or "")
        if len(text) > max(1, int(max_chars)):
            return self._err(f"一次最多写 {max_chars} 字到剪贴板")
        try:
            import pyperclip
            pyperclip.copy(text)
            return self._ok(f"写进剪贴板了（{len(text)} 字）", chars=len(text))
        except Exception as exc:  # noqa: BLE001
            return self._err(f"写剪贴板失败：{exc}")

    # ---------- UIA 快照与元素动作（2026-11-19，参考 agent-desktop） ----------

    def _uia_module(self):
        if self._uia_factory is not None:
            return self._uia_factory()
        import uiautomation as auto  # 延迟导入，未装依赖时不影响其它功能
        auto.SetGlobalSearchTimeout(2.0)
        return auto

    def uia_available(self) -> bool:
        try:
            self._uia_module()
            return True
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _rect_dict(control: Any) -> dict[str, int]:
        try:
            rect = control.BoundingRectangle
            if rect is None:
                return {}
            return {"x": int(rect.left), "y": int(rect.top),
                    "w": int(rect.right - rect.left), "h": int(rect.bottom - rect.top)}
        except Exception:  # noqa: BLE001
            return {}

    def _uia_window(self, title: str = "") -> tuple[Any, str]:
        """按标题拿顶层 UIA 控件；没标题就用前台窗口。"""
        auto = self._uia_module()
        query = str(title or "").strip().casefold()
        if query:
            windows = [w for w in self._enum_windows()
                       if query in str(w.get("title") or "").casefold()]
            if not windows:
                raise LookupError(f"没找到标题含「{title}」的窗口")
            exact = [w for w in windows if str(w.get("title") or "").casefold() == query]
            target = (exact or windows)[0]
            control = auto.ControlFromHandle(int(target["hwnd"]))
            if control is None:
                raise LookupError("窗口找到了，但 UIA 读不到它的树")
            return control, str(target.get("title") or title)
        active = auto.GetForegroundControl()
        if active is None:
            raise LookupError("当前没有前台窗口")
        return active, str(getattr(active, "Name", "") or "当前窗口")

    def uia_snapshot(self, title: str = "", max_depth: int = 6,
                     max_nodes: int = 150) -> dict[str, Any]:
        """读一棵 UIA 树，返回带 ref 的节点；不点、不输入、不抢焦点。"""
        if not sys.platform.startswith("win"):
            return self._err("只有 Windows 上能读 UIA 树")
        try:
            depth_limit = max(1, min(10, int(max_depth or 6)))
            node_limit = max(20, min(400, int(max_nodes or 150)))
        except (TypeError, ValueError):
            depth_limit, node_limit = 6, 150
        with self._uia_lock:
            try:
                root, window_title = self._uia_window(title)
                snap_id = f"s{datetime.now():%H%M%S}{int(time.time() * 1000) % 1000:03d}"
                nodes: list[dict[str, Any]] = []
                controls: dict[str, Any] = {}

                def walk(control: Any, depth: int) -> None:
                    if len(nodes) >= node_limit:
                        return
                    ref = f"{snap_id}:s{len(nodes)}"
                    rect = self._rect_dict(control)
                    name = str(getattr(control, "Name", "") or "")
                    ctype = str(getattr(control, "ControlTypeName", "") or "")
                    password = bool(getattr(control, "IsPassword", False))
                    # 只读 ValuePattern 给地址栏/输入框做证据；密码框绝不读值。
                    value = ""
                    if not password:
                        try:
                            pattern = control.GetValuePattern()
                            value = str(getattr(pattern, "Value", "") or "")[:300]
                        except Exception:  # noqa: BLE001
                            value = ""
                    nodes.append({
                        "ref": ref,
                        "type": ctype,
                        "name": name[:160],
                        "automation_id": str(getattr(control, "AutomationId", "") or "")[:80],
                        "class": str(getattr(control, "ClassName", "") or "")[:80],
                        "value": value,
                        "password": password,
                        "enabled": bool(getattr(control, "IsEnabled", True)),
                        "offscreen": bool(getattr(control, "IsOffscreen", False)),
                        **rect,
                    })
                    controls[ref] = control
                    if depth >= depth_limit:
                        return
                    try:
                        children = control.GetChildren()
                    except Exception:  # noqa: BLE001
                        return
                    for child in list(children or []):
                        if len(nodes) >= node_limit:
                            break
                        walk(child, depth + 1)

                walk(root, 0)
                self._uia_snapshot = {
                    "id": snap_id,
                    "window": window_title,
                    "created": time.monotonic(),
                    "nodes": nodes,
                    "controls": controls,
                }
                text = "\n".join(
                    f"{item['ref']} [{item['type']}] {item['name'] or '(无名)'}"
                    for item in nodes[:30]
                )
                return {"ok": True, "message": f"读了「{window_title}」的界面树，共 {len(nodes)} 个节点",
                        "snapshot_id": snap_id, "window": window_title,
                        "count": len(nodes), "nodes": nodes, "text": text}
            except Exception as exc:  # noqa: BLE001
                return self._err(f"读 UIA 树失败：{exc}")

    def uia_action(self, ref: str, action: str, text: str = "",
                   snapshot_id: str = "") -> dict[str, Any]:
        """按 ref 做一次 UIA 动作；快照过期/找不到/多匹配都拒绝。"""
        target = str(ref or "").strip()
        act = str(action or "click").strip().lower()
        act = {"点": "click", "点击": "click", "输入": "type", "写": "type",
               "改": "set_value", "聚焦": "focus", "展开": "expand",
               "收起": "collapse", "选择": "select", "勾选": "toggle"}.get(act, act)
        allowed = {"click", "type", "set_value", "focus", "expand", "collapse", "select", "toggle"}
        if act not in allowed:
            return self._err("元素动作只支持 click/type/set_value/focus/expand/collapse/select/toggle")
        with self._uia_lock:
            snap = self._uia_snapshot
            if not snap:
                return {"ok": False, "error": "STALE_REF：先发 /电脑 快照 读一棵树"}
            if time.monotonic() - float(snap.get("created") or 0) > 120:
                self._uia_snapshot = None
                return {"ok": False, "error": "STALE_REF：快照超过 120 秒，重新发 /电脑 快照"}
            sid = str(snap.get("id") or "")
            if snapshot_id and str(snapshot_id) != sid:
                return {"ok": False, "error": "STALE_REF：快照编号不匹配，重新发 /电脑 快照"}
            controls = snap.get("controls") or {}
            if target.startswith("name:"):
                wanted = target[5:].strip().casefold()
                matches = [item for item in (snap.get("nodes") or [])
                           if str(item.get("name") or "").casefold() == wanted]
                if not matches:
                    return {"ok": False, "error": "STALE_REF：没有叫这个的元素"}
                if len(matches) > 1:
                    return {"ok": False, "error": "AMBIGUOUS_TARGET：同名元素不止一个，请用 ref 指定"}
                target = str(matches[0]["ref"])
            control = controls.get(target)
            if control is None:
                return {"ok": False, "error": "STALE_REF：这个 ref 不在当前快照里"}
            if getattr(control, "IsPassword", False):
                return {"ok": False, "error": "密码框不碰"}
            try:
                if act == "focus":
                    control.SetFocus()
                elif act in ("type", "set_value"):
                    body = str(text or "")
                    if not body:
                        return {"ok": False, "error": "要输入什么"}
                    if len(body) > 2000:
                        return {"ok": False, "error": "一次最多输入 2000 字"}
                    control.SetFocus()
                    try:
                        pattern = control.GetValuePattern()
                        pattern.SetValue(body)
                    except Exception:  # noqa: BLE001
                        control.SendKeys(body)
                elif act == "click":
                    try:
                        control.GetInvokePattern().Invoke()
                    except Exception:  # noqa: BLE001
                        control.Click()
                elif act == "expand":
                    control.GetExpandCollapsePattern().Expand()
                elif act == "collapse":
                    control.GetExpandCollapsePattern().Collapse()
                elif act == "select":
                    control.GetSelectionItemPattern().Select()
                elif act == "toggle":
                    control.GetTogglePattern().Toggle()
                else:
                    return {"ok": False, "error": "元素动作不支持：" + act}
            except Exception as exc:  # noqa: BLE001
                return self._err(f"元素动作失败：{exc}")
            # 动作可能改变树，之后再用旧 ref 一律拒绝。
            self._uia_snapshot = None
            return self._ok(f"元素动作完成：{act} {target}", ref=target, action=act,
                            invalidated=True)

    def list_windows(self, limit: int = 30) -> dict[str, Any]:
        """列出当前开着的窗口，前台那个排第一，方便她'看见'桌面有什么。"""
        import sys

        if not sys.platform.startswith("win"):
            return {"ok": False, "message": "只有 Windows 上能列窗口"}
        try:
            items = self._enum_windows()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"列窗口失败：{exc}"}
        active = self.active_window().get("title") or ""
        items.sort(key=lambda w: (w["title"] != active, w["title"].lower()))
        try:
            limit = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            limit = 30
        shown = items[:limit]
        lines = [f"{w['title']}" for w in shown]
        msg = f"现在开着 {len(items)} 个窗口" if items else "没看到打开的窗口"
        return {
            "ok": True,
            "message": msg,
            "count": len(items),
            "active": active,
            "windows": shown,
            "text": "\n".join(lines),
        }

    def active_window(self) -> dict[str, Any]:
        """取当前前台窗口的标题，她是先知道自己在跟谁打交道。"""
        try:
            import ctypes

            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            hwnd = user32.GetForegroundWindow()
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return {"ok": False, "message": "当前没有前台窗口"}
            return {"ok": True, "message": title, "hwnd": int(hwnd), "title": title}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"取前台窗口失败：{exc}"}

    def focus_window(self, title: str) -> dict[str, Any]:
        title = (title or "").strip()
        if not title:
            return self._err("切到哪个窗口")
        try:
            import pygetwindow as gw
            windows = [w for w in gw.getAllWindows() if title.lower() in (w.title or "").lower()]
            if not windows:
                return self._err(f"没找到标题含「{title}」的窗口")
            target = windows[0]
            if target.isMinimized:
                try:
                    target.restore()
                except Exception as exc:  # noqa: BLE001
                    _se.handle("computer.py::focus_window::restore", exc, level="silent")
            # pygetwindow 的 activate 在 Win11 前台锁下会抛 code 0；
            # 它不一定是失败，用 Win32 再确认/补救一次，别让命令看起来成功但没切过去。
            try:
                target.activate()
            except Exception as exc:  # noqa: BLE001
                _se.handle("computer.py::focus_window::activate", exc, level="silent")
            hwnd = int(getattr(target, "_hWnd", 0) or 0)
            if hwnd:
                try:
                    import win32con
                    import win32gui
                    if win32gui.IsIconic(hwnd):
                        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                    foreground = win32gui.GetForegroundWindow()
                    if foreground != hwnd:
                        fg_tid = win32gui.GetWindowThreadProcessId(foreground)[0]
                        my_tid = win32gui.GetCurrentThreadId()
                        attached = bool(fg_tid and fg_tid != my_tid)
                        if attached:
                            win32gui.AttachThreadInput(fg_tid, my_tid, True)
                        try:
                            win32gui.SetForegroundWindow(hwnd)
                            win32gui.BringWindowToTop(hwnd)
                        finally:
                            if attached:
                                win32gui.AttachThreadInput(fg_tid, my_tid, False)
                except Exception as exc:  # noqa: BLE001
                    _se.handle("computer.py::focus_window::win32", exc, level="silent")
            time.sleep(0.25)
            if hwnd:
                try:
                    import win32gui
                    if win32gui.GetForegroundWindow() != hwnd:
                        return self._err(f"窗口找到了但没能抢到前台：{title[:60]}")
                except Exception as exc:  # noqa: BLE001
                    _se.handle("computer.py::focus_window::check", exc, level="silent")
            return self._ok(f"切到了：{target.title[:60]}")
        except Exception as exc:  # noqa: BLE001
            return self._err(f"切窗口失败：{exc}")
