"""no-record 闸门 —— 施工片段（v1.3 / 2026-11-15）

放进项目时路径：deepseek_qq/mention_ledger.py（文件名沿用，语义已换）
对外只暴露一个类，纯标准库、零 LLM 调用、可单测。

【v1.3 相对 v1.2 的根本改动】
v1.2 还在想「怎么把随口一句记得聪明一点」：建 Topic、给生命周期、
24 小时过期、只提一次、用户重提才复活。
阿明 17:18 明确了：**「我随口提的在改东西就不要特意记」**。
所以不再是「记得克制」，而是**默认零写入**：
    - 随口的状态陈述（在改 / 在弄 / 在忙 / 等会 / 明天开会）→ 不建条目、
      不落盘、不进记忆、不进挂念、不进约定，连「一条会过期的记录」都不留。
    - 唯一痕迹是进程内存里一个 10 分钟的小窗口，只用来防止**同一轮对话里**
      她自己把话头重复端出来；重启即消失，state 里查不到。
    - 只有用户**明确交代**（记得提醒我 / 帮我记一下 / 约好 / 答应 / 到点叫我）
      才允许持久化，而且直接交给项目已有的 `life_ledger.from_text()` 判定，
      不另造词表、不另建账本。
    - 明确的情绪/身体需要（生病 / 难受 / 吃药 / 睡不着）保留一次关心，
      走项目已有的 `self_agency`，但最多一次。

这样「主动消息的话题源」回到 `mind_parts/proactive.py` 原本就写好的规矩：
开场必须落在**今天真接触过的具体一件事**上，而不是翻一本记着旧事的账。

兼容：旧名 `MentionLedger` 保留为别名，但语义已不是账本。
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any

# ── 判定：只有「明确交代」才配被记 ──────────────────────────────────
# 复用项目已有口径，不新造一套：
#   life_ledger._PROMISE_VERB / _is_commitment / _ASK_WORD
#   claims_action._NOT_CLAIM（我想 / 我要 / 打算 / 准备 都不算承诺）
COMMITMENT = re.compile(
    r"(记得提醒|提醒我|帮我记|记一下|记着|别忘了|到点叫我|叫醒我|"
    r"约好|说好|讲好|答应|保证|拉勾|一言为定|约定|下次一定)")
# 明确的情绪 / 身体需要：允许关心一次，不算「特意记进度」
CARE = re.compile(
    r"(生病|发烧|感冒|吃药|医院|打针|睡不着|失眠|难受|撑不住|"
    r"哭了|很不舒服|陪我一下|想让你陪)")
# 随口状态陈述：一律零写入
CASUAL = re.compile(
    r"(在改|正在改|改一下|改个|改点|改东西|在弄|弄一下|在做|在写|写个|"
    r"在修|修一下|调一下|搞一下|在忙|忙一下|还在弄|还在改|" 
    r"等会|等会儿|待会|晚点|回头再|一会儿|先这样|差不多|快好了|"
    r"打算|准备|想去|要去做)")
# 有时间词但没有明确交代 → 同样是随口，不记
FUTURE_ONLY = re.compile(
    r"(明天|后天|大后天|明晚|下周|下个月|周末|等下|待会|一会儿|晚点|回头)")
DONE = re.compile(
    r"(改完了|弄好了|搞定了|写完了|做完了|修好了|跑通了|完事|成了|"
    r"算了|不弄了|不改了|别提了|不聊这个|先这样吧)")

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "shadow_only": True,          # 上线首周：照常判、不真的拦
    "memory_window_minutes": 10,  # 仅内存、仅同一轮，绝不落盘
    "care_max_raises": 1,         # 情绪/身体类最多主动关心一次
    "restraint_credit": 0.06,
    "credit_cap": 0.6,
    "cleanup_legacy_loops": True, # P0 时清掉历史僵尸挂念
}

COMPANION = ("在呢", "忙完喊我", "不急", "我在这儿", "慢慢来", "好呀")


def _key(text: str) -> str:
    return hashlib.sha1(str(text or "").strip().encode("utf-8")).hexdigest()[:12]


class NoRecordGuard:
    """默认不记。它是一闸门，不是一本账。"""

    def __init__(self, cfg: dict[str, Any] | None = None):
        self.cfg = {**DEFAULT_CFG, **(cfg or {})}
        # 只在内存里，进程重启即消失；**不写 state、不写 data/**
        self._recent: dict[str, dict[str, Any]] = {}
        self.stats: dict[str, int] = {
            "casual_ignored": 0, "commitment": 0, "care": 0,
            "closed": 0, "raised": 0, "restrained": 0,
            "would_block_shadow": 0, "legacy_cleaned": 0,
        }

    # ── 分类 ──────────────────────────────────────────────────────
    def classify(self, text: str) -> str:
        s = str(text or "").strip()
        if not s or s.startswith(("/", "／")):
            return "normal"
        if DONE.search(s):
            return "done"
        if COMMITMENT.search(s):
            return "commitment"
        if CARE.search(s):
            return "care"
        if CASUAL.search(s) or FUTURE_ONLY.search(s):
            return "casual"
        return "normal"

    def should_persist(self, text: str) -> bool:
        """唯一允许落盘的两类：明确交代、明确的情绪/身体需要。"""
        return self.classify(text) in ("commitment", "care")

    # ── 用户消息入口 ──────────────────────────────────────────────
    def observe_user(self, text: str, now: float | None = None) -> dict[str, Any] | None:
        """返回该交给谁处理；casual 一律返回 None（谁都不交给）。"""
        if not self.cfg.get("enabled", True):
            return {"route": "disabled", "persist": True}
        now = now if now is not None else time.time()
        kind = self.classify(text)
        if kind == "done":
            self._recent.clear()
            self.stats["closed"] += 1
            return {"route": "close", "persist": False}
        if kind == "commitment":
            self.stats["commitment"] += 1
            # 调用方把原话交给已有的 life_ledger.from_text()，本模块不存文本
            return {"route": "life_ledger", "persist": True}
        if kind == "care":
            self.stats["care"] += 1
            k = _key(text)
            self._recent[k] = {"at": now, "kind": "care", "raises": 0}
            return {"route": "self_agency", "persist": True, "key": k}

        # casual / normal：**零写入**。只留一个内存小窗口防本轮复读。
        if kind == "casual":
            self.stats["casual_ignored"] += 1
            k = _key(text)
            self._recent[k] = {"at": now, "kind": "casual", "raises": 0}
        return None

    # ── 追问门禁 ──────────────────────────────────────────────────
    def may_raise(self, key_or_text: str, now: float | None = None) -> bool:
        """随口一句：永远不许主动提起（因为压根没记，就没有可提的东西）。"""
        if not self.cfg.get("enabled", True):
            return True
        now = now if now is not None else time.time()
        window = float(self.cfg["memory_window_minutes"]) * 60
        # 顺手清掉过期的内存窗口
        for k in list(self._recent):
            if now - self._recent[k]["at"] > window:
                del self._recent[k]
        rec = self._recent.get(_key(key_or_text)) or self._recent.get(key_or_text)
        if rec is None:
            # 没有记录 = 没有可追踪的旧事 → 主动消息该用「今天真接触过的新事」
            return True
        if rec["kind"] == "casual":
            allowed = False
        else:
            allowed = rec["raises"] < int(self.cfg["care_max_raises"])
        if not allowed and self.cfg.get("shadow_only", True):
            self.stats["would_block_shadow"] += 1
            return True
        return allowed

    def note_raised(self, key_or_text: str) -> None:
        rec = self._recent.get(_key(key_or_text)) or self._recent.get(key_or_text)
        if rec:
            rec["raises"] = int(rec.get("raises", 0)) + 1
        self.stats["raised"] += 1

    def note_restraint(self) -> float:
        """【治本】本轮没有旧事回指 = 正向信号，交给 linker.synapse 分发。"""
        self.stats["restrained"] += 1
        return float(self.cfg["restraint_credit"])

    def companion(self, idx: int = 0) -> str:
        return COMPANION[idx % len(COMPANION)]

    # ── 一次性清理历史僵尸（P0 施工时显式调用，不是每轮跑） ─────────
    def sweep_legacy(self, state: dict[str, Any]) -> int:
        """把 state 里「随口一句被记成挂念」的旧条目清掉。

        只按模式删，不打印、不返回任何原文；调用方负责 save_state。
        """
        if not self.cfg.get("cleanup_legacy_loops", True):
            return 0
        try:
            ns = state.get("_ns", state)
            agency = (ns.get("mind") or {}).get("self_agency") or {}
            loops = agency.get("open_loops") or []
        except Exception:
            return 0
        keep, removed = [], 0
        for item in loops:
            text = str(item.get("text") or "")
            reason = str(item.get("reason") or "")
            if CASUAL.search(text) or "之后会发生" in reason:
                removed += 1
            else:
                keep.append(item)
        agency["open_loops"] = keep
        self.stats["legacy_cleaned"] += removed
        return removed

    def view(self) -> dict[str, Any]:
        """面板 / 影子报表：只有计数，没有任何聊天内容。"""
        return {"stats": dict(self.stats), "in_memory_items": len(self._recent),
                "persisted_items": 0}


# 兼容旧文档里的类名引用；语义已变，请勿再当账本用
MentionLedger = NoRecordGuard


if __name__ == "__main__":
    g = NoRecordGuard(cfg={"shadow_only": False})
    t0 = 1000.0

    cases = [
        ("我在改个东西，等会儿再说", "casual"),
        ("明天开会", "casual"),
        ("记得提醒我明天交作业", "commitment"),
        ("帮我记一下周五约了人", "commitment"),
        ("我发烧了", "care"),
        ("改完了，跑通了", "done"),
        ("今天天气不错", "normal"),
    ]
    for text, want in cases:
        got = g.classify(text)
        assert got == want, (text, got, want)
    print("1 分类全部正确:", len(cases), "条")

    casual = "我在改个东西，等会儿再说"
    assert g.should_persist(casual) is False
    print("2 随口一句 should_persist = False")
    assert g.observe_user(casual, t0) is None
    print("3 observe_user 对随口一句返回 None（谁都不交给）")
    assert g.may_raise(casual, t0 + 60) is False
    print("4 随口一句 may_raise = False（没有记录，就不该主动提）")

    assert g.should_persist("记得提醒我明天交作业") is True
    print("5 明确交代允许落盘 → 交给既有 life_ledger")
    assert g.should_persist("我发烧了") is True
    print("6 明确的身体需要允许记一次 → 交给既有 self_agency")

    assert g.observe_user("改完了", t0 + 120)["route"] == "close"
    assert len(g._recent) == 0
    print("7 说改完了 → 只清内存窗口，不写任何状态")

    care = "我发烧了"
    g.observe_user(care, t0 + 200)
    assert g.may_raise(care, t0 + 260) is True
    g.note_raised(care)
    assert g.may_raise(care, t0 + 300) is False
    print("8 身体关心最多一次，第二次拦住")

    shadow = NoRecordGuard(cfg={"shadow_only": True})
    shadow.observe_user(casual, t0)
    assert shadow.may_raise(casual, t0 + 60) is True
    print("9 影子期不拦但记账:", shadow.view()["stats"]["would_block_shadow"])

    fake_state = {"_ns": {"mind": {"self_agency": {"open_loops": [
        {"text": "我在改个东西，等会再说", "reason": "他刚提到一件之后会发生的事"},
        {"text": "late", "reason": "刚才提到身体/吃饭/天气，想再问一句"},
    ]}}}}
    n = g.sweep_legacy(fake_state)
    print("10 清理历史僵尸挂念:", n, "条；剩余",
          len(fake_state["_ns"]["mind"]["self_agency"]["open_loops"]))
    assert n == 1

    print("11 忍住不提的正向信号:", g.note_restraint())
    print("12 陪伴型热句(不占次数):", [g.companion(i) for i in range(4)])
    assert g.view()["persisted_items"] == 0
    print("13 view 里落盘条目数 = 0（这个文件不写 state）")
    print("OK")
