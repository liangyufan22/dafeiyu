"""按"读出来的需要"选一种接话策略。

不生成文本，只决定"这一轮该怎么接"：主策略 / 补一句的策略 / 允许多少问号 /
最多几句 / 不许做什么。选完由 eq_guard 在出口验收。

策略取自 ESConv（Liu et al., ACL 2021）的八类，换成人话：
    接情绪 / 复述 / 肯定 / 问一句 / 说自己 / 给建议 / 给信息 / 陪着

ESConv 的语料分布（2021 版）：探询 20.7%、给建议 16.1%、肯定安抚 15.4%、
其他 18.2%、自我披露 9.3%、反映情绪 7.8%、给信息 6.6%、复述 5.9%。
它家最要紧的一条结论：**Exploration → Comforting → Action** 是有顺序的，
过早给建议"可能冒犯人，甚至有害"。
"""

from __future__ import annotations

from typing import Any

STRATEGIES = ("接情绪", "复述", "肯定", "问一句", "说自己", "给建议", "给信息", "陪着")

# 高情商不是"会安慰"，是**先接住人、再谈事**。八条来自沟通类通用原则
# （NVC 观察-感受-需要-请求；ESConv 的 Exploration→Comforting→Action 顺序；
# 中文语境里"给台阶"比"给方案"重要），这里落成能抄的句子，不是规则条文。
#
# 每条都是"说人话的样板"：模型照着劲头说，别照抄——照抄就成了复读机。
EQ_LINES: dict[str, tuple[str, ...]] = {
    "接情绪": (
        "啊……这确实够难受的。",
        "听着就憋屈，换我我也火。",
        "难怪你提不起劲，这事儿搁谁身上都堵。",
        "嗯，先别急着往好处想，难受就先难受一会儿。",
    ),
    "复述": (
        "被老师当着人说的？那真是又委屈又下不来台。",
        "所以是活都压你一个人身上，还没人搭手。",
        "你的意思不是怕累，是觉得没人当回事。",
    ),
    "肯定": (
        "你能扛到现在已经很能撑了。",
        "这事儿本来就不该你一个人担。",
        "你会难受，说明你在乎，这不丢人。",
        "你已经做得比大部分人都细了。",
    ),
    "问一句": (
        "想说说当时怎么回事吗？",
        "现在是心里堵，还是单纯累得不想动？",
        "要我先听着，还是想让我出主意？",
    ),
    "说自己": (
        "我上次搞砸的时候，也是躺着刷了两小时手机才缓过来。",
        "我要是你，估计当场就绷不住了。",
        "这种时候我一般啥也不想干，就想有人陪着待着。",
        "我今天在屏幕里刷了半天视频，也没干成正事。",
    ),
    "给建议": (
        "要不先把最急的那件拎出来，剩下的明天再说？",
        "可以先跟老师说一句'我这周状态不好'，把时间往后挪一挪。",
        "今晚别碰了，睡一觉，明早脑子清楚点再看。",
    ),
    "给信息": (
        "一般这种是可以申诉的，别自己认了。",
        "这类事通常有流程，问一句辅导员比硬扛强。",
    ),
    "陪着": (
        "行，那我不问了。我在这儿。",
        "嗯，那就先不说话，陪你待一会儿。",
        "不想聊就不聊，我守着。",
    ),
}

# 低情商的说法：不是"不许说"，是提醒这位模型别往这几个坑里掉
EQ_AVOID: tuple[str, ...] = (
    "这有啥的 / 你想多了（否定他的感受）",
    "你应该……你要是早点……（还没接住就讲道理）",
    "我上次更惨（抢话题）",
    "所以你要学会……（总结陈词）",
    "别难过啦（把情绪按回去）",
)

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    # 他多难过时才把"给建议"这条路关掉（intensity >= 这个数）
    "advice_block_intensity": 4,
    "group_addressed_max_sentences": 3,
    "group_unaddressed_max_sentences": 1,
    "private_max_sentences": 4,
    "stranger_question_budget": 0,
}


def _cfg(over: dict[str, Any] | None) -> dict[str, Any]:
    cfg = dict(DEFAULT_CFG)
    if isinstance(over, dict):
        for key, value in over.items():
            if value is not None:
                cfg[key] = value
    return cfg


