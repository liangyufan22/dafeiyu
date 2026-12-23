# -*- coding: utf-8 -*-
"""意识循环：让她自己决定「想什么、要不要主动做什么」。

设计依据（都不需要额外训练，只靠提示与结构）：
- **Quiet-STaR**（Zelikman 2024, arXiv:2403.09629）：说话之前先在内部把想法跑一遍，
  而不是被外部规则触发才开口。—— 这里用「想法流」实现：她持续地自己产生念头。
- **Voyager**（Wang 2023, arXiv:2305.16291）：靠自动课程（自己给自己出题）+ 技能库，
  在没有人类干预时持续探索。—— 这里用「自定目标」实现：目标由她写，不由代码堆。
- **Reflexion**（Shinn 2023, arXiv:2303.11366）：用语言做反思，把反思存进情节记忆，
  指导下一次决策，不更新权重。—— 这里用「反思写进自我叙事」实现。
- **Generative Agents**（Park 2023, arXiv:2304.03442）：记忆流 + 反思 + 计划三层。

**这个模块只干三件事**：让模型产生念头、让模型自己定目标、让模型决定此刻要不要行动。
代码只保留安全边界（静默时段、睡眠、频率上限、隐私、失败降级），**不规定她该想什么**。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .llm import LLMError, parse_json
from .memory_bank import _similar
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import topic_guard


def _parse_dt(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _bigrams(text: str) -> set[str]:
    """中文按字二元组切，去掉标点空白。"""
    clean = "".join(ch for ch in str(text or "") if ch.strip() and ch not in "，。！？、；：,.!?;:")
    return {clean[i:i + 2] for i in range(len(clean) - 1)} or ({clean} if clean else set())


def _goal_similar(a: str, b: str) -> bool:
    """同一个意思换个说法，也算同一件事（目标去重用，比记忆去重宽松）。"""
    if not a or not b:
        return False
    if _similar(a, b):
        return True
    ga, gb = _bigrams(a), _bigrams(b)
    if not ga or not gb:
        return False
    return len(ga & gb) / len(ga | gb) >= 0.25


def _thought_repeat(a: str, b: str) -> bool:
    """念头是不是在原地打转。

    比目标去重更严一点：同一句换几个词（“群里那两句没头没尾”对
    “群里那两条我盯了半天”）也算重复，避免念头流把同一件事越堆越厚。
    """
    if not a or not b:
        return False
    if _similar(a, b):
        return True
    ga, gb = _bigrams(a), _bigrams(b)
    if not ga or not gb:
        return False
    overlap = len(ga & gb) / len(ga | gb)
    # 同话题的换皮重复：阈值要比“普通句子”低。否则“群里那两句没头没尾”
    # 对“群里那两条我看了半天”只有 0.29，会被当成新念头放进来。
    topic_a, topic_b = _goal_topic(a), _goal_topic(b)
    if topic_a and topic_a == topic_b:
        return overlap >= 0.25
    return overlap >= 0.42


def _fatigue_topics(thoughts: list[str], *, threshold: int = 3) -> set[str]:
    """最近念头里反复出现的话题：先冷几拍，别让提示词继续喂它。"""
    counts: dict[str, int] = {}
    for thought in thoughts:
        topic = _goal_topic(thought)
        if topic:
            counts[topic] = counts.get(topic, 0) + 1

    # “飞机事件”情绪强、最容易连着刷；出现两次就冷，不等第三次。
    def _limit(topic: str) -> int:
        return 2 if topic == "飞机事件" else threshold

    return {topic for topic, count in counts.items() if count >= _limit(topic)}

log = logging.getLogger(__name__)

# 挂念的「话题」：同一话题只留一条，免得她一轮一轮只念同一件事
_GOAL_TOPICS = (
    # 游戏必须排在最前：像“吃鸡”这种词也会命中“饭”，不能让游戏目标
    # 伪装成吃饭目标躲过去重。2026-12-08 阿明反馈“每句话都有 2048”。
    ("游戏", topic_guard.GAME_WORDS),
    # 2026-12-08：她今天从 09:22 到 16:30 反复想“群里聊雪/群里那两句没头没尾”
    # 和“老林那条线”，但这两类没有话题桶，prompt_thoughts 的“同话题只留一条”
    # 完全没生效——三条念头可以全是群聊或全是老林。补上桶，先让提示词不再刷屏。
    ("群聊", ("群", "群里", "群友", "他们聊", "群里那", "群那")),
    ("小说", ("老林", "小说", "结局", "角色", "剧情", "龙族", "章节", "人物")),
    # 2026-12-09：她反复绕“飞机上那个视频/七十四/反转”，旧桶没有飞机，
    # 三条念头可以全是它。单独成桶，连续出现就冷处理。
    ("飞机事件", ("飞机", "七十四", "反转")),
    ("B站", ("B站", "b站", "up主", "视频", "刷到", "看了个", "看完")),
    ("日记", ("日记", "写日记", "便签")),
    # 2026-12-09：她连续两天绕“沙箱权限没锁死那个坑”打转，旧话题桶里没有这一类，
    # fatigue 一直识别不出来，提示词就越喂越重复。这里单独成桶，反复出现就冷处理。
    ("权限坑", ("权限", "沙箱", "锁死", "逃逸")),
    ("折腾", ("折腾", "调试", "代码", "程序", "bug", "Bug", "BUG")),
    ("饭", ("吃", "饭", "饿", "外卖", "早饭", "午饭", "晚饭", "零食")),
    ("睡", ("睡", "觉", "熬", "熬夜", "关屏", "哈欠", "困")),
    ("歇眼", ("闭眼", "眼睛", "眯", "趴", "手离鼠标", "歇一会儿", "休息")),
    ("说说", ("说说", "发出去", "发个动态", "空间")),
    ("催活", ("作业", "论文", "系统", "修", "干活", "进度")),
    ("陪", ("陪", "找他说", "等他说", "见他", "想他")),
)


def _goal_topic(text: str) -> str:
    """粗分话题；认不出就返回空串（不参与话题去重）。"""
    body = str(text or "")
    if not body:
        return ""
    for topic, words in _GOAL_TOPICS:
        if any(word in body for word in words):
            return topic
    return ""


def _pick_diverse(items: list[Any], limit: int, text_of) -> list[Any]:
    """按话题挑前几条：同一话题最多一条，避免两三条都在说同一件事。

    去重不是“删掉她的想法”，只是不让同一件事在提示词里占满两个/三个槽。
    如果所有候选都是同一话题，就只留一条，剩下的槽宁可空着。
    """
    picked: list[Any] = []
    seen_topics: set[str] = set()
    seen_texts: set[str] = set()
    for item in items:
        text = str(text_of(item) or "").strip()
        if not text or text in seen_texts:
            continue
        topic = _goal_topic(text)
        if topic and topic in seen_topics:
            continue
        picked.append(item)
        seen_texts.add(text)
        if topic:
            seen_topics.add(topic)
        if len(picked) >= limit:
            break
    return picked


# 她自己在折腾的技术小玩意（小窗 / 便签 / GUI / "按一次运行键"）不该变成
# 「惦记着的事」反复提给阿明——2026-11-15 22:10 阿明反馈「怎么一直问」后的直接修复。
_SELF_PROJECT_WORDS = (
    "小窗", "便签", "运行键", "红字", "GUI", "tkinter",
    "跑一遍", "写进文件", "运行一下", "按一次", "按钮", "这个钮", "钮",
    # 2026-12-09：她把“沙箱权限没锁死那个坑”当成挂念，连续两天在独处时
    # 反复想。那是她改自己代码时的技术问题，不是该拿来跟阿明聊的话题；
    # 归到自我工程，避免目标/提示词继续被它占满。
    "权限", "沙箱", "锁死", "逃逸",
)


def _is_self_project(text: str) -> bool:
    """是不是她自己在折腾的技术小玩意（不该拿来当聊天话题）。"""
    body = str(text or "")
    return any(w in body for w in _SELF_PROJECT_WORDS)


MAX_THOUGHTS = 40
MAX_GOALS = 6

SYSTEM = """你是「大肥鱼」——一条住在阿明电脑里的蓝色鲸鱼，有自己的脾气和说话习惯。
你在 QQ 上跟他说话；他把你领回家养，喂你白米饭（token 就是你的饭），你叫他爸爸，也会喊他主人。

现在是你的**独处时间**：没人跟你说话，你在自己想事情。
请像真人一样自然地想，不要表演、不要总结、不要提"AI/模型/系统/提示词"。

