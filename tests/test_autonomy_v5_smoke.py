# -*- coding: utf-8 -*-
"""v5 根修冒烟：contact 不再变 curiosity、takeover 能发具体话、群聊不拿私聊。"""
import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.memory import Store
from deepseek_qq.life_kernel import LifeKernel
from deepseek_qq.life_agency import LifeAgency
from deepseek_qq.life_events import LifeEventLog

class Cfg:
    def get(self, dotted, default=None):
        if dotted == "bot.life_kernel":
            return {"enabled": True, "shadow": False, "context_inject": True,
                    "agency_takeover": True, "reflection_structured": True}
        if dotted == "bot.cross_chat":
            return {"enabled": True, "hours": 24, "max_threads": 8, "refresh_minutes": 0}
        return default

class LLM:
    def chat(self, messages, **kwargs):
        return "群里有人让我喊你一声——我喊了，你在吗？"

class Ev:
    def __init__(self, text, uid=10001, gid=0):
        self.text = text; self.user_id = uid; self.group_id = gid
        self.is_group = bool(gid); self.nickname = "阿明"

tmp = Path(tempfile.mkdtemp(prefix="v5-"))
store = Store(tmp)
store.state["owner_qq"] = 10001
store.state["mood"] = {"label": "平静", "valence": 0.1, "energy": 0.6}
kernel = LifeKernel(store, Cfg(), llm=LLM(), persona={"name": "大肥鱼"})
now = datetime.now()
item = kernel.agency.add("contact", "把群里那个喊人的活儿交了", why="群里有人让我喊你一声",
                         due_at=(now - timedelta(minutes=1)).isoformat(timespec="seconds"),
                         priority=0.9, uid=10001)
print("KIND", item.get("kind"), "STATUS", item.get("status"))
decision = kernel.takeover_decision({"do": "none", "skipped": ""}, now)
print("TAKEOVER", json.dumps(decision, ensure_ascii=False))
assert decision.get("do") == "message", decision
assert "喊" in decision.get("message", ""), decision

# 群聊旁听：privacy=group；私聊渲染可以看到，但群聊不能拿到私聊原文
kernel.record_message("in", Ev("群里的公开话", uid=20002, gid=999))
kernel.record_message("in", Ev("私聊里的秘密词", uid=10001))
print("EVENTS", [(e.get("type"), e.get("privacy")) for e in kernel.events.recent(5)])
group_ctx = kernel.render_reply_context(Ev("在吗", uid=20002, gid=999))
private_ctx = kernel.render_reply_context(Ev("在吗", uid=10001))
print("GROUP_HAS_PRIVATE", "私聊里的秘密词" in group_ctx)
print("PRIVATE_HAS_GROUP", "群里的公开话" in private_ctx)
assert "私聊里的秘密词" not in group_ctx
assert "私聊里的秘密词" in private_ctx
print("OK")
