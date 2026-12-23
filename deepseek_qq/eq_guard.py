"""出口闸（第二道）：问句预算、不许拿问句开场、说教/空话/低相关旧账。

设计原则（阿明 2026-11-10 拍板：**硬删**）：

- 只处理**已经被判为问题**的句子，正常的一句不动——测试里 30 条正常话（含脏话）
  必须逐字节不变；
- 改不好就**不说这句**（返回空串），宁缺勿错；
- 不调模型：这一层是纯字符串规则，能让"像人"的约束真的落到出口；
- 所有动作都返回给上层（`turn_trace.note("eq_guard", ...)` 能看到拦了什么）。

第一道闸是 `voice_guard`（颜文字/肢体/术语/长度），这里在它之后跑。
"""

from __future__ import annotations

import re
from typing import Any, Iterable

# 「他说关门了」——这几句之后本轮不许再问
CLOSED_WORDS = (
    "算了", "不想说", "别问了", "不想聊", "没事了", "当我没说", "不说了", "先这样",
)
# 说教句式（need=被听见/被理解 时一律不许出现）
ADVICE_PATTERNS = (
    r"你应该", r"你不该", r"你应该要", r"你需要", r"你可以试试", r"建议你",
    r"你得去", r"你要多", r"你要早", r"最好还是",
)
# 空安慰（没有具体指涉的万能句）
EMPTY_COMFORT = (
    "我完全理解", "我能理解你的感受", "我能感受到你的感受", "我懂你的感受",
    "一切都会好起来的", "加油哦", "加油鸭",
)
# 低相关时不许翻的旧账
MEMORY_REF = re.compile(r"(你之前|你上次|你以前|上次你说过|你还记得|你说过)")
QUESTION_TAIL = re.compile(r"[?？]\s*$")
QUESTION_WORDS = re.compile(r"(吗|呢|么|嘛)\s*$|[?？]")
_SENT_SPLIT = re.compile(r"(?<=[。！？!?…~～])")


_CLAUSE_SPLIT = re.compile(r"(?<=[，,、])")


