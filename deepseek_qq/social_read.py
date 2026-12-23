"""读空气：他这一句到底要什么。

一个便宜的统一判定门面——纯规则、零模型调用、结果可缓存的字典。
把它想成"把散落在 logic.py / intent_gate.py / human_brain.py 里的判断收成一份"。

判定六件东西：
  1. speech_act  他在干什么（陈述 / 提问 / 求方法 / 吐槽 / 玩笑 / 试探 / 骂人 / 告别）
  2. emotion     他什么情绪（九类离散 + intensity 1~5 + valence -1~1）
  3. need        他此刻要什么（被听见 / 被理解 / 要办法 / 要答案 / 被陪 / 要空间 / 闲聊）
  4. distance    我和他什么关系（owner / friend / group / stranger）
  5. occasion    什么场合（private / group_addressed / group_unaddressed / night）
  6. closed      他是不是把话关上了（算了 / 不想说 / 没事）

依据：
- Liu et al. (2021) ESConv：情绪支持先探清需要再选策略，过早给建议会冒犯人
- Searle (1969) 言语行为理论：字面内容不等于说话意图
- Rosenberg NVC：观察-感受-需要-请求
- Krznaric / 面子理论（Goffman）：对外人少追问，给他台阶

用法：
    read = read_turn("累死了，不想动了", relation="owner", hour=23)
    if read["need"] == "被听见": ...
    hint = prompt_hint(read)          # 塞进用户消息的那一两行
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------
# 词表（都写成小写中文/英文混排，匹配前统一 lower）
# --------------------------------------------------------------------------

# 大规模词表：大连理工情感词汇本体库（DLUT，约 2.7 万词，转成本项目的 8 类）。
# 自己手写的那 350 词在上面，是"高频 + 口语 + 否定式"，永远优先；
# 这个文件负责"他说了个我没写过的词，我也能认出来"。
_LEXICON = Path(__file__).with_name("lexicons") / "emotion_lexicon.tsv"


@lru_cache(maxsize=1)
def _lex_index() -> dict[str, tuple[tuple[str, str, int], ...]]:
    """首字 → 候选词（长的排前面），没有词表文件就退化成空。"""
    try:
        raw = _LEXICON.read_text(encoding="utf-8")
    except OSError:
        return {}
    table: dict[str, list[tuple[str, str, int]]] = {}
    for line in raw.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        word, emotion, weight = parts[0], parts[1], parts[2]
        try:
            w = max(1, min(3, int(weight)))
        except ValueError:
            w = 1
        table.setdefault(word[0], []).append((word, emotion, w))
    for key in table:
        table[key].sort(key=lambda item: -len(item[0]))
    return {key: tuple(value) for key, value in table.items()}


def lexicon_size() -> int:
    return sum(len(v) for v in _lex_index().values())


def _lex_hits(low: str) -> list[tuple[str, str, int]]:
    """最长优先扫一遍，不重叠。纯本地、无依赖，20 字的一句话约 0.02ms。"""
    index = _lex_index()
    if not index:
        return []
    out: list[tuple[str, str, int]] = []
    i = 0
    length = len(low)
    while i < length:
        for word, emotion, weight in index.get(low[i], ()):
            if low.startswith(word, i):
                out.append((word, emotion, weight))
                i += len(word)
                break
        else:
            i += 1
    return out


_EMOTIONS: dict[str, tuple[str, ...]] = {
    "开心": (
        "开心", "高兴", "高兴坏了", "爽", "太好了", "舒服", "美滋滋", "笑死", "哈哈",
        "嘿嘿", "成就", "搞定", "过了", "赢了", "中奖", "喜欢", "爱了", "好棒", "不错",
        "顺利", "幸福", "满足", "满意", "惊喜", "兴奋", "期待", "收获", "放心", "轻松",
        "悠哉", "松弛", "快乐", "好耶", "太好啦", "牛", "赚了", "干杯", "表扬", "夸",
        "好看", "精神", "有动力", "来劲", "上头", "安心", "心里暖", "暖暖", "治愈",
        "有救", "稳了", "成了", "做完了", "通过了", "过关", "终于", "总算", "没白干",
    ),
    "难过": (
        "难过", "伤心", "想哭", "哭了", "委屈", "失落", "低落", "心痛", "舍不得",
        "遗憾", "唉", "心酸", "丧", "抑郁", "没意思", "空落落", "心里堵", "堵得慌",
        "郁闷", "沮丧", "灰心", "绝望", "崩溃", "心里难受", "心情不好", "心情很差",
        "心碎", "凄凉", "憋屈", "想不通", "不甘心", "落寞", "委屈巴巴", "无力",
        "没指望", "失望", "心凉", "寒心", "被辜负", "被伤", "白费", "痛心",
    ),
    "焦虑": (
        "焦虑", "紧张", "慌", "担心", "怕", "害怕", "压力", "睡不着", "失眠", "来不及",
        "赶不上", "怎么办", "来不及了", "deadline", "截止", "急", "忐忑", "不安",
        "心慌", "坐不住", "悬着", "没底", "揪心", "着急", "手忙脚乱", "慌神", "赶工",
        "焦灼", "提心吊胆", "冒汗", "考试周", "复习不完", "怕考砸", "心里不踏实",
        "发愁", "愁", "忧虑", "恐慌", "怕来不及", "赶不上趟", "措手不及",
    ),
    "生气": (
        "生气", "气死", "烦死", "火大", "暴躁", "讨厌", "恶心", "无语", "服了", "受够",
        "凭什么", "妈的", "草", "滚", "过分", "离谱", "烦", "烦躁", "烦人", "恼火",
        "上火", "气炸", "火气", "闹心", "窝火", "烦透了", "来气", "忍不住了", "骂",
        "被骂", "被凶", "被阴阳", "被针对", "被群嘲", "忍不了", "摔东西", "不爽",
        "膈应", "冒火", "气不过", "嫌弃", "不屑", "不服", "憋火", "无名火",
    ),
    "羞耻": (
        "丢人", "丢脸", "尴尬", "难为情", "不好意思", "社死", "蠢", "笨死", "我不行",
        "废物", "配不上", "自卑", "出丑", "出了丑", "丢面", "下不来台", "脸红", "尬死",
        "尬", "翻车", "被笑", "抬不起头", "自我怀疑", "不够好", "真差劲", "丢死人了",
        "无地自容", "恨不得钻地缝",
    ),
    "疲惫": (
        "累", "困", "疲", "乏", "没力气", "撑不住", "扛不住", "瘫", "熬夜", "加班",
        "好累", "累死", "精疲力尽", "不想动", "干不动", "心累", "麻了", "没精神",
        "提不起劲", "没劲", "打不起精神", "累趴", "累瘫", "睡不够", "缺觉", "睁不开眼",
        "困死", "疲惫", "倦", "疲沓", "体力见底", "电量低", "硬撑", "忙一天", "忙死了",
        "忙炸", "想睡", "脑子不转", "宕机", "瘫着", "蔫", "没心思",
    ),
    "孤独": (
        "孤独", "寂寞", "一个人", "没人", "没人陪", "冷清", "想找人", "孤单", "没人懂",
        "没人说话", "没人理", "无人在意", "被忽略", "被冷落", "落单", "一个人待着",
        "空荡", "冷冰冰", "边缘", "融不进去", "没人听", "空落", "孤零零", "被遗忘",
        "只剩我", "没人在乎", "不敢找人",
    ),
    "受伤": (
        "疼", "痛", "难受", "不舒服", "发烧", "感冒", "头疼", "胃疼", "生病", "伤",
        "摔", "吐了", "过敏", "疼死", "抽筋", "拉肚子", "腹泻", "喉咙痛", "嗓子疼",
        "咳嗽", "流鼻血", "崴脚", "烫到", "腰疼", "牙疼", "痛经", "姨妈疼", "发炎",
        "红肿", "挂水", "打针", "吃坏", "头昏", "低烧", "挂彩",
    ),
}

# 否定式 / 含蓄说法：字面没有情绪词，但意思很明确（"心情不好"不是"不好"两个字）
_LOW_PHRASES: dict[str, tuple[str, int]] = {
    "心情不好": ("难过", 2), "心情不太好": ("难过", 2), "心情很差": ("难过", 2),
    "心情不好受": ("难过", 2), "高兴不起来": ("难过", 1), "开心不起来": ("难过", 1),
    "笑不出来": ("难过", 1), "不太开心": ("难过", 1), "不太高兴": ("难过", 1),
    "不太好": ("难过", 1), "不太行": ("难过", 1), "不咋样": ("难过", 1),
    "没心思": ("疲惫", 1), "提不起兴趣": ("疲惫", 1), "不想理人": ("疲惫", 1),
    "不想出门": ("疲惫", 1), "什么都不想干": ("疲惫", 2), "不想说话": ("疲惫", 2),
    "被骂": ("难过", 2), "被凶": ("难过", 1), "被怼": ("难过", 1),
    "被说": ("难过", 1), "被训": ("难过", 1), "被催": ("焦虑", 1),
    "被鸽": ("难过", 1), "被放鸽子": ("难过", 1), "被忽略": ("孤独", 1),
    "被冷落": ("孤独", 1), "破防": ("难过", 2), "麻了": ("疲惫", 1),
    "心累": ("疲惫", 2), "堵得慌": ("难过", 1), "翻车了": ("羞耻", 1),
    "社死现场": ("羞耻", 2), "没睡好": ("疲惫", 1),
    # 实测漏判补的（2026-11-10 接 DLUT 词表时一起挑出来的）
    "想家": ("孤独", 2), "想妈妈": ("孤独", 2), "一个人": ("孤独", 1),
    "没人说话": ("孤独", 2), "没人陪": ("孤独", 2), "孤零零": ("孤独", 2),
    "一夜没睡": ("疲惫", 3), "通宵": ("疲惫", 2), "没合眼": ("疲惫", 2),
    "对不起": ("难过", 1), "抱歉": ("难过", 1), "我错了": ("难过", 1),
}

# 说不准的说法用正则兜（"心情很不好"中间会插"很/挺/特别"，逐条写词组写不完）
_LOW_PAT: tuple[tuple[str, str, int], ...] = (
    (r"心情[^，。！？,.!?]{0,3}(?:不好|不太好|很差|差|糟)", "难过", 2),
    (r"(?:不想|不太想|懒得)(?:说话|聊|动|出门|见人|理人)", "疲惫", 2),
    (r"(?:被|给)[^，。！？,.!?]{0,4}(?:骂|凶|怼|说|训|批评|数落|嫌弃|阴|坑|怼)", "难过", 2),
    (r"(?:被|给)[^，。！？,.!?]{0,4}(?:催|逼|赶|派活)", "焦虑", 2),
    (r"(?:被|给)[^，。！？,.!?]{0,4}(?:忽略|冷落|晾|无视)", "孤独", 2),
    (r"(?:被|给)[^，。！？,.!?]{0,4}(?:针对|挂|阴阳|内涵|网暴)", "生气", 1),
    (r"(?:催得紧|催命|催死|催个没完|一直催)", "焦虑", 1),
    (r"提不起(?:精神|劲|兴趣)", "疲惫", 2),
    (r"(?:不想|没)活(?:了)?", "难过", 3),
    (r"(?:被|给|让|把我|被人)[^，。！？,.!?]{0,3}(?:鸽|放鸽子|晾在)", "难过", 2),
    (r"(?:一|整)[夜天晚][^，。！？,.!?]{0,2}(?:没睡|没合眼|没歇)", "疲惫", 2),
)

_POSITIVE = ("开心", "高兴", "舒服", "顺利", "不错", "好棒", "喜欢", "满足", "放松", "安心")
_NEG_MARK = ("不", "没", "别", "不太", "不算")

# 平手时谁优先：能说"伤的"就不说"累的"，能说"气的"就不说"烦的"
_PRIORITY = ("受伤", "羞耻", "生气", "焦虑", "难过", "孤独", "疲惫", "开心")


def _flipped(low: str, word: str) -> bool:
    """`word` 前面紧挨着否定词（"不开心" / "没什么好高兴的"）就算翻面。"""
    for mark in _NEG_MARK:
        if re.search(re.escape(mark) + r"[^，。！？,.!?]{0,3}" + re.escape(word), low):
            return True
    return False


def _score_emotion(text: str) -> tuple[str, int, float]:
    """返回 (情绪名, intensity, valence)。先看明确说法，再数词，否定式翻面。"""
    low = (text or "").lower()
    if not low:
        return "平静", 1, 0.0
    scores: dict[str, int] = {name: 0 for name in _EMOTIONS}
    # 1) 明确说法优先（"心情不好" 直接给 难过 +2）
    for phrase, (name, bonus) in _LOW_PHRASES.items():
        if phrase in low:
            scores[name] = scores.get(name, 0) + bonus
    # 1.5) 带插入词的口语说法（"心情很不好" / "不太想说话"）
    for pattern, name, bonus in _LOW_PAT:
        if re.search(pattern, low):
            scores[name] = scores.get(name, 0) + bonus
    # 2) 词表（正向词被否定就翻成难过）
    for name, words in _EMOTIONS.items():
        for word in words:
            if word not in low:
                continue
            if name == "开心" and word in _POSITIVE and _flipped(low, word):
                scores["难过"] = scores.get("难过", 0) + 1
                continue
            scores[name] = scores.get(name, 0) + 1
    # 3) 大词表兜底（"心灰意冷"/"窝火"/"怯场" 这种没写进手写表的说法）
    for word, name, weight in _lex_hits(low):
        if name == "开心" and _flipped(low, word):
            scores["难过"] = scores.get("难过", 0) + weight
            continue
        scores[name] = scores.get(name, 0) + weight
    total = sum(scores.values())
    if not total:
        return "平静", 1, 0.1
    best = max(_PRIORITY, key=lambda name: (scores.get(name, 0), -_PRIORITY.index(name)))
    if scores.get(best, 0) <= 0:
        return "平静", 1, 0.1
    return best, _intensity(low, total), _VALENCE.get(best, 0.0)

_VALENCE = {
    "开心": 0.8, "平静": 0.1, "中性": 0.0, "疲惫": -0.35, "孤独": -0.5,
    "焦虑": -0.55, "难过": -0.65, "生气": -0.7, "羞耻": -0.7, "受伤": -0.6,
}

_INTENSIFY = ("太", "超", "特别", "非常", "巨", "贼", "真", "简直", "极其", "极度", "相当")
_HARD = ("死", "爆", "疯了", "受不了", "要命", "崩了", "炸了", "扛不住", "撑不住", "救命")

_ADVICE_ASK = (
    "怎么办", "咋办", "怎么弄", "如何", "怎么才能", "有什么办法", "教我", "教教",
    "有没有办法", "该不该", "要不要", "怎么选", "帮我想", "给点建议", "怎么解决",
)
_SEEK_AGREE = (
    "是不是", "对不对", "你说我", "我这样", "我是不是", "是不是太", "你觉得我",
    "我是不是应该", "这样行吗", "我说得对吗",
)
_COMPANY = ("在吗", "陪我", "陪我聊", "无聊", "没人聊", "聊聊", "在不在", "理我")
_CLOSED = (
    "算了", "不想说", "不想聊", "没事了", "别问了", "不说了", "没什么好说",
    "别管我", "我自己待会", "先不聊", "不想提",
)
_URGENT = ("现在", "马上", "立刻", "赶紧", "急", "快点", "抓紧")
_NEG_AFTER_CLOSED = ("算了", "没什么", "不用", "别", "没事")

_INSULT = ("傻逼", "脑残", "废物", "闭嘴", "滚", "有病")
_JOKE = ("哈哈", "笑死", "绷不住", "狗头", "梗", "乐死", "离谱", "给我整", "蚌埠住了")
_FAREWELL = ("晚安", "睡了", "去睡", "拜拜", "下线", "先这样", "回头聊", "走了")
_QUESTION = re.compile(
    r"[?？]|吗|呢|是不是|有没有|对不对|行不行|好不好|能不能|要不要|怎么|为什么|哪|几号|几点|多久|多少"
    # 「什么都不想干」「没什么好说的」不是提问，所以 什么/啥 要排除后面接 都/也/就/不/没 的情况
    r"|(?<!没)什么(?![都也就算再没不])|(?<!没)啥(?![都也就算再没不])"
)


def _count(text: str, words: tuple[str, ...]) -> int:
    return sum(1 for w in words if w in text)


def _intensity(text: str, hits: int) -> int:
    score = 2 if hits else 1
    if hits >= 2:
        score += 1
    if any(w in text for w in _INTENSIFY):
        score += 1
    if any(w in text for w in _HARD):
        score += 1
    if re.search(r"[!！]{2,}|[。！!]{3,}", text):
        score += 1
    return max(1, min(5, score))


def detect_emotion(text: str) -> tuple[str, int, float]:
    """返回 (情绪名, intensity, valence)：见文件上方的 _score_emotion。"""
    return _score_emotion(text or "")


def detect_need(text: str, *, emotion: str, intensity: int, speech_act: str) -> str:
    low = (text or "").lower()
    if any(w in low for w in _CLOSED):
        return "要空间"
    if any(w in low for w in _ADVICE_ASK):
        return "要办法"
    if any(w in low for w in _SEEK_AGREE):
        return "被理解"
    if any(w in low for w in _COMPANY):
        return "被陪"
    if emotion in ("难过", "焦虑", "生气", "孤独", "受伤", "疲惫", "羞耻") and intensity >= 3:
        return "被听见"
    if speech_act in ("提问", "求方法"):
        return "要答案"
    return "闲聊"


def detect_speech_act(text: str) -> str:
    low = (text or "").lower().strip()
    if not low:
        return "陈述"
    if any(w in low for w in _INSULT):
        return "骂人"
    # 问句优先于告别：「你睡了吗」是在问，不是道晚安
    if _QUESTION.search(low):
        if any(w in low for w in _JOKE):
            return "玩笑"
        if any(w in low for w in _ADVICE_ASK):
            return "求方法"
        return "提问"
    if any(w in low for w in _FAREWELL) and len(low) <= 12:
        return "告别"
    if any(w in low for w in _JOKE):
        return "玩笑"
    if any(w in low for w in _ADVICE_ASK):
        return "求方法"
    if any(w in low for w in _CLOSED):
        return "关门"
    if re.search(r"^(?:你)?(?:帮我|给我|去|发|查|写|打开|记住|提醒|告诉|翻译|总结)", low):
        return "请求"
    return "陈述"


def detect_occasion(*, is_group: bool, addressed: bool, hour: int | None) -> str:
    if is_group:
        return "group_addressed" if addressed else "group_unaddressed"
    if hour is not None and (hour >= 23 or hour < 6):
        return "night"
    return "private"


def read_turn(
    text: str,
    *,
    relation: str = "owner",
    is_group: bool = False,
    addressed: bool = True,
    hour: int | None = None,
) -> dict[str, Any]:
    """一句话进来，一份判定出去（纯规则，零模型调用）。"""
    value = re.sub(r"\s+", " ", (text or "").strip())[:500]
    speech_act = detect_speech_act(value)
    emotion, intensity, valence = detect_emotion(value)
    need = detect_need(value, emotion=emotion, intensity=intensity, speech_act=speech_act)
    closed = any(w in value for w in _CLOSED) and not any(
        w in value for w in ("算了算了别管", "嗯算了我们聊别的")
    )
    if need == "要空间":
        closed = True
    occasion = detect_occasion(is_group=is_group, addressed=addressed, hour=hour)
    urgency = "急" if any(w in value for w in _URGENT) else ("一般" if need in ("要办法", "要答案") else "缓")
    distance = relation if relation in ("owner", "friend", "group", "stranger") else "group"
    return {
        "speech_act": speech_act,
        "emotion": emotion,
        "intensity": int(intensity),
        "valence": round(float(valence), 2),
        "need": need,
        "distance": distance,
        "occasion": occasion,
        "closed": bool(closed),
        "urgent": urgency == "急",
        "chars": len(value),
    }


_SNIPPET = re.compile(r"[\u4e00-\u9fa5]{2,}|[A-Za-z]{3,}")


def keywords(text: str, limit: int = 6) -> list[str]:
    """抽几个实词，用来要求"接住他这句话里的某个词"。"""
    stop = {
        "这个", "那个", "什么", "怎么", "就是", "然后", "所以", "因为", "但是",
        "可以", "一个", "我们", "你们", "他们", "自己", "现在", "今天", "真的",
        "有点", "已经", "还是", "感觉", "觉得", "好像", "的话",
    }
    out: list[str] = []
    for piece in _SNIPPET.findall(text or ""):
        if piece in stop or piece in out:
            continue
        out.append(piece)
        if len(out) >= limit:
            break
    return out


NEUTRAL: dict[str, Any] = {
    "speech_act": "陈述",
    "emotion": "平静",
    "intensity": 1,
    "valence": 0.0,
    "need": "闲聊",
    "distance": "主人",
    "occasion": "私聊",
    "closed": False,
    "urgent": False,
    "chars": 0,
}


def read_with_cfg(text: str, *, cfg: Any = None, **kwargs: Any) -> dict[str, Any]:
    """按配置决定要不要读空气；`bot.social_read.enabled=false` 时给中性判定。

    这样那个配置块就不再是"面板上有、代码不认"的死配置。
    """
    conf = cfg if isinstance(cfg, dict) else {}
    if conf and not conf.get("enabled", True):
        out = dict(NEUTRAL)
        out["chars"] = len(str(text or ""))
        return out
    return read_turn(text, **kwargs)


def prompt_hint(read: dict[str, Any], *, plan: dict[str, Any] | None = None) -> str:
    """给模型看的一两行（塞用户消息里，别塞 system 尾巴——会破前缀缓存）。"""
    if not read:
        return ""
    need = str(read.get("need") or "闲聊")
    emo = str(read.get("emotion") or "平静")
    level = int(read.get("intensity") or 1)
    label = {
        "被听见": "他这会儿要的是被听见，不是被指导",
        "被理解": "他说这些是想确认自己没想错，别急着纠正",
        "要办法": "他在问办法，可以给建议，但要先接一句情绪",
        "要答案": "他在问一件具体的事，先给答案再说别的",
        "被陪": "他想有人陪着，不是说教",
        "要空间": "他把话关上了，别追问，也别硬安慰",
        "闲聊": "就是日常闲聊，别上升，别审问",
    }.get(need, "日常聊天")
    tail = ""
    if plan:
        allow = int(plan.get("allow_question") or 0)
        tail = f"这一轮最多 {allow} 个问号。" if allow else "这一轮不要提问。"
    return f"【他这一句】{label}（情绪：{emo}{level}）。{tail}"


def as_prompt_block(read: dict[str, Any], keywords_: list[str] | None = None) -> str:
    """更完整的一小块：判定 + 咬住实词的要求。"""
    if not read:
        return ""
    kws = keywords_ or []
    parts = [prompt_hint(read)]
    if kws:
        parts.append("第一句最好带到他刚说的「" + kws[0] + "」，别换词重述他的意思。")
    return "".join(parts)