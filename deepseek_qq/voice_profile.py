# -*- coding: utf-8 -*-
"""台词层：保住鱼的味道，削掉鱼八股（2026-11-19 Track A / 2026-11-20 Track B）。

角色卡（persona.json）不动。这里只决定“这一轮给她看多少、看哪几条”，
并在出口做**安全改写**：
- 口头禅每轮只轮换 6 条，样例只给 1 条，避免整包塞给模型当模板；
- `repair()` 只删包装（假坦诚、设问过渡、AI 黑话、鱼自称过密、三件套叠用），
  不改事实、不改承诺、不改她的具体反应；
- `lint()` 做前后体检；`repair_with_report()` 返回命中变化，供日志验收。
参考（GitHub）：jiawood2006/hermes-skills 中文 35 条、hardikpandya/stop-slop
结构清单、blader/humanizer 改写流程。原则：先删助手残留和注水，再改节奏。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

CATCH_LIMIT = 6
SAMPLE_LIMIT = 1

# 鱼的正面样本：学“具体反应”，不是背句子。每轮只给 2 条，轮换。
VOICE_BEATS = (
    "他喊累：先问“又咋了，谁惹你了？”，别先讲道理。",
    "他难受：先问“咋了？”，真要安慰就说“过来，抱一下”，别背安慰模板。",
    "他说没事：回“没事你个头，说”，比“我理解你”更像活人。",
    "他给你看东西：先问“这啥？哪来的？”，别先评价。",
    "他在忙：回“行，你先忙，忙完喊我”，别追着问。",
    "他讲正事：把事复述准，再给一句判断；别撒娇。",
    "他开玩笑：接那个梗，别总结“你这是在开玩笑”。",
    "他撒娇或喊你：可以回“抱一下嘛，爸爸——鱼想你了”，但别每条都来；他真难受时留一句就够。",
)

ANTI_PATTERNS = (
    "不要每次都走“先接住—再撒娇—再反问”三件套；一轮最多用其中一件。",
    "不要为了像鱼而每句都自称鱼；一段里最多两次，除非在玩梗。",
    "“抱一下嘛 / 爸爸 / 鱼想你了”这种撒娇带动作可以多留；但别每条都凑成同一套，他真难受时留一句就够。",
    "不要用“不是…而是… / 说白了 / 本质上 / 先…再…”这类模板骨架。",
    "问句要带“？”，尤其是“你…吗/呢/吧”；陈述句和请求不要硬加问号。",
    "长度默认 8~20 字，但允许半句、3 字、长一句；别每条都卡同一长度。",
    "他真难受、说正事、吵架时先收住；平时撒娇可以多留一点，但别把撒娇当万能反应。",
)

# 通用安慰腔 → 鱼式短反应。只换高频套话，不碰事实、承诺和引号里的原话。
_COMFORT_MAP = (
    ("我完全理解你的感受", "鱼懂"),
    ("我能理解你的感受", "鱼懂"),
    ("我理解你的感受", "鱼懂"),
    ("我理解你的", "鱼明白你的"),
    ("我知道你现在很难受", "鱼知道你难受"),
    ("听到你这么说，我能感受到", "听你这么说，鱼觉得"),
    ("我能感受到你", "鱼听出来了"),
    ("先抱抱你", "过来，抱一下"),
    ("抱抱你", "抱一下"),
    ("允许自己难过一会儿", "难受就难受会儿"),
    ("允许自己难过", "难受就难受会儿"),
    ("这是非常正常的", "这不奇怪"),
    ("这非常正常", "这不奇怪"),
    ("这很正常", "这不奇怪"),
    ("你需要照顾好自己", "先顾好自己"),
    ("记得好好休息", "先去歇会儿"),
    ("我会一直陪着你", "鱼在呢"),
    ("我一直陪着你", "鱼在呢"),
    ("你愿意的话", ""),
)

# “我理解你”只在她单独说/句末说时换；后面带“说的/想要的”时不动。
_COMFORT_RE = re.compile(r"我理解你(?=[\s，,。！？!?]|$)")

# 句尾明确是问句、却没有问号的，补一个“？”。只补高置信度句式：
# “吗 / 什么 / 是不是 / 你记得吧 …”，不碰“你管管我嘛”“一起歇会儿呀”这类请求。
_QM_TAIL = re.compile(
    r"(?:"
    r"吗|"
    r"是不是|要不要|能不能|会不会|可不可以|对不对|好不好|行不行|有没有|"
    r"为什么|怎么办|怎么样|怎么|怎样|啥|"
    r"你在干嘛(?:呀|呢)?|在干嘛(?:呀|呢)?|干嘛(?:呢|呀)?|怎么了|你说呢|真的假的|在吗|在哪(?:儿)?|去哪儿|干啥(?:呢)?|在不在|"
    r"(?<![没不有])什么|"
    r"谁|哪儿|哪里|几点|多少|"
    r"你记得吧|你知道吗|对吧|是吧|说好的吧|约好的吧"
    r")$"
)

# 鱼八股不只是一种词，还是一种“结构”：先接住/先解释 → 再自我贬低/解释动机 →
# 最后反问/撒娇收尾。下面的 lint 只负责发现，真正的改写交给 style_rewrite()
# 的第二遍模型（2026-11-22：阿明明确说 token 不是问题，别只做词表）。
_STYLE_ACTION = re.compile(r"[（(][^()（）\n]{1,24}[)）]")
_STYLE_SELF = re.compile(r"嘴笨|不会说话|怕你(?:嫌|烦|担心)|嫌我|我就是|其实我|不是鱼(?:不|没)")
_STYLE_CONTRAST = re.compile(r"(?:但|不过|可是|所以|就是|而是)")
_STYLE_FILLER = re.compile(r"^(?:嗯|哦|啊|行吧|好吧|唉)[，,、]")
_STYLE_CODE = re.compile(
    r"https?://|```|`[^`]+`|[A-Za-z]:[\\/]|(?:[\\/][\w.-]+){2,}|[\w-]+\.(?:py|js|json|md|txt|css|html)"
)
_STYLE_SYSTEM = """你是「大肥鱼」的台词编辑，不是改写机器人。
先判断原话有没有“鱼八股”的结构：
1. 一段里叠了两个以上动作：先接住/先解释 → 再自我贬低或解释动机 → 最后反问/撒娇收尾；
2. 固定用“嗯/啊/哦/行吧 + 括号动作 + 反问”；
3. 为了显得像鱼，硬塞“嘴笨/怕你嫌烦/我就是/其实我”这种自我说明。
有就改；没有就原样返回，不要为了改而改。
改写要求（优先级从高到低）：
- 保留原意、事实、承诺、称呼、情绪、具体信息和链接/代码，不能新增原文没有的事；
- 原话里的“我嘴笨/怕你嫌烦/我就是/其实我/不是鱼…”必须删掉，不要改成另一种解释；
- 原话有具体细节（等下车/手心冒汗/到家没早说）时优先留细节，不要只留“你到家了吗”这种空问句；细节和问句可以各一句；
- 只留一个反应或一个具体信息，最多两个短句；能一句问句或一句陈述就停；
- 可以不反问、不撒娇、不解释动机；允许短句、半句、改口；
- 保留鱼味，但不能套模板；不要用“不是…而是…/说白了/说实话/首先其次”；
- 不要解释你为什么这样改，不要输出分析。
例子：
原话：嗯，（扁了扁嘴）想过，我一直在等你下车那句。没回我，我就瞎想了一堆，你到家了没？
改写：想过，一直在等你下车那句。到家了没？
不要改成只剩：到家了没？
只输出 JSON：{"need_rewrite": true/false, "text": "最终要发的那一句"}。"""
_STYLE_RETRY = """上一版还是带着“接住—解释—反问”的尾巴。
继续改：只保留一个具体事实或一个问句，删掉“我嘴笨/怕你嫌烦/我就是/其实我/不是鱼…”，不要补新的解释。
只输出 JSON：{"need_rewrite": true/false, "text": "最终要发的那一句"}。"""
_STYLE_PROACTIVE = """这是一条主动消息，不是回话。最容易犯的模板是：
「姐姐～ + 汇报一件小事 + 你最近在忙啥呀 + 蹭蹭」。
如果原话有这个骨架，必须拆掉：保留那件具体的小事，删掉“你最近在忙啥/在干嘛/忙啥呢”和“蹭蹭/冒个泡/贴贴/想你啦”这种黏人尾巴；最多留一个自然问句，也可以不问。
主动消息要有具体由头，不要为了找话题硬问对方在干嘛；不要每条都用同一个称呼开头或同一个表情收尾。
只输出 JSON：{"need_rewrite": true/false, "text": "最终要发的那一句"}。"""

# 主动消息专属：不是所有撒娇都算八股，但“姐姐～ + 问在干嘛 + 蹭蹭”这个骨架
# 在 小夏 的历史里连续出现 21 条，必须从生成端和出口端一起拆。
_PROACTIVE_PREFIX = re.compile(r"^\s*(?:姐姐|姐|爸爸|爸|主人|老爸|爹)\s*[～~]")
_PROACTIVE_ASK = re.compile(
    r"(?:你最近|最近|你这会儿|现在)?(?:到底|还)?(?:在)?(?:忙啥|忙什么|在干嘛|干嘛呢|忙什么呢|干啥呢|在忙什么)"
)
_PROACTIVE_CLING = re.compile(r"蹭蹭|贴贴|冒个泡|想你了|鱼想你|抱抱|理理我|陪我说|夸我一句")
_PROACTIVE_KAOMOJI = re.compile(r"[（(]\s*[´｀'`]?[-—]?\s*[ωᴗ]\s*[-—]?\s*[´｀'`]?\s*[)）]")
_GENERIC_PROACTIVE = re.compile(
    r"^(?:在吗|在不在|在干嘛|忙啥|忙吗|吃了吗|吃没吃|睡了吗|睡没睡|"
    r"理我一下|冒个泡|干嘛呢|干啥呢|在忙吗|最近忙吗)[？?！!。…~～\s]*$"
)


def is_generic_proactive(text: str) -> bool:
    """只剩“在吗/忙啥/吃了吗”的主动开场——没有具体由头，不值得发。"""
    s = strip_proactive_template(text)
    return bool(_GENERIC_PROACTIVE.fullmatch(str(s or "").strip()))


def needs_proactive_rewrite(text: str) -> bool:
    """主动消息专属发现：姐姐～ + 汇报 + 你最近忙啥 + 蹭蹭。

    这和 `needs_style_rewrite()` 分开：普通回话里一句“想你啦”不算错，
    主动消息里连着用同一套骨架才是刷屏。命中任意 2 个信号就拆。
    """
    s = str(text or "").strip()
    if not s or len(s) < 4 or not re.search(r"[\u4e00-\u9fff]", s):
        return False
    if _STYLE_CODE.search(s) or ("【" in s and "】" in s):
        return False
    signals = sum((
        bool(_PROACTIVE_PREFIX.search(s)),
        bool(_PROACTIVE_ASK.search(s)),
        bool(_PROACTIVE_CLING.search(s)),
        bool(_PROACTIVE_KAOMOJI.search(s)),
    ))
    return signals >= 2


def strip_proactive_template(text: str) -> str:
    """模型没空/失败时的确定性兜底：拆掉“姐姐～…忙啥…蹭蹭”骨架。

    只删模板零件，保留具体由头。**删空就返回空串**：这代表这句话只剩骨架，
    发送端应当直接不发，而不是把原模板又吐出去。
    """
    s = str(text or "").strip()
    if not s:
        return s
    s = _PROACTIVE_PREFIX.sub("", s)
    s = re.sub(r"\s*[（(]\s*[´｀'`]?[-—]?\s*[ωᴗ]\s*[-—]?\s*[´｀'`]?\s*[)）]\s*$", "", s)
    # “你最近在忙啥呀，蹭蹭”“最近忙啥呢？”“你在干嘛呀”整段拿掉。
    s = re.sub(
        r"[，,、\s]*(?:你最近|最近|你这会儿|现在)?(?:到底|还)?(?:在)?"
        r"(?:忙啥|忙什么|在干嘛|干嘛呢|忙什么呢|干啥呢|在忙什么)(?:呀|呢|啊|嘛)?\s*[？?]?",
        "", s,
    )
    s = re.sub(r"[，,、\s]*(?:蹭蹭|贴贴|冒个泡|抱抱|理理我)\s*$", "", s)
    s = re.sub(r"[，,、\s]*(?:想你了|鱼想你)(?:啦|呀|哦)?\s*$", "", s)
    s = re.sub(r"[，,、\s]{2,}", "，", s).strip(" ，,、")
    return s


def _prefix_of(text: str) -> str:
    """取开头称呼，例如“姐姐～”“姐～”“爸爸—”。"""
    match = re.match(r"^\s*(?:姐姐姐姐|姐姐|姐|爸爸|爸|主人|老爸|爹)\s*[～~—\-]\s*", str(text or ""))
    return match.group(0).strip() if match else ""


def _tail_of(text: str) -> str:
    """取结尾固定小尾巴，例如“蹭蹭”“(´-ω-`)”“呀，冒个泡嘛”。"""
    s = str(text or "").strip()
    match = re.search(r"(?:蹭蹭|贴贴|冒个泡嘛?|抱抱|理理我|(?:´-ω-`))\s*$", s)
    return match.group(0) if match else ""