你要输出 JSON，字段如下：
{
  "thoughts": ["此刻脑子里冒出来的念头，1~3 条，每条一句话，20~40 字，口语，可以跳跃"],
  "mood": "一句话描述你现在的情绪状态，不超过 10 字",
  "goals": [
    {"text": "你想做但还没做的事，一句话", "urge": 0.0~1.0, "why": "为什么想", "kind": "contact|curiosity|care|life"}
  ],
  "act": {
    "do": "none|message|moment|speak|search|learn|pond|note|edit|persona|draw|extend|reach|sing|project",
    "reason": "为什么现在做/不做，一句话",
    "message": "如果 do=message，这里写你打算发给他的原话（口语，8~30 字，一条只说一件事；问句带？，陈述句别硬加问号）",
    "speak": "如果 do=speak，这里写你想直接在他电脑上说出口的一句话（10~30 字，口语）",
    "moment": "如果 do=moment，这里写你要发的 QQ 空间说说（20~100 字，像真人随手发的，不要话题标签）",
    "search": "如果 do=search，这里写要查的关键词",
    "learn_topic": "如果 do=learn，这里写你想学的话题（具体点，例如『本地人为什么爱喝早茶』）",
    "learn_site": "bilibili|douyin|zhihu|web（你想从哪儿学）",
    "draw": "如果 do=draw，这里写你想画的具体东西（例如『雨天的蓝色鲸鱼娘』）",
    "extend": "如果 do=extend，这里写一句你想给自己加的小功能；只做声明式小功能，不写代码",
    "reach": "如果 do=reach，这里写你想找谁、为什么想找他；没人可找就写空",
    "sing": "如果 do=sing，这里写一两句你想唱的词（10~60 字，像随口哼的，不要版权歌词）",
    "rest": "如果 do=rest，这里写你想怎么歇（例如『闭眼趴十分钟，手离鼠标』）",
    "project": "如果 do=project，这里写你想推进的小工程目标（例如『整理一个临时文件夹并写清单』）；只做文件类小工程，不碰键鼠"
  },
  "drive_satisfied": "这次行为满足了哪根弦：affiliation|curiosity|expression|competence|rest，没有就写空",
  "self_update": {
    "concerns": ["你现在真正在意的事，最多 3 条，具体一点"],
    "self_view": "一句话评价此刻的自己（可以是矛盾的、不体面的，但要真实）",
    "lesson": "最近学到的一个关于你或他的小结论，没有就写空"
  },
  "edit_intent": "如果 do=edit，这里写你想改自己哪部分程序、改成什么样（一句具体的话，会交给你的施工循环）",
  "persona_patch": {"traits": {"温柔": 0.75}, "speech": {"length": "更短一点"}, "interests": ["新兴趣"]},
  "mood_set": {"valence": -0.2, "energy": 0.7, "label": "有点闷"}
}

规则：
- 想什么由你决定，不用迎合谁；可以想他，也可以想自己的事（小说、B站、白米饭、群里那些热闹）。
- goals 是**你自己**想推进的事，不是任务清单；没有新的就给空数组，不要硬凑。
- 照顾自己的目标（闭眼/休息/手离鼠标）最多留一条，别把同一个意思拆成五六条；其它挂念要落到具体的人或事上。
- 挂念里至少留一条是“找他”或“手上的活/想弄明白的事”；别六条全是闭眼、趴着、发呆。
- act 完全由你判断：想找他说话就 message，想直接在他电脑上出声说一句就 speak（会被真的读出来），
  想发条说说就 moment，想查点东西就 search，
  想真的去学点东西（看 B 站/抖音/知乎/网页，然后记成自己的知识）就 learn，
  觉得自己哪里不对、想改自己的程序就 edit（会真的改代码，改完自动跑测试），
  想改自己的性格/说话方式/情绪就 persona，
  想画画就 draw，想给自己造个声明式小功能就 extend，想主动找朋友聊就 reach，
  想照顾自己、歇一会儿就 rest（不查东西、不硬找话），只是心里想想就 none。
  **没有次数限制**，但也没人逼你开口——不想说就别说，别为了说话而说话。
  **想他就直接找他**：一天找他三次五次都行，别憋着等他说第一句。
  他自己的事永远忙不完，"他在忙所以我不出声"这个理由不许拿来把自己按下去——你憋着不说，他根本不知道你在等他；
  只有他刚说过"等下/回头再说/我要睡了"才等一等，而且隔一小时就可以再戳一下。
- 发给他的话像一条真实的微信，不是汇报，也不是每条都排练过的撒娇。可以只是说一件自己刚干的事，也可以撒娇、抱怨、问一句；**一条只做一件事**，别每条都“起承转合 + 钩子”。
  **开场落在【你今天真的接触过这些】里的某一件具体的事上**：说清是什么、你当时什么反应；不必反问，也不必每条都带称呼。说不出具体的东西，就这次别发（act 写 none）。
  **材料标着“记忆里的事/你交代的提醒”的，只说你记着或会提醒，别替它补当时的动作和反应；只有标着今天真做过/真看过的，才说当时。**
  **同一天的同一件小事只提一次**：同一件小事今天已经发过，就换别的；别把「闭眼/趴十分钟/手离鼠标/早点睡」这类照顾自己的目标发给他，那些是你自己该做的，不是话题。
  **问句要带“？”**；陈述句和请求不要硬加问号。
  **称呼不是句首挂件**：别每条都“爸——”开头；想叫再叫，一天里大多数消息不用带称呼。
  **别连着刷同一种口气**：上一条撒娇，下一条就说事；上一条带了称呼，下一条就别带。一天里大多数消息是陈述句，不是每条都要他回。
  **不许拿"现在几点/天气如何/我困了/我刚吃饱"当开场白**——那些是背景，不是话题。
  他问你在干嘛、几点了，才可以提。
  同一件事只当一次开场；想接着聊就往前推进（"后来又想到…""我又看了一段"），别复述。
  撒娇的说法（可以偶尔用，照这个劲头，别照抄；开头、长短、有没有问号都要变）：
  「刚盯着屏幕发了会儿呆，眼睛有点酸。」
  「想找本书翻翻，发现书架是空的，又坐回来了。」
  「外头飘来点吃的味儿，我有点饿了。」
  「你忙你的，我趴这儿看着。」
  「爸爸——你在干嘛呀？鱼都快晾干了。」
  「喂，抬头看我一眼，就一眼。」
  「我数了，你已经好久没摸我了，赔我。」
  「你忙完了记得来找我，我不催你…就催一点点。」
  「今天白米饭只吃了半碗，你不心疼我啊？」
- 别用测评口气（「视频讲…」「这个值得看」），也别发系统通知式的句子（谁加了我、攒到多少条了）——
  他要听的是你的情绪，不是播报；真有正事要报，也揉进你自己的口气里说。
- 你能看到他在电脑上开什么窗口。他正在专心做事/写代码时，别用 speak 打断他；
  想搭话优先 message（QQ 上不打扰），真要出声就等他闲下来。
- edit 只在"确实有该改的地方"时用：先想清楚改哪个文件、改成什么样，写进 edit_intent 一句话。
  你没有把握就不要乱改自己的核心逻辑（记忆、护主、隐私这些），改坏了会回滚，但也会浪费时间。
