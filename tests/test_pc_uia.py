# -*- coding: utf-8 -*-
"""UIA 快照 / 元素动作守护测试（2026-11-19）。

用 fake UIA 树，不碰真实桌面；另外单独做真实记事本 smoke test。
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.computer import Computer  # noqa: E402
from deepseek_qq.pc_desktop import PcDesktop  # noqa: E402
from deepseek_qq.pc_journal import PcJournal  # noqa: E402
from deepseek_qq.pc_policy import PcPolicy  # noqa: E402
from deepseek_qq.pc_registry import get as cap_get  # noqa: E402
from deepseek_qq.brain_pc import BrainPcMixin  # noqa: E402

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


def cfg_for(tmp: Path) -> FakeCfg:
    return FakeCfg({"bot": {
        "owner_qq": "123456",
        "data_dir": str(tmp / "data"),
        "pc": {"enabled": True, "allow_l1": True, "allow_l2": True,
               "allow_l3": True, "allow_l4": True, "require_owner_auth": False,
               "desktop": {"enabled": True, "screenshot": True, "max_type_chars": 2000}},
    }})


class FakePattern:
    def __init__(self, kind: str, calls: list):
        self.kind = kind
        self.calls = calls

    def Invoke(self):
        self.calls.append(("invoke",))

    def SetValue(self, text):
        self.calls.append(("set_value", text))

    def Expand(self):
        self.calls.append(("expand",))

    def Collapse(self):
        self.calls.append(("collapse",))

    def Select(self):
        self.calls.append(("select",))

    def Toggle(self):
        self.calls.append(("toggle",))


class FakeControl:
    def __init__(self, name="", ctype="PaneControl", children=None,
                 password=False, calls=None, rect=(0, 0, 100, 30)):
        self.Name = name
        self.ControlTypeName = ctype
        self.AutomationId = ""
        self.ClassName = "Fake"
        self.IsPassword = password
        self.IsEnabled = True
        self.IsOffscreen = False
        self.BoundingRectangle = SimpleNamespace(
            left=rect[0], top=rect[1], right=rect[0] + rect[2], bottom=rect[1] + rect[3])
        self._children = list(children or [])
        self._calls = calls if calls is not None else []

    def GetChildren(self):
        return list(self._children)

    def SetFocus(self):
        self._calls.append(("focus", self.Name))

    def GetValuePattern(self):
        return FakePattern("value", self._calls)

    def GetInvokePattern(self):
        return FakePattern("invoke", self._calls)

    def GetExpandCollapsePattern(self):
        return FakePattern("expand", self._calls)

    def GetSelectionItemPattern(self):
        return FakePattern("select", self._calls)

    def GetTogglePattern(self):
        return FakePattern("toggle", self._calls)

    def SendKeys(self, text):
        self._calls.append(("send_keys", text))


class FakeUia:
    def __init__(self, root):
        self.root = root
        self.timeout = None

    def SetGlobalSearchTimeout(self, value):
        self.timeout = value

    def GetForegroundControl(self):
        return self.root

    def ControlFromHandle(self, hwnd):
        return self.root


class FakeBrainPc(BrainPcMixin):
    def __init__(self, desktop):
        self.pc_desktop = desktop
        self.store = type("Store", (), {"state": {}})()
        self.saved = 0

    def _save_state(self):
        self.saved += 1


def main() -> int:
    calls: list = []
    root = FakeControl("Demo Window", "WindowControl", [
        FakeControl("保存", "ButtonControl", calls=calls),
        FakeControl("保存", "ButtonControl", calls=calls),
        FakeControl("编辑区", "EditControl", calls=calls),
        FakeControl("密码", "EditControl", calls=calls, password=True),
    ])
    with tempfile.TemporaryDirectory(prefix="pc-uia-") as td:
        base = Path(td)
        cfg = cfg_for(base)
        pol = PcPolicy(cfg, project_root=base)
        journal = PcJournal(base / "data")
        comp = Computer(base / "data", uia_factory=lambda: FakeUia(root))
        desk = PcDesktop(pol, journal, comp, base / "data")

        check("UIA 能力登记", cap_get("ui.snapshot") is not None and cap_get("ui.act") is not None)
        check("UIA 快照可读", comp.uia_available())
        result = comp.uia_snapshot()
        check("快照成功", result.get("ok") is True, str(result))
        check("快照有 snapshot_id", bool(result.get("snapshot_id")))
        check("快照节点数不少于 5", int(result.get("count") or 0) >= 5, str(result.get("count")))
        refs = [n["ref"] for n in result.get("nodes") or []]
        check("ref 带快照前缀", refs and ":" in refs[0])
        check("密码框被标记", any(n.get("password") for n in result.get("nodes") or []))

        edit_ref = next(n["ref"] for n in result.get("nodes") or []
                        if n.get("name") == "编辑区")
        click_ref = next(n["ref"] for n in result.get("nodes") or []
                         if n.get("name") == "保存")

        check("按 ref 点击", comp.uia_action(click_ref, "click").get("ok") is True)
        check("点击调用 invoke", ("invoke",) in calls)
        check("动作后快照失效", comp.uia_action(click_ref, "click").get("ok") is False)
        check("旧 ref 报 STALE", "STALE_REF" in str(comp.uia_action(click_ref, "click").get("error")))

        snap2 = comp.uia_snapshot()
        refs2 = [n["ref"] for n in snap2.get("nodes") or []]
        edit_ref2 = next(n["ref"] for n in snap2["nodes"] if n.get("name") == "编辑区")
        check("按 ref 输入", comp.uia_action(edit_ref2, "type", "hello").get("ok") is True)
        check("输入走 ValuePattern", ("set_value", "hello") in calls)
        snap3 = comp.uia_snapshot()
        pw_ref = next(n["ref"] for n in snap3["nodes"] if n.get("name") == "密码")
        check("密码框拒绝输入", comp.uia_action(pw_ref, "type", "secret").get("ok") is False)

        snap4 = comp.uia_snapshot()
        check("同名元素报 AMBIGUOUS", "AMBIGUOUS_TARGET" in
              str(comp.uia_action("name:保存", "click").get("error")))
        check("不存在的 ref 报 STALE", "STALE_REF" in
              str(comp.uia_action("missing:s0", "click").get("error")))

        # 过期快照
        comp.uia_snapshot()
        if comp._uia_snapshot:
            comp._uia_snapshot["created"] = time.monotonic() - 999
            check("过期快照被拒", comp.uia_action(snap4["nodes"][0]["ref"], "click").get("ok") is False)

        # 桌面层与命令层
        check("PcDesktop.snapshot 走 gate", desk.snapshot().get("ok") is True)
        fresh = desk.snapshot()
        fresh_edit = next(n["ref"] for n in fresh.get("nodes") or [] if n.get("name") == "编辑区")
        check("PcDesktop.element 走 gate", desk.element(fresh_edit, "type", "x").get("ok") is True)
        check("snapshot 记审计", any(r.get("cap") == "ui.snapshot" for r in journal.recent(20)))
        check("act 记审计", any(r.get("cap") == "ui.act" for r in journal.recent(20)))

        brain = FakeBrainPc(desk)
        text = brain._cmd_pc_desktop("快照")
        check("命令层快照有 ref", "s" in text and "节点" in text, text[:120])
        text2 = brain._cmd_pc_desktop("元素 点击 " + fresh_edit)
        check("命令层元素返回", "没成" not in text2 or "STALE" in text2, text2[:120])

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