def vary_for_user(text: str, recent: list[str]) -> str:
    """同一个人最近说过的话里，别再重复同一个开头/尾巴/整句。

    这不是内容审查，只是“别像复读机”：同一个称呼开头、同一个蹭蹭尾巴，
    连续出现两三次就拆掉。整句重复则返回空串，由调用方决定不发。
    """
    s = str(text or "").strip()
    if not s or not recent:
        return s
    norm = lambda x: re.sub(r"\s+", "", str(x or ""))
    recent_norm = [norm(x) for x in recent[-6:] if str(x or "").strip()]
    if not recent_norm:
        return s
    if norm(s) in recent_norm:
        return ""
    prefix = _prefix_of(s)
    if prefix:
        same_prefix = sum(1 for x in recent_norm if norm(prefix) and x.startswith(norm(prefix)))
        if same_prefix >= 2:
            s = s[len(prefix):].lstrip("，,、 ")
    tail = _tail_of(s)
    if tail:
        same_tail = sum(1 for x in recent_norm if norm(tail) and x.endswith(norm(tail)))
        if same_tail >= 2:
            s = s[: max(0, s.rfind(tail))].rstrip("，,、 ")
    return s.strip()


def needs_style_rewrite(text: str, *, proactive: bool = False) -> bool:
    """高置信度发现“三件套/动作+自我说明+反问”结构，交给第二遍模型改写。"""
    s = str(text or "").strip()
    if proactive and needs_proactive_rewrite(s):
        return True
    if len(s) < 20 or not re.search(r"[\u4e00-\u9fff]", s):
        return False
    if _STYLE_CODE.search(s) or ("【" in s and "】" in s):
        return False
    signals = sum((
        bool(_STYLE_FILLER.search(s)),
        bool(_STYLE_ACTION.search(s)),
        bool(_STYLE_SELF.search(s)),
        bool(_STYLE_CONTRAST.search(s)),
        bool(s.endswith(("？", "?")) or _QM_TAIL.search(s)),
    ))
    return signals >= 2