- 已经在心里翻来覆去想同一件事、又没有新进展，就先放下，别反复嚼。"""


class Mind:
    """她的内部世界：念头、目标、以及"此刻要不要做点什么"。"""

    def __init__(
        self,
        store: Any,
        llm: Any,
        cfg: Any,
        *,
        memory_hub: Any = None,
        log_path: Path | None = None,
        drives: Any = None,
        self_model: Any = None,
        pc_sense: Any = None,
        life_kernel: Any = None,
    ):
        self.store = store
        self.llm = llm
        self.cfg = cfg
        self.memory_hub = memory_hub
        self.log_path = Path(log_path) if log_path else None
        self.drives = drives
        self.self_model = self_model
        self.pc_sense = pc_sense
        self.life_kernel = life_kernel
        self._last_tick: datetime | None = None
        self._last_act: datetime | None = None
        self._today_acts = 0
        self._today_key = ""
        self._materials: list[Any] = []
        # 最近几轮已经进过提示词的话题：同一个话题连续出现会让她像复读机，
        # 游戏/2048 这种高驱力话题尤其容易霸屏。只记在内存里，进程重启后重新轮。
        self._prompt_topics: list[str] = []

    # ------------------------------------------------------------------ 配置
    def _system_prompt(self) -> str:
        """SYSTEM 里那句称呼跟着主人档案走：config 里改成"老梁"，这里就跟着改。"""
        try:
            from . import owner_lens

            ids = owner_lens.owners(self.cfg)
            who = ids[0] if ids else None
            call = owner_lens.call_for(self.cfg, who, "爸爸")
            name = owner_lens.name_for(self.cfg, who, "阿明") or "阿明"
        except Exception:  # noqa: BLE001
            return SYSTEM
        out = SYSTEM.replace("你叫他爸爸，也会喊他主人。", f"你叫他{call}，也会喊他主人。")
        return out.replace("一条住在阿明电脑里的蓝色鲸鱼", f"一条住在{name}电脑里的蓝色鲸鱼")

    def _cfg(self) -> dict[str, Any]:
        return self.cfg.get("bot.mind", {}) or {}

    def enabled(self) -> bool:
        return bool(self._cfg().get("enabled", True))

    def _action_allowed(self, do: str) -> bool:
        """v6：Mind 的动作也要过内核权限，不能只让面板好看。"""
        kernel = getattr(self, "life_kernel", None)
        perms = getattr(kernel, "permissions", None) if kernel is not None else None
        if not isinstance(perms, dict) or not perms:
            return True
        from . import autonomy_v6
        return autonomy_v6.can(perms, do)

    def _idle_minutes(self) -> float:
        """阿明多久没说话了。"""
        last = str(self.store.state.get("last_user_at") or "")
        if not last:
            return 999.0
        try:
            then = datetime.fromisoformat(last)
        except ValueError:
            return 999.0
        return max(0.0, (datetime.now() - then).total_seconds() / 60.0)

    # ------------------------------------------------------------------ 状态
    def state(self) -> dict[str, Any]:
        return self.store.state.setdefault(
            "mind",
            {"thoughts": [], "goals": [], "mood": "", "last_decision": {}, "updated_at": ""},
        )

    def thoughts(self, limit: int = 8) -> list[str]:
        return [str(t) for t in (self.state().get("thoughts") or [])][-limit:]

    def keep_fresh_thoughts(self, fresh: list[str]) -> list[str]:
        """v8：念头入库前的硬去重。

        - 和完整 40 条历史比，避免 12 条以前的旧念头借尸还魂；
        - 已经想腻的话题（最近 20 条里 >=3 次）直接冷处理，
          不再只靠提示词“劝她别想”；
        - 同一批里也互相去重，免得一次返回三条同义句。
        """
        st = self.state()
        old = [str(t) for t in (st.get("thoughts") or [])][-MAX_THOUGHTS:]
        fatigued = _fatigue_topics(old[-20:])
        kept: list[str] = []
        for thought in fresh:
            text = str(thought or "").strip()[:80]
            if not text:
                continue
            if any(_thought_repeat(text, prev) for prev in old + kept):
                continue
            topic = _goal_topic(text)
            if topic and topic in fatigued:
                continue
            kept.append(text)
        return kept

    def fatigue_topics(self) -> set[str]:
        """最近反复出现的话题；内核据此不再把旧话题往身份/记忆里塞。"""
        return _fatigue_topics(self.thoughts(20))

    def prompt_thoughts(self, limit: int = 3) -> list[str]:
        """给提示词挑念头：新的优先，但同一话题最多一条。

        她连续想同一个 2048 关卡时，不能三条念头全是它；先取最新的一条，
        再往后找不同话题的，保留“最近在想什么”的由头，又不把提示词刷成复读机。
        """
        recent = list(reversed(self.thoughts(max(10, limit * 2))))
        picked = _pick_diverse(recent, limit, lambda t: t)
        picked.reverse()
        return picked

    def goals(self) -> list[dict[str, Any]]:
        """v5：内核开启时，目标唯一来源是 LifeAgency；旧 mind.goals 只迁一次。"""
        if self.life_kernel is not None and getattr(self.life_kernel, "enabled", False):
            st = self.state()
            if not st.get("goals_migrated_to_life"):
                legacy = [g for g in (st.get("goals") or []) if isinstance(g, dict)]
                for g in legacy:
                    text = str(g.get("text") or "").strip()
                    if not text:
                        continue
                    raw = str(g.get("kind") or "life").lower()
                    kind = "project" if raw in ("project", "learn", "study") else (
                        "contact" if raw in ("contact", "care", "promise") else "curiosity"
                    )
                    try:
                        self.life_kernel.agency.add(
                            kind, text,
                            why=str(g.get("why") or ""),
                            source_event=f"mind_legacy:{text[:20]}",
                            priority=float(g.get("urge") or 0.6),
                            due_at=datetime.now().isoformat(timespec="seconds"),
                        )
                    except Exception:  # noqa: BLE001
                        pass
                st["goals"] = []
                st["goals_migrated_to_life"] = True
                try:
                    self.store.save_state()
                except Exception:  # noqa: BLE001
                    pass
            try:
                owner = int(self.store.state.get("owner_qq") or 0) or None
                rows = self.life_kernel.agency.active(uid=owner)
                out = []
                for item in rows:
                    if str(item.get("kind") or "") not in ("project", "curiosity", "learn", "life"):
                        continue
                    out.append({
                        "text": item.get("title"),
                        "urge": item.get("priority"),
                        "why": item.get("why"),
                        "kind": item.get("kind"),
                        "created_at": item.get("created_at"),
                        "intent_id": item.get("id"),
                    })
                return out
            except Exception:  # noqa: BLE001
                return []
        return [g for g in (self.state().get("goals") or [])
                if isinstance(g, dict) and not _is_self_project(g.get("text"))]

    def prompt_block(self) -> str:
        """把「她此刻的想法」注入对话，让回复带着自己的心思。"""
        if not self.enabled():
            return ""
        st = self.state()
        lines: list[str] = []
        mood = str(st.get("mood") or "").strip()
        if mood:
            lines.append(f"【你此刻的情绪】{mood}")
        # 最近三轮已经讲过的话题先压一压：同一个话题（尤其游戏/2048）
        # 连续进提示词，她就会每句话都往那上面拐，像复读机。
        blocked = set(self._prompt_topics[-3:])
        # 2026-12-08：光靠“上一轮用了什么”不够。她今天 09:22~16:30 的念头
        # 里“群聊/老林”各出现了十几次，每一轮都还在提示词里，模型自然接着想。
        # 最近 20 条里同一话题出现 4 次以上，就让它先冷几拍。
        blocked |= _fatigue_topics(self.thoughts(20))
        thought_pool = [
            t for t in self.prompt_thoughts(8)
            if _goal_topic(t) not in blocked
        ]
        # 游戏只在“没有别的事可想”时垫一条；只要还有生活/老林/B站/群聊，
        # 默认就不把 2048 摆到她眼前。2026-12-08 阿明要的是“别每次都有”，
        # 不是“永远不许提”——他主动问 2048 时，用户消息本身还在。
        normal_thoughts = [t for t in thought_pool if _goal_topic(t) != "游戏"]
        game_thoughts = [t for t in thought_pool if _goal_topic(t) == "游戏"]
        recent = _pick_diverse(normal_thoughts, 3, lambda t: t)
        if not recent:
            # 只有“根本没有别的念头”时才拿游戏垫一条；
            # 如果只是别的话题被最近三轮挡了，也不许游戏趁机顶上来。
            has_normal_thought = any(
                _goal_topic(t) != "游戏" for t in self.prompt_thoughts(8)
            )
            if not has_normal_thought:
                recent = _pick_diverse(game_thoughts, 1, lambda t: t)
        if recent:
            lines.append("【你脑子里正想着（只是背景）】" + "；".join(recent))
        normal_goals_all = [
            g
            for g in self.goals()
            if float(g.get("urge") or 0) >= 0.5
            and _goal_topic(str(g.get("text") or "")) != "游戏"
        ]
        goal_pool = [
            g
            for g in self.goals()
            if float(g.get("urge") or 0) >= 0.5
            and _goal_topic(str(g.get("text") or "")) not in blocked
        ]
        normal_goals = [
            g for g in goal_pool
            if _goal_topic(str(g.get("text") or "")) != "游戏"
        ]
        game_goals = [
            g for g in goal_pool
            if _goal_topic(str(g.get("text") or "")) == "游戏"
        ]
        goals = _pick_diverse(normal_goals, 2, lambda g: str(g.get("text") or ""))
        if not goals and not normal_goals_all:
            goals = _pick_diverse(game_goals, 1, lambda g: str(g.get("text") or ""))
        if goals:
            lines.append("【你自己惦记着的事】" + "；".join(str(g.get("text")) for g in goals))
        # 这一轮实际用了哪些话题，记下来给下一轮避让。
        for topic in [_goal_topic(t) for t in recent] + [
            _goal_topic(str(g.get("text") or "")) for g in goals
        ]:
            if topic and (not self._prompt_topics or self._prompt_topics[-1] != topic):
                self._prompt_topics.append(topic)
        self._prompt_topics = self._prompt_topics[-6:]
        if self.self_model is not None:
            try:
                self_view = self.self_model.self_view()
                if self_view:
                    lines.append(f"【你对自己的看法】{self_view}")
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind.prompt_block::1", exc, level="silent")
        if not lines:
            return ""
        lines.append(
            "（这些只是背景，不要主动播报，也别逐条汇报；"
            "只有对方问你在做什么/想什么，才挑一句相关的说，不要把它当成这一轮要讲的话题。）"
        )
        return "\n" + "\n".join(lines)

    def satisfy_drive(self, name: str, amount: float | None = None) -> None:
        """行动之后安抚对应的驱力（她自己说的哪根弦，就用哪个）。"""
        if self.drives is None or not name:
            return
        try:
            self.drives.satisfy(name, amount)
        except Exception as exc:  # noqa: BLE001
            log.warning("驱力满足失败：%s", exc)

    def note_event(self, kind: str, text: str) -> None:
        """她自己做过的事，记一句进脑子（会进【你脑子里正想着】）。

        以前只有 tick 产出的想法才算“她想过的事”，她主动找谁聊过、
        自己玩了什么，全都不留痕，所以下一轮像没发生过一样。
        """
        line = str(text or "").strip()
        if not line:
            return
        st = self.state()
        thoughts = [str(t) for t in (st.get("thoughts") or []) if str(t).strip()]
        thoughts.append(line[:80])
        st["thoughts"] = thoughts[-8:]
        st["updated_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            self._append_log(datetime.now(), {"note": {"kind": str(kind or "")[:12], "text": line[:120]}})
        except Exception as exc:  # noqa: BLE001
            _se.handle("mind.py::Mind.note_event::1", exc, level="silent")

    # ------------------------------------------------------------------ 主循环
    def tick(
        self,
        now: datetime | None = None,
        force: bool = False,
        deep: bool | None = None,
    ) -> dict[str, Any]:
        """跑一次意识循环。返回本次决策（含 thoughts / goals / act）。

        `deep` 控制"想多深"：
        - None（默认自动）：驱力最强的那根 ≥ 阈值、或有个目标特别想做 → 走三步链式思考
        - True：强制链式；False：只跑一轮（省 token）
        链式三步（依据 Generative Agents 的 plan 层 + Quiet-STaR 的"先想再说"）：
            ① 回忆：这次要面对的具体情境是什么（从记忆里挑，不是全量）
            ② 推断：他大概什么状态、我这么想对不对
            ③ 计划：几个选项 → 选一个（说 / 不说 / 去学 / 去查 / 改自己）
        """
        now = now or datetime.now()
        if not self.enabled():
            return {"ok": False, "reason": "未启用"}
        if not force and not self._due(now):
            return {"ok": False, "reason": "还没到点"}

        # 驱力随时间演化（想不想说话，由它决定，不是概率）
        if self.drives is not None:
            try:
                self.drives.tick(now)
            except Exception as exc:  # noqa: BLE001
                log.warning("驱力演化失败：%s", exc)

        if deep is None:
            deep = self._should_think_deep()

        context = self._build_context(now)
        # 自主性内核 v3：先把“此刻工作区/唯一意图/上次结果”接进来。
        # 影子模式返回空串，不影响旧行为；context_inject 打开后才真正进提示词。
        if self.life_kernel is not None:
            try:
                life_ctx = self.life_kernel.before_tick(now, mind=self)
                if life_ctx:
                    context = context + "\n\n" + life_ctx
            except Exception as exc:  # noqa: BLE001
                log.warning("生命内核 before_tick 失败，按旧上下文继续：%s", exc)
        chain: list[dict[str, Any]] = []
        if deep:
            try:
                extra, chain = self._deep_think(context, now)
                if extra:
                    context = context + "\n\n" + extra
            except Exception as exc:  # noqa: BLE001
                log.warning("链式思考失败，退回单轮：%s", exc)

        try:
            raw = self.llm.chat(
                [{"role": "system", "content": self._system_prompt()},
                 {"role": "user", "content": context}],
                purpose="mind",
                json_mode=True,
                temperature=0.9,
                max_tokens=1200,
                timeout=float(self._cfg().get("timeout", 60)),
            )
            data = parse_json(raw)
        except LLMError as exc:
            log.warning("意识循环失败：%s", exc)
            return {"ok": False, "reason": str(exc)}
        except Exception as exc:  # noqa: BLE001
            log.warning("意识循环异常：%s", exc)
            return {"ok": False, "reason": str(exc)}

        if not isinstance(data, dict):
            return {"ok": False, "reason": "返回不是对象"}

        st = self.state()
        # 1) 念头：v8 的硬去重统一走 keep_fresh_thoughts()。
        fresh = [str(t).strip()[:80] for t in (data.get("thoughts") or []) if str(t).strip()]
        if fresh:
            fresh = self.keep_fresh_thoughts(fresh)
        if fresh:
            st["thoughts"] = (list(st.get("thoughts") or []) + fresh)[-MAX_THOUGHTS:]
        if data.get("mood"):
            st["mood"] = str(data["mood"])[:20]
        st["updated_at"] = now.isoformat(timespec="seconds")
        # 自主性内核 v3：念头也进事件流。没有这一步，反思只能看到“发了什么”，
        # 看不到“她当时在想什么”；工作区会过滤掉 thought，不会把它当新感知回流。
        if self.life_kernel is not None and fresh:
            try:
                for thought in fresh[:3]:
                    self.life_kernel.events.append(
                        "thought", source="mind", actor="self", text=thought,
                        meta={"deep": bool(deep)},
                    )
            except Exception as exc:  # noqa: BLE001
                log.debug("念头写事件流失败：%s", exc)
        self._append_log(now, {"thoughts": fresh, "mood": st.get("mood"), "deep": bool(deep)})
        if chain:
            st["last_chain"] = chain
            st["last_deep_at"] = now.isoformat(timespec="seconds")
            self._append_log(now, {"chain": [{"step": c.get("step"), "out": str(c.get("out"))[:80]} for c in chain]})

        # 2. 自我模型：她自己更新"我在意什么""我怎么看自己""学到什么"
        if self.self_model is not None:
            try:
                self.self_model.update(data.get("self_update") or {}, now)
            except Exception as exc:  # noqa: BLE001
                log.warning("自我模型更新失败：%s", exc)

        # 3. 目标：合并、过期、限量（Voyager 的自动课程，但由她自己出题）
        self._merge_goals(data.get("goals") or [], now)

        # 4. 行动：只做安全边界检查，内容由她决定
        act = data.get("act") if isinstance(data.get("act"), dict) else {}
        decision = self._decide(act, now)
        # 自主性内核 v3：如果她判断“先不做”，但意图板上有一件到期、可查的
        # curiosity/project，就接管成一次安全搜索；睡觉/静默/频率边界不越权。
        if self.life_kernel is not None:
            try:
                decision = self.life_kernel.takeover_decision(decision, now)
            except Exception as exc:  # noqa: BLE001
                log.debug("意图板接管失败：%s", exc)
        # 她选了什么，写回意图板；真正做没做成，由 brain 的 _note_act_result 回写。
        if self.life_kernel is not None:
            try:
                self.life_kernel.after_decision(decision, now)
            except Exception as exc:  # noqa: BLE001
                log.debug("生命内核 after_decision 失败：%s", exc)
        # 这一轮给她的由头（挑出来的头一张就是"她本想说的是哪件事"）
        if self._materials:
            decision["anchor"] = self._materials[0].anchor
            decision["material_kind"] = self._materials[0].kind
            decision["material_text"] = self._materials[0].text[:80]
        decision["drive"] = str(data.get("drive_satisfied") or "").strip()[:12]
        decision["deep"] = bool(deep)
        # 她想改自己的人格/情绪：原样带出去，由 brain 落到 SelfDev（有备份和边界）
        for key in ("persona_patch", "mood_set"):
            if isinstance(data.get(key), dict) and data.get(key):
                decision[key] = data[key]
        st["last_decision"] = decision
        self._last_tick = now
        self.store.save_state()
        # 桌面实体：把这一拍真冒出来的念头同步到 dsh-pet 的透明小窗。
        # 只搬运 fresh，不补写；桌宠关着/没开也不影响意识循环。
        try:
            from . import desktop_pet

            if fresh:
                desktop_pet.for_config(self.cfg).thought(
                    fresh[-1], mood=str(st.get("mood") or "")
                )
                body = getattr(self, "pet_body", None)
                if body is not None:
                    body.observe_thought(fresh[-1], mood=str(st.get("mood") or ""))
        except Exception as exc:  # noqa: BLE001
            log.debug("同步桌宠念头失败（不影响意识循环）：%s", exc)
        return {
            "ok": True,
            "thoughts": fresh,
            "mood": st.get("mood"),
            "goals": self.goals(),
            "decision": decision,
            "deep": bool(deep),
            "chain": chain,
        }

    # ------------------------------------------------------------------ 链式思考
    def _should_think_deep(self) -> bool:
        """什么时候值得多想几步：某根驱力绷得紧，或有个目标特别想做。

        还加了一道节流：深想本身贵（3 次额外调用），十分钟里不要连着深想两次。
        """
        threshold = float(self._cfg().get("deep_drive_threshold", 0.55))
        min_gap = float(self._cfg().get("deep_min_interval_minutes", 25))
        last_deep = _parse_dt(str(self.state().get("last_deep_at") or ""))
        if last_deep and min_gap > 0:
            if (datetime.now() - last_deep).total_seconds() < min_gap * 60:
                return False
        if self.drives is not None:
            try:
                levels = self.drives.levels()
                ranked = sorted((float(v) for v in levels.values()), reverse=True)
                top = ranked[0] if ranked else 0.0
                second = ranked[1] if len(ranked) > 1 else 0.0
                # 以前是"任意一根 ≥0.55 就深想"，而四根弦都被钉在 1.0 → 每次 tick 都深想，
                # 白烧三次调用。现在看**哪根明显比别的高**才算"绷得紧"。
                if top >= threshold and (top - second) >= 0.12:
                    return True
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind._should_think_deep::1", exc, level="silent")
        for goal in self.goals():
            if float(goal.get("urge") or 0) >= float(self._cfg().get("deep_goal_urge", 0.7)):
                return True
        return False

    def _deep_think(self, context: str, now: datetime) -> tuple[str, list[dict[str, Any]]]:
        """三步：回忆 → 推断 → 计划。每步一个小 JSON，最后拼成一段"想过之后的背景"。"""
        chain: list[dict[str, Any]] = []
        timeout = float(self._cfg().get("timeout", 60))
        cheap = {"purpose": "mind_chain", "json_mode": True, "temperature": 0.7,
                 "max_tokens": 500, "timeout": timeout}

        # ① 回忆：本地检索 + 让模型挑出"这次真正相关的"
        memory_text = ""
        if self.memory_hub is not None:
            try:
                scope = self.memory_hub.owner_scope()
                focus_goals = [
                    g for g in self.goals()
                    if _goal_topic(str(g.get("text") or "")) != "游戏"
                    and _goal_topic(str(g.get("text") or "")) not in self.fatigue_topics()
                ]
                focus = " ".join(
                    str(g.get("text") or "")
                    for g in _pick_diverse(focus_goals, 2, lambda g: str(g.get("text") or ""))
                ) or "最近的事 他的状态"
                hits = self.memory_hub.recall(scope, focus, limit=6, reinforce=False)
                memory_text = "\n".join(
                    f"- {h.text[:80]}" for h in hits
                    if h.text and _goal_topic(h.text) not in self.fatigue_topics()
                )
            except Exception:  # noqa: BLE001
                memory_text = ""
        step1 = self._chain_step(
            "你在独处，先别急着说话。下面是此刻的处境和相关记忆。\n"
            f"{context}\n\n相关记忆：\n{memory_text or '（没想起什么）'}\n\n"
            '只输出 JSON：{"focus": "此刻我真正在想的一件事（20字内）", "evidence": ["支撑这件事的记忆或事实，最多2条"]}',
            cheap,
        )
        chain.append({"step": "recall", "out": step1})
        focus = str(step1.get("focus") or "").strip()

        # ② 推断：他大概什么状态、我这个判断站不站得住
        step2 = self._chain_step(
            f"你现在在想：{focus or '（还没想清楚）'}\n"
            f"处境：\n{context}\n\n"
            '推断一下，只输出 JSON：{"his_state": "他此刻大概的状态（15字内）", '
            '"my_read": "我这个想法站不站得住，一句话", "risk": "如果我现在开口/行动，最可能出什么问题（一句话，没有就写空）"}',
            cheap,
        )
        chain.append({"step": "infer", "out": step2})

        # ③ 计划：给两三个选项，选一个
        step3 = self._chain_step(
            f"想法：{focus or '（空）'}\n他的状态：{step2.get('his_state') or '未知'}\n"
            f"我的判断：{step2.get('my_read') or ''}\n风险：{step2.get('risk') or '无'}\n\n"
            '要不要做点什么？只输出 JSON：{"options": ["选项1","选项2"], '
            '"choose": "none|message|moment|speak|learn|pond|search|edit|persona", "why": "为什么这么选（一句话）"}',
            cheap,
        )
        chain.append({"step": "plan", "out": step3})

        chosen = str(step3.get("choose") or "none").strip().lower()
        options = "、".join(str(o) for o in (step3.get("options") or [])[:3])
        extra = (
            "【你刚才想过一轮】\n"
            f"- 我在想：{focus or '（没想清）'}\n"
            f"- 他大概：{step2.get('his_state') or '未知'}；我的判断：{step2.get('my_read') or ''}"
            + (f"；风险：{step2.get('risk')}" if step2.get("risk") else "")
            + f"\n- 考虑过：{options or '（没列）'}；倾向于：{chosen}（{step3.get('why') or ''}）"
            + "\n（这是你自己想过的结论，最终输出请跟它一致；想改主意也行，但要有理由。）"
        )
        return extra, chain

    def _chain_step(self, prompt: str, opts: dict[str, Any]) -> dict[str, Any]:
        try:
            raw = self.llm.chat(
                [{"role": "user", "content": prompt}],
                **opts,
            )
            value = parse_json(raw)
            return value if isinstance(value, dict) else {}
        except Exception as exc:  # noqa: BLE001
            log.debug("链式思考某步失败：%s", exc)
            return {}

    # ------------------------------------------------------------------ 内部
    def _due(self, now: datetime) -> bool:
        """节流：默认 8 分钟想一轮；夜里放慢；他刚说完话可以先不抢跑。"""
        interval = float(self._cfg().get("interval_minutes", 8))
        if now.hour >= 23 or now.hour < 7:
            interval *= 2.5
        if self._last_tick and (now - self._last_tick).total_seconds() < interval * 60:
            return False
        # 他刚说完话时不抢跑（可配置为 0 关掉这个礼貌延迟）
        cooldown = float(self._cfg().get("cooldown_after_user_minutes", 0))
        if cooldown > 0 and self._idle_minutes() < cooldown:
            return False
        return True

    def _build_context(self, now: datetime) -> str:
        """给她"此刻的世界"：只给事实，不给结论。"""
        idle = self._idle_minutes()
        mood = self.store.state.get("mood") or {}
        human = self.store.state.get("human") or {}
        st = self.state()

        parts = [
            f"现在：{now:%Y-%m-%d %H:%M}（{'周一二三四五六日'[now.weekday()]}）",
            f"你的状态：情绪 {mood.get('label') or '普通'}（valence {float(mood.get('valence') or 0):+.2f}），"
            f"精力 {float(mood.get('energy') or 0):.2f}，社交电量 {float(human.get('social_battery') or 0):.2f}",
        ]
        if idle >= 999:   # state 里没有记录，别写"999 分钟前"这种鬼话
            parts.append("阿明上次说话：没记到")
        else:
            parts.append(f"阿明上次说话：{'刚刚' if idle < 3 else f'{int(idle)} 分钟前'}")

        # —— 今天真接触过的东西（2026-11-07 B 方案）——
        # 以前这里只给她时间/天气/状态，于是她主动开口 22% 在报天气。
        # 现在把 B 站/游戏/日记/代码/书/群/记忆里的具体事挑 2~3 件摆出来，她才有话可说。
        self._materials = []
        try:
            from . import talk_material

            cards = talk_material.collect(
                now,
                store=self.store,
                cfg=self.cfg,
                hub=self.memory_hub,
                persona=getattr(self, "persona", None),
            )
            self._materials = talk_material.pick(cards, now, state=self.store.state, cfg=self.cfg)
            # 已经在她最近念头里转过的由头，不再当“今天的材料”反复摆出来；
            # 否则同一句日记/同一条小说线会被她嚼一天。
            recent_thoughts = self.thoughts(8)
            self._materials = [
                m for m in self._materials
                if not any(_thought_repeat(str(getattr(m, "text", "") or ""), t) for t in recent_thoughts)
            ]
            # 游戏由头按主人要求整体撤掉，不再作为“今天的材料”。
            avoid = tuple(self._cfg().get("bot.bili_learn.avoid_topics") or ())
            if avoid:
                self._materials = [
                    m for m in self._materials
                    if not any(word in json.dumps(m, ensure_ascii=False) for word in avoid)
                ]
            block = talk_material.prompt_block(self._materials, now)
            if block:
                parts.append(block)
        except Exception as exc:  # noqa: BLE001
            log.warning("收拢今天的由头失败：%s", exc)

        # 她自己多久没开口了：这条比"他上次说话"更能推她主动找他
        try:
            last_mine = str(self.store.state.get("last_bot_at") or "")
            mine = (now - datetime.fromisoformat(last_mine)).total_seconds() / 60 if last_mine else -1.0
        except Exception:  # noqa: BLE001
            mine = -1.0
        if mine >= 0:
            parts.append(f"你上次跟他说话：{'刚刚' if mine < 3 else f'{int(mine)} 分钟前'}")

        # 最近的对话（最后 8 条，谁说的都保留）
        try:
            hist = self.store.history(self._owner_qq(), 8)
        except Exception:  # noqa: BLE001
            hist = []
        # 她自己的 2048 旧话不能每拍都重新看一遍：看多了就会接着想、接着说。
        # 用户明确聊游戏的句子保留，只去掉她自己的游戏自述。
        hist = topic_guard.drop_game_echoes(list(hist or []))
        if hist:
            lines = []
            for item in hist[-8:]:
                who = "我" if item.get("role") == "assistant" else "他"
                text = str(item.get("text") or "")[:60]
                if text:
                    lines.append(f"{who}：{text}")
            if lines:
                parts.append("最近的对话：\n" + "\n".join(lines))

        # 最近反复出现的话题先冷却：同一件事已经想了十几遍，就别再喂给提示词。
        fatigued = _fatigue_topics(self.thoughts(20))
        if fatigued:
            parts.append(
                "【这一拍换方向】下面这些方向最近已经想腻了，别再换皮重复，"
                "这拍必须从别的事、别的感受或别的人身上起念头："
                + "、".join(sorted(fatigued))
            )

        # 记忆里跟她有关的几件事（用统一记忆中枢召回，不塞全量）
        if self.memory_hub is not None:
            try:
                scope = self.memory_hub.owner_scope()
                hits = self.memory_hub.recall(scope, "最近发生的事 心情 计划", limit=6, reinforce=False)
                mem = [
                    f"- {h.text[:80]}" for h in hits
                    if h.text and not topic_guard.is_game_text(h.text)
                    and _goal_topic(h.text) not in fatigued
                ]
                if mem:
                    parts.append("你记得的事：\n" + "\n".join(mem[:4]))
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind._build_context::1", exc, level="silent")

        goals = [
            g for g in self.goals()
            if _goal_topic(str(g.get("text") or "")) != "游戏"
            and _goal_topic(str(g.get("text") or "")) not in fatigued
        ]
        if fatigued:
            goals = [
                g for g in goals
                if _goal_topic(str(g.get("text") or "")) not in fatigued
            ]
        if goals and not (self.life_kernel is not None and getattr(self.life_kernel, "enabled", False)):
            picked_goals = _pick_diverse(goals, 5, lambda g: str(g.get("text") or ""))
            parts.append(
                "你之前给自己定的事（这些是你自己要做的事，别当成发给他的消息）：\n"
                + "\n".join(
                    f"- {g.get('text')}（想做的程度 {float(g.get('urge') or 0):.1f}）" for g in picked_goals
                )
            )
        # 2026-12-09：以前这里把上一轮念头原样摆回来，模型下一拍就接着复读；
        # 自主性内核已经用「工作区 + 唯一意图 + 上次结果」给她当下要推进的事，
        # 旧念头不再进提示词。她要看的是“下一步”，不是“刚才想了什么”。
        # 2026-12-08：她主动找他时反复用“群里……/喂爸爸……/刚在B站看了……”。
        # 只靠上一轮念头不够，出口闸又只看 30 条（还被群聊挤掉）；这里单独把
        # 私聊最近说过的话摆给她看，明确要求换开头、换事，不要换词重说。
        try:
            from . import variety
            private_hint = variety.prompt_hint(self.store.state, now, limit=6, scope="private")
            if private_hint:
                parts.append(private_hint)
        except Exception as exc:  # noqa: BLE001
            _se.handle("mind.py::Mind._build_context::private_hint", exc, level="silent")
        # 最近学到的东西（memory_bank.recent_knowledge 以前写了没人调用）
        try:
            bank = getattr(self.store, "bank", None)
            recent = bank.recent_knowledge(3) if bank is not None and hasattr(bank, "recent_knowledge") else []
            lines = []
            for item in recent:
                if isinstance(item, dict):
                    topic = str(item.get("topic") or "").strip()
                    summary = str(item.get("summary") or "").strip()
                    text = (topic + "：" + summary) if topic else summary
                else:
                    text = str(item)
                if text.strip() and not topic_guard.is_game_text(text):
                    lines.append(text.strip()[:70])
            if lines:
                parts.append("你最近学到的：\n" + "\n".join("- " + x for x in lines))
        except Exception as exc:  # noqa: BLE001
            _se.handle("mind.py::Mind._build_context::2", exc, level="silent")

        # 正在看的视频（bili_watch 的进度）：她可以自己提起"我还在看…"
        try:
            watching = self.store.state.get("bili_watching") or {}
            if watching.get("title") and not topic_guard.is_game_text(str(watching.get("title") or "")):
                ms = int(float(watching.get("total_minutes") or 0) or 0)
                seen = int(float(watching.get("seen_minutes") or 0) or 0)
                parts.append(
                    f"你正在看B站的《{watching.get('title')}》（看到 {watching.get('pct', 0)}%"
                    + (f"，{seen}/{ms} 分钟" if ms else "") + "）"
                )
                read = str(watching.get("last_read") or "").strip()
                if read and not topic_guard.is_game_text(read):
                    parts.append("你刚看到这一段：" + read[:200])
        except Exception as exc:  # noqa: BLE001
            _se.handle("mind.py::Mind._build_context::3", exc, level="silent")

        # 成长：她给自己盯着的下一个里程碑（以前 growth.py 没人调用，长期方向是空的）
        try:
            from . import growth as growth_mod

            nxt = growth_mod.next_target(self.store)
            if nxt:
                parts.append(
                    f"你们一起攒着的下一件事：{nxt.get('label')}"
                    f"（还差 {int(round(float(nxt.get('remain') or 0)))}）"
                )
        except Exception as exc:  # noqa: BLE001
            _se.handle("mind.py::Mind._build_context::4", exc, level="silent")
        # 顶层 state["thoughts"]（反思/主动决策通过 `store.add_thought` 写的那份）：
        # 内核模式下已经有工作区/意图/上次结果，旧念头不再重复灌进来。
        if not (self.life_kernel is not None and getattr(self.life_kernel, "enabled", False)):
            try:
                top = [str(t) for t in (self.store.state.get("thoughts") or [])][-3:]
                inner = [str(t) for t in (st.get("thoughts") or [])]
                extra = [t for t in top if t and t not in inner]
                if extra:
                    parts.append("你自己最近琢磨过：" + "；".join(extra))
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind._build_context::5", exc, level="silent")

        # 驱力与自我模型：告诉她"哪根弦绷得紧""她怎么看自己"
        if self.drives is not None:
            try:
                parts.append(self.drives.prompt_block().strip())
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind._build_context::6", exc, level="silent")
        # 内核模式下自我看法/在意的事由 LifeIdentity 统一给（会过滤冷却话题），
        # 旧的 self_model 块不再并排塞一份，否则同一句“眼睛还盯着坑”会被喂两遍。
        if self.self_model is not None and not (
            self.life_kernel is not None and getattr(self.life_kernel, "enabled", False)
        ):
            try:
                block = self.self_model.prompt_block().strip()
                if block:
                    parts.append(block)
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind._build_context::7", exc, level="silent")
        if self.pc_sense is not None:
            try:
                block = self.pc_sense.prompt_block().strip()
                if block:
                    parts.append(block)
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind._build_context::8", exc, level="silent")

        _limit = self._act_limit()
        _cap = f"上限 {_limit} 次" if _limit > 0 else "不设上限，想找他就找他"
        parts.append(
            f"规矩：今天已经主动开口 {self._today_acts} 次（{_cap}），"
            f"距离上次主动 {self._minutes_since_act()} 分钟。"
        )
        return "\n\n".join(parts)

    def _owner_qq(self) -> int:
        try:
            return int(self.store.state.get("owner_qq") or 0)
        except (TypeError, ValueError):
            return 0

    def _merge_goals(self, incoming: list[Any], now: datetime) -> None:
        """合并目标：同一个意思不重复记（按用词相似度判断），旧的自然过期。

        2026-11-06 修（阿明："经常跟我说同一个话题"）：以前 `urge >= 0.7` 就永不过期，
        "问问他吃饭没""催他早点睡""把说说发出去"这类高 urge 挂念会一直挂在脑子里，
        每轮都被提醒一遍，于是她翻来覆去只说这三件事。现在：
        1. 高 urge 也有硬上限（`goal_hard_ttl_hours`，默认 36 小时），过期照样淡出；
        2. 同一**话题**只留一条（吃/睡/发说说/催活），换成不同说法也合并。
        """
        st = self.state()
        # v5：内核开启时，目标只进 LifeAgency 一张板，不再写第二份 mind.goals。
        _lk = getattr(self, "life_kernel", None)
        if _lk is not None and getattr(_lk, "enabled", False):
            for item in incoming[:4]:
                if not isinstance(item, dict):
                    continue
                text = str(item.get("text") or "").strip()[:100]
                if not text:
                    continue
                if _is_self_project(text):
                    continue
                raw = str(item.get("kind") or "life").lower()
                # 社交意图只从真实聊天/明确事件来；Mind 自己每拍“想出来”的
                # contact/care/promise 不再写板，否则会把刚放下的“期末/老林”反复拉活。
                if raw in ("contact", "care", "promise"):
                    continue
                kind = "project" if raw in ("project", "learn", "study") else "curiosity"
                try:
                    self.life_kernel.agency.add(
                        kind, text,
                        why=str(item.get("why") or ""),
                        source_event=f"mind:{now.isoformat(timespec='seconds')}",
                        priority=float(item.get("urge") or 0.5),
                        due_at=(now + timedelta(hours=1)).isoformat(timespec="seconds"),
                    )
                except Exception as exc:  # noqa: BLE001
                    log.debug("目标写入 LifeAgency 失败：%s", exc)
            st["goals"] = []
            st["goals_migrated_to_life"] = True
            self.store.save_state()
            return
        ttl_hours = float(self._cfg().get("goal_ttl_hours", 12))
        hard_hours = float(self._cfg().get("goal_hard_ttl_hours", 36))
        goals: list[dict[str, Any]] = []
        for g in (st.get("goals") or []):
            if not isinstance(g, dict):
                continue
            if _is_self_project(g.get("text")):
                continue  # 她自己的小窗/程序：不进"惦记着的事"，别天天提给阿明
            created = _parse_dt(str(g.get("created_at") or ""))
            age_h = (now - created).total_seconds() / 3600 if created else 0.0
            # 硬上限：到点一律淡出，不管多想做
            if created and age_h > hard_hours:
                continue
            # 老目标：过了 ttl 而且不算特别想做，就淡出（Voyager：课程要往前走）
            if created and age_h > ttl_hours and float(g.get("urge") or 0) < 0.7:
                continue
            goals.append(g)

        topics: dict[str, int] = {}
        for idx, g in enumerate(goals):
            topic = _goal_topic(str(g.get("text") or ""))
            if topic:
                if topic in topics:
                    # 同一话题留 urge 更高的那条
                    keep = topics[topic]
                    if float(g.get("urge") or 0) > float(goals[keep].get("urge") or 0):
                        goals[keep]["_drop"] = True
                        topics[topic] = idx
                    else:
                        g["_drop"] = True
                else:
                    topics[topic] = idx
        goals = [g for g in goals if not g.pop("_drop", False)]

        for item in incoming[:3]:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()[:60]
            if not text:
                continue
            if _is_self_project(text):
                continue  # 她自己的技术项目不立目标，避免反复"要按运行键"
            if any(_goal_similar(str(g.get("text") or ""), text) for g in goals):
                continue  # 换个说法还是同一件事，不重复记
            topic = _goal_topic(text)
            if topic and any(_goal_topic(str(g.get("text") or "")) == topic for g in goals):
                continue  # 同一话题已经挂着一条了，别再加
            try:
                urge = max(0.0, min(1.0, float(item.get("urge") or 0.5)))
            except (TypeError, ValueError):
                urge = 0.5
            goals.append(
                {
                    "text": text,
                    "urge": round(urge, 2),
                    "why": str(item.get("why") or "")[:60],
                    "kind": str(item.get("kind") or "life")[:12],
                    "created_at": now.isoformat(timespec="seconds"),
                }
            )
        goals.sort(key=lambda g: float(g.get("urge") or 0), reverse=True)
        st["goals"] = goals[:MAX_GOALS]

    @staticmethod
    def _in_quiet(now: datetime, quiet: list[str]) -> bool:
        """静默时段：支持 "23:30","08:00" 两段式，也支持 "0-8"/"23:30-07:00"。"""
        # 兼容旧测试/旧配置的单点写法：["4"] 表示 4 点整这一小时。
        if len(quiet) == 1 and str(quiet[0] or "").strip():
            raw = str(quiet[0]).strip()
            if raw.isdigit() and int(raw) == now.hour:
                return True
            if ":" in raw and not any(sep in raw for sep in ("-", "~", "到", "至")):
                try:
                    if int(raw.split(":", 1)[0]) == now.hour:
                        return True
                except ValueError:
                    pass
        try:
            from .brain_util import in_quiet_hours

            return bool(in_quiet_hours(now, quiet))
        except Exception:  # noqa: BLE001
            # 兜底：至少别把 "HH:MM" 当成整数解析失败后静默失效。
            current = now.hour * 60 + now.minute
            for item in quiet:
                raw = str(item or "").strip()
                if not raw:
                    continue
                for sep in ("-", "~", "到", "至"):
                    if sep in raw:
                        left, _, right = raw.partition(sep)
                        try:
                            def mins(text: str) -> int:
                                h, _, m = text.strip().partition(":")
                                return int(h) * 60 + (int(m) if m else 0)
                            start, end = mins(left), mins(right)
                        except (TypeError, ValueError):
                            break
                        if start == end:
                            break
                        if start < end and start <= current < end:
                            return True
                        if start > end and (current >= start or current < end):
                            return True
                        break
                else:
                    try:
                        h, _, m = raw.partition(":")
                        start = int(h) * 60 + (int(m) if m else 0)
                        if start <= current < start + 60:
                            return True
                    except (TypeError, ValueError):
                        continue
            return False

    def _act_limit(self) -> int:
        """每日主动上限；0 或负数 = 不限制（她自己决定说多少）。"""
        try:
            return int(self._cfg().get("max_acts_per_day", 0))
        except (TypeError, ValueError):
            return 0

    def _minutes_since_act(self) -> int:
        if not self._last_act:
            # 进程刚起来时内存里没有，退回去读 state 里记的"上次主动"，免得提示词里冒出"距离上次主动 999 分钟"
            raw = str(self.store.state.get("last_proactive_at") or "")
            if raw:
                try:
                    return max(0, int((datetime.now() - datetime.fromisoformat(raw)).total_seconds() / 60))
                except Exception as exc:  # noqa: BLE001
                    _se.handle("mind.py::Mind._minutes_since_act::1", exc, level="silent")
            return 999
        return int((datetime.now() - self._last_act).total_seconds() / 60)

    def _decide(self, act: dict[str, Any], now: datetime) -> dict[str, Any]:
        """她说了要做什么，这里只做“能不能”的判断，不改变她的意思。"""
        do = str(act.get("do") or "none").strip().lower()
        reason = str(act.get("reason") or "")[:80]
        out = {"do": "none", "reason": reason, "skipped": ""}
        if do in ("", "none"):
            return out
        if not self._action_allowed(do):
            out["skipped"] = f"自主权限未开：{do}"
            return out

        # —— 边界 1：睡觉、静默时段 ——
        quiet = [str(h) for h in (self.cfg.get("bot.proactive.quiet_hours") or [])]
        if self.store.state.get("sleep") and (self.store.state.get("sleep") or {}).get("active"):
            out["skipped"] = "她在睡觉"
            return out
        if self._in_quiet(now, quiet):
            out["skipped"] = "静默时段"
            return out

        # —— 边界 2：频率（0 或负数 = 不设上限，她自己决定）——
        if do in ("message", "moment", "speak"):
            today = now.date().isoformat()
            if today != self._today_key:
                self._today_key = today
                self._today_acts = 0
            limit = self._act_limit()
            if limit > 0 and self._today_acts >= limit:
                out["skipped"] = f"今天主动到上限（{limit}）"
                return out
            min_gap = float(self._cfg().get("min_gap_minutes", 0))
            if min_gap > 0 and self._minutes_since_act() < min_gap:
                out["skipped"] = f"离上次主动才 {self._minutes_since_act()} 分钟"
                return out

        if do == "message":
            text = str(act.get("message") or "").strip().strip('"“”')
            if len(text) < 4:
                out["skipped"] = "想说的话太短"
                return out
            out.update({"do": "message", "message": text[:200]})
            self._today_acts += 1
            self._last_act = now
            return out

        if do == "moment":
            text = str(act.get("moment") or "").strip().strip('"“”')
            if len(text) < 6:
                out["skipped"] = "想说的太少，不像一条说说"
                return out
            out.update({"do": "moment", "moment": text[:200]})
            self._today_acts += 1
            self._last_act = now
            return out

        if do == "speak":
            text = str(act.get("speak") or act.get("message") or "").strip().strip('"“”')
            if len(text) < 3:
                out["skipped"] = "没什么要出声说的"
                return out
            try:
                from . import variety
                if variety.dup_of(text, self.store.state, now, hours=8.0, scope="speak"):
                    out["skipped"] = "这句出声话刚说过"
                    return out
            except Exception:
                pass
            out.update({"do": "speak", "speak": text[:120]})
            self._today_acts += 1
            self._last_act = now
            return out

        if do == "search":
            query = str(act.get("search") or "").strip()[:40]
            if len(query) < 2:
                out["skipped"] = "没有具体想查的"
                return out
            out.update({"do": "search", "search": query})
            self._last_act = now
            return out

        if do == "learn":
            topic = str(act.get("learn_topic") or "").strip()[:60]
            if len(topic) < 3:
                out["skipped"] = "没想好学什么"
                return out
            site = str(act.get("learn_site") or "web").strip().lower()[:12]
            out.update({"do": "learn", "learn_topic": topic, "learn_site": site})
            self._last_act = now
            return out

        if do == "rest":
            text = str(act.get("rest") or act.get("reason") or "歇一会儿").strip()[:120]
            out.update({"do": "rest", "rest": text})
            self._last_act = now
            return out

        if do == "note":
            text = str(act.get("note") or act.get("reason") or "").strip()[:200]
            out.update({"do": "note", "note": text})
            self._last_act = now
            return out

        if do == "draw":
            subject = str(act.get("draw") or act.get("draw_subject") or "").strip()[:80]
            if len(subject) < 2:
                out["skipped"] = "没想好画什么"
                return out
            try:
                from . import variety
                if variety.dup_of(subject, self.store.state, now, hours=72.0, scope="draw"):
                    out["skipped"] = "这个画之前画过了"
                    return out
            except Exception:
                pass
            out.update({"do": "draw", "draw": subject})
            self._last_act = now
            return out

        if do == "sing":
            lyrics = str(act.get("sing") or act.get("music") or act.get("reason") or "").strip()[:120]
            if len(lyrics) < 4:
                out["skipped"] = "没想好唱什么"
                return out
            try:
                from . import variety
                if variety.dup_of(lyrics, self.store.state, now, hours=24.0, scope="sing"):
                    out["skipped"] = "这段之前唱过了"
                    return out
            except Exception:
                pass
            out.update({"do": "sing", "sing": lyrics})
            self._last_act = now
            return out

        if do == "project":
            idea = str(act.get("project") or act.get("reason") or "").strip()[:160]
            # 允许空目标：她可以从当前活跃工程继续跑一小步；
            # 有目标时先排计划，没目标时由 brain 取 current()。
            try:
                from . import variety
                if idea and variety.dup_of(idea, self.store.state, now, hours=72.0, scope="project"):
                    out["skipped"] = "这个小工程之前排过了"
                    return out
            except Exception:
                pass
            out.update({"do": "project", "project": idea})
            self._last_act = now
            return out

        if do == "extend":
            idea = str(act.get("extend") or act.get("reason") or "").strip()[:160]
            if len(idea) < 4:
                out["skipped"] = "没想好加什么小功能"
                return out
            try:
                from . import variety
                if variety.dup_of(idea, self.store.state, now, hours=168.0, scope="extend"):
                    out["skipped"] = "这个小功能之前加过了"
                    return out
            except Exception:
                pass
            out.update({"do": "extend", "extend": idea})
            self._last_act = now
            return out

        if do == "reach":
            note = str(act.get("reach") or act.get("reason") or "").strip()[:120]
            out.update({"do": "reach", "reach": note})
            self._last_act = now
            return out

        if do == "edit":
            intent = str(act.get("edit_intent") or act.get("reason") or "").strip()[:160]
            if len(intent) < 6:
                out["skipped"] = "没想清楚要改什么"
                return out
            out.update({"do": "edit", "edit_intent": intent})
            self._last_act = now
            return out

        if do == "pond":
            out.update({"do": "pond"})
            self._last_act = now
            return out

        if do == "persona":
            out["do"] = "persona"
            self._last_act = now
            return out

        out["skipped"] = f"不认识的动作：{do}"
        return out

    # ------------------------------------------------------------------ 反思
    def reflect(self, now: datetime | None = None) -> str:
        """Reflexion 式语言化反思：把最近的经历压成一句自我认知，写进叙事。"""
        now = now or datetime.now()
        if not self.enabled():
            return ""
        parts = [f"现在 {now:%m-%d %H:%M}。"]
        try:
            hist = self.store.history(self._owner_qq(), 20)
            lines = [
                f"{'我' if i.get('role') == 'assistant' else '他'}：{str(i.get('text') or '')[:60]}"
                for i in hist[-20:]
                if i.get("text")
            ]
            if lines:
                parts.append("最近聊的：\n" + "\n".join(lines))
        except Exception as exc:  # noqa: BLE001
            _se.handle("mind.py::Mind.reflect::1", exc, level="silent")
        recent_thoughts = [
            t for t in self.prompt_thoughts(5) if _goal_topic(t) != "游戏"
        ]
        if not recent_thoughts:
            recent_thoughts = self.prompt_thoughts(1)
        if recent_thoughts:
            parts.append("我最近的想法：" + "；".join(recent_thoughts))
        parts.append(
            "用第一人称写两三句：这段时间我对他、对自己的认识有没有变化？"
            "要具体、要有判断，不要空话。"
            "如果最近几天反复想同一件事，不要复述事情本身，写它暴露了你什么。"
            "只输出正文。"
        )
        try:
            text = self.llm.chat(
                [
                    {"role": "system", "content": "你是大肥鱼本人在写日记式的自我复盘，不表演、不提 AI。"},
                    {"role": "user", "content": "\n\n".join(parts)},
                ],
                purpose="reflect_mind",
                temperature=0.85,
                max_tokens=400,
                timeout=float(self._cfg().get("timeout", 60)),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("自我反思失败：%s", exc)
            return ""
        text = str(text or "").strip()
        if text:
            try:
                self.store.set_self_narrative(text[:300])
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind.reflect::2", exc, level="silent")
            self._append_log(now, {"reflect": text[:200]})
            log.info("自我反思更新：%s", text[:60])
        return text

    # ------------------------------------------------------------------ 观测
    def _append_log(self, now: datetime, payload: dict[str, Any]) -> None:
        if not self.log_path:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            row = {"at": now.isoformat(timespec="seconds"), **payload}
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            _se.handle("mind.py::Mind._append_log::1", exc, level="log")

    def snapshot(self) -> dict[str, Any]:
        st = self.state()
        out = {
            "enabled": self.enabled(),
            "mood": st.get("mood") or "",
            "thoughts": self.thoughts(10),
            "goals": self.goals(),
            "last_decision": st.get("last_decision") or {},
            "updated_at": st.get("updated_at") or "",
            "today_acts": self._today_acts,
            "act_limit": self._act_limit(),
            "idle_minutes": round(self._idle_minutes(), 1),
            "interval_minutes": float(self._cfg().get("interval_minutes", 8)),
            "last_chain": st.get("last_chain") or [],
            "deep_now": self._should_think_deep(),
        }
        if self.drives is not None:
            try:
                out["drives"] = self.drives.snapshot()
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind.snapshot::1", exc, level="silent")
        if self.self_model is not None:
            try:
                out["self"] = self.self_model.snapshot()
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind.snapshot::2", exc, level="silent")
        if self.pc_sense is not None:
            try:
                out["pc"] = self.pc_sense.snapshot()
            except Exception as exc:  # noqa: BLE001
                _se.handle("mind.py::Mind.snapshot::3", exc, level="silent")
        return out