def choose(read: dict[str, Any] | None, *, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """返回 plan：{strategy, secondary, allow_question, max_sentences, bans, why}。"""
    conf = _cfg(cfg)
    if not conf.get("enabled", True) or not read:
        return {
            "strategy": "闲聊",
            "secondary": "",
            "allow_question": 1,
            "max_sentences": 3,
            "bans": (),
            "why": "没读到判定",
        }

    need = str(read.get("need") or "闲聊")
    emo = str(read.get("emotion") or "平静")
    level = int(read.get("intensity") or 1)
    distance = str(read.get("distance") or "owner")
    occasion = str(read.get("occasion") or "private")
    closed = bool(read.get("closed"))

    bans: list[str] = []
    secondary = ""
    allow = 1

    if occasion == "group_unaddressed":
        max_sentences = int(conf["group_unaddressed_max_sentences"])
    elif occasion == "group_addressed":
        max_sentences = int(conf["group_addressed_max_sentences"])
    else:
        max_sentences = int(conf["private_max_sentences"])

    if closed or need == "要空间":
        strategy = "陪着"
        allow = 0
        max_sentences = min(max_sentences, 2)
        bans.extend(["追问", "说教", "安慰套话"])
        why = "他把话关上了"
    elif need == "被听见":
        strategy = "接情绪"
        secondary = "肯定"
        # 他正在倒苦水时反问会像敷衍；只有情绪很轻时才留一个问号
        allow = 1 if level <= 2 else 0
        bans.append("说教")
        if level >= int(conf["advice_block_intensity"]):
            bans.extend(["给建议", "追问细节"])
        why = f"{emo}·{level} 级，要先接住"
    elif need == "被理解":
        strategy = "复述"
        secondary = "肯定"
        allow = 1
        bans.append("说教")
        why = "他想确认自己没想错"
    elif need == "要办法":
        if emo in ("难过", "焦虑", "生气", "羞耻", "孤独") and level >= int(conf["advice_block_intensity"]):
            strategy = "接情绪"
            secondary = "问一句"
            allow = 1
            bans.append("给建议")
            why = "情绪还很重，先别给方案"
        else:
            strategy = "给建议"
            secondary = "接情绪"
            allow = 1
            why = "他在问办法"
    elif need == "要答案":
        strategy = "给信息"
        secondary = "接情绪" if emo not in ("平静", "中性") else ""
        allow = 1
        why = "他在问一件事"
    elif need == "被陪":
        strategy = "说自己"
        secondary = "问一句"
        allow = 1
        why = "他想有人陪着"
    else:  # 闲聊
        strategy = "说自己" if distance == "owner" else "接情绪"
        secondary = "问一句"
        allow = 1
        why = "日常闲聊"

    # 对外人少追问：不给问号额度
    if distance in ("stranger", "group") and occasion != "private":
        allow = min(allow, 1 if distance == "group" else int(conf["stranger_question_budget"]))

    return {
        "strategy": strategy,
        "secondary": secondary,
        "allow_question": int(allow),
        "max_sentences": int(max_sentences),
        "bans": tuple(dict.fromkeys(bans)),
        "why": why,
    }


def hint(plan: dict[str, Any] | None) -> str:
    """把 plan 翻成一句给模型看的话（短，能塞进用户消息）。"""
    if not plan:
        return ""
    strategy = str(plan.get("strategy") or "")
    secondary = str(plan.get("secondary") or "")
    text = f"这一轮主要用「{strategy}」" + (f"，接完可以补一句「{secondary}」" if secondary else "")
    bans = plan.get("bans") or ()
    if bans:
        text += "；别" + "、别".join(str(b) for b in bans)
    allow = int(plan.get("allow_question") or 0)
    text += f"；问号最多 {allow} 个" if allow else "；不要提问"
    sentences = int(plan.get("max_sentences") or 3)
    text += f"；最多 {sentences} 句。"
    # 闲聊不给样板：这时候塞一句"我上次也是…"反而像硬找话
    if str(plan.get("why") or "") != "日常闲聊":
        sample = sample_for(strategy)
        if sample:
            text += f"（大概这个劲头，别照抄：{sample}）"
    return text


def sample_for(strategy: str, *, rng: Any = None) -> str:
    """给某个策略抽一条样板句；没有就返回空。"""
    lines = EQ_LINES.get(str(strategy or "")) or ()
    if not lines:
        return ""
    if rng is not None and hasattr(rng, "choice"):
        return str(rng.choice(lines))
    import random as _random

    return str(_random.choice(lines))