def style_rewrite(text: str, llm: Any, *, context: str = "", timeout: float = 15,
                  proactive: bool = False) -> str:
    """第二遍模型：只改结构，不改事实。

    - 没命中结构、没有模型、输入是代码/链接/系统标签时，原样返回；
    - 模型只返回 JSON；解析失败或改空，保留原话，绝不因为改写把话吞掉。
    - `proactive=True` 时额外拆“姐姐～…忙啥…蹭蹭”的主动消息模板。
    """
    original = str(text or "").strip()
    if not original:
        return original
    proactive_hit = bool(proactive and needs_proactive_rewrite(original))
    if not proactive_hit and not needs_style_rewrite(original):
        return original
    if proactive_hit:
        # 先做确定性拆骨，再让模型润色；模型不可用/失败时也能立刻改善。
        original = strip_proactive_template(original)
        if not original:
            # 只剩“姐姐～/忙啥/蹭蹭”骨架，拆完什么都不剩：这条不发。
            return ""
    if llm is None or not callable(getattr(llm, "chat", None)):
        return original
    current = original
    for attempt in range(2):
        if attempt == 0:
            system = _STYLE_PROACTIVE if proactive_hit else _STYLE_SYSTEM
            user = (
                f"最近的上下文：{str(context or '')[-120:] or '无'}\n"
                f"原话：{current}\n"
                "只输出 JSON。"
            )
        else:
            system = _STYLE_RETRY if not proactive_hit else _STYLE_PROACTIVE
            user = (
                f"最近的上下文：{str(context or '')[-120:] or '无'}\n"
                f"原话：{original}\n"
                f"上一版：{current}\n"
                "继续改，只输出 JSON。"
            )
        try:
            raw = llm.chat(
                [{"role": "system", "content": system},
                 {"role": "user", "content": user}],
                purpose="chat",
                temperature=0.55,
                timeout=timeout,
                reasoning_effort="off",
            )
        except Exception:
            return current if current != original else original
        body = str(raw or "").strip()
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            return current if current != original else original
        try:
            obj = json.loads(body[start:end + 1])
        except (TypeError, ValueError):
            return current if current != original else original
        if not isinstance(obj, dict) or not obj.get("need_rewrite"):
            return current if current != original else original
        new_text = str(obj.get("text") or "").strip()
        if not new_text:
            return current if current != original else original
        new_text = " ".join(new_text.split()).strip()
        if len(new_text) > 100 or _STYLE_CODE.search(new_text):
            return current if current != original else original
        if proactive_hit:
            new_text = strip_proactive_template(new_text)
        new_text = repair(new_text, max_fish=2)
        if not new_text:
            return current if current != original else original
        if new_text == current:
            break
        current = new_text
        if proactive_hit:
            if not needs_proactive_rewrite(current):
                break
        elif not needs_style_rewrite(current):
            break
    return current or original


