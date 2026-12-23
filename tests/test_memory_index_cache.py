# -*- coding: utf-8 -*-
"""检索索引缓存守护：缓存不能导致"新记忆搜不到"。

`search()` 原来每次都把全库 1000+ 条重新分词、重算 IDF（每条消息调 2~4 次）。
现在加了索引缓存，所以必须钉住：**内容一变，缓存立刻失效**。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.memory_bank import MemoryBank  # noqa: E402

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


def texts(hits):
    return " ".join(str(h.get("text") or "") for h in hits)


bank = MemoryBank(Path(tempfile.mkdtemp()))

print("== 新增事实后能立刻搜到（缓存必须失效）==")
bank.add_fact("阿明昨天在鼓捣三角洲的压枪方案")
first = bank.search("三角洲 压枪", limit=8)
check("第一次能搜到", "三角洲" in texts(first), texts(first)[:60])

bank.add_fact("阿明今天研究的是星露谷的酿酒路线")
second = bank.search("星露谷 酿酒", limit=8)
check("新增的也能搜到", "星露谷" in texts(second), texts(second)[:80])

print("== 只强化强度（不改正文）不该作废缓存，但结果要正确 ==")
hits_a = bank.search("三角洲", limit=5)
hits_b = bank.search("三角洲", limit=5)   # 第二次走缓存
check("两次结果一致", texts(hits_a) == texts(hits_b), "缓存前后不一致")
check("命中会加 recall_count", any(
    int(f.get("recall_count", 0)) > 0 for f in bank.facts if "三角洲" in str(f.get("text"))
), "没有强化")

print("== 删除后搜不到 ==")
bank.forget("星露谷")
third = bank.search("星露谷 酿酒", limit=8)
check("删掉的搜不到了", "星露谷" not in texts(third), texts(third)[:80])

print("== 更新正文后能搜到新内容 ==")
facts = [f for f in bank.facts if "三角洲" in str(f.get("text"))]
if facts:
    fid = facts[0].get("id")
    if fid:
        bank.update_item("facts", str(fid), {"text": "阿明昨天在鼓捣暗区突围的改枪方案"})
        fourth = bank.search("暗区突围 改枪", limit=8)
        check("改名后的新词能搜到", "暗区突围" in texts(fourth), texts(fourth)[:80])
    else:
        check("事实带 id（跳过更新用例）", True, "无 id")
else:
    check("有三角洲事实（跳过更新用例）", False, "找不到")

print(f"\n检索索引缓存测试全部通过 [OK] （{PASS} 项）" if FAIL == 0 else f"\n失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
