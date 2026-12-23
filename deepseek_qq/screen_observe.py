# -*- coding: utf-8 -*-
"""屏幕观察：把“截图”升级成“看一眼并读出来”（2026-11-19，P0）。

边界：
- 只在主人私聊调用；群里不截、不报桌面。
- 黑屏/锁屏直接返回失败，不发黑图。
- 敏感窗口（银行/支付/密码/私聊/无痕）不读画面，只报“敏感窗口”。
- 只按需看，不连续录屏；截图保留在 data/computer，按现有清理策略处理。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from . import vision

log = logging.getLogger(__name__)

SCREEN_PROMPT = (
    "这是这台电脑的屏幕。只描述你看得到的东西："
    "当前主要在用哪个应用、画面上最明显的区域或窗口、有没有正在发生的变化。"
    "不要猜主人的意图，不要读密码/支付/聊天内容，不要编。"
    "最多三句话；看不清就说看不清。"
)

SENSITIVE_TITLE = (
    "银行", "支付", "支付宝", "微信支付", "密码", "登录", "验证码",
    "authenticator", "keepass", "1password", "bitwarden", "wallet",
    "私聊", "secret", "incognito", "无痕",
)


def _is_sensitive(title: str) -> bool:
    low = str(title or "").lower()
    return any(word.lower() in low for word in SENSITIVE_TITLE)


class ScreenObserver:
    """一个 Brain 一个实例。用 PcDesktop 的截图闸，不绕过 pc_policy。"""

    def __init__(self, desktop: Any, llm: Any, cfg: Any | None = None):
        self.desktop = desktop
        self.llm = llm
        self.cfg = cfg

    def _policy_check(self) -> dict[str, Any] | None:
        policy = getattr(self.desktop, "policy", None)
        if policy is None or not hasattr(policy, "can"):
            return None
        try:
            ok, why = policy.can("ui.observe")
        except Exception as exc:  # noqa: BLE001
            log.debug("屏幕观察权限检查失败：%s", exc)
            return {"ok": False, "error": "屏幕观察权限检查失败"}
        if not ok:
            return {"ok": False, "error": why}
        return None

    def observe(self, mode: str = "both", max_chars: int = 1200) -> dict[str, Any]:
        denied = self._policy_check()
        if denied:
            return denied
        shot = self.desktop.screenshot()
        if not shot.get("ok"):
            return {
                "ok": False,
                "error": str(shot.get("error") or shot.get("message") or "截不到屏幕"),
                "path": "",
            }
        path = str(shot.get("path") or "")
        active = ""
        windows: list[str] = []
        try:
            inspect = self.desktop.inspect()
            if inspect.get("ok"):
                active = str(inspect.get("active") or "")
                windows = [
                    str(item.get("title") or "")[:50]
                    for item in (inspect.get("windows") or [])
                    if item.get("title")
                ][:8]
        except Exception as exc:  # noqa: BLE001
            log.debug("读窗口失败：%s", exc)

        result: dict[str, Any] = {
            "ok": True,
            "path": path,
            "active": active,
            "windows": windows,
            "summary": "",
            "ocr": "",
            "sensitive": _is_sensitive(active),
            "mode": mode,
        }
        if result["sensitive"]:
            result["summary"] = "前台是敏感窗口，我不细看。"
            return result
        if not path:
            result["summary"] = "截到了，但没拿到图片路径。"
            return result

        want_summary = mode in ("both", "summary", "画", "画面")
        want_ocr = mode in ("both", "ocr", "字", "文字")
        if want_summary:
            try:
                result["summary"] = vision.describe(path, self.llm, SCREEN_PROMPT, max_side=1024).strip()
            except Exception as exc:  # noqa: BLE001
                log.warning("看屏幕画面失败：%s", exc)
        if want_ocr:
            try:
                result["ocr"] = vision.read_text(path, self.llm, max_side=1400, max_chars=max_chars).strip()
            except Exception as exc:  # noqa: BLE001
                log.warning("读屏幕文字失败：%s", exc)
        return result

    def render(self, result: dict[str, Any]) -> str:
        if not result.get("ok"):
            return str(result.get("error") or "屏幕没看成")
        active = str(result.get("active") or "").strip()
        summary = str(result.get("summary") or "").strip()
        ocr = str(result.get("ocr") or "").strip()
        lines: list[str] = []
        if active:
            lines.append(f"前台是「{active}」。")
        elif result.get("windows"):
            lines.append("前台没抓到，但开着这些窗口：")
            lines.extend(f"- {t}" for t in result["windows"][:5])
        if summary:
            lines.append("画面：" + summary)
        if ocr:
            lines.append("屏幕上的字：" + ocr[:800])
        if not summary and not ocr:
            lines.append("我截到了，但这一眼没读出内容。")
        lines.append("（只看了这一眼，没一直盯着。）")
        return "\n".join(lines)
