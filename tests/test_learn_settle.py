# -*- coding: utf-8 -*-
"""学习沉淀守护：学到的"心得"要真正变成"我学到的经验"，不能只躺在日记里。

以前 `linker.learn` 把 insight（心得）只写进 journal，从没进 self_model.lessons，
于是 prompt_block 的【你学到的】永远空着——这就是"学习空转"。
现在：insight 同时进 journal + self_model.lessons。
"""

from __future__ import annotations

import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import linker  # noqa: E402
from deepseek_qq.self_model import SelfModel  # noqa: E402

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


class FakeBank:
    def __init__(self):
        self.journals = []

    def add_journal(self, text, **kw):
        self.journals.append(text)
        return True


class FakeStore:
    def __init__(self):
        self.state = {}
        self.bank = FakeBank()
        self.lock = threading.Lock()

    def save_state(self):
        return None


class FakeDrives:
    def satisfy(self, name, amount):
        return None


class FakeCfg:
    def get(self, key, default=None):
        return default


class FakeBrain:
    def __init__(self):
        self.store = FakeStore()
        self.cfg = FakeCfg()
        self.drives = FakeDrives()
        self.self_model = SelfModel(self.store, self.cfg)


print("== 学到心得：进日记 + 进'我学到的经验' ==")
b = FakeBrain()
digest = {"summary": "这枪的后坐力可以这么压", "insight": "越是长期的事越要拆成小步，别一上来就想一口吃成胖子", "idea": ""}
linker.learn(b, "三角洲压枪", digest, None, datetime.now())
check("日记写进去了", any("长期" in j for j in b.store.bank.journals), str(b.store.bank.journals))
lessons = b.self_model.lessons(10)
check("心得进了 self_model.lessons", any("长期" in x for x in lessons), str(lessons))
check("prompt_block 里带【你学到的】", "【你学到的】" in b.self_model.prompt_block())

print("== 没心得时，不塞空 lesson ==")
b2 = FakeBrain()
n_before = len(b2.self_model.lessons(20))
linker.learn(b2, "随便看看", {"summary": "x", "insight": "", "idea": ""}, None, datetime.now())
check("没有空心得时不加 lesson", len(b2.self_model.lessons(20)) == n_before)

print("== 重复心得去重（不重复塞同一条）==")
b3 = FakeBrain()
d = {"summary": "x", "insight": "同一句心得", "idea": ""}
linker.learn(b3, "t", d, None, datetime.now())
linker.learn(b3, "t", d, None, datetime.now())
check("同一条心得只记一次", sum(1 for x in b3.self_model.lessons(20) if x == "同一句心得") == 1)

print(f"\n学习沉淀测试全部通过 [OK] （{PASS} 项）" if FAIL == 0 else f"\n失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
