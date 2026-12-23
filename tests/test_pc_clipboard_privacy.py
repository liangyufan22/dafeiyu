# -*- coding: utf-8 -*-
"""剪贴板隐私边界测试（2026-11-19）。

读剪贴板只允许主人显式命令；默认不进模型上下文，审计不落原文。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_desktop import PcDesktop  # noqa: E402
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
    def __init__(self, context: bool = False):
        self.context = context

    def get(self, path: str, default=None):
        if path == "bot.pc":
            return {"enabled": True, "allow_l1": True, "allow_l2": True,
                    "allow_l3": True, "allow_l4": True,
                    "desktop": {"enabled": True, "clipboard_context": self.context}}
        if path == "bot.pc.desktop":
            return {"enabled": True, "clipboard_context": self.context}
        return default


class FakeComputer:
    def __init__(self):
        self.calls = []

    def clipboard_read(self, max_chars=4000):
        return {"ok": True, "text": "秘密原文", "chars": 4, "truncated": False}

    def clipboard_write(self, text, max_chars=4000):
        self.calls.append(("write", text))
        return {"ok": True, "message": "写好了", "chars": len(text)}


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pc-clip-") as td:
        base = Path(td)
        policy = PcPolicy(FakeCfg(), project_root=base)
        journal = PcJournal(base / "data")
        comp = FakeComputer()
        desk = PcDesktop(policy, journal, comp, base / "data")

        check("默认不进上下文", desk.clipboard_context_enabled() is False)
        result = desk.clipboard("读")
        check("显式读返回文本", result.get("ok") and result.get("text") == "秘密原文", str(result))
        check("标记 explicit", result.get("explicit") is True)
        check("标记 context_enabled false", result.get("context_enabled") is False)
        check("提示不进上下文", "不进" in str(result.get("note") or ""))

        rows = journal.recent(20)
        clip = [r for r in rows if r.get("cap") == "ui.clipboard"]
        check("有剪贴板审计", bool(clip))
        check("审计不落原文", all("秘密原文" not in str(r) for r in clip), str(clip))
        check("审计只记字数", any((r.get("args") or {}).get("chars") == 4 for r in clip), str(clip))

        ctx_policy = PcPolicy(FakeCfg(context=True), project_root=base)
        ctx_desk = PcDesktop(ctx_policy, journal, comp, base / "data")
        check("打开开关才进上下文", ctx_desk.clipboard_context_enabled() is True)
        ctx = ctx_desk.clipboard("读")
        check("打开后标记 context_enabled true", ctx.get("context_enabled") is True)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