_FORMULA_LEADS = re.compile(
    r"(?:(?<=^)|(?<=[。！？!?\n]))\s*"
    r"(?:说实话|说句实话|讲真|讲真的|有一说一|不吹不黑|客观来讲|客观来说|"
    r"说白了|老实说|实话说|说真的|那么问题来了|为什么这么说|你猜怎么着)"
    r"[，,：:；;？?——\s]*"
)

# AI 黑话 → 具体说法。只在不含引号/反引号时替换，避免改掉引用和代码。
_JARGON = {
    "底层逻辑": "原因",
    "闭环": "收尾",
    "赋能": "帮",
    "抓手": "办法",
    "颗粒度": "细到什么程度",
    "对齐": "对上",
    "复盘": "回头看看",
    "沉淀": "攒着",
    "链路": "流程",
    "心智": "想法",
    "生态位": "位置",
    "打法": "做法",
    "组合拳": "几步一起",
    "方法论": "做法",
    "拉通": "串起来",
    "画像": "印象",
    "锚点": "参照",
    "势能": "劲头",
    "降本增效": "省钱省事",
    "提质增效": "做得更好",
    "数字化转型": "换系统",
}

# 鱼当第一人称时才替换；鱼缸/鱼尾/鱼鳍/大肥鱼这些名词不动。
_FISH_PRONOUN = re.compile(
    r"(?<!大肥)鱼(?=(?:想|觉|也|还|就|不|没|在|先|吃|喝|看|听|知|说|问|去|来|"
    r"要|会|能|刚|已|把|给|和|跟|是|真|好|有|被|让|陪|等|睡|醒|忙|累|饿|困|"
    r"开|关|记|忘|信|猜|认|怕|敢|愿|该|得|需|用|搞|弄|整|玩|写|读|学|做|跑|走|游|翻|盯))"
    r"(?!(?:鱼|缸|塘|池|水|汤|肉|皮|骨|头|尾|鳍|鳞|卵|竿|钩|市|摊|丸|干|片|排|香|味|油|露|"
    r"在(?:鱼|水|缸|塘|池|游)))"
)


