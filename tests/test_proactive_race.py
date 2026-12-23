# -*- coding: utf-8 -*-
"""主动消息生成期间主人又说话：这条不能插进去。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.proactive_race import owner_spoke_since  # noqa: E402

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


def main() -> int:
    check("没变化不拦", not owner_spoke_since("2026-11-23T15:00:00", "2026-11-23T15:00:00"))
    check("生成期间又说话就拦", owner_spoke_since("2026-11-23T15:00:00", "2026-11-23T15:00:03"))
    check("开始没有标记但当前有，拦", owner_spoke_since("", "2026-11-23T15:00:03"))
    check("当前为空，不拦", not owner_spoke_since("2026-11-23T15:00:00", ""))
    check("同一秒但字符串不同，也拦", owner_spoke_since("2026-11-23T15:00:00", "2026-11-23T15:00:00.100000"))

    proactive_src = (ROOT / "deepseek_qq" / "mind_parts" / "proactive.py").read_text(encoding="utf-8")
    mind_src = (ROOT / "deepseek_qq" / "brain_mind.py").read_text(encoding="utf-8")
    deliver_src = (ROOT / "deepseek_qq" / "reply" / "deliver.py").read_text(encoding="utf-8")
    check("主动生成后检查一次", "生成期间主人又说话了，这条不插" in proactive_src)
    check("意识循环生成后也检查", "主动消息生成期间主人又开口了" in mind_src)
    check("出口前再检查一次", "出口前发现主人刚说话" in deliver_src)
    check("直发把开始标记传下去", "expect_owner_mark=race_mark" in proactive_src)
    check("意识循环直发也传标记", "expect_owner_mark=race_mark" in mind_src)
    check("直发函数接收标记", "expect_owner_mark: str = \"\"" in deliver_src)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
