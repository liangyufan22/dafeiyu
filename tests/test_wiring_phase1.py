# -*- coding: utf-8 -*-
"""整机连接（阶段1）：心理学的"被冷落""有话没说出口"终于有触发者了。

以前 `psychology.felt_overlooked()` / `wanted_to_say()` 是死代码——
安全感/焦虑/"没说出口的话"这些信号写了却永远没人触发。
现在：连说两次他没回 → felt_overlooked；主动消息被意志力压下去 → wanted_to_say。
"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import linker  # noqa: E402
from deepseek_qq.attitudes import Attitudes  # noqa: E402
from deepseek_qq.psychology import PsychologySystem  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeStore:
    def __init__(self):
        self.state = {}
        import threading
        self.lock = threading.Lock()

    def save_state(self):
        return None


class FakeBrain:
    def __init__(self):
        self.store = FakeStore()
        tmp = Path(tempfile.mkdtemp())
        self.attitudes = Attitudes(tmp, owner_qq=100010001)
        self.psychology = PsychologySystem(self.store)
        self.owner_qq = 100010001
        self.owner_name = "阿明"


print("== 被冷落：连说两次没回，安全感降、焦虑涨 ==")
b = FakeBrain()
b.store.state["unanswered_proactive"] = 2
sec0 = float(b.psychology._data()["security"])
anx0 = float(b.psychology._data()["anxiety"])
linker.attitudes_sync(b, datetime.now())
sec = float(b.psychology._data()["security"])
anx = float(b.psychology._data()["anxiety"])
check("安全感降了", sec < sec0, f"{sec0} -> {sec}")
check("焦虑涨了", anx > anx0, f"{anx0} -> {anx}")
check("心里记下'他发了朋友圈'场景", bool(b.psychology._data().get("inner_scene")))


print("== 被冷落不会误伤：只连说一次没回，不触发 ==")
b2 = FakeBrain()
b2.store.state["unanswered_proactive"] = 1
s0 = float(b2.psychology._data()["security"])
linker.attitudes_sync(b2, datetime.now())
check("一次没回不触发", float(b2.psychology._data()["security"]) == s0)


print("== 有话没说出口：wanted_to_say 会把话记进 unspoken（会被提示词读到）==")
b3 = FakeBrain()
b3.psychology.wanted_to_say("他忙")
unspoken = b3.psychology._data().get("unspoken") or []
check("记了一句没说出口的话", len(unspoken) >= 1, str(unspoken))
check("这句能进提示词（hint_text 里能读到）",
      any("有句话你没说出口" in b3.psychology.hint_text() for _ in range(30)))


print(f"\n整机连接阶段1测试全部通过 [OK] （{PASS} 项）" if FAIL == 0 else f"\n失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