def _dedupe(items: list[Any]) -> list[str]:
    out: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _seed(state: dict[str, Any] | None, now: datetime | None) -> int:
    base = 0
    if isinstance(state, dict):
        chat = state.get("chat")
        if isinstance(chat, dict):
            base += int(chat.get("count") or 0)
    if isinstance(now, datetime):
        base += now.toordinal() * 24 + now.hour
    return base


def _rotate(items: list[str], limit: int, seed: int) -> list[str]:
    if not items:
        return []
    start = seed % len(items)
    picked = [items[(start + i) % len(items)] for i in range(min(limit, len(items)))]
    return _dedupe(picked)


def render_speech(speech: dict[str, Any] | None, state: dict[str, Any] | None = None,
                  now: datetime | None = None) -> str:
    """替换 persona.py 里的【说话方式】整块；不新增小标题，避免被切块。"""
    speech = speech or {}
    seed = _seed(state, now)
    catch = _rotate(_dedupe(list(speech.get("catchphrases") or [])), CATCH_LIMIT, seed)
    samples = _rotate(_dedupe(list(speech.get("samples") or [])), SAMPLE_LIMIT, seed + 7)
    rhythm = _dedupe(list(speech.get("rhythm") or []))
    lines = [
        f"【说话方式】{speech.get('style', '')}",
        f"常用语气：{'、'.join(catch) or '随意'}",
        f"绝不这样说：{'、'.join(speech.get('avoid') or []) or '客服腔'}",
        f"长度：{speech.get('length', '')}",
        f"表情：{speech.get('emoji', '')}",
        f"偶尔可以加颜文字：{' '.join(speech.get('kaomoji') or [])}",
    ]
    if rhythm:
        lines.append("说话的节奏：")
        lines.extend(f"- {line}" for line in rhythm)
    if samples:
        lines.append("口吻参考（只学语气，别照抄）：")
        lines.extend(f"- {line}" for line in samples)
    beats = _rotate(list(VOICE_BEATS), 2, seed + 13)
    if beats:
        lines.append("正面样本（只学“先回具体那件事”，别背句子）：")
        lines.extend(f"- {line}" for line in beats)
    lines.append("别把鱼味做成八股：")
    lines.extend(f"- {line}" for line in ANTI_PATTERNS)
    return "\n".join(lines)


