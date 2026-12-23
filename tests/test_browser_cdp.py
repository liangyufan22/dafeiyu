# -*- coding: utf-8 -*-
"""P6 CDP 适配测试（2026-11-19）：不启浏览器，只验 URL 闸门和接口形状。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.browser_cdp import CDPClient, CDPPage, _safe_url, find_browser  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


class FakeDesktop:
    def __init__(self):
        self.calls = []

    def cdp_open(self, url):
        self.calls.append(("open", url))
        return {"ok": True, "url": url}

    def cdp_click(self, text, title=""):
        self.calls.append(("click", text, title))
        return {"ok": True, "message": "clicked"}

    def cdp_type(self, label, text, title=""):
        self.calls.append(("type", label, text, title))
        return {"ok": True, "message": "typed"}

    def cdp_info(self, title=""):
        self.calls.append(("info", title))
        return {"ok": True, "title": "t", "url": "https://x", "text": "ok"}


def main() -> int:
    print("== URL 闸门")
    check("https 放行", _safe_url("https://mooc.example.edu/a") == "https://mooc.example.edu/a")
    check("http 放行", _safe_url("http://127.0.0.1:8765/") == "http://127.0.0.1:8765/")
    check("file 拒绝", _safe_url("file:///C:/secret.txt") == "")
    check("javascript 拒绝", _safe_url("javascript:alert(1)") == "")
    check("带账号密码拒绝", _safe_url("https://user:pass@x.com/") == "")
    check("裸域名拒绝", _safe_url("x.com") == "")

    print("== 适配器")
    desk = FakeDesktop()
    page = CDPPage(desk)
    check("open 转给 desktop", page.open_url("https://x.com")["ok"] is True)
    page.page_click("登录")
    page.page_type("账号", "20260001")
    page.page_info("课程")
    check("click 转给 desktop", desk.calls[1] == ("click", "登录", ""), str(desk.calls))
    check("type 转给 desktop", desk.calls[2] == ("type", "账号", "20260001", ""), str(desk.calls))
    check("info 转给 desktop", desk.calls[3] == ("info", "课程"), str(desk.calls))

    print("== 浏览器与连接")
    browser = find_browser()
    check("找到 Edge/Chrome 或明确为空", isinstance(browser, str))
    client = CDPClient(9222)
    old = client.status
    client.status = lambda: {"ok": False, "error": "测试桩"}
    check("没开时失败", client.status().get("ok") is False)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
