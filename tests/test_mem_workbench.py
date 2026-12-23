# -*- coding: utf-8 -*-
"""记忆工作台测试：回收站（软删/恢复/彻底删）、合并、凭什么被想起来（explain）。

这层是面板「记忆库管理」的撤销与合并按钮，也是"她记错了能不能改回来"的最后一道。
以前 `delete_item` 是硬删，手一抖就没了；现在删了一定进回收站，且合并可整体撤销。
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


def build(root: Path) -> MemoryBank:
    bank = MemoryBank(root)
    bank.add_fact("他冬至要吃汤圆", category="喜好", importance=0.85)
    bank.add_fact("他爱吃甜的，尤其是酒酿", category="喜好", importance=0.7)
    bank.add_fact("他讨厌香菜", category="喜好")
    bank.add_episode("晚上一起把那个 MV 渲完了", topics=["一起做事"], kind="session")
    bank.add_episode("他凌晨还在改代码，我陪到三点", topics=["熬夜"], kind="session")
    bank.add_knowledge(topic="冬至", summary="冬至那天家里会煮汤圆，南方是甜的", source="他说的")
    return bank


def rows(bank: MemoryBank, kind: str) -> list[dict]:
    return bank.items(kind)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="mem_wb_"))

    print("\n一、软删进回收站")
    bank = build(tmp)
    on_disk = tmp / "memory" / "trash.jsonl"
    facts = rows(bank, "facts")
    target = facts[0]
    out = bank.delete_item("facts", target["id"], reason="记错了")
    check("删掉要 ok", out.get("ok") is True, str(out)[:120])
    check("回一个 tid", bool(out.get("tid")), str(out)[:120])
    check("列表里少一条", len(rows(bank, "facts")) == len(facts) - 1)
    check("回收站里有一条", bank.trash_stats() == 1)
    check("回收站落盘", on_disk.exists())
    trashed = bank.trash()
    check("回收站带原文", trashed and target["text"][:6] in trashed[0]["text"], str(trashed)[:120])
    check("回收站带原因", trashed and trashed[0]["reason"] == "记错了", str(trashed)[:120])
    check("回收站带类型", trashed and trashed[0]["kind"] == "facts")

    print("\n二、撤销（恢复）")
    got = bank.restore(trashed[0]["tid"])
    check("恢复要 ok", got.get("ok") is True, str(got)[:140])
    check("回到原来的类别", got.get("kind") == "facts")
    check("列表里又多回来", len(rows(bank, "facts")) == len(facts))
    check("回收站空了", bank.trash_stats() == 0)
    check("恢复不存在的 tid 要报错", bank.restore("t-not-exist").get("ok") is False)
    check("恢复后内容还在", any(target["text"][:6] in r["text"] for r in rows(bank, "facts")))

    print("\n三、core 也能撤销")
    bank.add_core("她怕黑", reason="他说过")
    core_row = rows(bank, "core")[0]
    out = bank.delete_item("core", core_row["id"])
    check("删 core 要 ok", out.get("ok") is True, str(out)[:120])
    check("core 进了回收站", bank.trash_stats() == 1)
    back = bank.restore(bank.trash()[0]["tid"])
    check("core 能恢复", back.get("ok") is True and back.get("kind") == "core", str(back)[:120])
    check("core 回到库里", any("怕黑" in r["text"] for r in rows(bank, "core")))

    print("\n四、彻底删")
    ep = rows(bank, "episodes")[0]
    bank.delete_item("episodes", ep["id"])
    tid = bank.trash()[0]["tid"]
    out = bank.purge(tid=tid)
    check("按 tid 彻底删", out.get("ok") is True and out.get("removed") == 1, str(out)[:120])
    check("回收站清空了", bank.trash_stats() == 0)
    bank.delete_item("episodes", rows(bank, "episodes")[0]["id"])
    check("再删一条", bank.trash_stats() == 1)
    out = bank.purge()
    check("全清", out.get("ok") is True and out.get("left") == 0)

    print("\n五、合并（facts）")
    bank = build(tmp / "merge")
    two = rows(bank, "facts")[:2]
    before = len(rows(bank, "facts"))
    out = bank.merge("facts", [two[0]["id"], two[1]["id"]])
    check("合并要 ok", out.get("ok") is True, str(out)[:160])
    check("两条并成一条", len(rows(bank, "facts")) == before - 1, str(len(rows(bank, "facts"))))
    check("新条目含两边内容", all(k in out["text"] for k in ("汤圆", "酒酿")), out.get("text", "")[:80])
    check("原来的进回收站", bank.trash_stats() == 2, str(bank.trash_stats()))
    check("回收站写了合并原因", all("合并进" in t["reason"] for t in bank.trash()), str(bank.trash())[:160])
    check("合并只能勾两条以上", bank.merge("facts", [rows(bank, "facts")[0]["id"]]).get("ok") is False)
    check("core 不许合并", bank.merge("core", ["#0", "#1"]).get("ok") is False)
    check("不认识的类型要报错", bank.merge("nosuch", ["a", "b"]).get("ok") is False)
    check("给了 text 就按 text 写", bank.merge(
        "facts", [rows(bank, "facts")[0]["id"], rows(bank, "facts")[1]["id"]],
        text="他爱吃甜的，汤圆和酒酿都行",
    ).get("ok") is True)

    print("\n六、合并可以整体撤销")
    bank = build(tmp / "undo")
    two = rows(bank, "facts")[:2]
    out = bank.merge("facts", [two[0]["id"], two[1]["id"]])
    check("合并后回收站两条", bank.trash_stats() == 2)
    for t in bank.trash():
        bank.restore(t["tid"])
    check("撤销后都回来了", bank.trash_stats() == 0 and len(rows(bank, "facts")) == 4,
          f"{bank.trash_stats()} / {len(rows(bank, 'facts'))}")

    print("\n七、合并 episodes / knowledge")
    bank = build(tmp / "kinds")
    eps = rows(bank, "episodes")
    out = bank.merge("episodes", [eps[0]["id"], eps[1]["id"]], text="那晚陪他改代码到三点，顺手把 MV 渲完了")
    check("情景能合并", out.get("ok") is True, str(out)[:140])
    check("情景少一条", len(rows(bank, "episodes")) == 1)
    known = rows(bank, "knowledge")
    bank.add_knowledge(topic="汤圆", summary="汤圆是糯米做的，煮到浮起来就熟", source="他说的")
    known = rows(bank, "knowledge")
    out = bank.merge("knowledge", [known[0]["id"], known[1]["id"]], topic="糯米")
    check("知识能合并", out.get("ok") is True, str(out)[:140])
    check("知识少一条", len(rows(bank, "knowledge")) == 1, str(len(rows(bank, "knowledge"))))

    print("\n八、凭什么被想起来（explain）")
    bank = build(tmp / "why")
    fact = rows(bank, "facts")[0]
    out = bank.explain("facts", fact["id"], "汤圆")
    check("explain 要 ok", out.get("ok") is True, str(out)[:140])
    for key in ("age_days", "recency", "strength", "importance", "token_hits", "tags", "why"):
        check(f"带 {key}", key in out, str(sorted(out.keys()))[:120])
    check("命中词里有汤圆", "汤圆" in (out.get("token_hits") or []), str(out.get("token_hits")))
    check("最近记的 recency 高", float(out.get("recency") or 0) > 0.9, str(out.get("recency")))
    check("why 是人话", isinstance(out.get("why"), str) and len(out["why"]) > 6, str(out.get("why")))
    out2 = bank.explain("facts", fact["id"], "")
    check("没给 query 也能解释", out2.get("ok") is True)
    check("没 query 时提示没命中", "没命中" in (out2.get("why") or ""), out2.get("why"))
    check("找不到要报错", bank.explain("facts", "f-没这条").get("ok") is False)
    check("类型不对要报错", bank.explain("nosuch", "1").get("ok") is False)

    print("\n九、回收站上限")
    bank = MemoryBank(tmp / "cap")
    bank.TRASH_MAX = 5
    for i in range(9):
        bank.add_fact(f"临时记忆 {i} 号", category="其他")
        row = [r for r in rows(bank, "facts") if f"临时记忆 {i} 号" in r["text"]]
        if row:
            bank.delete_item("facts", row[0]["id"])
    check("回收站不超上限", bank.trash_stats() <= 5, str(bank.trash_stats()))
    check("留的是最新的", "8 号" in bank.trash()[0]["text"], bank.trash()[0]["text"][:20])

    print("\n十、落盘与重载")
    bank2 = MemoryBank(tmp / "merge")
    check("重载后回收站还在", bank2.trash_stats() > 0, str(bank2.trash_stats()))
    check("重载后回收站有内容", bool(bank2.trash()[0]["text"]))

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())