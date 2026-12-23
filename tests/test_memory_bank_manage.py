# -*- coding: utf-8 -*-
"""记忆库/知识库管理测试：列、搜、改、删、统计、落盘。

面板「记忆库管理」和 /api/memory/bank* 全靠这一层，
所以每条失败路径（找不到、字段名不对、类型不对）都要有明确回话。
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

MANAGE_KINDS = MemoryBank.MANAGE_KINDS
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


def build(root: Path) -> MemoryBank:
    bank = MemoryBank(root)
    bank.add_core("她怕黑，晚上要留一条缝", reason="阿明说的")
    bank.add_core("她不吃香菜", reason="自己提的")
    bank.add_fact("阿明在做大肥鱼这个项目", category="工作", importance=0.9)
    bank.add_fact("阿明喜欢喝冰美式", category="喜好", importance=0.7)
    bank.add_episode("今晚一起把记忆库管理的面板接完了", topics=["开发"])
    bank.add_journal("今天把面板的记忆库管理补上了，改删都能点。")
    bank.add_knowledge("Transformer", "自注意力把序列里任意两个位置直接连起来，省掉循环结构。",
                       source="B站 科普视频")
    return bank


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bank = build(root)

        print("== 统计与分类 ==")
        stats = bank.manage_stats()
        check("五类都在统计里", set(stats) == set(MANAGE_KINDS), str(stats))
        check("core 统计对了", stats["core"] == 2, str(stats.get("core")))
        check("facts 统计对了", stats["facts"] == 2, str(stats.get("facts")))
        check("knowledge 统计对了", stats["knowledge"] == 1, str(stats.get("knowledge")))

        print("== 列表 ==")
        facts = bank.items("facts")
        check("事实能列出来", len(facts) == 2, str(len(facts)))
        check("每条都有可操作的 id", all(i["id"] for i in facts), str([i["id"] for i in facts]))
        check("带文本", any("冰美式" in i["text"] for i in facts))
        check("knowledge 文本是 topic：summary",
              "：" in bank.items("knowledge")[0]["text"], bank.items("knowledge")[0]["text"])
        core_rows = bank.items("core")
        check("core 也能按同一种结构列", len(core_rows) == 2 and core_rows[0]["text"])

        print("== 搜索 ==")
        hit = bank.items("facts", query="美式")
        check("按关键词能搜到", len(hit) == 1 and "美式" in hit[0]["text"], str(hit))
        check("搜不到就是空", bank.items("facts", query="完全不相干的东西") == [])
        check("limit 生效", len(bank.items("facts", limit=1)) == 1)

        print("== 改 ==")
        target = [i for i in facts if "美式" in i["text"]][0]
        out = bank.update_item("facts", target["id"], {"text": "阿明喜欢喝冰手冲，不爱加糖"})
        check("改成功", out.get("ok") is True, str(out))
        check("报了改了哪些字段", out.get("changed") == ["text"], str(out.get("changed")))
        again = bank.items("facts", query="冰手冲")
        check("改完能搜到新文本", len(again) == 1, str(again))
        check("旧文本搜不到了", bank.items("facts", query="冰美式") == [])

        kn = bank.items("knowledge")[0]
        out = bank.update_item("knowledge", kn["id"], {"summary": "自注意力让任意两个位置直连。"})
        check("知识改 summary 成功", out.get("ok") is True, str(out))
        check("知识改完内容变了", "任意两个位置直连" in bank.items("knowledge")[0]["text"])
        out = bank.update_item("knowledge", kn["id"], {"text": "想拿 text 覆盖"})
        check("知识不接受 text 字段", out.get("ok") is False, str(out))

        print("== 改的失败路径 ==")
        check("找不到这条", bank.update_item("facts", "f-不存在", {"text": "x"})["ok"] is False)
        check("字段名不对要报错",
              bank.update_item("facts", target["id"], {"nonsense": "x"})["ok"] is False)
        check("内容没变要报错",
              bank.update_item("facts", target["id"], {"text": "阿明喜欢喝冰手冲，不爱加糖"})["ok"] is False)
        check("空值不改", bank.update_item("facts", target["id"], {"text": "   "})["ok"] is False)
        check("类型不认识要报错", bank.update_item("nosuch", target["id"], {"text": "x"})["ok"] is False)

        print("== 改完落盘 ==")
        fresh = MemoryBank(root)
        check("重新加载还在", any("冰手冲" in f.get("text", "") for f in fresh.facts), str(fresh.facts[:1]))
        check("磁盘上没有旧文本", not any("冰美式" in f.get("text", "") for f in fresh.facts))

        print("== 删 ==")
        ep = bank.items("episodes")[0]
        out = bank.delete_item("episodes", ep["id"])
        check("删成功", out.get("ok") is True, str(out))
        check("列表里没了", bank.items("episodes") == [])
        check("删完落盘", MemoryBank(root).items("episodes") == [])

        core_row = [c for c in core_rows if "香菜" in c["text"]][0]
        out = bank.delete_item("core", core_row["id"])
        check("核心记忆能删", out.get("ok") is True, str(out))
        check("核心记忆真的没了",
              not any("香菜" in c.get("text", "") for c in MemoryBank(root).core_items()))
        check("另一条核心记忆没被误删",
              any("怕黑" in c.get("text", "") for c in MemoryBank(root).core_items()))

        print("== 删的失败路径 ==")
        check("删不存在的要报错", bank.delete_item("facts", "f-没这条")["ok"] is False)
        check("删不认识的类型要报错", bank.delete_item("nosuch", "1")["ok"] is False)
        check("重复删第二次要报错", bank.delete_item("episodes", ep["id"])["ok"] is False)

        print("== 索引兜底 ==")
        j = bank.items("journal")[0]
        idx_key = f"#{j['index']}"
        out = bank.update_item("journal", idx_key, {"text": "今天把记忆库管理的改删都跑通了。"})
        check("用 #序号 也能定位（老数据没 id 时）", out.get("ok") is True, str(out))

        print("== 前端契约 ==")
        row = bank.items("facts")[0]
        check("行里有 kind/id/text/ts", all(k in row for k in ("kind", "id", "text", "ts")), str(row.keys()))
        check("行里带 raw 方便回填编辑框", isinstance(row.get("raw"), dict) and row["raw"])

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
