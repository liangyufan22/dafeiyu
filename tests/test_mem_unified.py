"""统一检索入口 + 夜间提炼的守护测试。

以前记忆有两套检索（`MemoryBank.search()` 和 `MemoryHub.recall()` 各算一遍 IDF），
同一个 query 两条路召回的记忆能不一样；`build_context()` 还自己切一份 facts[:9]/eps[:6]，
跟 bank 那边 facts[:8]/episodes[:5] 对不上。这个文件钉住三件事：

1. 同一个 query，`bank.context_for_prompt()` 和 `hub.build_context()` 命中**同一批**记忆；
2. `consolidate_nightly()` 能把经历按主题压成带来源的事实，重复调用不产生重复事实；
3. 被替代的记忆标 `superseded`（可追溯到新那条），**不删**；空库不炸。
"""

import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.memory_bank import MemoryBank  # noqa: E402
from deepseek_qq.memory_hub import MemoryHub  # noqa: E402

# 凌晨三点：夜间提炼该跑的那个点
NOW = datetime(2026, 10, 31, 3, 0, 0)

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    flag = "OK" if ok else "FAIL"
    line = f"  [{flag}] {name}"
    if detail and not ok:
        line += f"  —— {detail}"
    print(line)


def make_bank(prefix: str) -> tuple[Path, MemoryBank, MemoryHub]:
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    bank = MemoryBank(tmp)
    hub = MemoryHub(tmp, owner_qq=10001, owner_bank=bank)
    return tmp, bank, hub


def seed_bank(bank: MemoryBank) -> None:
    """一份小样本库：事实 / 经历 / 日记 / 知识各有，彼此不重复。"""
    bank.add_fact("他喜欢在深夜写代码，风扇声很大", category="习惯", importance=0.8)
    bank.add_fact("他戒了冰美式，改喝热牛奶", category="偏好", importance=0.7)
    bank.add_episode("昨晚一起打三角洲，他在长弓溪谷被狙了三次", topics=["三角洲", "游戏"],
                     importance=0.8)
    bank.add_episode("今天研究深海鱼能潜一千米，他听得很认真", topics=["深海鱼"],
                     importance=0.6)
    bank.add_journal("今天被夸聪明，尾巴翘起来了")
    bank.add_knowledge("深海鱼", "深海鱼能潜到一千米以下，压力很大", source="自学",
                       importance=0.6)
    for item in bank.facts + bank.episodes + bank.journal + bank.knowledge:
        item["ts"] = (NOW - timedelta(hours=6)).isoformat(timespec="seconds")
    bank._text_rev += 1


def plain_lines(text: str) -> list[str]:
    return [ln[2:].strip() for ln in (text or "").splitlines() if ln.startswith("- ")]


# ---------------------------------------------------------------- ① 两条路径一致
def test_same_recall(tmp: Path, bank: MemoryBank, hub: MemoryHub, query: str) -> None:
    print(f"\n[1] 同一个 query「{query}」两条路径召回一致")

    bank_hits = bank.search(query, now=NOW, limit=40)
    bank_texts = {h["text"] for h in bank_hits if h["kind"] != "core"}

    scope = hub.owner_scope()
    hub_hits = hub.recall(scope, query, now=NOW, limit=40, expand_links=False, reinforce=False)
    hub_texts = {
        h.text for h in hub_hits
        if h.source == "记忆库" and h.tier != "identity"
    }
    check("bank 侧确实召回到东西", bool(bank_texts), f"{len(bank_texts)} 条")
    check("两条路径命中集合相同", bank_texts == hub_texts,
          f"只 bank 有={sorted(bank_texts - hub_texts)[:3]} 只 hub 有={sorted(hub_texts - bank_texts)[:3]}")

    # 拼提示词这一层：hub 的段落必须**包含** bank 的每一行（hub 只多不少）
    ctx_bank = bank.context_for_prompt(query, now=NOW)
    ctx_hub = hub.build_context(scope, query, now=NOW)
    check("bank 段落非空", bool(ctx_bank.strip()))
    check("hub 段落非空", bool(ctx_hub.strip()))
    missing = [ln for ln in plain_lines(ctx_bank) if ln not in plain_lines(ctx_hub)]
    check("hub 段落包含 bank 段落的每一行", not missing, f"缺了 {missing[:2]}")

    # 同一条 query 连问两次，结果必须一样（以前模糊回忆用的是 random.choice）
    again = bank.context_for_prompt(query, now=NOW)
    check("同一 query 两次拼出来的段落一致", again == ctx_bank)


