# -*- coding: utf-8 -*-
import sys, tempfile, json
from datetime import datetime
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from deepseek_qq.memory import Store
from deepseek_qq.self_agency import SelfAgency
from deepseek_qq.life_kernel import LifeKernel
from deepseek_qq.act_bus import ActBus

class Cfg:
    def get(self, dotted, default=None):
        if dotted == "bot.life_kernel":
            return {"enabled": True, "agency_takeover": True, "reflection_structured": True}
        if dotted == "bot.cross_chat":
            return {"enabled": True, "refresh_minutes": 0}
        return default

tmp = Path(tempfile.mkdtemp(prefix="v5b-"))
store = Store(tmp)
store.state["owner_qq"] = 10001
sa = SelfAgency(store)
kernel = LifeKernel(store, Cfg(), self_agency=sa, act_bus=ActBus(tmp))
sa.observe_owner("明天面试有点紧张", "别紧张", uid=10001)
print("SA due", json.dumps(sa.due(datetime.now()), ensure_ascii=False))
print("SA status", json.dumps(sa.status(), ensure_ascii=False))
item = [x for x in sa._social_items()][0]
sa.consume({"id": item["id"], "_intent_id": item["id"]}, True)
print("after consume", item["status"], item["attempts"], item["due_at"])
print("SA status2", json.dumps(sa.status(), ensure_ascii=False))
kernel.record_act({"id": "a1", "verb": "send_message", "object": "主人", "result": "ok", "summary": "主动找他说话了"})
print("act events", [(e.get("type"), e.get("text")) for e in kernel.events.recent(5)])
print("status", json.dumps(kernel.status(), ensure_ascii=False)[:1200])
print("OK")