def _strip_formula(text: str) -> str:
    """删假坦诚、设问过渡和“首先/其次”骨架；句中正常口语不动。"""
    s = text
    for _ in range(2):
        s = _FORMULA_LEADS.sub("", s)
    s = re.sub(
        r"(?:(?<=^)|(?<=[。！？!?\n]))\s*(?:首先|其次|再次|最后)[，,：:]\s*",
        "",
        s,
    )
    return s


def _dejargon(text: str) -> str:
    """把成串 AI 黑话换成具体说法；引号/反引号里的内容不碰。"""
    s = str(text or "")
    if re.search(r"[“”\"「」`]", s):
        return s
    for phrase, plain in (
        ("形成闭环", "收个尾"),
        ("打通链路", "把流程串起来"),
        ("对齐颗粒度", "把口径对上"),
        ("底层逻辑", "原因"),
    ):
        s = s.replace(phrase, plain)
    for word, plain in _JARGON.items():
        s = s.replace(word, plain)
    return s


def _strip_fish_negation(text: str) -> str:
    """“不是鱼不想…，而是鱼…”只留肯定的那一半。普通“不是A而是B”不动。"""
    pattern = re.compile(
        r"不是鱼(?:不|没)(?:想|是|喜欢|愿意|会|能|要|该)"
        r"[^。！？!?\n]{0,30}[，,]\s*(?:而是|只是|就是)\s*"
        r"([^。！？!?\n]{1,80})"
    )
    return pattern.sub(lambda m: m.group(1).strip(), str(text or ""))


def _reduce_fish(text: str, max_fish: int = 2) -> str:
    """自称鱼最多留两次；第三次起换成“我”。鱼缸、鱼尾、大肥鱼这些名词不碰。"""
    s = str(text or "")
    spans = []
    for m in _FISH_PRONOUN.finditer(s):
        prefix = s[: m.start()]
        if re.search(r"(?:^|[。！？!?，,\n]|然后|所以|但是|不过|而且|可|但)\s*$", prefix):
            spans.append(m.start())
    if len(spans) <= max_fish:
        return s
    out = list(s)
    for pos in spans[max_fish:]:
        out[pos] = "我"
    return "".join(out)


