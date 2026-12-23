# -*- coding: utf-8 -*-
"""电脑感知（她住在这台电脑里）的离线单测。

    python tests/test_pc_sense.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import pc_sense  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class FakeCfg:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled

    def get(self, dotted: str, default=None):
        if dotted == "bot.pc_sense":
            return {"enabled": self.enabled}
        return default


def main() -> None:
    # 1. 已知程序能翻译成人话
    cases = [
        ({"exe": "deltaforce.exe", "title": "三角洲行动"}, "在打三角洲", "game"),
        ({"exe": "Code.exe", "title": "brain.py - Visual Studio Code"}, "在用 VS Code 写代码", "work"),
        ({"exe": "msedge.exe", "title": "某个网页 - Microsoft Edge"}, "在用浏览器", "browse"),
        ({"exe": "msedge.exe", "title": "【三角洲】新赛季 - 哔哩哔哩"}, "在刷 B 站", "media"),
        ({"exe": "QQ.exe", "title": "QQ"}, "在 QQ 上", "chat"),
        ({"exe": "msedge.exe", "title": "GitHub - someone/project"}, "在看 GitHub", "work"),
    ]
    for win, want_text, want_kind in cases:
        got = pc_sense.describe(win)
        check(f"{win['exe']} → {want_text}", got["text"] == want_text and got["kind"] == want_kind, str(got))

    # 2. 陌生程序也不崩
    got = pc_sense.describe({"exe": "unknownapp.exe", "title": "某某窗口"})
    check("陌生程序给个兜底说法", "unknownapp" in got["text"], str(got))
    got = pc_sense.describe({})
    check("拿不到窗口也不崩", got["text"] == "" and got["kind"] == "unknown")

    # 3. 缓存与场景切换
    sense = pc_sense.PcSense(FakeCfg(), cache_seconds=60)
    first = sense.observe(force=True)
    check("能观测到当前窗口", isinstance(first, dict))
    # 直接注入两次不同类别的窗口，验证切换检测
    sense._last = {"text": "在用 VS Code 写代码", "kind": "work", "title": "", "exe": "code.exe"}
    sense._last_at = 0.0
    sense._previous = {}
    sense.observe(force=True)
    sense._last = {"text": "在打三角洲", "kind": "game", "title": "", "exe": "deltaforce.exe"}
    sense._previous = {"text": "在用 VS Code 写代码", "kind": "work", "title": "", "exe": "code.exe"}
    sense._changed_at = __import__("time").time()
    switched = sense.just_switched()
    check("能发现场景切换", bool(switched) and switched["to"] == "在打三角洲", str(switched))

    # 4. 提示块
    block = sense.prompt_block()
    check("能进提示词", "他在电脑上" in block and "三角洲" in block, block[:60])

    # 5. 关掉就什么都不给
    off = pc_sense.PcSense(FakeCfg(enabled=False))
    check("关掉后不观测", off.observe(force=True) == {})
    check("关掉后不注入", off.prompt_block() == "")

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"电脑感知测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