# ---------------------------------------------------------------- ②③ 夜间提炼
def test_nightly(tmp: Path, bank: MemoryBank, hub: MemoryHub) -> None:
    print("\n[2] 夜间提炼：经历按主题压成事实，且带来源")
    day = NOW - timedelta(hours=4)
    episodes = [
        "他今天在长弓溪谷被狙了，气得想摔键盘",
        "他又去打三角洲了，说这次一定要赢回来",
        "打完三角洲他说手感回来了，笑得很大声",
    ]
    for i, summary in enumerate(episodes):
        bank.add_episode(summary, topics=["三角洲"], importance=0.7)
        bank.episodes[-1]["ts"] = (day - timedelta(hours=i)).isoformat(timespec="seconds")
    ep_ids = [
        ep["id"] for ep in bank.episodes
        if "三角洲" in str(ep.get("summary") or "") or "三角洲" in list(ep.get("topics") or [])
    ]

    got = hub.consolidate_nightly(now=NOW)
    check("返回三个计数字段", set(got) == {"facts_added", "superseded", "episodes_linked"},
          f"实际={sorted(got)}")
    check("提炼出了新事实", got["facts_added"] >= 1, f"facts_added={got['facts_added']}")
    check("挂上了经历条数", got["episodes_linked"] >= 2, f"episodes_linked={got['episodes_linked']}")

    nightly = [f for f in bank.facts if f.get("source") == "nightly"]
    check("库里有一条夜间事实", len(nightly) == 1, f"实际 {len(nightly)} 条")
    fact = nightly[0] if nightly else {}
    sources = [str(x) for x in (fact.get("source_episode_ids") or [])]
    check("事实带 source_episode_ids", bool(sources), f"={sources}")
    check("来源 id 指回真实经历",
          all(any(i == str(ep.get("id")) for ep in bank.episodes) for i in sources),
          f"episodes={ep_ids} sources={sources}")
    check("来源覆盖这几条经历", set(ep_ids) <= set(sources), f"sources={sources}")
    check("事实带主题", str(fact.get("theme") or ""), f"theme={fact.get('theme')!r}")

    print("\n[3] 同一批经历再提炼一次：幂等")
    before_facts = len(bank.facts)
    before_ids = {f["id"] for f in bank.facts}
    again = hub.consolidate_nightly(now=NOW)
    check("第二次不再新增事实", again["facts_added"] == 0, f"facts_added={again['facts_added']}")
    check("事实总数没变", len(bank.facts) == before_facts, f"{before_facts} -> {len(bank.facts)}")
    check("事实 id 没变", {f["id"] for f in bank.facts} == before_ids)
    check("第二次的 episode 计数也不虚报", again["episodes_linked"] == 0,
          f"episodes_linked={again['episodes_linked']}")

    print("\n[3b] 夜间闸门 nightly_due")
    check("刚提炼过、当天不再做", hub.nightly_due(NOW) is False)
    fresh = MemoryHub(tmp / "hub-gate", owner_qq=10001)
    check("新 hub 凌晨三点该做", fresh.nightly_due(NOW) is True)
    check("下午三点不该做", fresh.nightly_due(NOW.replace(hour=15)) is False)
    fresh.consolidate_nightly(now=NOW)
    check("同一天不重复做", fresh.nightly_due(NOW) is False)


