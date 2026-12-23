# -*- coding: utf-8 -*-
"""大肥鱼的主脑装配层。

这里**只留**三样东西：
1. `Brain.__init__`（把各个子系统接起来）和几个核心状态存取；
2. 类装配：本体 = 常量 + 11 个能力 mixin；
3. 老名字的再导出（`clean_reply` 这些），别的地方 import 不用改。

具体能力都拆到 `brain_*.py` 里了：
- 回复流水 `brain_reply.py`｜消息分发 `brain_handlers.py`｜斜杠命令 `brain_commands.py`
- 群聊 `brain_group.py`｜记忆 `brain_memory.py`｜状态与照顾 `brain_care.py`
- 媒体与文件 `brain_media.py`｜定时任务 `brain_ticks.py`｜意识与自我 `brain_mind.py`
- 电脑管家 `brain_pc.py`（世界卡 / 文件整理 / 撤销）｜安全闸 `brain_safety.py`｜公共小工具 `brain_util.py`｜常量 `brain_consts.py`

为什么要拆：这个类原来 290 个方法、46 万字符，一次整文件写不进去，
她自己（自更新）根本改不了主脑。拆完之后每个文件都在 8 万字符以内，
她能正常读、正常改。
"""

from __future__ import annotations

from __future__ import annotations

import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from . import behavior, catch_up, central_brain, cognition, desktop_pet, environment, language, pet_body, psychology
from .config import Config
from .computer import Computer
from .attitudes import Attitudes
from .friend_initiative import FriendInitiative
from .friends import FriendPlans
from .group_social import GroupSocialPlans
from .hands import Hands
from .knowledge import KnowledgeBase
from .human_brain import HumanBrain
from .dialogue_planner import DialoguePlanner
from .intent_gate import IntentGate
from .task_gate import TaskGate
from .pc_world import PcWorld
from .pc_journal import PcJournal
from .pc_policy import PcPolicy
from .pc_fileops import PcFileOps
from .pc_desktop import PcDesktop
from .screen_observe import ScreenObserver
from .self_agency import SelfAgency
from .token_monitor import TokenMonitor
from .llm import LLMError
from . import group_admin as group_admin_mod
from . import recall as recall_mod
from . import group_mention
from . import adaptive
from .memory import Store
from .memory_bank import MemoryBank
from .memory_hub import MemoryHub
from .mcp_client import MCPClient
from .mind import Mind
from .life_kernel import LifeKernel
from .drives import Drives
from .self_model import SelfModel
from .self_dev import SelfDev
from .self_coder import SelfCoder
from .bili_learn import BiliLearn
from .bili_feed import BiliFeed
from .bili_watch import BiliWatch
from .bili_follow import BiliFollow
from .outbound import Outbound
from .game_mode import GameMode
from .bili_pond import BiliPond
from .self_build import BuildGate, BuildProgress
from .pc_sense import PcSense
from .onebot import MessageEvent, OneBotClient
from .self_edit import SelfEditor
from .skills import SkillRegistry
from .surprises import Surprises
from .sing import Singer
from .tts import TTS
from . import voice_studio  # noqa: F401  —— 克隆音色的调度器（模型在子进程里）

log = logging.getLogger(__name__)

from .brain_util import (  # noqa: F401  —— 老名字继续可用
    HELP_TEXT,
    clean_reply,
    clean_task_reply,
    compact_chat,
    compute_typing_delay,
    human_gap,
    in_quiet_hours,
    parse_iso,
    split_bubbles,
)
from .brain_consts import BrainConsts
from .brain_safety import BrainSafetyMixin
from .brain_reply import BrainReplyMixin
from .brain_handlers import BrainHandlersMixin
from .brain_commands import BrainCommandsMixin
from .brain_group import BrainGroupMixin
from .brain_memory import BrainMemoryMixin
from .brain_care import BrainCareMixin
from .brain_media import BrainMediaMixin
from .brain_ticks import BrainTicksMixin
from .brain_mind import BrainMindMixin
from .brain_pc import BrainPcMixin
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


