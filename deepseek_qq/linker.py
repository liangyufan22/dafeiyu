# -*- coding: utf-8 -*-
"""跨系统联动层：让她的几个系统互相影响，而不是各跑各的。

为什么要有这一层：以前 `drives`、`mood`、`attitudes`、`knowledge`、`self_model`、`mind`
各写各的 state，互相之间只有零星几处 `state.get`，谁也不会因为别处发生变化而改变。
人不是这样的——学到新东西会开心、开心了更想说话、被冷落会闷、闷久了就想找人，
这些在代码里都需要**显式连起来**，否则就是七个孤岛。

这里只做"连线"，不重复实现任何子系统：
    learn()      学到东西 → 知识上涨 + 兴趣变浓 + 心情变好 + 驱力被安抚 + 记进自我模型
    synapse()    每次调度跑一遍：把情绪、关系、驱力、兴趣之间的耦合补上（带上下限，不会失控）
    propose()    学到的东西里有"我该改自己"的念头 → 过安全闸 → 交给施工队真去改

所有联动都写进 state["linker_log"]（最近 40 条），面板能看，方便判断"她到底因为什么变了"。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import topic_guard

log = logging.getLogger(__name__)

LOG_KEY = "linker_log"
MAX_LOG = 40

# 心情标签（跟 brain_care 的用词保持一致）
def mood_label(valence: float, energy: float) -> str:
    if energy < 0.25:
        return "困"
    if valence >= 0.4:
        return "开心"
    if valence >= 0.2:
        return "轻快"
    if valence <= -0.35:
        return "有点难过"
    if valence <= -0.15:
        return "有点闷"
    return "平静"


def _log(brain: Any, kind: str, detail: str, effects: dict[str, Any] | None = None) -> None:
    rows = list(brain.store.state.get(LOG_KEY) or [])
    rows.append({
        "at": datetime.now().isoformat(timespec="seconds"),
        "kind": kind,
        "detail": str(detail)[:120],
        "effects": effects or {},
    })
    brain.store.state[LOG_KEY] = rows[-MAX_LOG:]


def recent(brain: Any, limit: int = 12) -> list[dict[str, Any]]:
    return list(brain.store.state.get(LOG_KEY) or [])[-limit:]


# ---------------------------------------------------------------- 学到的联动
def learn(brain: Any, topic: str, digest: dict[str, Any], video: dict[str, Any] | None = None,
          now: datetime | None = None) -> dict[str, Any]:
    """一轮 B 站学习之后：知识/兴趣/心情/驱力/自我模型 一起动。

    这是"她学东西会开心"的实现点——以前学完只是往库里塞一条知识，她自己毫无变化。
    """
    now = now or datetime.now()
    effects: dict[str, Any] = {}

    # ① 兴趣变浓：把话题里最能代表兴趣的那截记进 learned_interests（去重、留最近 12 条）
    key = str(topic or "").strip()
    if key and topic_guard.is_game_text(key):
        # 学游戏可以进知识库，但不再把它写进“兴趣”，否则兴趣块会每轮
        # 把游戏带回提示词（2026-12-08 阿明反馈“每次说话都有 2048”）。
        key = ""
    if key:
        learned = [str(x) for x in (brain.store.state.get("learned_interests") or [])]
        same = [x for x in learned if x == key]
        if not same:
            learned.append(key[:40])
            brain.store.state["learned_interests"] = learned[-12:]
            effects["interest_added"] = key[:40]
        # 下次挑学习话题时优先考虑（B 站学习那条线已经不再单独挑话题了，留着给记忆检索加权）
        boost = dict(brain.store.state.get("interest_boost") or {})
        boost[key[:40]] = {
            "at": now.isoformat(timespec="seconds"),
            "score": float(boost.get(key[:40], {}).get("score") or 0) + 1.0,
        }
        if len(boost) > 20:
            keep = sorted(boost.items(), key=lambda kv: str(kv[1].get("at") or ""))[-20:]
            boost = dict(keep)
        brain.store.state["interest_boost"] = boost
        effects["interest_boost"] = round(boost[key[:40]]["score"], 2)

    # ② 心情变好：学到新东西本来就该开心（有上限，别飘）
    mood = dict(brain.store.state.get("mood") or {})
    v0 = float(mood.get("valence", 0.1) or 0.0)
    e0 = float(mood.get("energy", 0.6) or 0.6)
    v1 = max(-0.6, min(0.75, v0 + 0.055))
    e1 = max(0.05, min(1.0, e0 + 0.03))
    mood.update({"valence": round(v1, 3), "energy": round(e1, 3),
                 "label": mood_label(v1, e1)})
    brain.store.state["mood"] = mood
    effects["mood"] = {"from": round(v0, 3), "to": round(v1, 3), "label": mood["label"]}

    # ③ 驱力：好奇心被满足一点，"想做成事"也松一口
    for name, amount in (("curiosity", 0.22), ("competence", 0.1)):
        try:
            brain.drives.satisfy(name, amount)
        except Exception as exc:  # noqa: BLE001
            _se.handle("linker.py::learn::1", exc, level="silent")
    # 学过就不再是"饿着"状态
    brain.store.state.pop("learning_hungry_at", None)
    effects["drives"] = {"curiosity": -0.22, "competence": -0.1}

    # ④ 记进自我模型（"我学到了什么"）
    try:
        brain.self_model.note_action("learn", f"在B站学了{topic[:30]}", now)
    except Exception as exc:  # noqa: BLE001
        _se.handle("linker.py::learn::2", exc, level="silent")

    # ⑤ 挂心的事 + 一句日记 + 一条"经验"（让心得真正沉淀成"我学到的"）
    try:
        bank = getattr(brain.store, "bank", None)
        insight = str((digest or {}).get("insight") or "").strip()
        if bank is not None and insight:
            bank.add_journal(insight)
        # 心得也要进自我模型「我学到的」（lesson），否则它只躺在日记里，聊到相关话题她接不上。
        # 这正是"学习空转"的那一环：以前 insight 只进 journal，从没进 lessons。
        if insight:
            try:
                brain.self_model.update({"lesson": insight}, now)
                effects["lesson"] = insight[:40]
            except Exception as exc:  # noqa: BLE001
                _se.handle("linker.py::learn::3", exc, level="silent")
    except Exception as exc:  # noqa: BLE001
        _se.handle("linker.py::learn::4", exc, level="silent")

    _log(brain, "learn", f"学了「{key[:30]}」", effects)
    return effects


# ---------------------------------------------------------------- 周期耦合
def synapse(brain: Any, now: datetime | None = None) -> dict[str, Any]:
    """把情绪 / 关系 / 驱力 / 兴趣之间的耦合补上。带上下限，不会越跑越极端。"""
    now = now or datetime.now()
    state = brain.store.state
    effects: dict[str, Any] = {}

    mood = dict(state.get("mood") or {})
    valence = float(mood.get("valence", 0.0) or 0.0)
    energy = float(mood.get("energy", 0.6) or 0.6)
    human = dict(state.get("human") or {})
    depth = float(human.get("relationship_depth", 0.0) or 0.0)
    battery = float(human.get("social_battery", 0.7) or 0.7)

    levels = {}
    try:
        levels = dict(brain.drives.levels())
    except Exception:  # noqa: BLE001
        levels = {}

    # ① 心情好 + 电量足 → 想说话；心情闷 + 电量低 → 想歇会儿
    #    （⚠️ 以前这里写的是 `satisfy("想表达")`，而 drives 只认英文键，
    #    这几条联动全都静默失效。现在 drives 认中文别名，但这里统一用英文键。）
    if valence > 0.25 and battery > 0.5:
        brain.drives.satisfy("expression", 0.05)
        effects["chatty"] = "心情好，想说话"
    elif valence < -0.2 or battery < 0.3:
        brain.drives.satisfy("rest", 0.08)
        effects["tired"] = "闷/电量低，想歇会儿"

    # ② 跟阿明越熟，越敢主动黏一点（关系深度直接抬"想靠近"）
    if depth > 0.35:
        sat = min(0.06, depth * 0.1)
        brain.drives.satisfy("affiliation", sat)
        effects["close"] = f"关系深度 {depth:.2f}，想靠近一点"

    # ③ 好奇长期不被满足 → 打一个"该学点东西了"的标记（刷 B 站的 tick 会优先去）
    try:
        curiosity = brain.drives.level("curiosity")
    except Exception:  # noqa: BLE001
        curiosity = float(levels.get("curiosity", 0.4) or 0.4)
    if curiosity > 0.62:
        state["learning_hungry_at"] = now.isoformat(timespec="seconds")
        effects["curious"] = f"好奇 {curiosity:.2f}，该学点东西了"

    # ④ 心情低到一定程度会想有人陪（这个标记由 mind 的主动概率消费，见 brain_mind）
    if valence <= -0.3 and battery > 0.15:
        state["wants_company"] = True
        effects["lonely"] = "心情偏低，想有人陪"
    elif valence > 0.1:
        # 心情好了就不需要"求陪"了；这个标记是**一次性**的，消费完要清
        state.pop("wants_company", None)

    # ⑤ 态度：他理不理我，会真的改她对这个人的温度和耐心
    try:
        effects.update(attitudes_sync(brain, now))
    except Exception as exc:  # noqa: BLE001
        log.debug("态度同步失败：%s", exc)

    if effects:
        _log(brain, "synapse", "；".join(str(v) for v in effects.values()), effects)
    return effects


def _dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def attitudes_sync(brain: Any, now: datetime | None = None) -> dict[str, Any]:
    """把"他怎么对我"变成态度变化 —— 这是态度系统真正活着的地方。

    以前 attitudes 只有「被骂 → 火气 +80」一条输入，平时永远是默认值，
    所以他觉得"态度系统一点用都没有"。现在两条真实输入：
      ① 她主动找他，他回了 → 温度/耐心 +
      ② 她连着主动好几次他都不理（或回了但很久） → 耐心/温度 -，火气 +
    变化会写进 attitudes.json 的 note，并在面板显示。
    """
    now = now or datetime.now()
    att = getattr(brain, "attitudes", None)
    owner = int(getattr(brain, "owner_qq", 0) or 0)
    if att is None or not owner:
        return {}
    state = brain.store.state
    entry = att.get(owner, getattr(brain, "owner_name", "") or "")
    last_user = _dt(state.get("last_user_at"))
    last_pro = _dt(state.get("last_proactive_at"))
    unanswered = int(state.get("unanswered_proactive") or 0)
    effects: dict[str, Any] = {}

    warm = float(entry.get("warmth", 0.55) or 0.55)
    patience = float(entry.get("patience", 0.55) or 0.55)

    # ① 我主动说的话他回了（他回话时间晚于我最后一次主动）
    if last_user and last_pro and last_user > last_pro and unanswered > 0:
        state["unanswered_proactive"] = 0
        att.update(owner, {"warmth": min(1.0, warm + 0.03),
                           "patience": min(1.0, patience + 0.02),
                           "note": "我主动找他，他回了"}, name=entry.get("name") or "")
        effects["attitude"] = "他回我了，暖和一点"

    # ①.5 连说两次他没回 → 心理学层"被冷落"：安全感降、焦虑涨（跟态度的"温度/耐心"是两套东西）
    if unanswered >= 2:
        try:
            psych = getattr(brain, "psychology", None)
            if psych is not None:
                psych.felt_overlooked()
                effects["psychology"] = "我连着找他，他都没回，有点被晾着"
        except Exception as exc:  # noqa: BLE001
            _se.handle("linker.py::attitudes_sync::1", exc, level="silent")

    # ② 连说三次他都没理：别装作没事，耐心和温度都掉，火气涨一点
    if unanswered >= 3:
        state["unanswered_proactive"] = 0
        att.update(owner, {
            "warmth": max(0.0, warm - 0.05),
            "patience": max(0.0, patience - 0.08),
            "anger": min(100.0, float(entry.get("anger", 0) or 0) + 4.0),
            "note": "我连说几次他都没回",
        }, name=entry.get("name") or "")
        effects["attitude"] = f"他{unanswered}次没理我，有点蔫"

    return effects


# ---------------------------------------------------------------- 学到 → 改自己
def _update_state(brain: Any) -> dict[str, Any]:
    return brain.store.state.setdefault("learn_self_update", {})


# 能落地成功能的说法（缺了这些，多半只是一句学习心得）
CODE_HINTS = (
    "加个", "加一个", "做一个", "做个", "命令", "功能", "模块", "能力", "工具",
    "导出", "整理成", "统计", "表格", "提醒", "记录", "自动", "定时", "脚本",
    "检查", "校验", "分类", "排序", "汇总", "对比",
)
# 纯心得的说法：这类不该派给施工队（会白翻 14 步什么都不改）
SOFT_HINTS = ("学着", "以后要", "注意", "记得", "养成", "尽量", "要多", "要少", "习惯")


def looks_buildable(idea: str, now: datetime | None = None) -> tuple[bool, str]:
    """这句"改进"到底能不能落成代码？"""
    text = str(idea or "").strip()
    if len(text) < 6:
        return False, "太短"
    hard = [w for w in CODE_HINTS if w in text]
    soft = [w for w in SOFT_HINTS if w in text]
    if hard and (not soft or len(hard) > len(soft)):
        return True, "像能干的事：" + "、".join(hard[:2])
    if soft:
        return False, f"这是心得不是功能（{'、'.join(soft[:2])}），该记进经验而不是改代码"
    return False, "没说要加什么具体功能"


def should_self_update(brain: Any, idea: str, now: datetime | None = None) -> tuple[bool, str]:
    """学到的东西里冒出"我该改自己"的念头时，判断现在能不能真动手。"""
    now = now or datetime.now()
    conf = dict((brain.cfg.get("bot.bili_learn", {}) or {}).get("self_update") or {})
    if not bool(conf.get("enabled", True)):
        return False, "开关关着"
    idea = str(idea or "").strip()
    if len(idea) < int(conf.get("min_idea_chars", 8)):
        return False, "想法太短，不够具体"

    # ① 必须是"能落地成功能"的说法，纯心得不算
    buildable, why = looks_buildable(idea, now)
    if not buildable:
        return False, why

    # ② 连续空跑（改了 0 个文件）就别再试了，省 token
    st0 = _update_state(brain)
    if int(st0.get("dry_streak") or 0) >= int(conf.get("max_dry_streak", 2)):
        return False, "连续几次都没真改出东西，先停一阵"

    # 她正在施工就别插队
    if bool(conf.get("only_when_idle", True)):
        try:
            if (brain.store.state.get("self_build_progress") or {}).get("active"):
                return False, "她正在改自己，排队"
        except Exception as exc:  # noqa: BLE001
            _se.handle("linker.py::should_self_update::1", exc, level="silent")

    st = _update_state(brain)
    today = now.date().isoformat()
    if str(st.get("date") or "") != today:
        st["date"] = today
        st["count"] = 0
    if int(st.get("count") or 0) >= int(conf.get("max_per_day", 3)):
        return False, "今天因为学习改自己已经够次数了"
    last = str(st.get("last_at") or "")
    if last:
        try:
            gap = (now - datetime.fromisoformat(last)).total_seconds() / 60
            if gap < float(conf.get("min_gap_minutes", 90)):
                return False, f"刚改过（{int(gap)} 分钟前），再等等"
        except ValueError as exc:
            _se.handle("linker.py::should_self_update::2", exc, level="log")
    return True, "可以动手"


def propose(brain: Any, idea: str, topic: str = "", now: datetime | None = None) -> dict[str, Any]:
    """把"我该给自己加个什么"变成真的施工任务（走 self_coder 那套安全闸）。"""
    now = now or datetime.now()
    ok, why = should_self_update(brain, idea, now)
    if not ok:
        _log(brain, "self_update_skip", f"{why}｜想法：{str(idea)[:40]}")
        return {"ok": False, "reason": why}

    intent = f"给自己加个能力：{str(idea).strip()[:80]}（来自 B 站学习：{str(topic)[:30]}）"
    st = _update_state(brain)
    st["count"] = int(st.get("count") or 0) + 1
    st["last_at"] = now.isoformat(timespec="seconds")
    st.setdefault("ideas", []).append({"at": st["last_at"], "idea": idea[:100], "topic": topic[:40]})
    st["ideas"] = st["ideas"][-20:]
    _log(brain, "self_update", f"决定照学到的改自己：{str(idea)[:50]}")

    try:
        out = brain.run_self_build(intent)
        changed = list(out.get("changed") or [])
        if changed:
            st["dry_streak"] = 0
        else:
            st["dry_streak"] = int(st.get("dry_streak") or 0) + 1
            _log(brain, "self_update_dry", f"这条想法没改成东西：{str(idea)[:40]}")
        return {"ok": bool(out.get("ok")) and bool(changed), "intent": intent,
                "changed": changed, "result": out}
    except Exception as exc:  # noqa: BLE001
        log.warning("按学到的改自己失败：%s", exc)
        return {"ok": False, "reason": str(exc)}


def status(brain: Any) -> dict[str, Any]:
    st = dict(_update_state(brain))
    return {
        "ok": True,
        "today": st.get("date"),
        "count": st.get("count", 0),
        "dry_streak": st.get("dry_streak", 0),
        "last_at": st.get("last_at"),
        "recent_ideas": (st.get("ideas") or [])[-3:],
        "recent_links": recent(brain, 8),
        "interest_boost": dict(brain.store.state.get("interest_boost") or {}),
        "interest_count": len(brain.store.state.get("learned_interests") or []),
    }