# ---------------------------------------------------------------- ④ 冲突不删
def test_superseded(tmp: Path, bank: MemoryBank, hub: MemoryHub) -> None:
    print("\n[4] 冲突/被替代的记忆标 superseded，不删")
    old = bank.add_fact("他喜欢打三角洲", category="偏好", importance=0.7)
    old_fact = bank.facts[-1]
    bank.add_fact("他最近不喜欢打三角洲了，说没意思", category="偏好", importance=0.7)
    new_fact = bank.facts[-1]
    check("旧事实还在库里", any(f["id"] == old_fact["id"] for f in bank.facts))
    check("旧事实标了 superseded", old_fact.get("status") == "superseded",
          f"status={old_fact.get('status')}")
    check("旧事实记住了被谁替代", old_fact.get("superseded_by") == new_fact["id"],
          f"superseded_by={old_fact.get('superseded_by')} new={new_fact['id']}")
    check("新事实是 active", new_fact.get("status") == "active")
    check("add_fact 返回值：旧的合并/新的写入", old is False or old is True)

    print("\n[4b] 夜间提炼出的旧事实被新主题事实替代（也不删）")
    day1 = NOW - timedelta(days=10)
    for i, summary in enumerate(["那天他第一次说想学做菜", "他说做菜比写代码难"]):
        bank.add_episode(summary, topics=["做饭"], importance=0.6)
        bank.episodes[-1]["ts"] = (day1 - timedelta(hours=i)).isoformat(timespec="seconds")
    hub.consolidate_nightly(now=day1)
    old_nightly = [f for f in bank.facts if f.get("source") == "nightly" and f.get("theme") == "做饭"]
    check("第一天提炼出一条做饭事实", len(old_nightly) == 1, f"{len(old_nightly)} 条")

    day2 = NOW
    for i, summary in enumerate(["他今天照着视频做出了番茄炒蛋", "他自己吃了两碗饭说还成"]):
        bank.add_episode(summary, topics=["做饭"], importance=0.6)
        bank.episodes[-1]["ts"] = (day2 - timedelta(hours=i)).isoformat(timespec="seconds")
    got = hub.consolidate_nightly(now=day2)
    check("第二次提炼出新事实", got["facts_added"] >= 1, f"facts_added={got['facts_added']}")
    check("旧的那条标 superseded", got["superseded"] >= 1, f"superseded={got['superseded']}")
    old_row = next((f for f in bank.facts if f["id"] == old_nightly[0]["id"]), None) if old_nightly else None
    check("旧事实没被删掉", old_row is not None)
    check("旧事实状态是 superseded",
          bool(old_row) and old_row.get("status") == "superseded",
          f"status={old_row.get('status') if old_row else 'NA'}")
    check("旧事实指向新事实",
          bool(old_row) and str(old_row.get("superseded_by") or ""),
          f"superseded_by={old_row.get('superseded_by') if old_row else 'NA'}")
    survivors = [f for f in bank.facts if f.get("theme") == "做饭"]
    check("两条做饭事实都还在（只是旧的失效）", len(survivors) >= 2, f"{len(survivors)} 条")


# ---------------------------------------------------------------- ⑤ 空数据
def test_empty(tmp: Path) -> None:
    print("\n[5] 空数据不炸")
    bank = MemoryBank(tmp)
    hub = MemoryHub(tmp, owner_qq=10001, owner_bank=bank)
    scope = hub.owner_scope()

    check("空库 context_for_prompt 返回空串", bank.context_for_prompt("今天吃什么") == "")
    check("空库 context_for_prompt(空 query) 也不炸", bank.context_for_prompt("") == "")
    check("空库 hub.build_context 返回空串", hub.build_context(scope, "今天吃什么") == "")
    check("空库 hub.recall 返回空列表",
          hub.recall(scope, "今天吃什么", reinforce=False) == [])
    got = hub.consolidate_nightly(now=NOW)
    check("空库夜间提炼返回零",
          got == {"facts_added": 0, "superseded": 0, "episodes_linked": 0}, f"={got}")
    check("空库 nightly_due 不炸", isinstance(hub.nightly_due(NOW), bool))
    check("空库 scope_stats 不炸", isinstance(hub.scope_stats(scope), dict))

    # 只有一条经历（凑不成一组）也不该造出事实
    bank.add_episode("孤零零的一条经历，没有同伴", topics=["孤单"])
    bank.episodes[-1]["ts"] = (NOW - timedelta(hours=2)).isoformat(timespec="seconds")
    got2 = hub.consolidate_nightly(now=NOW)
    check("一条经历不成组、不造事实", got2["facts_added"] == 0, f"={got2}")
    check("库里仍然只有那一条经历", len(bank.episodes) == 1)


def main() -> None:
    print("== 统一记忆入口 / 夜间提炼 ==")
    tmp1, bank1, hub1 = make_bank("dfy-mem-unified-a-")
    tmp2, bank2, hub2 = make_bank("dfy-mem-unified-b-")
    tmp3, bank3, hub3 = make_bank("dfy-mem-unified-c-")
    tmp4, _, hub4 = make_bank("dfy-mem-unified-d-")
    try:
        seed_bank(bank1)
        test_same_recall(tmp1, bank1, hub1, "昨晚打三角洲怎么样")
        test_same_recall(tmp1, bank1, hub1, "深海鱼能潜多深")

        seed_bank(bank2)
        test_nightly(tmp2, bank2, hub2)

        test_superseded(tmp3, bank3, hub3)
        test_empty(tmp4 / "empty")
    finally:
        for tmp in (tmp1, tmp2, tmp3, tmp4):
            shutil.rmtree(tmp, ignore_errors=True)

    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f"\nPASS {len(RESULTS) - len(failed)} / FAIL {len(failed)}")
    if failed:
        print("失败项：" + "；".join(failed))
        sys.exit(1)
    print("记忆统一入口 + 夜间提炼测试全部通过 [OK]")


if __name__ == "__main__":
    main()