def _field(obj: Any, name: str, default: Any = None) -> Any:
    """read/plan 既可能是对象也可能是 dict（判定层还没上线时上层只能给 dict）。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        value = obj.get(name, default)
        return default if value is None else value
    value = getattr(obj, name, default)
    return default if value is None else value


def _strip_clauses(text: str, patterns: Iterable[str]) -> tuple[str, int]:
    """按小句删：一句话里只有那句带毛病时，别把整句话都扔掉。

    "别难过了，你应该早点睡，下次早点休息。" → "别难过了，下次早点休息。"
    "我完全理解你，我懂你的感受。"          → ""（整句都是空话）
    """
    pats = [re.compile(p) for p in patterns]
    out: list[str] = []
    dropped = 0
    for sentence in split_sentences(text):
        clauses = [c for c in _CLAUSE_SPLIT.split(sentence) if c]
        kept: list[str] = []
        for clause in clauses:
            if any(pat.search(clause) for pat in pats):
                dropped += 1
                continue
            kept.append(clause)
        if not kept:
            continue
        piece = "".join(kept).strip().rstrip("，,、；; ")
        if not piece or piece in ("。", "！", "？", "，", ","):
            continue
        if not re.search(r"[。！？!?…~～]$", piece):
            piece += "。"
        out.append(piece)
    if not dropped:
        # 一个字都没删就原样还回去：正常的话必须逐字节不变（测试钉着）
        return str(text or ""), 0
    return "".join(out).strip(), dropped


def split_sentences(text: str) -> list[str]:
    """按中文句末标点切句；保留标点，原样还能拼回去。"""
    parts = [p for p in _SENT_SPLIT.split(str(text or "")) if p.strip()]
    return parts or ([str(text)] if str(text or "").strip() else [])


def is_question(sentence: str) -> bool:
    """是不是问句。注意：必须在剥尾巴之前判，否则问号先没了。"""
    value = str(sentence or "").strip()
    if not value:
        return False
    return bool(QUESTION_WORDS.search(value))


def question_count(text: str) -> int:
    return sum(1 for s in split_sentences(text) if is_question(s))


def closed_requested(*texts: str) -> bool:
    """他是不是说了"算了/不想说/别问了"这类关门话。"""
    for text in texts:
        value = str(text or "")
        if not value:
            continue
        if any(word in value for word in CLOSED_WORDS):
            return True
    return False


def _hit(sentence: str, patterns: Iterable[str]) -> bool:
    return any(re.search(p, sentence) for p in patterns)


def _strip_reply_class(text: str, patterns: Iterable[str]) -> tuple[str, int]:
    """整句删掉命中任一模式的句子；返回 (新文本, 删了几句)。"""
    kept: list[str] = []
    dropped = 0
    for sentence in split_sentences(text):
        if _hit(sentence, patterns):
            dropped += 1
            continue
        kept.append(sentence)
    return "".join(kept).strip(), dropped


def guard(
    text: str,
    *,
    kind: str = "chat",
    read: Any = None,
    plan: Any = None,
    history: Iterable[str] = (),
    last_user_text: str = "",
    cfg: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """跑一遍出口闸。

    kind: "chat" / "group" / "group_unaddressed" / "proactive"
    read / plan 可以给 `social_read.SocialRead` / `eq_strategy.EqPlan`，也可以不给
    （P0 只靠规则也能跑）。返回 (改后的文本, 动作清单)；文本为空表示"这句别发了"。
    """
    settings = dict(cfg or {})
    if settings.get("enabled") is False:
        return text, []
    value = str(text or "")
    if not value.strip():
        return value, []

    actions: list[str] = []

    # ---- 本轮允许几个问号
    budget_default = {
        "chat": int(settings.get("ask_budget", 1)),
        "group": int(settings.get("ask_budget", 1)),
        "group_unaddressed": 0,
        "proactive": int(settings.get("ask_budget_proactive", 1)),
    }.get(kind, 1)
    budget = budget_default
    if plan is not None:
        allow = _field(plan, "allow_question", None)
        if allow is not None:
            budget = min(budget, int(allow))
    if closed_requested(last_user_text) or bool(_field(read, "closed", False)):
        budget = int(settings.get("ask_budget_when_closed", 0))
        actions.append("关门了不追问")

    # ---- G3/G1：问句超预算就整句删（硬删）
    sentences = split_sentences(value)
    questions = [i for i, s in enumerate(sentences) if is_question(s)]
    if len(questions) > budget:
        drop = set(questions[budget:])
        kept = [s for i, s in enumerate(sentences) if i not in drop]
        sentences = kept
        value = "".join(kept).strip()
        actions.append(f"问句超预算（{len(questions)}>{budget}），删掉 {len(drop)} 句")
        if not value:
            actions.append("删完没话了，这句不发")
            return "", actions

    # ---- G2：不许拿问句开场（第一句是问句且后面还有别的话）
    #
    # 2026-11-17：默认从"删第一句"改成"不删"。
    # 实测这句闸把最正常的回应砍瘸了——"你吃了吗？我刚吃了。" → "我刚吃了。"
    # 用户那边看到的就是"答非所问、说一半"。真正防追问的是上面的 G3
    # （每轮最多 1 个问句；没人点名的群聊 0 个），第一句是不是问句并不重要。
    # 想恢复老行为就在 config 里写 "ban_question_opener": true。
    sentences = split_sentences(value)
    if len(sentences) > 1 and is_question(sentences[0]):
        if budget <= 0 or settings.get("ban_question_opener", False):
            value = "".join(sentences[1:]).strip()
            actions.append("拿问句开场，删掉第一句")
            if not value:
                return "", actions + ["删完没话了，这句不发"]

    # ---- G4：他要的是被听见/被理解，不许说教
    need = str(_field(read, "need", "") or "")
    if settings.get("ban_advice_when_listened", True) and need in ("被听见", "被理解"):
        value, dropped = _strip_clauses(value, ADVICE_PATTERNS)
        if dropped:
            actions.append(f"他要的是被听见，删掉 {dropped} 句说教")
            if not value:
                return "", actions + ["删完没话了，这句不发"]

    # ---- G5：空安慰（没有具体指涉的万能句）
    if settings.get("empty_comfort_ban", True):
        value, dropped = _strip_clauses(value, EMPTY_COMFORT)
        if dropped:
            actions.append(f"空安慰 {dropped} 句")

    # ---- G6：本轮没有高相关记忆，就不许翻旧账
    # 只在判定层真的报了分才拦：没给分数的时候乱猜会误伤
    # （"你还记得那家面吗"这种正常问句不能因为拿不到分数就被删）。
    min_score = float(settings.get("memory_ref_min_score", 0.35))
    raw_top = _field(read, "memory_top_score", None)
    if raw_top is not None and MEMORY_REF.search(value):
        top_score = float(raw_top or 0.0)
        if top_score < min_score:
            value, dropped = _strip_reply_class(value, (MEMORY_REF.pattern,))
            if dropped:
                actions.append("没有相关记忆却翻旧账，删掉")

    if not value.strip():
        actions.append("删完没话了，这句不发")
        return "", actions
    return value.strip(), actions


def summary() -> dict[str, Any]:
    return {
        "closed_words": list(CLOSED_WORDS),
        "advice_patterns": list(ADVICE_PATTERNS),
        "empty_comfort": list(EMPTY_COMFORT),
        "module": "eq_guard",
    }