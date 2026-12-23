# -*- coding: utf-8 -*-
"""P1 执行桥测试（2026-11-19）：只验映射，不碰真实文件/桌面。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_bridge import PcBridge  # noqa: E402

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


class FakeOps:
    def __init__(self):
        self.calls = []

    def list_dir(self, path, limit=200):
        self.calls.append(("list_dir", path, limit))
        return {"ok": True, "path": path, "entries": [], "count": 0}

    def search(self, keyword, roots=None, limit=50):
        self.calls.append(("search", keyword, roots, limit))
        return {"ok": True, "keyword": keyword, "hits": []}

    def read_text(self, path):
        self.calls.append(("read_text", path))
        return {"ok": True, "path": path, "text": "x"}

    def hash_file(self, path):
        self.calls.append(("hash_file", path))
        return {"ok": True, "sha256": "abc"}

    def plan_organize(self, root_name="desktop", dest_name="大肥鱼归档"):
        self.calls.append(("plan_organize", root_name, dest_name))
        return {"ok": True, "root_name": root_name, "actions": []}

    def execute_plan(self, plan):
        self.calls.append(("execute_plan", plan.get("root_name")))
        return {"ok": True, "moved": 0, "manifest": "m.json"}

    def copy(self, src, dst):
        self.calls.append(("copy", src, dst))
        return {"ok": True, "task_id": "t-copy"}

    def move(self, src, dst):
        self.calls.append(("move", src, dst))
        return {"ok": True, "task_id": "t-move"}

    def mkdir(self, path):
        self.calls.append(("mkdir", path))
        return {"ok": True, "path": path}

    def archive(self, src, dst):
        self.calls.append(("archive", src, dst))
        return {"ok": True, "task_id": "t-archive"}

    def trash(self, path):
        self.calls.append(("trash", path))
        return {"ok": True, "task_id": "t-trash"}

    def undo(self, task_id=""):
        self.calls.append(("undo", task_id))
        return {"ok": True, "task_id": task_id}


class FakeDesktop:
    def __init__(self):
        self.calls = []

    def open_app(self, name):
        self.calls.append(("open_app", name))
        return {"ok": True, "message": f"开了{name}"}

    def focus(self, title):
        self.calls.append(("focus", title))
        return {"ok": True}

    def screenshot(self):
        self.calls.append(("screenshot",))
        return {"ok": True, "path": "shot.png"}

    def click(self, x, y, button="left", clicks=1):
        self.calls.append(("click", x, y, button, clicks))
        return {"ok": True}

    def type_text(self, text):
        self.calls.append(("type", text))
        return {"ok": True}

    def hotkey(self, keys):
        self.calls.append(("hotkey", tuple(keys)))
        return {"ok": True}

    def shell(self, command, confirmed=False):
        self.calls.append(("shell", command, confirmed))
        return {"ok": True, "message": "done"}

    def cdp_open(self, url):
        self.calls.append(("cdp_open", url))
        return {"ok": True, "title": "页", "url": url}

    def cdp_info(self, title=""):
        self.calls.append(("cdp_info", title))
        return {"ok": True, "title": "页", "text": "正文"}

    def cdp_read(self, title=""):
        self.calls.append(("cdp_read", title))
        return {"ok": True, "title": "页", "question_count": 1}


def main() -> int:
    ops = FakeOps()
    desktop = FakeDesktop()
    bridge = PcBridge(ops, desktop)

    print("== 文件映射")
    check("file.list 可用", bridge.available("file.list"))
    check("file.list 参数", bridge.call("file.list", {"path": "下载", "limit": 5})["ok"])
    check("list 收到 limit", ops.calls[-1][2] == 5)
    check("file.search", bridge.call("file.search", {"keyword": "报告", "limit": 3})["ok"])
    check("file.read", bridge.call("file.read", {"path": "a.txt"})["ok"])
    check("file.hash", bridge.call("file.hash", {"path": "a.txt"})["ok"])
    check("file.copy", bridge.call("file.copy", {"src": "a", "dst": "b"})["ok"])
    check("file.move", bridge.call("file.move", {"src": "a", "dst": "b"})["ok"])
    check("file.mkdir", bridge.call("file.mkdir", {"path": "x"})["ok"])
    check("file.archive", bridge.call("file.archive", {"src": "a", "dst": "a.zip"})["ok"])
    check("file.trash", bridge.call("file.trash", {"path": "a"})["ok"])
    check("file.undo", bridge.call("file.undo", {"task_id": "t1"})["ok"])

    print("== 复合文件动作")
    check("file.organize_execute 可用", bridge.available("file.organize_execute"))
    result = bridge.call("file.organize_execute", {"root_name": "downloads"})
    check("先计划再执行", result["ok"] and ops.calls[-2][0] == "plan_organize"
          and ops.calls[-1][0] == "execute_plan")
    check("传入现成 plan 不重复计划", bridge.call(
        "file.organize_execute", {"plan": {"ok": True, "root_name": "desktop"}}
    )["ok"])

    print("== 桌面映射")
    check("app.launch", bridge.call("app.launch", {"name": "浏览器"})["ok"])
    check("app.focus", bridge.call("app.focus", {"title": "学习通"})["ok"])
    check("ui.screenshot", bridge.call("ui.screenshot", {})["ok"])
    check("ui.click", bridge.call("ui.click", {"x": 10, "y": 20, "clicks": 2})["ok"])
    check("ui.type", bridge.call("ui.type", {"text": "hello"})["ok"])
    check("ui.hotkey", bridge.call("ui.hotkey", {"keys": ["ctrl", "s"]})["ok"])
    check("sys.shell 透传 confirmed", bridge.call(
        "sys.shell", {"command": "echo hi", "confirmed": True})["ok"])
    check("shell 收到 confirmed", desktop.calls[-1] == ("shell", "echo hi", True))

    print("== CDP 单步")
    check("browser.cdp 可用", bridge.available("browser.cdp"))
    check("CDP 导航", bridge.call("browser.cdp", {
        "action": "open", "url": "https://example.com"})["ok"])
    check("CDP 读页面", bridge.call("browser.cdp", {"action": "info"})["ok"])
    check("CDP 读结构化", bridge.call("browser.cdp", {"action": "read"})["ok"])
    check("CDP 未知动作失败", not bridge.call("browser.cdp", {"action": "x"})["ok"])

    print("== fail closed")
    check("未知能力不可用", not bridge.available("made.up"))
    check("未知能力调用失败", not bridge.call("made.up", {})["ok"])
    check("空能力失败", not bridge.call("", {})["ok"])
    empty = PcBridge()
    check("没有文件管家时失败", not empty.call("file.list", {"path": "x"})["ok"])
    check("没有桌面时失败", not empty.call("ui.screenshot", {})["ok"])

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
