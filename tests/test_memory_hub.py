# -*- coding: utf-8 -*-
"""分层记忆中枢的单元测试（不联网、不调模型）。

    python tests/test_memory_hub.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.memory_bank import MemoryBank  # noqa: E402
from deepseek_qq.memory_hub import MemoryHub  # noqa: E402


class FakeKnowledge:
    def __init__(self, rows: list[dict] | None = None):
        self.rows = rows or []

    def all(self) -> list[dict]:
        return list(self.rows)

    def add(self, category, topic, summary):  # noqa: D401
        self.rows.append({"category": category, "topic": topic, "summary": summary, "ts": datetime.now().isoformat()})


class FakeSkills:
    def list(self) -> list[dict]:
        return [{"name": "写诗", "description": "用五言写小诗"}]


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


def make_hub(tmp: Path, guard=None) -> MemoryHub:
    bank = MemoryBank(tmp)
    knowledge = FakeKnowledge([{"category": "兴趣", "topic": "三角洲行动", "summary": "常玩长弓溪谷", "ts": time_ago(1)}])
    return MemoryHub(
        tmp,
        owner_qq=10001,
        knowledge=knowledge,
        skills=FakeSkills(),
        text_guard=guard,
        owner_bank=bank,
    )


def time_ago(days: float) -> str:
    return (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="hubtest-"))
    try:
        hub = make_hub(tmp)
        scope = hub.owner_scope()

        # 1. 写入各层
        hub.remember(scope, "fact", "阿明喜欢在深夜打三角洲行动", importance=0.8)
        hub.remember(scope, "episode", "昨晚一起打了两把长弓溪谷，他夸我枪法变好了", importance=0.7)
        hub.remember(scope, "journal", "今天他回消息很慢，我有点闷。")
        hub.remember(scope, "core", "我是林小满，只对阿明用真名")
        hub.remember(scope, "knowledge", "三角洲行动新赛季加了新地图", topic="三角洲新赛季")
        bank = scope.bank
        check("事实写入", len([f for f in bank.facts if f.get("status") == "active"]) == 1)
        check("情景写入", len(bank.episodes) == 1)
        check("日记写入", len(bank.journal) == 1)
        check("核心写入", len(bank.core) == 1)

        # 2. 重复写入应合并而不是追加（Mem0 的 update 语义）
        action, _ = hub.remember(scope, "fact", "阿明喜欢在深夜打三角洲行动", importance=0.9)
        active = [f for f in bank.facts if f.get("status") == "active"]
        check("重复事实合并", action == "merged" and len(active) == 1, f"action={action} n={len(active)}")
        check("合并后强化", float(active[0].get("strength", 1)) > 1.0)

        # 3. 跨层检索：事实、情景、知识都能被同一句查询召回到
        hits = hub.recall(scope, "昨晚打三角洲怎么样", limit=8, reinforce=False)
        tiers = {h.tier for h in hits}
        check("跨层检索命中事实/情景", {"semantic", "episodic"} <= tiers, f"tiers={tiers}")
        check("检索结果有分数排序", all(h.score >= 0 for h in hits) and hits[0].score >= hits[-1].score)

        # 4. 外部知识（她自己学的）也能进检索
        hits2 = hub.recall(scope, "三角洲新赛季有什么变化", limit=8, reinforce=False)
        check("知识层命中知识库", any("新赛季" in h.text for h in hits2), str([h.text[:20] for h in hits2])[:120])

        # 5. prompt 组装：包含核心、事实、时间线，且有长度上限
        ctx = hub.build_context(scope, "昨晚打三角洲", now=datetime.now(), budget=1200)
        check("prompt 含核心记忆", "我记得的几件小事" in ctx, ctx[:120])
        check("prompt 含事实", "相关的事实" in ctx)
        check("prompt 不超预算", len(ctx) <= 1300, f"len={len(ctx)}")
        body_lines = [ln.strip() for ln in ctx.splitlines() if ln.strip().startswith("- ")]
        check("prompt 不重复塞同一条", len(body_lines) == len(set(body_lines)), f"{len(body_lines)} vs {len(set(body_lines))}")

        # 6. 作用域隔离 + 隐私闸门：好友范围看不到主人私事
        person = hub.person_scope(20002)
        hub.remember(person, "fact", "这个人是隔壁班同学", importance=0.5)

        def guard(text: str) -> bool:
            return "阿明" in text or "长弓溪谷" in text

        hub.text_guard = guard
        hits_person = hub.recall(person, "阿明 昨晚 三角洲", limit=10, reinforce=False)
        check("好友范围不串主人记忆", all("阿明" not in h.text and "长弓溪谷" not in h.text for h in hits_person),
              str([h.text[:16] for h in hits_person])[:120])
        check("好友范围能拿到自己的事", any("隔壁班" in h.text for h in hits_person))
        hub.text_guard = None

        # 7. 链接图：相同词的记忆之间应该连上边
        links_before = hub.build_links(scope)
        check("链接图建立", links_before >= 1, f"edges={links_before}")
        data = hub.load_links(scope)
        check("链接图有节点", int(data.get("nodes") or 0) >= 3)

        # 8. 整理：老记忆衰减、低价值情景归档、重复事实合并
        old_ep = bank.add_episode("很久以前的一条无关紧要的琐事", topics=["琐事"], importance=0.3)
        old = [e for e in bank.episodes if "无关紧要" in str(e.get("summary"))][0]
        old["ts"] = time_ago(40)
        old["strength"] = 0.6
        old["recall_count"] = 0
        result = hub.consolidate(scope, now=datetime.now())
        check("归档陈旧低价值情景", result["archived"] >= 1, str(result))
        old_after = [e for e in bank.episodes if "无关紧要" in str(e.get("summary"))][0]
        check("归档后不再进检索",
              all("无关紧要" not in h.text for h in hub.recall(scope, "无关紧要的琐事", reinforce=False)))

        # 9. 数字衰减
        fact = [f for f in bank.facts if f.get("status") == "active"][0]
        fact["ts"] = time_ago(400)
        before = float(fact.get("strength", 1.0))
        hub.consolidate(scope, now=datetime.now())
        check("长期没回忆会衰减", float(fact.get("strength", 1.0)) < before,
              f"{before} -> {fact.get('strength')}")

        # 10. 统计
        stats = hub.stats()
        check("统计有分层数字", stats["tiers"]["identity"] == 1 and stats["tiers"]["semantic"] >= 1, str(stats["tiers"]))
        check("统计含范围列表", len(stats["scopes"]) >= 2)

        # 11. 会话门面（对话层用的就是它）
        view = hub.view(scope)
        prompt = view.context_for_prompt("在干嘛", datetime.now(), include_personal=True)
        check("门面可用", isinstance(prompt, str) and len(prompt) > 0)
        check("门面兼容旧接口", hasattr(view, "core_items") and len(view.core_items()) == 1)

        # 12. 整库整理入口
        allstats = hub.consolidate_all(now=datetime.now())
        check("整理入口可用", allstats["total"]["scopes"] >= 2, str(allstats["total"]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"分层记忆中枢测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
