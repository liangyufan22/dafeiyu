# -*- coding: utf-8 -*-
"""v6 最大自主权限：权限表、Mind 闸门、内核多动作接管。"""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import autonomy_v6
from deepseek_qq.life_kernel import LifeKernel
from deepseek_qq.mind import Mind
from deepseek_qq.memory import Store


class Cfg:
    def __init__(self, mode="max", permissions=None):
        self.mode = mode
        self.permissions = permissions or {}

    def get(self, dotted, default=None):
        if dotted == "bot.autonomy_v5":
            return {"enabled": True, "mode": self.mode, "context_inject": True,
                    "capability_prompt": True}
        if dotted == "bot.life_kernel":
            return {"enabled": True, "shadow": False, "context_inject": True,
                    "agency_takeover": True, "reflection_structured": True}
        if dotted == "bot.life_kernel.permissions":
            return self.permissions
        if dotted == "bot.cross_chat":
            return {"enabled": True, "hours": 24, "max_threads": 8, "refresh_minutes": 0}
        if dotted == "bot.proactive":
            return {"quiet_hours": []}
        return default

    def set(self, key, value):
        pass

    def save(self):
        pass


def check(label, cond, extra=""):
    if not cond:
        raise AssertionError(f"{label} {extra}")
    print(f"[ok] {label}")


def main():
    cfg = Cfg("max")
    perms = autonomy_v6.permissions(cfg)
    check("max 放开 moment", perms["moment"] is True, perms)
    check("max 放开 self_edit", perms["self_edit"] is True, perms)
    check("max 仍禁键鼠", perms["mouse"] is False and perms["keyboard"] is False, perms)
    check("max 仍禁自动玩", perms["game"] is False, perms)
    check("do=edit 映射 self_edit", autonomy_v6.can(perms, "edit") is True)
    check("do=note 映射 life", autonomy_v6.can(perms, "note") is True)
    check("do=pond 映射 bilibili", autonomy_v6.can(perms, "pond") is True)
    check("do=draw 映射 image", autonomy_v6.can(perms, "draw") is True)
    check("do=extend 映射自扩展", autonomy_v6.can(perms, "extend") is True)
    check("do=reach 映射社交", autonomy_v6.can(perms, "reach") is True)

    safe = autonomy_v6.permissions(Cfg("safe"))
    check("safe 关掉自修改", safe["self_edit"] is False, safe)
    check("safe 关掉说说", safe["moment"] is False, safe)
    check("safe 仍可回话", safe["message"] is True, safe)

    class K:
        permissions = {"message": True, "self_edit": False, "moment": False,
                       "search": True, "learn": True, "life": True,
                       "bilibili": True, "project": True, "image": True,
                       "music": True, "social_chat": True, "group_social": True,
                       "pc_read": True, "pc_action": False, "game": False,
                       "mouse": False, "keyboard": False, "self_extension": False}
    m = Mind(Store(Path(tempfile.mkdtemp(prefix="v6m-"))), None, Cfg("max"), life_kernel=K())
    check("Mind 拦住未开的自修改", m._action_allowed("edit") is False)
    check("Mind 放行回话", m._action_allowed("message") is True)
    check("Mind 拦住未开的说说", m._action_allowed("moment") is False)

    class KMax:
        permissions = dict(perms)
    mm = Mind(Store(Path(tempfile.mkdtemp(prefix="v6max-"))), None, Cfg("max"), life_kernel=KMax())
    for action, payload in (
        ("draw", {"do": "draw", "draw": "雨天的蓝色鲸鱼娘"}),
        ("extend", {"do": "extend", "extend": "一个会报时的小功能"}),
        ("reach", {"do": "reach", "reach": "找个朋友聊两句"}),
    ):
        got = mm._decide(payload, datetime.now())
        check(f"Mind 放行 {action}", got.get("do") == action, got)

    # v7：同一个画画主题不能无限复读
    from deepseek_qq import variety
    draw_payload = {"do": "draw", "draw": "雨天的蓝色鲸鱼娘"}
    variety.note(draw_payload["draw"], mm.store.state, datetime.now(), scope="draw", kind="draw")
    again = mm._decide(draw_payload, datetime.now())
    check("重复画画主题被拦", again.get("do") == "none" and "画过" in str(again.get("skipped")), again)

    table = autonomy_v6.capability_table(cfg)
    check("能力表含自修改", "自修改/自扩展" in table, table)
    check("能力表含硬边界说明", "群管理" in table, table)

    tmp = Path(tempfile.mkdtemp(prefix="v6-"))
    store = Store(tmp)
    store.state["owner_qq"] = 10001
    kernel = LifeKernel(store, cfg, llm=None, persona={"name": "大肥鱼"})
    check("内核模式 max", kernel.status().get("mode") == "max", kernel.status())
    check("内核权限已落盘", kernel.permissions.get("self_edit") is True)

    now = datetime.now()
    learn = kernel.agency.add("learn", "把 Python 异步再学扎实一点",
                             why="一直想弄明白", source_event="test:v6",
                             due_at=now.isoformat(timespec="seconds"), priority=0.8)
    decision = kernel.takeover_decision({"do": "none", "skipped": ""}, now)
    check("学习意图走真学习", decision.get("do") == "learn", decision)
    check("学习意图带话题", "异步" in str(decision.get("learn_topic") or ""), decision)

    life = kernel.agency.add("life", "今天想把这段时间记下来",
                             why="值得留一笔", source_event="test:v6",
                             due_at=now.isoformat(timespec="seconds"), priority=0.7)
    kernel.data["last_selected"] = life["id"]
    decision2 = kernel.takeover_decision({"do": "none", "skipped": ""}, now)
    check("生活意图走记事", decision2.get("do") == "note", decision2)
    check("记事带内容", "记一下" in str(decision2.get("note") or ""), decision2)

    ev = kernel.record_note("这是 v6 测试写的一笔", now=now)
    check("note 进了生活流", bool(ev) and ev.get("type") == "note", ev)
    print("V6 OK")


if __name__ == "__main__":
    main()
