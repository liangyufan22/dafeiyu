# -*- coding: utf-8 -*-
"""她在聊天里"接活"的通道：阿明说一句"你给自己加个 XX"，她真的去写。

为什么要一个 `<build>` 标签：她的回复是自然语言，没有工具调用通道。与其在代码里写
关键词规则（"加个/帮我做个/写个功能"——那就是脚本式硬编码，她不该被关键词牵着走），
不如告诉她：**你觉得这句话是要你改自己的程序，就在回话之外单独标一句任务**，
由模型自己判断。判断在模型里，落活在她手里，代码只当搬运工。

对应文献：ReAct（think→act→observe）、Voyager 的技能迭代、Reflexion 的自我修正。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

TAG_RE = re.compile(r"<\s*build\s*>(.*?)(?:<\s*/\s*build\s*>|$)", re.S | re.I)

# 给主人的旁注：只在他私聊时注入，群里不掺这个
HINT = (
    "\n【改自己的通道】如果阿明是在让你改自己的程序/加新功能（不是让你嘴上答应），"
    "回话之外单独另起一行写：<build>一句话说清要做什么</build>，系统会真的派你去写代码"
    "（有备份、测试、自动重启）。这种情况下正文就自然回一句'行，我去改'之类的，"
    "别解释技术细节，也别说自己做不到。他只是在聊天、没让你改代码时，绝对不要写这个标签。"
)


def extract(text: str) -> tuple[str, str]:
    """把 <build> 任务抠出来，返回（干净正文, 任务）。没标签就原样返回。"""
    raw = str(text or "")
    match = TAG_RE.search(raw)
    if not match:
        return raw, ""
    intent = " ".join(str(match.group(1) or "").split())[:300]
    clean = TAG_RE.sub("", raw)
    clean = re.sub(r"[ \t]+\n", "\n", clean)
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    return clean, intent


def strip(text: str) -> str:
    """只清标签不取任务（发送前的保底，任何路径都不该把标签发到 QQ）。"""
    return extract(text)[0] if "<" in str(text) else str(text)


class BuildGate:
    """频率闸：她不能因为一句玩笑把整台机器写崩，也不能一天重启十次。"""

    def __init__(self, cfg: Any, store: Any):
        self.cfg = cfg
        self.store = store

    def _conf(self) -> dict[str, Any]:
        return self.cfg.get("bot.self_build", {}) or {}

    def _times(self) -> list[str]:
        return list(self.store.state.get("self_build_times") or [])

    def allow(self, now: datetime | None = None, is_owner: bool = True) -> tuple[bool, str]:
        conf = self._conf()
        if not bool(conf.get("enabled", True)):
            return False, "自己接活的功能关着"
        if not is_owner:
            return False, "只有阿明能让她改自己"
        now = now or datetime.now()
        # 0 或负数 = 不限（用户要求解除限制）
        per_hour = int(conf.get("max_per_hour", 2))
        per_day = int(conf.get("max_per_day", 6))
        day = now.strftime("%Y-%m-%d")
        times = [t for t in self._times() if isinstance(t, str)]
        today = [t for t in times if t.startswith(day)]
        if per_day > 0 and len(today) >= per_day:
            return False, f"今天已经自己动手 {len(today)} 次了，先歇歇"
        recent = 0
        for stamp in today:
            try:
                when = datetime.fromisoformat(stamp)
            except ValueError:
                continue
            if (now - when).total_seconds() < 3600:
                recent += 1
        if per_hour > 0 and recent >= per_hour:
            return False, f"这一小时已经动手 {recent} 次了，等会儿再说"
        return True, ""

    def note(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        times = self._times()
        times.append(now.isoformat(timespec="seconds"))
        self.store.state["self_build_times"] = times[-40:]
        self.store.bump("self_build", now)


def clean_intent(intent: str) -> str:
    """任务描述做一点清洗：去掉引号和多余空行，太长截断。"""
    text = " ".join(str(intent or "").split())
    text = text.strip(" \t\"'“”「」")
    return text[:300]


# --------------------------------------------------------------------------- 进度
# 进度按"她干到哪一步"算，不按步数：步数上限是 200，除以 200 出来的百分比是假的。
PHASES = (
    ("在翻代码", 8),
    ("在动手写", 45),
    ("在跑测试", 76),
    ("在检查有没有接错线", 90),
    ("等新代码上线", 97),
)
PHASE_OF_ACTION = {
    "": 0, "list": 0, "read": 0,
    "write": 1,
    "test": 2,
    "smoke": 3,
    "restart": 4, "done": 4,
}


class BuildProgress:
    """她改自己时的进度条：面板实时看，也用来决定"该不该跟他说一句"。"""

    def __init__(self, store: Any):
        self.store = store

    def _s(self) -> dict[str, Any]:
        return self.store.state.setdefault("self_build_progress", {})

    def begin(self, intent: str, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now()
        state = {
            "active": True,
            "intent": clean_intent(intent),
            "phase": PHASES[0][0],
            "percent": 3,
            "step": 0,
            "thought": "",
            "files": [],
            "started_at": now.isoformat(timespec="seconds"),
            "updated_at": now.isoformat(timespec="seconds"),
            "finished_at": "",
            "summary": "",
            "ok": None,
            "told_mid": False,
            "told_trouble": False,
        }
        self.store.state["self_build_progress"] = state
        return state

    def update(
        self,
        action: str = "",
        step: int = 0,
        thought: str = "",
        changed: list[str] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """只往前走，不往回跳（否则进度条会抖）。"""
        now = now or datetime.now()
        state = self._s()
        if not state.get("active"):
            return state
        index = PHASE_OF_ACTION.get(str(action or "").lower(), 0)
        phase, base = PHASES[min(index, len(PHASES) - 1)]
        percent = max(int(state.get("percent") or 0), base)
        state.update({
            "phase": phase,
            "percent": min(99, percent) if not state.get("finished_at") else percent,
            "step": int(step or state.get("step") or 0),
            "thought": str(thought or "")[:80],
            "files": list(changed or state.get("files") or [])[-8:],
            "updated_at": now.isoformat(timespec="seconds"),
        })
        return state

    def end(
        self,
        ok: bool = True,
        summary: str = "",
        now: datetime | None = None,
        files: list[str] | None = None,
    ) -> dict[str, Any]:
        now = now or datetime.now()
        state = self._s()
        state.update({
            "active": False,
            "percent": 100 if ok else int(state.get("percent") or 0),
            "phase": "弄好了" if ok else "卡住了",
            "ok": bool(ok),
            "summary": str(summary or "")[:200],
            "files": list(files or state.get("files") or [])[-8:],
            "finished_at": now.isoformat(timespec="seconds"),
            "updated_at": now.isoformat(timespec="seconds"),
        })
        return state

    def dismiss(self) -> dict[str, Any]:
        """面板上的「知道了」：清掉上次那条，进度条收起来。

        以前失败一次就永远挂着"上次卡住了 45%"，看着像她一直卡着。
        """
        self.store.state["self_build_progress"] = {}
        return {"active": False}

    def snapshot(self) -> dict[str, Any]:
        state = dict(self._s())
        if not state:
            return {"active": False}
        try:
            started = datetime.fromisoformat(str(state.get("started_at") or ""))
            state["elapsed"] = int((datetime.now() - started).total_seconds())
        except (ValueError, TypeError):
            state["elapsed"] = 0
        state["bar"] = text_bar(int(state.get("percent") or 0))
        return state

    @staticmethod
    def bar(percent: int) -> str:
        return text_bar(percent)


def text_bar(percent: int, width: int = 8) -> str:
    """给她发消息时用的小进度条，别太长，一条微信里看得出来就行。"""
    try:
        value = max(0, min(100, int(percent)))
    except (TypeError, ValueError):
        value = 0
    filled = int(round(value / 100 * width))
    return "▰" * filled + "▱" * (width - filled) + f" {value}%"

