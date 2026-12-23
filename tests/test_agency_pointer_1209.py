# -*- coding: utf-8 -*-
"""v5 死指针回归：已放下的意图不能被重新选中，也不能再被接管执行。"""
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.memory import Store
from deepseek_qq.life_agency import LifeAgency
from deepseek_qq.life_kernel import LifeKernel


class Cfg:
    def get(self, dotted, default=None):
        if dotted == "bot.life_kernel":
            return {"enabled": True, "shadow": False, "context_inject": False,
                    "agency_takeover": True, "reflection_structured": True}
        if dotted == "bot.cross_chat":
            return {"enabled": True, "refresh_minutes": 0}
        if dotted == "bot.autonomy_v5":
            return {"enabled": True, "context_inject": False}
        return default


tmp = Path(tempfile.mkdtemp(prefix="v5-pointer-"))
store = Store(tmp)
store.state["owner_qq"] = 10001
board = LifeAgency(store)
now = datetime.now()
item = board.add(
    "contact", "把群里那个喊人的活儿交了", why="群里有人让我喊你一声",
    due_at=(now - timedelta(minutes=1)).isoformat(timespec="seconds"),
    priority=0.9, uid=10001, max_attempts=1,
)
chosen = board.select(now, uid=10001)
assert chosen and chosen["id"] == item["id"], chosen
board.record_outcome(item["id"], "failed", "测试：这次没送出去", now=now)
assert board.snapshot()["last_selected"] == "", board.snapshot()
assert board.select(now, uid=10001) is None, "已放下/失败的意图不能再被选中"

kernel = LifeKernel(store, Cfg())
kernel.data["last_selected"] = item["id"]
decision = kernel.takeover_decision({"do": "none", "skipped": ""}, now)
assert decision.get("do") == "none", decision
assert kernel.status()["last_selected"] == "", kernel.status()

# 发说说/发空间不能把“期末/社交”意图误标成完成
item2 = kernel.agency.add(
    "open_loop", "这个月我要备考期末考试了", why="他提过",
    due_at=(now + timedelta(hours=1)).isoformat(timespec="seconds"),
    priority=0.8, uid=10001,
)
kernel.after_outcome("moment", True, "发了一条空间说说", now=now, item_id=item2["id"])
assert kernel.agency.get(item2["id"])["status"] == "active", kernel.agency.get(item2["id"])

# 飞机视频的两种说法必须归到同一话题，只留一条，不能两条都在板上
plane1 = board.add(
    "curiosity", "把飞机上那件事的后续翻清楚，别只看个七十四进度就撂下",
    due_at=(now + timedelta(hours=1)).isoformat(timespec="seconds"), priority=0.6, uid=10001,
)
plane2 = board.add(
    "curiosity", "弄明白那个飞机事件后来到底反转了什么",
    due_at=(now + timedelta(hours=2)).isoformat(timespec="seconds"), priority=0.7, uid=10001,
)
plane_active = [x for x in board.active() if "飞机" in str(x.get("title") or "")]
assert len(plane_active) == 1, plane_active
assert plane_active[0]["id"] in (plane1["id"], plane2["id"]), plane_active

print("POINTER OK")
