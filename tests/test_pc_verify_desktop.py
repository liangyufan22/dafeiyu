# -*- coding: utf-8 -*-
"""P2 桌面验收器测试（2026-11-19）：不碰真桌面，只吃假 desktop。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_verify import DesktopVerifier, verify, verify_many  # noqa: E402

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
    def __init__(self, windows=None, nodes=None, clipboard=""):
        self.windows = windows or [
            {"title": "学习通 - Google Chrome"},
            {"title": "微信"},
        ]
        self.nodes = nodes or [
            {"ref": "s0:1", "type": "ButtonControl", "name": "登录",
             "automation_id": "loginBtn", "class": "Button"},
            {"ref": "s0:2", "type": "EditControl", "name": "账号",
             "automation_id": "account", "class": "Edit", "value": "user@example.com"},
            {"ref": "s0:3", "type": "TextControl", "name": "计算机网络作业",
             "automation_id": "", "class": "Text"},
        ]
        self.clipboard_text = clipboard

    def inspect(self):
        return {"ok": True, "active": "学习通 - Google Chrome",
                "count": len(self.windows), "windows": self.windows}

    def snapshot(self, title="", max_nodes=240):
        return {"ok": True, "window": title or "当前窗口", "nodes": self.nodes}

    def clipboard(self, action="read", text=""):
        if action == "read":
            return {"ok": True, "text": self.clipboard_text}
        return {"ok": True}

    def page_info(self, title=""):
        return {"ok": True, "title": "计算机网络 - 学习通",
                "url": "https://mooc.example.edu/course/123",
                "text": "计算机网络作业 第一章 提交截止 12月1日",
                "count": 300}


def main() -> int:
    d = FakeDesktop(clipboard="大肥鱼验收完成")
    print("== 窗口")
    r = verify({"type": "window_exists", "title": "学习通"}, desktop=d)
    check("窗口存在", r.ok, r.detail)
    r = verify({"type": "window_exists", "title": "不存在的窗口"}, desktop=d)
    check("窗口不存在 -> fail", not r.ok, r.detail)
    r = verify({"type": "window_active", "title": "学习通"}, desktop=d)
    check("窗口在前台", r.ok, r.detail)
    r = verify({"type": "window_active", "title": "微信"}, desktop=d)
    check("窗口不在前台 -> fail", not r.ok, r.detail)

    print("== UIA 元素")
    r = verify({"type": "ui_element", "title": "学习通", "name": "登录"}, desktop=d)
    check("按名字找元素", r.ok, r.detail)
    r = verify({"type": "ui_element", "title": "学习通", "automation_id": "account"}, desktop=d)
    check("按 automation_id 找", r.ok, r.detail)
    r = verify({"type": "ui_element", "title": "学习通", "name": "不存在"}, desktop=d)
    check("元素不存在 -> fail", not r.ok, r.detail)
    r = verify({"type": "ui_element", "title": "学习通", "control_type": "Button",
                "require_unique": True}, desktop=d)
    check("唯一匹配", r.ok, r.detail)
    dup = FakeDesktop(nodes=[
        {"name": "登录", "automation_id": "a", "type": "ButtonControl", "class": "Button"},
        {"name": "登录", "automation_id": "b", "type": "ButtonControl", "class": "Button"},
    ])
    r = verify({"type": "ui_element", "title": "学习通", "name": "登录",
                "require_unique": True}, desktop=dup)
    check("重复匹配 -> fail", not r.ok, r.detail)
    r = verify({"type": "ui_text", "title": "学习通", "text": "计算机网络"}, desktop=d)
    check("界面文字存在", r.ok, r.detail)
    r = verify({"type": "ui_text", "title": "学习通", "text": "不存在的字"}, desktop=d)
    check("界面文字不存在 -> fail", not r.ok, r.detail)
    r = verify({"type": "ui_value", "title": "学习通", "automation_id": "account",
                "expect": "user@example.com", "equals": True}, desktop=d)
    check("输入框值精确匹配", r.ok, r.detail)
    r = verify({"type": "ui_value", "title": "学习通", "automation_id": "account",
                "expect": "other@example.com", "equals": True}, desktop=d)
    check("输入框值不匹配 -> fail", not r.ok, r.detail)
    r = verify({"type": "ui_value", "title": "学习通", "name": "账号",
                "expect": "user@", "equals": False}, desktop=d)
    check("输入框值包含", r.ok, r.detail)
    r = verify({"type": "ui_element", "title": "学习通", "name": "账号",
                "visible": True}, desktop=d)
    check("可见元素", r.ok, r.detail)

    print("== 剪贴板")
    r = verify({"type": "clipboard_contains", "text": "验收完成"}, desktop=d)
    check("剪贴板包含", r.ok, r.detail)
    r = verify({"type": "clipboard_equals", "text": "大肥鱼验收完成"}, desktop=d)
    check("剪贴板相等", r.ok, r.detail)
    r = verify({"type": "clipboard_equals", "text": "别的"}, desktop=d)
    check("剪贴板不等 -> fail", not r.ok, r.detail)

    print("== 网页页面")
    r = verify({"type": "page_url_contains", "text": "mooc.example.edu"}, desktop=d)
    check("网页地址含域名", r.ok, r.detail)
    r = verify({"type": "page_url_equals",
                "text": "https://mooc.example.edu/course/123"}, desktop=d)
    check("网页地址相等", r.ok, r.detail)
    r = verify({"type": "page_title_contains", "text": "计算机网络"}, desktop=d)
    check("网页标题含课程", r.ok, r.detail)
    r = verify({"type": "page_text_contains", "text": "提交截止"}, desktop=d)
    check("网页正文含截止", r.ok, r.detail)
    r = verify({"type": "page_text_contains", "text": "不存在的作业"}, desktop=d)
    check("网页正文不含 -> fail", not r.ok, r.detail)
    r = verify({"type": "page_url_contains", "text": "mooc.example.edu"})
    check("没有 desktop 读网页 fail", not r.ok, r.detail)

    print("== 进程")
    own = Path(sys.executable).stem
    r = verify({"type": "process_running", "name": own}, desktop=d)
    check("当前进程在跑", r.ok, r.detail)
    r = verify({"type": "process_running", "name": "肯定不存在的进程名-xyz"}, desktop=d)
    check("不存在进程 -> fail", not r.ok, r.detail)

    print("== 组合与 fail closed")
    r = verify({"type": "all", "checks": [
        {"type": "window_exists", "title": "学习通"},
        {"type": "ui_element", "title": "学习通", "name": "登录"},
    ]}, desktop=d)
    check("all 递归拿到 desktop", r.ok, r.detail)
    r = verify_many([{"type": "window_exists", "title": "微信"}], desktop=d)
    check("verify_many 拿到 desktop", r.ok, r.detail)
    r = verify({"type": "window_exists", "title": "学习通"})
    check("没有 desktop fail closed", not r.ok, r.detail)
    r = verify({"type": "ui_element", "title": "学习通", "name": "登录"})
    check("没有 desktop 读 UIA fail", not r.ok, r.detail)
    v = DesktopVerifier(d)
    check("DesktopVerifier 可调用", v({"type": "window_exists", "title": "学习通"}).ok)
    check("DesktopVerifier 空桌面失败", not DesktopVerifier()(
        {"type": "window_exists", "title": "学习通"}).ok)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