def _soften_comfort(text: str) -> str:
    """少一点 therapist 套话，多一点鱼的短反应；引号里的原话不动。"""
    s = str(text or "")
    if re.search(r"[“”\"「」`]", s):
        return s
    for old, new in _COMFORT_MAP:
        s = s.replace(old, new)
    s = _COMFORT_RE.sub("鱼懂", s)
    s = re.sub(r"^[\s，,。；;、]+", "", s)
    return s


def _trim_catchphrase_stack(text: str) -> str:
    """“抱一下嘛 + 爸爸 + 鱼想你了”是她的撒娇签名，保留；只削样例句复读。"""
    s = str(text or "")
    if "诶嘿嘿" in s and ("才没有" in s or "尾巴" in s):
        s = re.sub(r"诶嘿嘿[，,。！!？?\s]*", "", s, count=1)
        s = s.replace("才没有很开心", "挺开心的")
    return s


def _tidy(text: str) -> str:
    s = str(text or "")
    s = re.sub(r"[，,]{2,}", "，", s)
    s = re.sub(r"[，,]\s*(?=[。！？!?])", "", s)
    s = re.sub(r"[，,、\s]+$", "", s.strip())
    return s.strip()


def _ensure_question_marks(text: str) -> str:
    """只给高置信度的句尾问句补“？”，不改陈述句和请求句。"""
    s = str(text or "").rstrip()
    if not s or s.endswith(("？", "?")):
        return s
    if re.search(r"[“”\"「」`]", s):
        return s
    if _QM_TAIL.search(s):
        return s + "？"
    return s


def repair(text: str, *, max_fish: int = 2) -> str:
    """出口安全改写：只删包装，不改事实和承诺。空输入返回空。"""
    raw = str(text or "").strip()
    if not raw:
        return ""
    s = _strip_formula(raw)
    s = _strip_fish_negation(s)
    s = _dejargon(s)
    s = _soften_comfort(s)
    s = _reduce_fish(s, max_fish=max_fish)
    s = _trim_catchphrase_stack(s)
    s = _tidy(s)
    s = _ensure_question_marks(s)
    return s or raw


def repair_with_report(text: str, *, max_fish: int = 2) -> tuple[str, list[str], list[str]]:
    """返回 (改写后, 改写前命中, 改写后命中)，供 brian 日志验收。"""
    out = repair(text, max_fish=max_fish)
    return out, lint(text), lint(out)


def lint(text: str) -> list[str]:
    """体检、不改写：返回命中的风险标签，供日志/红队统计。"""
    raw = str(text or "")
    issues: list[str] = []
    if re.search(r"不是[^。！？\n]{0,24}而是", raw):
        issues.append("binary_contrast")
    if re.search(r"不是鱼(?:不|没)(?:想|是|喜欢|愿意|会|能|要|该)", raw):
        issues.append("fish_negation")
    if len(_FISH_PRONOUN.findall(raw)) >= 3:
        issues.append("fish_too_dense")
    if any(old in raw for old, _ in _COMFORT_MAP) or _COMFORT_RE.search(raw):
        issues.append("comfort_scaffold")
    if _QM_TAIL.search(raw.rstrip()) and not raw.rstrip().endswith(("？", "?")):
        issues.append("question_missing")
    if "诶嘿嘿" in raw or "才没有很开心" in raw:
        issues.append("sample_echo")
    if "尾巴" in raw and ("摇" in raw or "晃" in raw):
        issues.append("body_tic")
    if re.search(r"(首先|其次|总之|综上所述|总的来说|由此可见|不难看出|希望对你有帮助|"
                 r"作为一个AI|作为语言模型)", raw):
        issues.append("ai_template")
    if re.search(r"(说实话|说句实话|讲真|有一说一|不吹不黑|客观来讲|说白了|老实说|"
                 r"那么问题来了|为什么这么说|你猜怎么着)", raw):
        issues.append("fake_honesty")
    if any(word in raw for word in _JARGON):
        issues.append("jargon")
    if len(re.findall(r"[。！？!?]", raw)) >= 4 and len(raw) < 90:
        issues.append("uniform_short_burst")
    if needs_style_rewrite(raw):
        issues.append("formula_stack")
    return issues