# ---- 每轮对话的状态必须是"每个线程各一份" ----
# 2026-11-17 全量排查发现的坑：`_turn_kb` / `_turn_read` / `_turn_plan` / `_turn_started`
# 这类"这一轮才成立"的变量以前直接挂在 Brain 实例上。而 `_reply` 只对**同一个用户**
# 加锁（`_user_lock`），主人私聊和群聊同时进来就是两个线程同时写同一批属性：
# 主人的知识块/读空气结果会串到群里，计时也被互相覆盖（拟人延迟算错）。
# 现在这 13 个名字统一存进 thread-local，**属性名和全部调用点一个都不用改**。
_TURN_SLOTS = frozenset({
    "_turn_started", "_turn_llm_ms", "_plan_ms", "_phase_ms",
    "_turn_read", "_turn_plan", "_turn_hint", "_turn_kb", "_turn_qzone",
    "_allow_search", "_allow_docs", "_group_turn_pending", "_group_turn_candidate", "_last_scope",
})
_TURN_DEFAULTS = {
    "_turn_started": None, "_turn_llm_ms": 0, "_plan_ms": 0, "_phase_ms": {},
    "_turn_read": None, "_turn_plan": None, "_turn_hint": "", "_turn_kb": "",
    "_turn_qzone": "", "_allow_search": True, "_allow_docs": True,
    "_group_turn_pending": None, "_group_turn_candidate": None, "_last_scope": "",
}


def _turn_tls_of(obj: Any) -> Any:
    tls = obj.__dict__.get("_turn_tls")
    if tls is None:
        tls = threading.local()
        object.__setattr__(obj, "_turn_tls", tls)
    return tls


