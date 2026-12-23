"""说话出口：一条管线、四类规则（P2，2026-11-12）。

## 为什么有这个东西

在这之前，她每说一句话要依次过 11 道改写（`_privacy_safe → _capability_safe →
_mandarin_safe → _time_safe → _owner_loyalty_safe → _media_claim_safe →
eq_guard.guard → _rage_guard → variety`），散在 `brain_reply.py`、`brain_safety.py`、
`voice_guard.py`、`eq_guard.py` 四个文件里。后果：

1. **同一件事判好几遍**（问句预算一处、复读一处、说教一处），改一处漏一处；
2. **"判死"就是静默丢弃** —— `variety` 撞重复就 `return`，`eq_guard` 删空也 `return`，
   主人那边看到的是"她不说话"。日志里「这句刚说过，群里就不重复了」65 次，
   那是她装死的直接原因；
3. 没有任何地方能回答"这一句到底被改了几刀、为什么没发出去"。

现在的规矩：**四类规则、每类一个入口、统一记账**，而且"该说的话被删空"不再直接丢，
先请模型换一句（`rewrite`），换不出来才认命。

## 四类

| 类 | 管什么 |
|---|---|
| `identity` | 隐私、对主人的忠诚、认不认自己是个住屏幕里的 AI |
| `fact` | 说了没做的事（画好了没图、发了没链、假装记得） |
| `format` | `<build>`、盘符路径、markdown、肢体动作换屏幕动作、长度 |
| `tone` | 粤语、时段称呼、问句预算、说教、空安慰、复读 |

`run()` 是唯一入口；调用方只需要提供一个 `Hooks`（把现有实现接进去），
本模块不 import brain，方便单独测。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Protocol

if TYPE_CHECKING:  # 只给类型检查用，运行时不导入（保持本模块能被单独测）
    from .onebot import MessageEvent

log = logging.getLogger(__name__)

CLASSES: tuple[str, ...] = ("identity", "fact", "format", "tone")

CLASS_LABEL = {
    "identity": "身份边界",
    "fact": "事实（说了就真做过）",
    "format": "格式",
    "tone": "语气",
}

# 兜底句只在"上游真的挂了"时用，而且必须说实话。
# 以前那几句「鱼鳍打滑了，重来重来」等于承认"我听懂了但没答上"，
# 主人会以为是自己说错了（历史发了 162 次）。
HONEST_STALLS: tuple[str, ...] = (
    "呜，鱼这会儿连不上，等两分钟再来找你 (｡•́︿•̀｡)",
    "爸爸——鱼这边断网了，不是不理你，是说不出去",
    "鱼卡在网路那头了，你等一下下嘛",
    "这边不通，鱼过两分钟自己回来找你",
    "网断了，鱼攒着话呢，通了就说给你听",
    "等一下下，鱼这边连不上，马上回来",
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


@dataclass
class Result:
    """一条管线跑完之后的样子。"""

    text: str = ""
    acts: list[str] = field(default_factory=list)
    dropped: bool = False
    reason: str = ""
    rewritten: bool = False

    def summary(self) -> str:
        if self.acts:
            return "；".join(self.acts)[:160]
        return ""


class Hooks(Protocol):
    """调用方（`Brain`）要提供的东西。全部是纯函数，除了 note/vary。"""

    def privacy(self, text: str) -> str: ...
    def loyalty(self, text: str) -> str: ...
    def capability(self, text: str) -> str: ...
    def media_fact(self, text: str) -> str: ...
    def claim(self, text: str) -> str: ...
    def fmt(self, text: str) -> str: ...
    def mandarin(self, text: str) -> str: ...
    def clock(self, text: str) -> str: ...
    def tone(self, text: str) -> tuple[str, list[str]]: ...
    def rage(self, text: str) -> str: ...
    def dup(self, text: str) -> str: ...
    def vary(self, text: str) -> str: ...
    def note(self, text: str) -> None: ...
    def polish(self, text: str) -> str: ...


def _changed(before: str, after: str) -> bool:
    return (before or "").strip() != (after or "").strip()


def _pc_text(text: str) -> str:
    """电脑回执的轻量清理：只去 markdown 强调符，不删路径/清单/确认提示。"""
    body = str(text or "").strip()
    for mark in ("**", "`"):
        body = body.replace(mark, "")
    return body


def _run_quiet(name: str, fn: Callable[[str], str], text: str,
               acts: list[str], cls: str) -> str:
    """跑一步；这一步炸了也不能把整句话弄没（以前 except 一包就按原样发）。"""
    try:
        after = fn(text)
    except Exception as exc:  # noqa: BLE001
        log.debug("出口[%s]出错，按原样过：%s", name, exc)
        return text
    if _changed(text, after):
        acts.append("%s:%s" % (cls, name))
    return after


def run(
    text: str,
    hooks: Hooks,
    *,
    is_group: bool = False,
    channel: str = "chat",
    cfg: dict[str, Any] | None = None,
    rewrite: Callable[[str, str], str] | None = None,
) -> Result:
    """过一遍出口管线。唯一入口。

    `rewrite(原话, 原因)` 由调用方给（一般就是"请模型换一句"）。
    只有两种情况会请它出手：`tone` 把话删空了、群里撞了复读。
    它返回空串或再撞车，就真的丢掉——宁缺勿错。

    `channel="pc"`：电脑回执不是闲聊，跳过 identity/fact/format/tone 四类改写，
    只保留轻量 markdown 清理；路径、清单、确认提示必须原样到 QQ。
    """
    conf = dict(cfg or {})
    allow_rewrite = bool(conf.get("rewrite", True))
    res = Result(text=(text or "").strip())
    if not res.text:
        res.dropped = True
        res.reason = "空话"
        return res
    if channel == "pc":
        res.text = _pc_text(res.text)
        if not res.text:
            res.dropped = True
            res.reason = "电脑回执清空"
        return res
    if not conf.get("enabled", True):
        # 关掉就完全按原样发（出问题时的手动刹车，控制台一个开关）
        return res

    original = res.text

    def rewrite_once(why: str) -> bool:
        """请模型换一句。成功（有字且不再撞车）就接上，失败返回 False。"""
        if not (allow_rewrite and rewrite):
            return False
        try:
            fresh = (rewrite(original, why) or "").strip()
        except Exception as exc:  # noqa: BLE001
            log.debug("换一句失败：%s", exc)
            return False
        if not fresh:
            return False
        # 换出来的新句子也必须重新过事实闸：以前这里只过 format/tone，
        # 结果模型一句"我二刷了"被拦、换一句又编回来，事实闸等于白做。
        for name, fn in (("media", getattr(hooks, "media_fact", None)),
                         ("claim", getattr(hooks, "claim", None))):
            if callable(fn):
                try:
                    fresh = fn(fresh) or ""
                except Exception as exc:  # noqa: BLE001
                    log.debug("换句后事实闸[%s]出错：%s", name, exc)
                if not fresh.strip():
                    return False
        # 新句子也要过 format / tone 这半段（身份与事实那半段上面已经重跑）
        for name, fn in (("fmt", hooks.fmt), ("mandarin", hooks.mandarin),
                         ("clock", hooks.clock)):
            fresh = _run_quiet(name, fn, fresh, res.acts, "format")
        fell_back = False
        try:
            fresh, extra = hooks.tone(fresh)
            res.acts.extend("tone:%s" % a for a in (extra or []))
        except Exception as exc:  # noqa: BLE001
            log.debug("换句后过语气闸出错：%s", exc)
            fell_back = True
        if fell_back or not (fresh or "").strip():
            return False
        # 2026-11-17 修：换出来的新句子也必须过出口整形。
        # 以前这里只过 fmt/mandarin/clock/tone，新句子带着尾逗号、颜文字、顿号直接发出去——
        # 实测 11-16/17 那些"…戳秃了说吧，"「Codex那不就是GPT换了个壳，」全是重写漏网。
        polish_fn = getattr(hooks, "polish", None)
        if callable(polish_fn):
            fresh = _run_quiet("polish", polish_fn, fresh, res.acts, "format")
            if not (fresh or "").strip():
                return False
        try:
            if hooks.dup(fresh):
                return False
        except Exception as exc:  # noqa: BLE001
            _se.handle("speech_out.py::run.rewrite_once::1", exc, level="silent")
        res.text = fresh
        res.rewritten = True
        res.acts.append("rewrite:%s" % why[:30])
        return True

    # ---- 1. identity：隐私 / 忠诚 / 能力边界 ----
    for name, fn in (("privacy", hooks.privacy), ("loyalty", hooks.loyalty),
                     ("capability", hooks.capability)):
        res.text = _run_quiet(name, fn, res.text, res.acts, "identity")
        if not res.text.strip():
            res.dropped = True
            res.reason = "identity:%s 把话弄空了" % name
            return res

    # ---- 2. fact：说了没做的事 ----
    res.text = _run_quiet("media", hooks.media_fact, res.text, res.acts, "fact")
    # 说了"我改了/我画了/我学了"——拿动作总线核对，没做过就换成实话
    claim_fn = getattr(hooks, "claim", None)
    if callable(claim_fn) and res.text:
        res.text = _run_quiet("claim", claim_fn, res.text, res.acts, "fact")
    if not res.text.strip():
        res.dropped = True
        res.reason = "fact:media 把话弄空了"
        return res

    # ---- 3. format：标签 / 路径 / markdown / 屏幕动作 ----
    res.text = _run_quiet("fmt", hooks.fmt, res.text, res.acts, "format")
    if not res.text.strip():
        res.dropped = True
        res.reason = "format 把话弄空了"
        return res

    # ---- 4. tone：语言 / 称呼 / 问句预算 / 说教 / 复读 ----
    for name, fn in (("mandarin", hooks.mandarin), ("clock", hooks.clock)):
        res.text = _run_quiet(name, fn, res.text, res.acts, "tone")
    before_tone = res.text
    tone_acts: list[str] = []
    try:
        res.text, tone_acts = hooks.tone(res.text)
    except Exception as exc:  # noqa: BLE001
        log.debug("语气闸出错，按原样发：%s", exc)
    res.acts.extend("tone:%s" % a for a in (tone_acts or []))
    res.text = _run_quiet("rage", hooks.rage, res.text, res.acts, "tone") if res.text else res.text

    if not res.text.strip():
        # 关键改动：以前这里直接 return（"她装死"）。现在先请模型换一句。
        if rewrite_once("闸把话删空了"):
            # 2026-11-17 修：换出来的句子也要进「刚说过」账本。
            # 以前这条分支直接 return，新句子不记账，下一轮它自己再撞一次又被判复读。
            try:
                hooks.note(res.text)
            except Exception as exc:  # noqa: BLE001
                _se.handle("speech_out.py::run::3", exc, level="silent")
            return res
        res.dropped = True
        res.reason = "tone 删空且换不出来" if before_tone else "tone 删空"
        return res

    # 复读：群里撞车以前直接不说。现在也先换一句。
    try:
        clash = hooks.dup(res.text)
    except Exception:  # noqa: BLE001
        clash = ""
    if clash:
        where = "群里" if is_group else "私聊"
        if rewrite_once("刚才说过类似的（%s）" % where):
            try:
                hooks.note(res.text)
            except Exception as exc:  # noqa: BLE001
                _se.handle("speech_out.py::run::1", exc, level="silent")
            return res
        try:
            varied = hooks.vary(res.text)
        except Exception:  # noqa: BLE001
            varied = ""
        if varied and varied.strip() and _changed(varied, res.text):
            res.text = varied
            res.acts.append("tone:vary")
        else:
            res.dropped = True
            res.reason = "撞复读且换不出来"
            return res

    try:
        hooks.note(res.text)
    except Exception as exc:  # noqa: BLE001
        _se.handle("speech_out.py::run::2", exc, level="silent")
    return res


def stall_line(history: list[str] | None = None, *, rng: Any = None) -> str:
    """上游真挂了时说的那句。挑一句不跟上两次重复的。"""
    recent = [x for x in (history or []) if x][-2:]
    pool = [x for x in HONEST_STALLS if x not in recent] or list(HONEST_STALLS)
    if rng is not None:
        return rng.choice(pool)
    import random

    return random.choice(pool)


def panel() -> dict[str, Any]:
    """给控制台看的：这条管线有哪四类、诚实兜底句有哪几句。"""
    return {
        "classes": [{"name": n, "label": CLASS_LABEL.get(n, n)} for n in CLASSES],
        "stalls": list(HONEST_STALLS),
        "rewrite_on_drop": True,
    }


class BrainHooks:
    """把现有的那些 `_xxx_safe` 接进管线里。

    老老实实做适配层，不重写规则本身：规则都已经被 130 项 `test_voice_guard`、
    87 项 `test_human_speak`、126 项 `test_voice_guard` 守着，重写只会让它们一起红。
    这里只负责"归到哪一类、按什么顺序问"。
    """

    __slots__ = ("brain", "event", "where")

    def __init__(self, brain: Any, event: MessageEvent) -> None:
        self.brain = brain
        self.event = event
        self.where = "group" if event.is_group else "private"

    # --- identity ---
    def privacy(self, text: str) -> str:
        return self.brain._privacy_safe(text, self.event)

    def loyalty(self, text: str) -> str:
        return self.brain._owner_loyalty_safe(text, self.event)

    def capability(self, text: str) -> str:
        return self.brain._capability_safe(text)

    # --- fact ---
    def media_fact(self, text: str) -> str:
        return self.brain._media_claim_safe(text, self.event)

    def claim(self, text: str) -> str:
        """"我改了/我画了/我刚二刷/我读了"要和真实证据对得上。"""
        try:
            conf = self.brain.cfg.get("bot.act_bus", {}) or {}
        except Exception:  # noqa: BLE001
            conf = {}
        if not conf.get("claim_check", True):
            return text
        # 统一事实层：聊天出口不再只靠动作总线的"6 小时内做过同类"。
        try:
            from . import grounding, turn_trace
            ledger = getattr(self.brain, "grounding", None)
            if ledger is not None:
                clean, problems = grounding.enforce(text, ledger)
                if problems:
                    try:
                        turn_trace.note("grounding", "；".join(
                            f"{v.claim.kind}:{v.reason}" for v in problems[:2]))
                    except Exception as exc:  # noqa: BLE001
                        _se.handle("speech_out.py::BrainHooks.claim::grounding", exc, level="silent")
                    log.info("出口拦下无证据经历：%s", "；".join(v.reason for v in problems[:2]))
                return clean
        except Exception as exc:  # noqa: BLE001
            log.debug("统一事实闸出错，退回动作总线：%s", exc)
        try:
            bus = self.brain.act_bus()
        except Exception:  # noqa: BLE001
            return text
        try:
            from . import claims_action, turn_trace
            fixed, info = claims_action.check(text, bus=bus)
            if info.get("acted") in ("claim", "book_claim"):
                try:
                    turn_trace.note("claims_action", info.get("why") or "")
                except Exception as exc:  # noqa: BLE001
                    _se.handle("speech_out.py::BrainHooks.claim::1", exc, level="silent")
            return fixed
        except Exception as exc:  # noqa: BLE001
            log.debug("核对动作声明失败：%s", exc)
            return text

    # --- format ---
    def fmt(self, text: str) -> str:
        """格式类：模型标签 / 盘符路径 / markdown / 肢体动作换屏幕动作 / 颜文字限量。

        **不收长度**：长文本（`/待同意` 那种三行清单）由 `onebot._prepared()`
        按场景决定上限，这里设 10 万就是为了不截。
        """
        try:
            from . import voice_guard

            return voice_guard.guard(
                text, where=self.where, cfg={"max_chars": 100000},
            ).text
        except Exception:  # noqa: BLE001
            return text

    # --- tone ---
    def mandarin(self, text: str) -> str:
        return self.brain._mandarin_safe(text)

    def clock(self, text: str) -> str:
        return self.brain._time_safe(text)

    def tone(self, text: str) -> tuple[str, list[str]]:
        from . import eq_guard

        return eq_guard.guard(
            text,
            kind="group" if self.event.is_group else "chat",
            read=self.brain._eq_read(self.event),
            plan=getattr(self.brain, "_turn_plan", None),
            last_user_text=str(getattr(self.event, "text", "") or ""),
            cfg=self.brain.cfg.get("bot.eq_guard", {}) or {},
        )

    def rage(self, text: str) -> str:
        if (self.event.is_group and self.event.group_id
                and self.brain._is_owner(self.event.user_id)
                and self.brain._rage_group(self.event.group_id)):
            return self.brain._rage_guard(text, True, self.event.text)
        return text

    # --- 去重 ---
    def dup(self, text: str) -> str:
        from . import variety

        # 2026-11-17 修：必须带上本轮的作用域（dm:xxx / group:xxx）。
        # 以前不传 scope，"私聊里刚说过的话"会因为"群里也说过"被判复读整条丢掉。
        return variety.dup_of(text, self.brain.store.state,
                              scope=getattr(self.brain, "_last_scope", "") or None)

    def vary(self, text: str) -> str:
        from . import variety

        kaomoji = list((self.brain.persona.get("speech") or {}).get("kaomoji") or [])
        return variety.vary(text, kaomoji)

    def polish(self, text: str) -> str:
        """"换一句"产出的新句子也要过出口整形（去掉尾逗号/颜文字/顿号）。

        不查重（guard=None）：这是刚生成的话，还没进过账本，查重会把它自己吞掉。
        """
        try:
            from . import outlet_polish as op

            is_group = bool(self.event.is_group)
            owner = int(getattr(self.brain, "owner_qq", 0) or 0)
            is_owner = bool(owner) and int(self.event.user_id or 0) == owner
            return op.polish(text, is_owner=is_owner, is_group=is_group, guard=None)
        except Exception as exc:  # noqa: BLE001
            log.debug("换句后整形失败，按原样过：%s", exc)
            return text

    def note(self, text: str) -> None:
        from . import variety

        variety.note(text, self.brain.store.state,
                     scope=getattr(self.brain, "_last_scope", "dm:0"))
