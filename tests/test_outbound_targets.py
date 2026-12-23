# -*- coding: utf-8 -*-
"""主动外发和私聊共用目标判断：主人静默时，B站分享/提醒也不许绕过去。"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.outbound import Outbound  # noqa: E402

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
    out = object.__new__(Outbound)
    out.brain = SimpleNamespace(_owner_targets=lambda: [], owner_qq=111,
                                cfg={"bot": {"owners": [111]}})
    check("静默时外发目标为空", out._targets() == [])

    out.brain = SimpleNamespace(_owner_targets=lambda: [222], owner_qq=111,
                                cfg={"bot": {"owners": [111]}})
    check("按人目标原样透传", out._targets() == [222])

    out.brain = SimpleNamespace(owner_qq=111, cfg={"bot": {"owners": [111]}})
    check("老 brain 兜底主号", out._targets() == [111])

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
