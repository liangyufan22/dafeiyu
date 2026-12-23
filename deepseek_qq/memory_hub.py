"""统一记忆中枢：把「记忆 / 知识 / 技能 / 时间线」合成一套分层系统。

分层依据（都是公开文献，实现是工程化取舍，不是照搬）：

- **CoALA**（Sumers et al., TMLR 2024, arXiv:2309.02427）：语言智能体的记忆应拆成
  working / episodic / semantic / procedural 四类，读写作分开。
- **MemGPT**（Packer et al., 2023, arXiv:2310.08560）：把上下文当"内存分层"管，
  主上下文只放当前需要的，其余放外部存储、按需调页。
- **Generative Agents**（Park et al., UIST 2023, arXiv:2304.03442）：检索分数 =
  相关性 + 时效性 + 重要性；记忆随时间衰减、被回忆会强化。
- **MemoryBank**（Zhong et al., 2023, arXiv:2305.10250）：用艾宾浩斯曲线做遗忘与强化。
- **A-MEM**（Xu et al., NeurIPS 2025, arXiv:2502.12110）：记忆之间要有链接网络
  （Zettelkasten），新记忆能反过来更新旧记忆。
- **HippoRAG**（Gutiérrez et al., NeurIPS 2024, arXiv:2405.14831）：用一个"索引图"做
  单步多跳扩展，比迭代检索便宜 10~30 倍。
- **Mem0**（Chhikara et al., 2025, arXiv:2504.19413）：写入不是纯 append，而是
  add / update / merge 的冲突消解；比全量塞上下文省 90% token。
- **Zep / Graphiti**（Rasmussen et al., 2025, arXiv:2501.13956）：图谱要带时间维度，
  事实有有效期，旧事实不删除而是失效。

本模块的分层（L0 最不该忘 → L5 最易挥发）：

    L0 identity    核心 + 档案      core.json / profile.json        永不淘汰
    L1 semantic    去情景事实        facts.jsonl                     半衰期 180 天
    L2 episodic    事件 + 日记       episodes.jsonl / journal.jsonl  半衰期 21 天
    L3 knowledge   自学 + 书 + 知识库 knowledge.jsonl / entries.jsonl 半衰期 90 天
    L4 procedural  技能 + 内化规律   skills / data/knowledge/*.md     基本不衰减
    L5 working     当前对话窗口        Store.history                   不落盘

对外只暴露一个门面：`MemoryHub`。调用方（对话、控制台、调度器）只跟它打交道，
不用再分别找 MemoryBank、KnowledgeBase、learning、skills。
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from .memory_bank import MemoryBank, _similar, normalize, tags_of, tokens

log = logging.getLogger(__name__)

# 分层常量：tier -> (中文名, 半衰期天数, 重要性权重)
TIERS: dict[str, tuple[str, float, float]] = {
    "identity": ("核心身份", 100000.0, 1.0),
    "semantic": ("语义事实", 180.0, 0.45),
    "episodic": ("情景事件", 21.0, 0.35),
    "knowledge": ("知识", 90.0, 0.3),
    "procedural": ("程序性记忆", 365.0, 0.2),
}
TIER_ORDER = ("identity", "semantic", "knowledge", "episodic", "procedural")

# 写库时只认这五种 kind（语义层的 semantic/episodic 是检索用的层名，不是写入名）
_KIND_OK = frozenset({"core", "fact", "episode", "journal", "knowledge"})
# 2026-11-06：以前 brain_ticks 写 "semantic"/"episodic"，remember 只认上面五种、
# 其余静默 return "skipped"，好友档案整条链路一条都没落地还查不出来（审计②的高危 §3.2）。
# 现在别名照收，真写错的直接抛，不许再静默丢。
_KIND_ALIAS = {
    "semantic": "fact",
    "episodic": "episode",
    "facts": "fact",
    "episodes": "episode",
    "journals": "journal",
    "identity": "core",
}


def _rel(q: set[str], text: str, idf: dict[str, float]) -> float:
    """跟 bank 同一套 IDF 算相关度（idf 直接借 bank 的索引缓存，不再自己分词一遍）。"""
    if not q:
        return 0.0
    terms = q & tokens(text)
    if not terms:
        return 0.0
    if not idf:
        return float(len(terms))
    return sum(idf.get(term, 0.0) for term in terms)


@dataclass
class MemoryHit:
    tier: str
    text: str
    ts: str = ""
    score: float = 0.0
    source: str = ""
    ref: str = ""
    scope: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def line(self, width: int = 160) -> str:
        text = re.sub(r"\s+", " ", self.text).strip()[:width]
        day = self.ts[:10]
        prefix = f"{day[5:]}：" if day else ""
        return f"- {prefix}{text}"


@dataclass
class Scope:
    kind: str  # owner / person / group
    ident: int
    label: str
    bank: MemoryBank

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.ident}"


class ScopeView:
    """给对话层用的门面：`build_system_prompt(..., bank=view)` 直接可用。"""

    def __init__(self, hub: "MemoryHub", scope: Scope):
        self.hub = hub
        self.scope = scope

    # —— 对话层实际会用到的方法 ——
    def context_for_prompt(
        self,
        query: str,
        now: datetime | None = None,
        include_personal: bool = True,
    ) -> str:
        return self.hub.build_context(self.scope, query, now=now, include_personal=include_personal)

    def search(self, query: str, now: datetime | None = None, limit: int = 8) -> list[dict[str, Any]]:
        hits = self.hub.recall(self.scope, query, now=now, limit=limit)
        return [
            {
                "kind": hit.tier,
                "text": hit.text,
                "ts": hit.ts,
                "score": hit.score,
                "source": hit.source,
                "importance": hit.extra.get("importance"),
            }
            for hit in hits
        ]

    def timeline_context(self, query: str, now: datetime | None = None, limit: int = 8) -> str:
        return self.scope.bank.timeline_context(query, now, limit=limit)

    def stats(self) -> dict[str, Any]:
        return self.hub.scope_stats(self.scope)

    # 其余方法一律转给原 MemoryBank，保持向后兼容
    def __getattr__(self, item: str) -> Any:
        return getattr(self.scope.bank, item)


class MemoryHub:
    """所有记忆/知识/技能的唯一入口。"""

    # bank 的记忆类别 → hub 的层。检索本体在 MemoryBank.recall_hits()，
    # 这里只负责把结果贴上层的标签（以前这里还算了一遍 IDF，两套打分）。
    KIND_TIER = {
        "fact": "semantic",
        "episode": "episodic",
        "journal": "episodic",
        "knowledge": "knowledge",
        "core": "identity",
    }
    # 夜间提炼只在凌晨跑（这时候没人跟她说话，整理记忆不挡道）
    NIGHTLY_HOURS = (2, 3, 4, 5, 6)
    NIGHTLY_WINDOW_DAYS = 3

    def __init__(
        self,
        data_dir: Path,
        owner_qq: int = 0,
        knowledge: Any = None,
        skills: Any = None,
        text_guard: Callable[[str], bool] | None = None,
        owner_bank: MemoryBank | None = None,
        grounding: Any = None,
    ):
        self.data_dir = Path(data_dir)
        self.owner_qq = int(owner_qq or 0)
        self.knowledge = knowledge
        self.skills = skills
        # 统一事实账本：记忆写入时用它给"第一人称经历"分级
        self.grounding = grounding
        # 非主人视角的隐私闸门：返回 True 表示这段文本不能给外人看
        self.text_guard = text_guard
        self.lock = threading.RLock()
        self._scopes: dict[str, Scope] = {}
        self._links: dict[str, dict[str, Any]] = {}
        self._links_dirty: set[str] = set()
        self._last_consolidate: str = ""
        self._md_cache: dict[str, str] = {}
        if owner_bank is not None:
            self.register(Scope("owner", self.owner_qq, "主人", owner_bank))

    # ------------------------------------------------------------------ 范围
    def register(self, scope: Scope) -> Scope:
        with self.lock:
            self._scopes[scope.key] = scope
        return scope

    def owner_scope(self, qq: int | None = None) -> Scope:
        """主人级作用域。

        支持多主人：每个主人**各自一份**主人级记忆（同等级、不共享内容——
        小夏 不能看到阿明的私人记忆，反之亦然）。
        主号存在 `data/memory/`；其他主人存在 `data/memory_owners/<qq>/`，等级一样。
        """
        qq = int(qq or self.owner_qq or 0)
        key = f"owner:{qq}"
        scope = self._scopes.get(key)
        if scope is None:
            if qq == int(self.owner_qq or 0):
                bank = MemoryBank(self.data_dir)
            else:
                bank = MemoryBank(self.data_dir / "memory_owners" / str(qq))
            scope = self.register(Scope("owner", qq, "主人", bank))
        return scope

    def person_scope(self, qq: int) -> Scope:
        qq = int(qq or 0)
        if qq == self.owner_qq:
            return self.owner_scope()
        key = f"person:{qq}"
        scope = self._scopes.get(key)
        if scope is None:
            scope = self.register(
                Scope("person", qq, f"好友{qq}", MemoryBank(self.data_dir / "memory_people" / str(qq)))
            )
        return scope

    def group_scope(self, group_id: int) -> Scope:
        gid = int(group_id or 0)
        key = f"group:{gid}"
        scope = self._scopes.get(key)
        if scope is None:
            scope = self.register(
                Scope("group", gid, f"群{gid}", MemoryBank(self.data_dir / "memory_groups" / str(gid)))
            )
        return scope

    def shared_scope(self) -> Scope:
        """跨作用域的"公共记忆"：她在哪儿学到的事，别处也能想起来。

        2026-11-06 修（阿明："不互通"）：以前群聊写成 `data/memory_groups/<gid>`、
        好友写成 `data/memory_people/<qq>`，跟主号记忆是彼此隔离的岛——她在群里
        听来的事，私聊跟阿明提一句都想不起来。现在凡是"她自己学到的事实"
        （群聊摘出来的、群友说的、公开的）都额外写一份到这里，
        主人/好友回忆时会把这一份也捞进来（只捞事实，不捞大段聊天记录）。
        """
        key = "shared:0"
        scope = self._scopes.get(key)
        if scope is None:
            scope = self.register(
                Scope("shared", 0, "公共", MemoryBank(self.data_dir / "memory_shared"))
            )
        return scope

    def view(self, scope: Scope) -> ScopeView:
        return ScopeView(self, scope)

    def scopes(self) -> list[Scope]:
        with self.lock:
            return list(self._scopes.values())

    # ------------------------------------------------------------------ 写入
    def remember(
        self,
        scope: Scope,
        kind: str,
        text: str,
        *,
        importance: float = 0.6,
        topics: Iterable[str] | None = None,
        source: str = "",
        topic: str = "",
        origin: str = "owner",
        now: datetime | None = None,
        verification: str | None = None,
        attributed_to: str = "user",
    ) -> tuple[str, str]:
        """写一条记忆。kind: fact / episode / journal / knowledge / core。

        返回 (action, id)，action 为 added / merged / skipped，语义参考 Mem0：
        新信息与旧记忆重复时不是无脑追加，而是合并并强化。

        `verification`:
        - verified：有真实动作/观察证据
        - user_stated：主人自己说的
        - unverified：模型生成/推断，可存档但不进提示词
        - quarantined：已确认假，完全不进检索
        `attributed_to="assistant"` 时，高风险第一人称经历必须过事实闸；
        不过闸就降级为 unverified，不污染下一次对话。
        """
        text = re.sub(r"\s+", " ", (text or "").strip())
        if not text:
            return "skipped", ""
        raw_kind = str(kind or "").strip().lower()
        kind = _KIND_ALIAS.get(raw_kind, raw_kind)
        if kind not in _KIND_OK:
            log.warning(
                "hub.remember 收到不认识的 kind=%r（只认 %s），这条没写：%s",
                kind, "/".join(sorted(_KIND_OK)), text[:60],
            )
            raise ValueError(f"unknown memory kind: {raw_kind or '(空)'}")
        bank = scope.bank
        now = now or datetime.now()

        # ---- 统一记忆准入：先定 verification，再落盘 ----
        try:
            from . import grounding as _g
            if verification is None:
                if attributed_to == "user" and str(origin or "") in ("owner", "user", ""):
                    verification = "user_stated"
                else:
                    verification = "legacy"
            verification = _g.normalize_verification(verification, "legacy")
            if kind in ("episode", "fact", "journal") and verification in ("legacy", "unverified"):
                if _g.is_high_risk_experience(text):
                    if self.grounding is not None:
                        problems = _g.check_text(text, self.grounding, now=now)
                        verification = "unverified" if problems else "verified"
                    else:
                        verification = "unverified"
            if verification == "quarantined":
                log.info("记忆准入拒绝一条已确认假记忆：%s", text[:60])
                return "skipped", ""
        except Exception as exc:  # noqa: BLE001
            log.debug("记忆事实闸出错，按 legacy 放行：%s", exc)
            verification = verification or "legacy"
        if kind == "core":
            bank.add_core(text)
            self._links_dirty.add(scope.key)
            return "added", ""
        if kind == "fact":
            for fact in bank.facts[-120:]:
                if fact.get("status") != "active":
                    continue
                if _similar(fact.get("text", ""), text):
                    # 假记忆不能靠“相似合并”把已可见的真事实改脏：直接跳过。
                    def _fact_visible(item):
                        try:
                            from . import grounding as _gg
                            return _gg.memory_visible(item)
                        except Exception:  # noqa: BLE001
                            return True
                    if verification in ("unverified", "quarantined") and _fact_visible(fact):
                        return "skipped", str(fact.get("id") or "")
                    # 新证据更硬（verified/user_stated）时，允许把旧条目的级别提上来。
                    if verification in ("verified", "user_stated") and _fact_visible(fact) is False:
                        fact["verification"] = verification
                    fact["strength"] = min(4.0, float(fact.get("strength", 1.0)) + 0.3)
                    fact["recall_count"] = int(fact.get("recall_count", 0)) + 1
                    fact["last_recalled_at"] = now.isoformat(timespec="seconds")
                    fact["importance"] = round(max(float(fact.get("importance", 0.5)), importance), 3)
                    if len(text) > len(fact.get("text", "")) * 1.4:
                        fact["text"] = text
                    bank._save_facts()
                    self._links_dirty.add(scope.key)
                    return "merged", str(fact.get("id") or "")
            bank.add_fact(text, importance=importance, category=(list(topics or []) or [None])[0],
                          origin=origin, verification=verification)
            self._links_dirty.add(scope.key)
            return "added", ""
        if kind == "episode":
            bank.add_episode(text, topics=list(topics or []), origin=origin,
                             verification=verification)
            self._links_dirty.add(scope.key)
            return "added", ""
        if kind == "journal":
            ok = bank.add_journal(text, verification=verification)
            self._links_dirty.add(scope.key)
            return ("added" if ok else "skipped"), ""
        if kind == "knowledge":
            ok = bank.add_knowledge(topic or text[:20], text, source=source, importance=importance)
            self._links_dirty.add(scope.key)
            return ("added" if ok else "merged"), ""
        return "skipped", ""

    # ------------------------------------------------------------------ 检索
    def _docs(self, scope: Scope) -> list[tuple[str, dict[str, Any], str]]:
        """把一个范围内的全部可检索条目摊平成 (tier, item, 检索文本)。"""
        bank = scope.bank
        docs: list[tuple[str, dict[str, Any], str]] = []
        try:
            from . import grounding as _g
        except Exception:  # noqa: BLE001
            _g = None
        def _visible(item: dict[str, Any]) -> bool:
            return _g.memory_visible(item) if _g is not None else True
        for fact in bank.facts:
            if fact.get("status") != "active" or not _visible(fact):
                continue
            docs.append(("semantic", fact, f"{fact.get('text', '')} {fact.get('category', '')}"))
        for ep in bank.episodes:
            if ep.get("archived") or not _visible(ep):
                continue
            docs.append(("episodic", ep, f"{ep.get('summary', '')} {' '.join(ep.get('topics') or [])}"))
        for entry in bank.journal:
            if not _visible(entry):
                continue
            docs.append(("episodic", entry, entry.get("text", "")))
        for item in bank.knowledge:
            docs.append(("knowledge", item, f"{item.get('topic', '')} {item.get('summary', '')}"))
        for core in bank.core:
            docs.append(("identity", core, str(core.get("text") or "")))
        return docs

    def _external_docs(self, scope: Scope, query: str) -> list[MemoryHit]:
        """她自己学到的知识：KnowledgeBase 词条 + 最近在读的书。"""
        hits: list[MemoryHit] = []
        if self.knowledge is not None:
            try:
                entries = self.knowledge.all()
            except Exception:
                entries = []
            for item in entries:
                topic = str(item.get("topic") or "")
                summary = str(item.get("summary") or "")
                category = str(item.get("category") or "")
                if not topic:
                    continue
                if scope.kind != "owner" and category == "家人":
                    continue
                hits.append(
                    MemoryHit(
                        tier="knowledge",
                        text=f"{topic}：{summary}" if summary else topic,
                        ts=str(item.get("ts") or ""),
                        source=f"知识库·{category or '其他'}",
                        ref=str(item.get("id") or ""),
                        scope=scope.key,
                        extra={"importance": float(item.get("importance") or 0.5)},
                    )
                )
        return hits

    def _procedural_hits(self, scope: Scope, query: str) -> list[MemoryHit]:
        """程序性记忆：她会做的技能 + 内化下来的规律（几乎不衰减）。

        以前这个方法和"读书"那段写在一起，删书架时被一起带走了，这里补回来。
        """
        hits: list[MemoryHit] = []
        skills = getattr(self, "skills", None)
        items = []
        try:
            items = list(skills.list() or []) if skills is not None else []
        except Exception:  # noqa: BLE001
            items = []
        for item in items:
            if isinstance(item, dict):
                name = str(item.get("name") or "")
                desc = str(item.get("description") or item.get("desc") or "")
            else:
                name = str(getattr(item, "name", "") or "")
                desc = str(getattr(item, "description", "") or "")
            if not name:
                continue
            hits.append(
                MemoryHit(
                    tier="procedural",
                    text=f"{name}：{desc}" if desc else name,
                    ts="",
                    scope=scope.key,
                    source="技能",
                )
            )
        return hits

    def recall(
        self,
        scope: Scope,
        query: str,
        *,
        now: datetime | None = None,
        limit: int = 8,
        tiers: Iterable[str] | None = None,
        expand_links: bool = True,
        reinforce: bool = True,
    ) -> list[MemoryHit]:
        """跨层检索：相关性 × 时效性 × 重要性，再做一跳链接扩展。

        ⚠️ **检索本体只有一份**：`MemoryBank.recall_hits()`。以前 hub 自己算一遍 IDF，
        跟 `bank.search()` 是两套打分，同一句话两条路召回的记忆能不一样。现在这里只做
        三件事：把 tier 翻译成 bank 的 kind、映射成 MemoryHit、补上 bank 看不见的层
        （外部知识库 / 技能 / 链接图邻居）。
        """
        now = now or datetime.now()
        limit = max(1, int(limit))
        wanted = set(tiers or TIER_ORDER)
        bank = scope.bank
        # tier 收窄 → kind 收窄："只看情景"这类查询就不用算一堆无关候选
        kinds: list[str] | None = None
        if tiers is not None:
            kinds = [k for k, tier in self.KIND_TIER.items() if tier in wanted and k != "core"]

        pool = bank.recall_hits(
            query, now=now, limit=max(40, limit * 4), reinforce=reinforce, kinds=kinds,
        )
        idf = getattr(bank, "_idx_idf", None) or {}
        q = tokens(query or "")
        scored: list[MemoryHit] = []
        for hit in pool:
            tier = self.KIND_TIER.get(str(hit.get("kind")), "semantic")
            if tier not in wanted:
                continue
            item = hit.get("item") or {}
            scored.append(
                MemoryHit(
                    tier=tier,
                    text=str(hit.get("text") or ""),
                    ts=str(hit.get("ts") or ""),
                    score=float(hit.get("score") or 0.0),
                    source="记忆库",
                    ref=str(item.get("id") or ""),
                    scope=scope.key,
                    extra={
                        "importance": float(hit.get("importance") or 0.6),
                        "item": item,
                        "kind": hit.get("kind"),
                    },
                )
            )

        # 核心身份层不衰减，也不靠相似度筛：她"绝对不能忘"的东西永远在场
        if "identity" in wanted:
            for item in bank.core_items():
                text = str(item.get("text") or "")
                if not text:
                    continue
                scored.append(
                    MemoryHit(
                        tier="identity",
                        text=text,
                        ts=str(item.get("ts") or ""),
                        score=round(
                            _rel(q, text, idf)
                            + float(item.get("importance") or 0.9) * 0.6 + 0.5, 4,
                        ),
                        source="记忆库",
                        ref=str(item.get("id") or "core"),
                        scope=scope.key,
                        extra={"importance": 1.0, "item": item, "kind": "core"},
                    )
                )

        for hit in self._external_docs(scope, query):
            rel = _rel(q, hit.text, idf)
            if q and rel <= 0:
                continue
            hit.score = round(rel * 1.0 + float(hit.extra.get("importance") or 0.5) * 0.3 + 0.05, 4)
            scored.append(hit)
        if "procedural" in wanted:
            scored.extend(self._procedural_hits(scope, query))

        # 跨作用域互通：公共记忆（群里/别处学到的事）也算她的记忆，只是降权
        if scope.key != "shared:0" and scope.kind in ("owner", "person") and (
            "semantic" in wanted or "episodic" in wanted
        ):
            try:
                shared = self.shared_scope()
                for hit in shared.bank.recall_hits(
                    query, now=now, limit=6, reinforce=False, kinds=["fact", "episode"]
                ):
                    item = hit.get("item") or {}
                    scored.append(
                        MemoryHit(
                            tier="semantic",
                            text=str(hit.get("text") or ""),
                            ts=str(hit.get("ts") or ""),
                            score=float(hit.get("score") or 0.0) * 0.75,
                            source="公共记忆",
                            ref=str(item.get("id") or ""),
                            scope=shared.key,
                            extra={
                                "importance": float(hit.get("importance") or 0.5),
                                "item": item,
                                "kind": hit.get("kind"),
                            },
                        )
                    )
            except Exception as exc:  # noqa: BLE001
                log.debug("召回公共记忆失败：%s", exc)

        scored.sort(key=lambda h: (h.score, h.ts), reverse=True)
        picked = self._dedupe(scored)[:limit]
        if expand_links:
            picked = self._expand(scope, picked, scored, limit=limit)

        if scope.kind != "owner" and self.text_guard is not None:
            picked = [h for h in picked if not self.text_guard(h.text)]
        # 回忆强化（strength / recall_count / 落盘）已经由 bank.recall_hits 做完了，
        # 这里不再叠一层，否则同一个 0.1 加两遍、衰减平衡就飘了
        return picked

    # 只在前这么多个里做去重：后面的本来就轮不到（limit 一般 8~12）
    DEDUPE_WINDOW = 60

    @staticmethod
    def _dedupe(hits: list[MemoryHit]) -> list[MemoryHit]:
        """去重：以前是 O(n²)（835 条两两比较 = 34 万次分词，13 秒）。

        现在：只处理前 DEDUPE_WINDOW 条、每条的 key 只分一次词、
        先用"长度差 + 完全相同"做廉价预筛，再算 Jaccard。
        """
        out: list[MemoryHit] = []
        seen: list[tuple[str, set[str]]] = []
        for hit in hits[: MemoryHub.DEDUPE_WINDOW]:
            key = re.sub(r"\s+", "", hit.text or "")[:40]
            if not key:
                continue
            dup = False
            for other_key, other_tokens in seen:
                if key == other_key:
                    dup = True
                    break
                if abs(len(key) - len(other_key)) > max(6, int(len(key) * 0.6)):
                    continue        # 长度差太多，肯定不是同一条
                tokens_key = tokens(key)
                union = tokens_key | other_tokens
                if not union:
                    continue
                if len(tokens_key & other_tokens) / len(union) >= 0.86:
                    dup = True
                    break
            if dup:
                continue
            seen.append((key, tokens(key)))
            out.append(hit)
        return out

    # ------------------------------------------------------------------ 链接图
    def _links_path(self, scope: Scope) -> Path:
        return scope.bank.dir / "links.json"

    def load_links(self, scope: Scope) -> dict[str, Any]:
        with self.lock:
            if scope.key in self._links:
                return self._links[scope.key]
        data: dict[str, Any] = {"built_at": "", "edges": {}}
        path = self._links_path(scope)
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data.update(loaded)
            except (json.JSONDecodeError, OSError):
                log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: memory_hub:L597 副路径，失败不影响本轮结果
        with self.lock:
            self._links[scope.key] = data
        return data

    def build_links(self, scope: Scope, max_df: int = 40) -> int:
        """用稀有词建立记忆之间的边（A-MEM 的链接网络 / HippoRAG 的索引图简化版）。

        只在「稀有词」上连边：同一个词出现在太多条目里说明它没区分度。
        """
        docs = self._docs(scope)
        index: dict[str, list[int]] = defaultdict(list)
        doc_tokens: list[set[str]] = []
        refs: list[str] = []
        for i, (tier, item, text) in enumerate(docs):
            toks = tokens(text)
            doc_tokens.append(toks)
            refs.append(f"{tier}:{item.get('id') or i}")
            for term in toks:
                index[term].append(i)
        edges: dict[str, dict[str, float]] = defaultdict(dict)
        for _term, ids in index.items():
            if len(ids) < 2 or len(ids) > max_df:
                continue
            weight = 1.0 / math.log(2 + len(ids))
            for a_pos, a in enumerate(ids):
                for b in ids[a_pos + 1:]:
                    edges[refs[a]][refs[b]] = edges[refs[a]].get(refs[b], 0.0) + weight
                    edges[refs[b]][refs[a]] = edges[refs[b]].get(refs[a], 0.0) + weight
        trimmed: dict[str, dict[str, float]] = {}
        for ref, nbrs in edges.items():
            top = sorted(nbrs.items(), key=lambda kv: kv[1], reverse=True)[:8]
            trimmed[ref] = {k: round(v, 3) for k, v in top}
        data = {
            "built_at": datetime.now().isoformat(timespec="seconds"),
            "nodes": len(refs),
            "edges": trimmed,
        }
        with self.lock:
            self._links[scope.key] = data
            self._links_dirty.discard(scope.key)
        try:
            path = self._links_path(scope)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: memory_hub:L644 副路径，失败不影响本轮结果
        return sum(len(v) for v in trimmed.values())

    def _expand(
        self,
        scope: Scope,
        picked: list[MemoryHit],
        pool: list[MemoryHit],
        limit: int,
    ) -> list[MemoryHit]:
        """一跳扩展：把命中记忆的邻居按权重折算进来（HippoRAG 的单步多跳思路）。"""
        if not picked:
            return picked
        links = self.load_links(scope) if not self._links_dirty else {"edges": {}}
        edges: dict[str, dict[str, float]] = links.get("edges") or {}
        if not edges:
            return picked
        by_ref = {hit.ref: hit for hit in pool if hit.ref}
        have = {hit.ref for hit in picked}
        extra: list[MemoryHit] = []
        for seed in picked[:5]:
            nbrs = edges.get(seed.ref) or {}
            for ref, weight in sorted(nbrs.items(), key=lambda kv: kv[1], reverse=True)[:3]:
                if ref in have:
                    continue
                nbr = by_ref.get(ref)
                if nbr is None:
                    continue
                clone = MemoryHit(
                    tier=nbr.tier,
                    text=nbr.text,
                    ts=nbr.ts,
                    score=round(seed.score * min(0.45, weight * 0.8), 4),
                    source=f"关联·{seed.tier}",
                    ref=nbr.ref,
                    scope=nbr.scope,
                    extra=nbr.extra,
                )
                extra.append(clone)
                have.add(ref)
        merged = picked + extra
        merged.sort(key=lambda h: h.score, reverse=True)
        return merged[: max(limit, len(picked))]

    # ------------------------------------------------------------------ 拼 prompt
    def build_context(
        self,
        scope: Scope,
        query: str,
        *,
        now: datetime | None = None,
        include_personal: bool = True,
        budget: int | None = None,
    ) -> str:
        """把各层记忆按「开头重要、结尾也重要」的顺序拼成 prompt 段落。

        ⚠️ **拼装本体只有一份**：`MemoryBank.context_for_prompt()`。以前这里自己切
        facts[:9] / eps[:6]，bank 那边切 facts[:8] / episodes[:5]，同一个 query 两条路
        召回的不是同一批记忆。现在配额只在 `CONTEXT_CAPS` 里定义一次，这里只把 hub
        独有的三层（外部知识库 / 技能 / 链接图邻居）当 `extra_blocks` 传进去。

        预算：owner 3600 字符，别的 scope 1600 字符 —— 提示词总预算有 6 万字符，
        记忆占 2~3 千只占 5%，却决定她记不记得住事，所以别为了省 token 砍这块。
        """
        now = now or datetime.now()
        bank = scope.bank
        include_personal = include_personal or scope.kind == "owner"
        budget = int(budget or (3600 if scope.kind == "owner" else 1600))
        return bank.context_for_prompt(
            query,
            now=now,
            include_personal=include_personal,
            budget=budget,
            core_limit=self._identity_limit(bank),
            timeline_limit=4,
            extra_blocks=self._hub_extras(scope, query, now=now),
            tail_title="【最相关】",
            line_guard=self.text_guard if scope.kind != "owner" else None,
        )

    @staticmethod
    def _identity_limit(bank: MemoryBank) -> int:
        """核心身份层保留最后 10 条（`core_items()[-10:]`，跟以前 hub 的数字一致）。"""
        return len(bank.core_items()[-10:])

    def _hub_extras(
        self,
        scope: Scope,
        query: str,
        *,
        now: datetime | None = None,
    ) -> list[tuple[str, list[str]]]:
        """hub 独有的三层补充：外部知识库、技能、链接图邻居（bank 里没有这些）。"""
        now = now or datetime.now()
        out: list[tuple[str, list[str]]] = []
        idf = getattr(scope.bank, "_idx_idf", None) or {}
        q = tokens(query or "")

        scored: list[MemoryHit] = []
        for hit in self._external_docs(scope, query):
            rel = _rel(q, hit.text, idf)
            if q and rel <= 0:
                continue
            hit.score = round(rel + float(hit.extra.get("importance") or 0.5) * 0.3 + 0.05, 4)
            scored.append(hit)
        scored.sort(key=lambda h: h.score, reverse=True)
        if scored:
            out.append(("【你知道的】", [h.line(120) for h in scored[:3]]))

        skills = self._procedural_hits(scope, query)[:3]
        if skills:
            out.append(("【她会做的事】", [h.line(120) for h in skills]))

        linked = self._link_rows(scope, query, now=now)
        if linked:
            out.append(("【相关联的】", linked))
        return out

    def _link_rows(self, scope: Scope, query: str, now: datetime, limit: int = 3) -> list[str]:
        """链接图的一跳邻居：她提到 A 的时候，跟 A 连过的 B 也算"想起来了"。"""
        if scope.key in self._links_dirty:
            return []           # 图还没重建好，别现场重算（30 分钟一次就够了）
        edges = self.load_links(scope).get("edges") or {}
        if not edges:
            return []
        seeds = scope.bank.recall_hits(query, now=now, limit=40, reinforce=False)
        if not seeds:
            return []
        by_ref: dict[str, str] = {}
        for kind, item, text in self._docs(scope):
            rid = item.get("id")
            if rid:
                by_ref[f"{self.KIND_TIER.get(kind, 'semantic')}:{rid}"] = str(text)[:140]
        rows: list[str] = []
        for hit in seeds[:5]:
            item = hit.get("item") or {}
            ref = f"{self.KIND_TIER.get(str(hit.get('kind')), 'semantic')}:{item.get('id')}"
            neighbours = edges.get(ref) or {}
            for nbr, _weight in sorted(neighbours.items(), key=lambda kv: kv[1], reverse=True)[:3]:
                text = by_ref.get(nbr)
                if text and text not in rows:
                    rows.append(text)
                if len(rows) >= limit:
                    return rows
        return rows

    # ------------------------------------------------------------------ 整理
    # ------------------------------------------------------------------ 夜间提炼
    def nightly_due(self, now: datetime | None = None) -> bool:
        """该不该做夜间提炼：凌晨 2~6 点之间，且今天还没做过。"""
        now = now or datetime.now()
        if int(now.hour) not in self.NIGHTLY_HOURS:
            return False
        return str(getattr(self, "_last_nightly_at", ""))[:10] != now.date().isoformat()

    @staticmethod
    def _theme_of(item: dict[str, Any]) -> str:
        """主题键：显式 theme/topic > 同义 tag > 文本前缀。用来判断"说的是不是同一件事"。"""
        explicit = str(item.get("theme") or "").strip()
        if explicit:
            return explicit[:12]
        for topic in list(item.get("topics") or ()) + ([item.get("topic")] if item.get("topic") else []):
            key = normalize(str(topic)).strip()
            if key:
                return key[:12]
        body = str(item.get("summary") or item.get("text") or "")
        tags = sorted(tags_of(body))
        if tags:
            return tags[0]
        return normalize(body)[:8] or "杂事"

    def consolidate_nightly(self, now: datetime | None = None, max_groups: int = 6) -> dict[str, int]:
        """夜间提炼：把这几天的经历按主题压成事实 —— 可追溯、幂等、不删旧记忆。

        判断规则：
        - 只处理近 ``NIGHTLY_WINDOW_DAYS`` 天、没归档、摘要 >= 4 字的 episode；
        - 同一主题（显式 topic / 同义 tag / 文本前缀）**至少 2 条**才算一"组"，
          组按组内最新时间排序，取前 ``max_groups`` 组（别一次压上百条）；
        - 组里已经有事实指着这些 episode（``source_episode_ids`` 相交）→ 只补来源，
          **不重复产生事实**（同一批 episode 调多少次都只有一条）；
        - 同主题、比这批经历更旧的提炼事实（source=nightly/consolidated）→ 标
          ``superseded`` + ``superseded_by``，**不删**（Zep：事实有有效期，旧的失效不是消失）；
        - 结果写进 ``self._last_nightly`` 并记日志。
        """
        now = now or datetime.now()
        totals = {"facts_added": 0, "superseded": 0, "episodes_linked": 0}
        for scope in (self.scopes() or [self.owner_scope()]):
            got = self._nightly_scope(scope, now=now, max_groups=max_groups)
            for key in totals:
                totals[key] += int(got.get(key, 0))
        stamp = now.isoformat(timespec="seconds")
        self._last_nightly_at = stamp
        self._last_nightly = dict(totals, at=stamp)
        log.info(
            "夜间记忆提炼：新增事实 %s 条、标记被替代 %s 条、挂上经历 %s 条",
            totals["facts_added"], totals["superseded"], totals["episodes_linked"],
        )
        return totals

    def _nightly_scope(
        self,
        scope: Scope,
        *,
        now: datetime,
        max_groups: int,
    ) -> dict[str, int]:
        bank = scope.bank
        cutoff = (now - timedelta(days=self.NIGHTLY_WINDOW_DAYS)).date().isoformat()
        out = {"facts_added": 0, "superseded": 0, "episodes_linked": 0}
        with bank.lock:
            recent = [
                ep for ep in bank.episodes
                if not ep.get("archived")
                and str(ep.get("ts") or "")[:10] >= cutoff
                and len(str(ep.get("summary") or ep.get("text") or "").strip()) >= 4
            ]
            if len(recent) < 2:
                return out

            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for ep in recent:
                groups[self._theme_of(ep)].append(ep)
            themes = [(key, eps) for key, eps in groups.items() if len(eps) >= 2]
            if not themes:
                return out
            themes.sort(key=lambda kv: max(str(e.get("ts") or "") for e in kv[1]), reverse=True)

            known: dict[str, dict[str, Any]] = {}
            for fact in bank.facts:
                if fact.get("status") not in (None, "active"):
                    continue
                for eid in fact.get("source_episode_ids") or ():
                    known.setdefault(str(eid), fact)

            changed = False
            for theme, eps in themes[: max(1, int(max_groups))]:
                ids = [str(e.get("id") or "") for e in eps if e.get("id")]
                if not ids:
                    continue
                latest = max(eps, key=lambda e: str(e.get("ts") or ""))
                newest = str(latest.get("ts") or "")
                absorbed = next((known[i] for i in ids if i in known), None)
                if absorbed is not None:
                    # 幂等：这批经历已经被这条事实吸收过 → 只补来源，不新增
                    before = set(str(x) for x in (absorbed.get("source_episode_ids") or ()))
                    after = before | set(ids)
                    if len(after) != len(before):
                        absorbed["source_episode_ids"] = sorted(after)
                        absorbed["strength"] = min(
                            4.0, float(absorbed.get("strength", 1.0)) + 0.05,
                        )
                        out["episodes_linked"] += len(after) - len(before)
                        changed = True
                    continue

                summary = str(latest.get("summary") or latest.get("text") or "").strip()
                text = f"{theme}：{summary}"[:180]
                before_ids = {str(f.get("id")) for f in bank.facts}
                added = bank.add_fact(
                    text,
                    category="事件",
                    importance=max(0.5, float(latest.get("importance") or 0.6)),
                    source="nightly",
                )
                fact = next((f for f in bank.facts if str(f.get("id")) not in before_ids), None)
                if fact is None:
                    # add_fact 觉得跟已有事实重复，合并掉了 → 把来源挂到那条上去
                    fact = next(
                        (f for f in bank.facts if _similar(str(f.get("text") or ""), text)),
                        None,
                    )
                if fact is None:
                    continue
                linked = set(str(x) for x in (fact.get("source_episode_ids") or ())) | set(ids)
                fact["source_episode_ids"] = sorted(linked)
                fact["theme"] = theme
                if added:
                    fact["ts"] = newest or fact.get("ts")
                    out["facts_added"] += 1
                out["episodes_linked"] += len(linked & set(ids))
                out["superseded"] += self._supersede_older(
                    bank, theme=theme, newest=newest, keep=fact.get("id"),
                )
                changed = True

            if changed:
                bank._save_facts()
        return out

    @staticmethod
    def _supersede_older(
        bank: MemoryBank,
        *,
        theme: str,
        newest: str,
        keep: Any,
    ) -> int:
        """同主题、更旧的提炼事实失效（标 superseded），不删除。"""
        count = 0
        for fact in bank.facts:
            if str(fact.get("id")) == str(keep):
                continue
            if fact.get("status") != "active":
                continue
            if str(fact.get("source") or "") not in ("nightly", "consolidated", "self"):
                continue
            if MemoryHub._theme_of(fact) != theme:
                continue
            if newest and str(fact.get("ts") or "") >= newest:
                continue            # 不比这批经历旧，不动它
            if float(fact.get("strength", 1.0)) >= 2.0:
                continue            # 反复被想起来的老事实，留着
            fact["status"] = "superseded"
            fact["superseded_by"] = keep
            fact["superseded_at"] = datetime.now().isoformat(timespec="seconds")
            count += 1
        return count

    def consolidate(self, scope: Scope, *, now: datetime | None = None) -> dict[str, Any]:
        """像睡觉时整理记忆：衰减、归档、合并重复、更新链接图。不调用模型，纯本地。"""
        now = now or datetime.now()
        bank = scope.bank
        decayed = archived = merged = 0

        # 衰减基准用每条记忆自己的 `decayed_at`（见 _decay），不靠全局内存变量，
        # 所以进程重启也不会"每次重启砍一天"。
        with bank.lock:
            for fact in bank.facts:
                if fact.get("status") != "active":
                    continue
                if self._decay(fact, now):
                    decayed += 1
            for ep in bank.episodes:
                if ep.get("archived"):
                    continue
                if self._decay(ep, now):
                    decayed += 1
                age_days = self._age_days(ep.get("ts"), now)
                strength = float(ep.get("strength", 1.0))
                if age_days > 21 and strength < 0.85 and int(ep.get("recall_count", 0)) < 2:
                    ep["archived"] = True
                    archived += 1
            for item in bank.knowledge:
                if self._decay(item, now):
                    decayed += 1
            merged = self._merge_duplicates(bank)
            if decayed:
                bank._save_facts()
                bank._save_episodes()
                bank._save_knowledge()
            if archived:
                bank._save_episodes()
            if merged:
                bank._save_facts()

        links = 0
        if scope.key in self._links_dirty or not self._links_path(scope).exists():
            # 节流：链接图只用于"一跳扩展"召回，30 分钟重建一次足够。
            # 以前每次整理（5 分钟）只要记忆有写入就整张重建 + 重写 300KB（实测 141ms/次）。
            last_built = None
            try:
                raw_built = str((self.load_links(scope) or {}).get("built_at") or "")
                if raw_built:
                    last_built = datetime.fromisoformat(raw_built)
            except (ValueError, TypeError):
                last_built = None
            if last_built is None or (now - last_built).total_seconds() >= 30 * 60:
                links = self.build_links(scope)
        self._last_consolidate = now.isoformat(timespec="seconds")
        return {"scope": scope.key, "decayed": decayed, "archived": archived,
                "merged": merged, "links": links}

    def consolidate_all(self, *, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now()
        results = []
        for scope in self.scopes():
            try:
                results.append(self.consolidate(scope, now=now))
            except Exception as exc:  # noqa: BLE001
                results.append({"scope": scope.key, "error": str(exc)})
        if not self.scopes():
            results.append(self.consolidate(self.owner_scope(), now=now))
        total = {
            "scopes": len(results),
            "decayed": sum(int(r.get("decayed") or 0) for r in results),
            "archived": sum(int(r.get("archived") or 0) for r in results),
            "merged": sum(int(r.get("merged") or 0) for r in results),
            "links": sum(int(r.get("links") or 0) for r in results),
            "at": now.isoformat(timespec="seconds"),
        }
        return {"total": total, "detail": results}

    @staticmethod
    def _age_days(ts: Any, now: datetime) -> float:
        if not ts:
            return 0.0
        try:
            then = datetime.fromisoformat(str(ts))
        except ValueError:
            return 0.0
        return max(0.0, (now - then).total_seconds() / 86400.0)

    def _decay(self, item: dict[str, Any], now: datetime,
               delta_days: float | None = None) -> bool:
        """艾宾浩斯式衰减：被回忆过的记忆衰减更慢。

        ⚠️ 必须按**这条记忆自己距上次衰减过去了多久**来算，而不是每次拿
        `strength * exp(-age/stability)` 重算 —— 后者每 5 分钟跑一次就是复利衰减，
        实测把 facts/knowledge 的 1/4 压到地板 0.2（等于忘了），比该忘的速度快十几倍。

        用 item 自己的 `decayed_at` 做基准，所以**进程重启也不会退化**（不用靠内存变量）。
        """
        strength = float(item.get("strength", 1.0))
        if strength <= 0.2:
            return False
        if delta_days is None:
            last = item.get("decayed_at")
            delta_days = None
            if last:
                try:
                    delta_days = max(0.0, (now - datetime.fromisoformat(str(last))).total_seconds() / 86400.0)
                except (ValueError, TypeError):
                    delta_days = None
            if delta_days is None:
                # 从没衰减过：按它自己的年龄补一次（第一次）
                delta_days = self._age_days(item.get("ts") or item.get("date"), now)
        delta_days = min(3.0, max(0.0, float(delta_days)))   # 单次最多按 3 天，停机久了别一刀砍太狠
        if delta_days <= 0:
            return False
        recalls = int(item.get("recall_count", 0))
        # 回忆次数越多越"稳"（忘得越慢）：0 次约 15 天，10 次以上约 165 天
        stability = 30.0 * (1.0 + min(recalls, 10)) / 2.0
        fresh = strength * math.exp(-delta_days / max(1.0, stability))
        if strength - fresh < 0.005:
            return False
        item["strength"] = round(max(0.2, fresh), 3)
        item["decayed_at"] = now.isoformat(timespec="seconds")
        return True

    def _merge_duplicates(self, bank: MemoryBank) -> int:
        merged = 0
        active = [f for f in bank.facts if f.get("status") == "active"]
        dead: set[str] = set()
        for i, a in enumerate(active):
            if a.get("id") in dead:
                continue
            for b in active[i + 1:]:
                if b.get("id") in dead:
                    continue
                if not _similar(a.get("text", ""), b.get("text", "")):
                    continue
                keep, drop = (a, b) if float(a.get("strength", 1)) >= float(b.get("strength", 1)) else (b, a)
                keep["strength"] = min(4.0, max(float(keep.get("strength", 1)), float(drop.get("strength", 1))) + 0.2)
                keep["recall_count"] = int(keep.get("recall_count", 0)) + int(drop.get("recall_count", 0))
                keep["importance"] = round(max(float(keep.get("importance", 0.5)), float(drop.get("importance", 0.5))), 3)
                if len(str(drop.get("text") or "")) > len(str(keep.get("text") or "")) * 1.3:
                    keep["text"] = drop.get("text")
                drop["status"] = "merged"
                drop["merged_into"] = keep.get("id")
                dead.add(str(drop.get("id")))
                merged += 1
        return merged

    # ------------------------------------------------------------------ 统计
    def scope_stats(self, scope: Scope) -> dict[str, Any]:
        bank = scope.bank
        links = self.load_links(scope)
        active_facts = [f for f in bank.facts if f.get("status") == "active"]
        return {
            "key": scope.key,
            "kind": scope.kind,
            "label": scope.label,
            "identity": len(bank.core) + len(bank.profile_items()),
            "semantic": len(active_facts),
            "episodic": len([e for e in bank.episodes if not e.get("archived")]),
            "episodic_archived": len([e for e in bank.episodes if e.get("archived")]),
            "journal": len(bank.journal),
            "knowledge": len(bank.knowledge) + (len(self.knowledge.all()) if (self.knowledge is not None and scope.kind == "owner") else 0),
            "links": sum(len(v) for v in (links.get("edges") or {}).values()),
            "links_built_at": links.get("built_at") or "",
        }

    def stats(self) -> dict[str, Any]:
        scopes = [self.scope_stats(s) for s in self.scopes()]
        tiers = {
            "identity": sum(s["identity"] for s in scopes),
            "semantic": sum(s["semantic"] for s in scopes),
            "episodic": sum(s["episodic"] for s in scopes),
            "knowledge": sum(s["knowledge"] for s in scopes),
            "links": sum(s["links"] for s in scopes),
        }
        return {
            "scopes": scopes,
            "tiers": tiers,
            "tier_names": {k: v[0] for k, v in TIERS.items()},
            "last_consolidate": self._last_consolidate,
            "dirty": sorted(self._links_dirty),
        }
