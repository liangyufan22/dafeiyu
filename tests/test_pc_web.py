# -*- coding: utf-8 -*-
"""浏览器页面层测试（2026-11-19）：不真开浏览器，只验 URL 读取、脱敏和打开边界。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_desktop import PcDesktop, redact_url  # noqa: E402
from deepseek_qq.pc_journal import PcJournal  # noqa: E402
from deepseek_qq.pc_policy import PcPolicy  # noqa: E402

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


class FakeCfg:
    def __init__(self, data: dict):
        self.data = data

    def get(self, path: str, default=None):
        node = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


class FakeComputer:
    def __init__(self):
        self.actions = []

    def uia_snapshot(self, title="", max_depth=6, max_nodes=150):
        return {
            "ok": True,
            "window": "计算机网络 - 学习通 - Google Chrome",
            "count": 7,
            "nodes": [
                {"ref": "s:0", "type": "EditControl", "name": "Address and search bar",
                 "automation_id": "address-bar", "class": "Edit",
                 "value": "https://mooc.example.edu/course/123?token=SECRET&x=1",
                 "password": False},
                {"ref": "s:1", "type": "TextControl", "name": "计算机网络作业",
                 "automation_id": "", "class": "Text", "value": "", "password": False},
                {"ref": "s:2", "type": "ButtonControl", "name": "登录",
                 "automation_id": "login", "class": "Button", "value": "", "password": False},
                {"ref": "s:3", "type": "ButtonControl", "name": "提交",
                 "automation_id": "submit1", "class": "Button", "value": "", "password": False},
                {"ref": "s:4", "type": "ButtonControl", "name": "提交",
                 "automation_id": "submit2", "class": "Button", "value": "", "password": False},
                {"ref": "s:5", "type": "EditControl", "name": "账号",
                 "automation_id": "account", "class": "Edit", "value": "", "password": False},
                {"ref": "s:6", "type": "EditControl", "name": "密码",
                 "automation_id": "password", "class": "Edit",
                 "value": "不该读到的密码", "password": True},
            ],
        }

    def uia_action(self, ref, action, text="", snapshot_id=""):
        self.actions.append((ref, action, text))
        return {"ok": True, "message": f"{action}:{ref}"}


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pc-web-") as td:
        base = Path(td)
        cfg = FakeCfg({"bot": {
            "owner_qq": "123456",
            "data_dir": str(base / "data"),
            "pc": {"enabled": True, "allow_l1": True, "allow_l2": True,
                   "allow_l3": False, "allow_l4": False,
                   "desktop": {"enabled": True, "screenshot": True}},
        }})
        pol = PcPolicy(cfg, project_root=base)
        journal = PcJournal(base / "data")
        comp = FakeComputer()
        desk = PcDesktop(pol, journal, comp, base / "data")

        print("== URL 脱敏")
        safe = redact_url("https://mooc.example.edu/course/123?token=SECRET&x=1")
        check("token 被抹掉", "SECRET" not in safe, safe)
        check("保留 host/path", "mooc.example.edu" in safe and "/course/123" in safe, safe)
        check("file 协议拒绝", redact_url("file:///C:/secret.txt") == "")
        check("javascript 拒绝", redact_url("javascript:alert(1)") == "")

        print("== 页面读取")
        page = desk.page_info()
        check("读到网页", page.get("ok") is True, str(page))
        check("地址栏 URL 读到", "mooc.example.edu" in str(page.get("url")), str(page))
        check("token 不落证据", "SECRET" not in str(page.get("url")), str(page))
        check("标题读到", "学习通" in str(page.get("title")), str(page))
        check("正文读到", "计算机网络作业" in str(page.get("text")), str(page))
        check("密码框内容不进正文", "不该读到的密码" not in str(page.get("text")), str(page))
        check("页面审计写入", any(r.get("cap") == "ui.page" for r in journal.recent(10)))

        print("== 页面动作")
        result = desk.page_click("登录")
        check("按文字点唯一按钮", result.get("ok") is True, str(result))
        check("点的是登录 ref", ("s:2", "click", "") in comp.actions, str(comp.actions))
        result = desk.page_click("提交")
        check("同名按钮不硬点", result.get("ok") is False, str(result))
        result = desk.page_click("不存在的按钮")
        check("找不到按钮不硬点", result.get("ok") is False, str(result))
        result = desk.page_type("账号", "20260001")
        check("按标签填输入框", result.get("ok") is True, str(result))
        check("填的是账号 ref", ("s:5", "set_value", "20260001") in comp.actions,
              str(comp.actions))
        result = desk.page_type("密码", "secret")
        check("密码框拒绝填写", result.get("ok") is False, str(result))
        result = desk.page_type("不存在", "x")
        check("找不到标签拒绝填写", result.get("ok") is False, str(result))

        print("== 打开网页边界")
        with mock.patch("webbrowser.open", return_value=True) as opened:
            result = desk.open_url("https://mooc.example.edu/course/123")
            check("http 可以打开", result.get("ok") is True, str(result))
            check("只调一次默认浏览器", opened.call_count == 1, str(opened.call_count))
        result = desk.open_url("file:///C:/secret.txt")
        check("file 协议打不开", result.get("ok") is False, str(result))
        result = desk.open_url("https://user:pass@example.com/")
        check("带账号密码的 URL 打不开", result.get("ok") is False, str(result))
        check("浏览器打开有审计", any(r.get("cap") == "browser.open" for r in journal.recent(20)))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