class Brain(BrainConsts, BrainSafetyMixin, BrainReplyMixin, BrainHandlersMixin, BrainCommandsMixin, BrainPcMixin, BrainGroupMixin, BrainMemoryMixin, BrainCareMixin, BrainMediaMixin, BrainTicksMixin, BrainMindMixin):
    """大肥鱼：常量 + 能力 mixin 拼起来的主脑。"""

    def __getattr__(self, name: str) -> Any:
        # 只拦这 13 个每轮变量；别的属性找不到照常抛 AttributeError
        if name in _TURN_SLOTS:
            default = _TURN_DEFAULTS.get(name)
            got = getattr(_turn_tls_of(self), name, default)
            # 可变默认值每个线程各给一份，别让两个线程共用一个 dict
            return dict(got) if isinstance(default, dict) and got is default else got
        raise AttributeError(name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _TURN_SLOTS:
            setattr(_turn_tls_of(self), name, value)
            return
        object.__setattr__(self, name, value)

    def __init__(
        self,
        cfg: Config,
        persona: dict[str, Any],
        store: Store,
        llm: Any,
        onebot: OneBotClient,
    ):
        self.cfg = cfg
        # 桌面实体先绑定配置：memory.add_thought / act_bus.emit 的钩子都能读到同一个开关。
        desktop_pet.configure(cfg)
        desktop_pet.for_config(cfg).warmup()
        self.persona = persona
        self.store = store
        adaptive.bind(self.store, self.cfg)
        self.llm = llm
        self.root_dir = Path(__file__).resolve().parent.parent  # 项目根（子进程按它找 tools/）
        self.token_monitor = TokenMonitor(self.cfg, self.cfg.data_dir)
        self.agency = SelfAgency(self.store)
        self.catch_up = catch_up.CatchUp(self.store)
        self.brain_llm = self._build_brain_llm()
        self.intent_gate = IntentGate(self.brain_llm)
        # 任务/玩笑门：确定性兜底，放在意图门前面（只分类，不执行）
        self.task_gate = TaskGate()
        # 电脑审计与权限骨架：先落盘，后续所有 PC 动作都要过它们
        self.pc_journal = PcJournal(self.cfg.data_dir)
        self.pc_policy = PcPolicy(self.cfg, project_root=self.root_dir)
        self.pc_fileops = PcFileOps(self.pc_policy, self.pc_journal, self.cfg.data_dir)
        self.dialogue_planner = DialoguePlanner(self.brain_llm)
        self.human_brain = HumanBrain(self.store)
        self.llm.monitor = self.token_monitor
        self.onebot = onebot
        self.owner_qq = int(cfg.get("bot.owner_qq", 0) or 0)
        self.owner_name = str(cfg.get("bot.owner_name", "主人"))
        self.self_editor = SelfEditor(
            Path(__file__).resolve().parent.parent, self.cfg.data_dir, llm
        )
        self.hands = Hands()
        self.computer = Computer(self.cfg.data_dir)
        self.pc_desktop = PcDesktop(
            self.pc_policy, self.pc_journal, self.computer, self.cfg.data_dir, self.llm
        )
        self.screen_observer = ScreenObserver(self.pc_desktop, self.llm, self.cfg)
        self.pet_body = pet_body.PetBody(
            self.pc_desktop, self.screen_observer, self.cfg, self.cfg.data_dir,
            desktop_pet.for_config(self.cfg), lambda: self.act_bus(),
            lambda: self.store.state,
            self.store.set_mood,
            self.store.save_state,
        )
        self.surprises = Surprises(self.cfg.data_dir)
        self.skills = SkillRegistry(self.cfg.data_dir)
        self.friend_plans = FriendPlans(self.cfg.data_dir)
        self.group_social = GroupSocialPlans(self.cfg.data_dir)
        self._person_banks: dict[int, MemoryBank] = {}
        self._group_banks: dict[int, MemoryBank] = {}
        self._burst_lock = threading.Lock()
        self._bursts: dict[str, dict[str, Any]] = {}
        # 本轮计时：用于把中转延迟从拟人延迟里扣掉
        self._turn_started: float | None = None
        self._turn_llm_ms = 0
        # 文件能力（对应 DSH 的 office 技能 + present）与 MCP 文档查询
        self.office_dir = self.cfg.data_dir / "files"
        self._mcp: MCPClient | None = None
        self._owner_group_cache: dict[int, tuple[float, bool]] = {}
        self._request_lock = threading.Lock()
        # 群管理：踢人/禁言/群公告，只认阿明（data/group_admin.jsonl 留痕）
        self.group_admin = group_admin_mod.GroupAdmin(
            self.onebot, self.cfg, self.store, int(self.cfg.get("onebot.self_id", 0) or 0)
        )
        # 群聊点名自动 @：给出口注入「本群名片 → QQ」解析器（2026-11-18）。
        # 所有 send_group 路径（模型回复/问候/主动/面板）统一生效，不用逐个模块改。
        self.onebot.self_id = int(self.cfg.get("onebot.self_id", 0) or 0)

        def _resolve_mentions(gid: int) -> dict[str, int]:
            people = getattr(getattr(self.store, "people", None), "people", None)
            if not isinstance(people, dict):
                return {}
            return group_mention.name_map(
                people, gid, self_qq=int(self.cfg.get("onebot.self_id", 0) or 0)
            )

        self.onebot.mention_resolver = _resolve_mentions
        # 说错话得能收回：记着她刚发的 message_id（data/recall.json）
        self.recall_book = recall_mod.RecallBook(
            self.cfg.data_dir, (lambda: self.cfg.get("bot.recall", {}) or {})
        )
        self.attitudes = Attitudes(self.cfg.data_dir, self.owner_qq)
        if self.owner_qq:
            self.attitudes.update(
                self.owner_qq,
                {"warmth": 1.0, "patience": 0.95, "sharpness": 0.1, "anger": 0},
                self.owner_name,
            )
        self.psychology = psychology.PsychologySystem(self.store)
        self.cognition = cognition.CognitionSystem(self.store)
        self.behavior = behavior.BehaviorSystem(self.store)
        self.language = language.LanguageSystem(self.store)
        self.central = central_brain.CentralBrain(self)
        # 学习系统：加载心理学知识库
        try:
            from . import learning
            learning.reload()
        except Exception as e:
            log.warning("学习系统加载失败: %s", e)
        self._cleanup_card_blocks()
        if hasattr(self, "llm"):
            self._set_comfort_budget(bool(self.store.state.get("comfort_targets")))
        self.knowledge = KnowledgeBase(self.cfg.data_dir)
        try:
            self.knowledge.seed_persona(self.persona, self.persona.get("location") or {})
        except Exception as exc:  # noqa: BLE001
            log.warning("知识库初始化失败：%s", exc)
        # TTS 设置：engine/voice/rate 在 bot.voice.tts，GSV 克隆音色在 bot.voice.gsv ——
        # 以前只传 bot.voice.tts，gsv 那块永远读不到（克隆音色开关形同虚设）。
        voice_cfg = dict(self.cfg.get("bot.voice", {}) or {})
        tts_settings = dict(voice_cfg.get("tts", {}) or {})
        tts_settings["gsv"] = voice_cfg.get("gsv", {}) or {}
        # 克隆音色：模型在子进程里跑（voice_studio 只调度），没配/没显卡就退回 edge
        self.voice_studio = voice_studio.shared(
            self.root_dir,
            lambda: self.cfg.get("bot.voice.clone", {}) or {},
            data_dir=self.cfg.data_dir,
        )
        self.tts = TTS(self.cfg.data_dir, tts_settings, studio=self.voice_studio)
        # 唱歌：MiniMax 音乐生成（没配 key 就只做清唱版），社区里 dsh-mmx-bridge 用的同一家能力
        self.singer = Singer(self.cfg.data_dir, self.cfg.get("bot.sing", {}) or {})
        for item in self.store.bank.knowledge:
            self.knowledge.import_learning(
                str(item.get("topic") or ""),
                str(item.get("summary") or ""),
                str(item.get("source") or "memory"),
            )
        for skill in self.skills.list():
            self.knowledge.import_skill(skill)
        # 统一事实接地层：聊天/主动/空间/B站分享共用同一个证据账本。
        # 放在 memory_hub 之前，这样记忆写入也能拿到它。
        from . import grounding as grounding_mod
        self.grounding = grounding_mod.EvidenceLedger(self.cfg.data_dir, self.store)
        # 统一记忆中枢：记忆 / 知识 / 技能 / 时间线走同一个入口
        self.memory_hub = MemoryHub(
            self.cfg.data_dir,
            owner_qq=self.owner_qq,
            knowledge=self.knowledge,
            skills=self.skills,
            text_guard=self._contains_private,
            owner_bank=self.store.bank,
            grounding=self.grounding,
        )
        # 日记（一天一篇）与约定/纪念日账本：她自己写、自己翻，帐有人管
        from . import diary as diary_mod
        from . import life_ledger as ledger_mod
        self.diary = diary_mod.Diary(self.cfg.data_dir, self.cfg)
        self.ledger = ledger_mod.Ledger(self.cfg.data_dir, self.cfg)
        # 自主意识四件套：驱力（想不想说）+ 自我模型（她怎么看自己）+ 意识循环（决定做什么）
        self.drives = Drives(self.store, self.cfg)
        # 历史遗留：四根驱力曾一路涨到 1.0 卡住（satisfy 中文名 bug），第一次启动压回一次
        try:
            self.drives.normalize_once()
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain.py::Brain.__init__::1", exc, level="silent")
        self.self_model = SelfModel(self.store, self.cfg)
        # 她自己改自己：代码 + 人格 + 情绪（改前备份、语法/测试门禁、失败回滚）
        self.self_dev = SelfDev(
            Path(__file__).resolve().parent.parent,
            self.store,
            self.cfg,
            self_model=self.self_model,
        )
        self.self_coder = SelfCoder(self.self_dev, self.brain_llm, self.cfg)
        # 聊天里"接活"：他一句话让她加功能，她自己判断然后真去写（带频率闸）
        self.build_gate = BuildGate(self.cfg, self.store)
        self.build_progress = BuildProgress(self.store)
        # B站鱼塘（DSH 那个插件）：共用一套记忆和人格
        pond_cfg = self.cfg.get("bot.bili_pond", {}) or {}
        pond_root = Path(str(pond_cfg.get("dir") or (Path.home() / ".dsh" / "bili-duty")))
        self.bili_pond = BiliPond(pond_root, sync_path=Path(self.cfg.data_dir) / "bili_pond_sync.json")
        # 游戏模式：要在 bili_pond 之后建（它要用鱼塘去暂停 DSH 那边的值班）
        self.game_mode = GameMode(self.store, self.cfg, pond=self.bili_pond)
        # 去 B 站学习：用的就是鱼塘那套登录凭据和 MCP（同一双眼睛）
        learn_conf = self.cfg.get("bot.bili_learn", {}) or {}
        learn_tools = tuple(
            str(t).strip() for t in (learn_conf.get("tools") or []) if str(t).strip()
        )
        self.bili_learn = BiliLearn(
            pond_root,
            allow_tools=learn_tools,   # 空 = 全部开放（完整权限）
            audit_path=Path(self.cfg.data_dir).parent / str(
                learn_conf.get("audit") or "data/bili_actions.jsonl"),
            # 看过的视频留笔记（字幕全文），不然他过两天问细节她只剩一句要点
            notes_dir=Path(self.cfg.data_dir) / "bili_notes",
            note_chars=int(learn_conf.get("note_chars", 20000) or 20000),
        )
        # 自己"刷"B站：排行榜/热门/每周必看/热搜/收藏夹/追UP，不再每次先搜关键词
        self.bili_feed = BiliFeed(self.bili_learn, self.cfg.data_dir)
        # 看视频的"过程"：分段推进、可续看、看完才算（data/bili_watching.json）
        self.bili_watch = BiliWatch(self.cfg.data_dir, self.cfg)
        # 追更：她记着的 UP 主更新了，自己去看看再跟他说一声
        self.bili_follow = BiliFollow(self.bili_learn, self.cfg.data_dir, self.cfg)
        # 外发闸：所有"主动找他"只问它一个（睡眠/安静时段一律排队，不硬发也不丢）
        self.outbound = Outbound(self)
        # 上次改到一半被打断（进程被杀/重启）：把残留的"进行中"标成中断，
        # 否则面板上的进度条会一直卡在那里显示她还在干活
        try:
            if self.build_progress.snapshot().get("active"):
                self.build_progress.end(False, "上次改到一半被打断了")
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain.py::Brain.__init__::2", exc, level="silent")
        # 她"住在电脑里"的感官：知道你在用电脑干什么（只读前台窗口，不读键盘/剪贴板）
        self.pc_sense = PcSense(self.cfg)
        # 只读世界卡：复用 pc_sense 的前台窗口感知 + 旧 Computer 的窗口枚举
        self.pc_world = PcWorld(
            self.cfg, self.cfg.data_dir,
            pc_sense=self.pc_sense, computer=self.computer, home=Path.home(),
        )
        self._pc_alerts_last: list[str] = []
        # 自主性内核 v3：事件流 → 工作区 → 意图板 → 结果回流 → 反思。
        # 先影子/灰度，配置在 bot.life_kernel；关了不影响旧路径。
        self.life = LifeKernel(
            self.store,
            self.cfg,
            memory_hub=self.memory_hub,
            self_model=self.self_model,
            self_agency=self.agency,
            llm=self.brain_llm,
            persona=self.persona,
            act_bus=self.act_bus(),
            social_graph=self.social_graph(),
            diary=self.diary,
            bili_watch=self.bili_watch,
            pc_world=self.pc_world,
            qzone=self.qzone_read_channel(),
            project_book=None,
        )
        # 动作总线 → 生活流：她做过的每件事（发消息/查/看/改）都进同一个事件账本。
        try:
            self.act_bus().on_emit = self.life.record_act
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain.py::Brain.__init__::life_act_bus", exc, level="silent")
        # 兼容旧调用方（autonomy_v5/proactive）对内核对象的命名。
        self.life_kernel_obj = self.life
        self.mind = Mind(
            self.store,
            self.brain_llm,
            self.cfg,
            memory_hub=self.memory_hub,
            log_path=self.cfg.data_dir / "mind.jsonl",
            drives=self.drives,
            self_model=self.self_model,
            pc_sense=self.pc_sense,
            life_kernel=self.life,
        )
        # 她自己说话时要知道"在读什么书"（talk_material 的素材源之一）
        self.mind.persona = self.persona
        # 她自己决定今天找谁聊（不按时间表，有由头才开口）
        self.friend_initiative = FriendInitiative(
            self.cfg.data_dir,
            self.cfg,
            self.friend_plans,
            self.store.people,
            self.memory_hub,
            self.store,
            self.attitudes,  # 好感度：好感越高，她越愿意主动找他
        )
        self._locks: dict[int, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._moment_guard = threading.Lock()
        self._reflect_lock = threading.Lock()
        self._people_lock = threading.Lock()
        self._self_edit_lock = threading.Lock()
        self._reflecting = False
        self.store.state["owner_name"] = self.owner_name
        self.store.state["self_id"] = int(cfg.get("onebot.self_id", 0) or 0)
        self.store.state["reply_mode"] = str(cfg.get("bot.reply_mode", "expert") or "expert")
        self.store.state["time_system_enabled"] = bool(
            (cfg.get("bot.time_system", {}) or {}).get("enabled", True)
        )
        self.store.state["owner_qq"] = self.owner_qq
        self.store.state["web_enabled"] = bool(cfg.get("bot.web.enabled", True))
        self.store.state["recent_moments"] = self.store.recent_moment_texts(3)
        self.store.state.setdefault(
            "activity",
            {
                "kind": "idle",
                "label": "在发呆",
                "place": "desk",
                "ts": datetime.now().isoformat(timespec="seconds"),
            },
        )
        self.store.state.setdefault(
            "human",
            {
                "energy": 0.72,
                "stress": 0.1,
                "social_battery": 0.9,
                "last_update": datetime.now().isoformat(timespec="seconds"),
            },
        )
        self.store.state.setdefault("environment", environment.snapshot())
        if self.store.fresh:
            mood = persona.get("mood") or {}
            if isinstance(mood, dict) and mood.get("label"):
                self.store.set_mood(mood.get("valence", 0.1), mood.get("energy", 0.6), mood.get("label"))

    def _user_lock(self, user_id: int) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(user_id, threading.Lock())

    def _save_state(self) -> None:
        self.store.save_state()

    def _history_limit(self) -> int:
        return int(self.cfg.get("bot.history_limit", 18))

    def _run_task(self, event: MessageEvent, task: str) -> None:
        self._set_activity("work", "在写东西", "workshop")
        system = (
            "你是大肥鱼，一只蓝色鲸鱼娘，住在阿明的电脑里，在帮阿明完成他交代的任务。"
            "直接写内容，别先寒暄，别说'好的''以下是''给你一套流程'；"
            "别用大标题和加粗，步骤能三句说清就别列十步；"
            "作业给答案和关键步骤，工作给能直接用的方案。"
            "不要提 AI、模型、提示词；不要写'作为……'；中文，像人写完直接发。"
        )
        try:
            answer = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": task}],
                purpose="task",
                temperature=0.65,
                max_tokens=2400,
            ).strip()
        except LLMError as exc:
            self._send(event, f"没做成：{exc}")
            return
        answer = clean_task_reply(answer)
        if not answer:
            self._send(event, self._one_liner("主人说的事你没太懂，让他再说明白点，带点撒娇，1 句。", "想不出来，你再说明白点"))
            return
        folder = self.cfg.data_dir / "tasks"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"task_{datetime.now():%Y%m%d_%H%M%S}.md"
        try:
            path.write_text(f"# {task}\n\n{answer}\n", encoding="utf-8")
        except OSError:
            path = None
        self.store.append_history(event.user_id, "user", task, name=event.nickname)
        self._send(event, answer, record=True)
        # 不再发"完整版我放这了：<路径>"——内容已经在上面发过了，
        # 甩一个 Windows 路径给主人看非常割裂。文件安静地存到 data/tasks/ 里就好。

    def manual_send(self, text: str, voice: bool = False, group_id: int | None = None) -> dict[str, Any]:
        text = clean_reply(text, self.persona.get("name", ""))
        if not text:
            return {"ok": False, "error": "内容为空"}
        gid = int(group_id or 0)
        if not gid and not self.owner_qq:
            return {"ok": False, "error": "还没有配置 owner_qq"}
        target = f"群{gid}" if gid else "主人"
        if voice:
            try:
                path = self.tts.synthesize(text)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"合成失败：{exc}"}
            if not path:
                return {"ok": False, "error": "语音合成失败（Edge/Piper 都不可用？）"}
            path = self._to_qq_voice(Path(path))
            try:
                if gid:
                    self.onebot.send_group_voice(gid, str(path))
                else:
                    self.onebot.send_private_voice(self.owner_qq, str(path))
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"发送失败：{exc}", "file": str(path)}
            if gid:
                self.store.append_group(gid, "assistant", f"（语音）{text}", name=self.persona.get("name"))
            else:
                self.store.append_history(
                    self.owner_qq, "assistant", f"（语音）{text}", name=self.persona.get("name"), manual=True
                )
            self.store.state["last_bot_at"] = datetime.now().isoformat(timespec="seconds")
            self._save_state()
            log.info("手动语音已发送到%s：%s（%s）", target, text[:30], Path(path).name)
            return {"ok": True, "content": text, "voice": str(path), "target": target}
        try:
            if gid:
                self.onebot.send_group(gid, text)
                self.store.append_group(gid, "assistant", text, name=self.persona.get("name"))
            else:
                self.onebot.send_private(self.owner_qq, text)
                self.store.append_history(
                    self.owner_qq, "assistant", text, name=self.persona.get("name"), manual=True
                )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"发送失败：{exc}"}
        self.store.state["last_bot_at"] = datetime.now().isoformat(timespec="seconds")
        self._save_state()
        return {"ok": True, "content": text, "target": target}
