# -*- coding: utf-8 -*-
"""P5 页面流程测试（2026-11-19）：不碰真桌面，只验顺序、停止和脚本解析。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.browser_flow import BrowserFlow, parse_script  # noqa: E402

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
        self.text = ""
        self.url = ""

    def open_url(self, url):
        self.calls.append(("open", url))
        self.url = url
        return {"ok": True, "message": f"开了 {url}", "url": url}

    def page_click(self, text):
        self.calls.append(("click", text))
        if text == "坏按钮":
            return {"ok": False, "error": "同名按钮不止一个"}
        return {"ok": True, "message": f"点了 {text}"}

    def page_type(self, label, text):
        self.calls.append(("type", label, text))
        if label == "密码":
            return {"ok": False, "error": "密码框不填"}
        self.text = f"{self.text} {label}={text} 计算机网络"
        return {"ok": True, "message": f"填了 {label}"}

    def page_info(self):
        return {"ok": True, "title": "学习通", "url": self.url,
                "text": self.text, "count": 10}


def main() -> int:
    print("== 脚本解析")
    actions = parse_script("打开 https://mooc.example.edu | 点击 登录 | "
                           "输入 账号=20260001 | 看到 计算机网络")
    check("解析出 4 步", len(actions) == 4, str(actions))
    check("打开是 open", actions[0] == {"kind": "open", "url": "https://mooc.example.edu"})
    check("点击是 click", actions[1] == {"kind": "click", "text": "登录"})
    check("输入拆标签和值", actions[2] == {"kind": "type", "label": "账号", "text": "20260001"})
    check("看到是 wait", actions[3] == {"kind": "wait", "text": "计算机网络"})
    try:
        parse_script("")
        check("空脚本报错", False)
    except ValueError:
        check("空脚本报错", True)
    try:
        parse_script("打开")
        check("打开缺网址报错", False)
    except ValueError:
        check("打开缺网址报错", True)
    try:
        parse_script("乱写 东西")
        check("不认识动作报错", False)
    except ValueError:
        check("不认识动作报错", True)

    print("== 流程执行")
    desk = FakeDesktop()
    result = BrowserFlow(desk).run(actions)
    check("流程成功", result.get("ok") is True, str(result))
    check("按顺序执行", [c[0] for c in desk.calls] == ["open", "click", "type"],
          str(desk.calls))
    check("等待看到文字", "计算机网络" in str(result.get("text")), str(result))
    check("日志有 4 步", result.get("steps") == 4, str(result))

    desk = FakeDesktop()
    result = BrowserFlow(desk).run([
        {"kind": "open", "url": "https://mooc.example.edu"},
        {"kind": "click", "text": "坏按钮"},
        {"kind": "type", "label": "账号", "text": "20260001"},
    ])
    check("坏按钮让流程停下", result.get("ok") is False, str(result))
    check("停下后不再填", ("type", "账号", "20260001") not in desk.calls, str(desk.calls))
    check("失败标出步骤", result.get("step") == 2, str(result))

    desk = FakeDesktop()
    result = BrowserFlow(desk).run([
        {"kind": "type", "label": "密码", "text": "secret"},
    ])
    check("密码框在流程里也拒绝", result.get("ok") is False, str(result))

    result = BrowserFlow(None).run([{"kind": "open", "url": "https://x"}])
    check("没有桌面失败", result.get("ok") is False, str(result))

    result = BrowserFlow(desk).run([{"kind": "乱写"}])
    check("未知动作失败", result.get("ok") is False, str(result))
    check("超过 20 步解析拒绝", _too_many() is True)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


def _too_many() -> bool:
    try:
        parse_script(" | ".join(["点击 登录"] * 21))
        return False
    except ValueError:
        return True


if __name__ == "__main__":
    raise SystemExit(main())
