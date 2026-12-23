# -*- coding: utf-8 -*-
"""自主性内核 v3 的离线单测：事件流 / 工作区 / 意图板 / 结果回流 / 反思。

    python tests/test_life_kernel_1209.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.memory import Store  # noqa: E402
from deepseek_qq.life_kernel import LifeKernel  # noqa: E402
from deepseek_qq.life_events import LifeEventLog  # noqa: E402
from deepseek_qq.life_workspace import LifeWorkspace  # noqa: E402
from deepseek_qq.life_agency import LifeAgency  # noqa: E402
from deepseek_qq.life_reflect import LifeReflector  # noqa: E402
from deepseek_qq.life_identity import LifeIdentity  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class FakeCfg:
    def __init__(self, enabled: bool = True, shadow: bool = False,
                 inject: bool = True, reflect: bool = True, takeover: bool = False):
        self.conf = {
            "enabled": enabled, "shadow": shadow,
            "context_inject": inject, "agency_takeover": takeover,
            "reflection_structured": reflect,
        }

    def get(self, dotted: str, default=None):
        if dotted == "bot.life_kernel":
            return self.conf
        return default


class FakeLLM:
    def __init__(self, payload: dict | None = None):
        self.payload = payload or {}

    def chat(self, messages, **kwargs):
        return json.dumps(self.payload, ensure_ascii=False)


class FakeEvent:
    def __init__(self, text: str, uid: int = 10001, group: int = 0):
        self.text = text
        self.user_id = uid
        self.group_id = group
        self.is_group = bool(group)
        self.nickname = "阿明"


class FakeSelfAgency:
    def __init__(self, loops=None):
        self.data = {"open_loops": list(loops or [])}

    def consume(self, loop, sent: bool, now=None):
        if sent:
            self.data["open_loops"] = [
                x for x in self.data["open_loops"] if x.get("id") != loop.get("id")
            ]
        else:
            for x in self.data["open_loops"]:
                if x.get("id") == loop.get("id"):
                    x["attempts"] = int(x.get("attempts") or 0) + 1


class FakeMind:
    def __init__(self, goals=None):
        self._goals = list(goals or [])

    def goals(self):
        return list(self._goals)


class FakeSelfModel:
    def self_view(self):
        return "嘴上说不管了，眼睛还盯着那个没解开的坑"


def make_store(tmp: Path, name: str = "s") -> Store:
    store = Store(tmp / name)
    store.state["owner_qq"] = 10001
    store.state["mood"] = {"label": "平静", "valence": 0.1, "energy": 0.6}
    store.state["human"] = {"social_battery": 0.7}
    store.state["relationship"] = "熟悉"
    return store


def make_loop(now: datetime) -> dict:
    return {
        "id": "loop1",
        "uid": 10001,
        "text": "明天面试怎么样了",
        "reason": "他刚提到明天面试",
        "priority": 0.85,
        "due": (now - timedelta(minutes=1)).isoformat(timespec="seconds"),
        "created": (now - timedelta(hours=1)).isoformat(timespec="seconds"),
        "attempts": 0,
    }


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="life-"))
    now = datetime.now()

    # ---------- 1. 事件流 ----------
    log = LifeEventLog(tmp)
    e1 = log.append("message.in", source="qq.private:10001", actor="owner", text="在吗")
    e2 = log.append("action.sent", source="test", actor="self", text="发了", evidence=[e1.get("id", "")])
    check("事件流写入", bool(e1.get("id") and e2.get("id")))
    check("哈希链校验", log.verify(limit=10).get("ok") is True, str(log.verify(limit=10)))
    check("最近事件倒序", log.recent(limit=1)[0].get("id") == e2.get("id"))
    check("按 id 查事件", (log.by_id(e1["id"]) or {}).get("text") == "在吗")

    # ---------- 2. 工作区 ----------
    store = make_store(tmp, "ws")
    ws = LifeWorkspace(store)
    ws.ingest_events([e1, e2], max_items=4)
    ws.set_body(None, {"label": "平静"}, {"social_battery": 0.7})
    ws.set_goal({"id": "int1", "title": "问面试", "next_action": "接一句", "priority": 0.8})
    ws.set_questions(["我是不是太急了"])
    winners = ws.compete()
    check("工作区有赢家", len(winners) > 0, str(len(winners)))
    check("工作区不超过 8 条", len(winners) <= 8, str(len(winners)))
    check("工作区包含目标", any(x.get("slot") == "goal" for x in winners), str([x.get("slot") for x in winners]))
    block = ws.render(winners)
    check("工作区能渲染", "此刻工作区" in block and "问面试" in block, block[:80])
    # 她自己的旧念头不能当新感知回流，否则工作区变回音壁
    thought = log.append("thought", source="mind", actor="self", text="还是卡在128，气人")
    ws_thought = LifeWorkspace(make_store(tmp, "ws_thought"))
    ws_thought.ingest_events([thought], max_items=4)
    check("旧念头不进入工作区", ws_thought.compete() == [], str(ws_thought.compete()))

    # ---------- 3. 意图板 ----------
    store = make_store(tmp, "agency")
    board = LifeAgency(store)
    # 挂念要按性质给下一步，不能全都“问一句”
    board.sync_from_self_agency(FakeSelfAgency([{
        "id": "loop_study", "uid": 10001, "text": "这个月我要备考期末考试了",
        "reason": "他提了一嘴", "priority": 0.8,
        "due": (now - timedelta(minutes=1)).isoformat(timespec="seconds"),
        "created": (now - timedelta(hours=1)).isoformat(timespec="seconds"),
    }]), now)
    study = board.items()[0]
    check("备考挂念的下一步不是查岗", "考试" in study.get("next_action", "") or "进度" in study.get("next_action", ""),
          study.get("next_action", ""))
    # 项目目标要指向“做一小步”，不是“接一句”
    board.sync_from_mind_goals(FakeMind([{
        "text": "把日记整理成一本书", "urge": 0.7, "why": "想留下点东西", "kind": "project",
        "created_at": now.isoformat(timespec="seconds"),
    }]), now)
    project = [x for x in board.items() if "日记" in x.get("title", "")][0]
    check("项目目标的下一步是动手", "做" in project.get("next_action", "") or "查" in project.get("next_action", ""),
          project.get("next_action", ""))

    # 四条换汤不换药的“小说结局”不能并排上板
    topic_board = LifeAgency(make_store(tmp, "agency_topic"))
    for i, title in enumerate((
        "把老林那条线和结局弄明白",
        "老林最后到底怎么收",
        "把小说结局弄明白",
    )):
        topic_board.add("curiosity", title, priority=0.6 + i * 0.05)
    topic_board = LifeAgency(make_store(tmp, "agency_topic"))
    active_topics = [
        x for x in topic_board.active()
        if any(w in x.get("title", "") for w in ("老林", "小说"))
    ]
    check("同一话题只留一条", len(active_topics) == 1, str([x.get("title") for x in active_topics]))

    store = make_store(tmp, "agency2")
    board = LifeAgency(store)
    item = board.add(
        "open_loop", "明天面试怎么样了",
        why="他刚提到明天面试", source_event="evt_1",
        next_action="问一句，别追问", success_criteria="他有下文",
        due_at=(now - timedelta(minutes=1)).isoformat(timespec="seconds"),
        expires_at=(now + timedelta(hours=2)).isoformat(timespec="seconds"),
        priority=0.8,
    )
    check("意图创建", bool(item.get("id")))
    board.add("open_loop", "明天面试怎么样了", why="重复", due_at=now.isoformat(timespec="seconds"))
    check("意图近似去重", len(board.items()) == 1, str(len(board.items())))
    chosen = board.select(now)
    check("意图能选中", bool(chosen and chosen.get("id") == item.get("id")), str(chosen))
    board.record_outcome(item["id"], "sent", "发出去", now=now)
    check("发出后进入等待，不再直接结束", (board.get(item["id"]) or {}).get("status") == "waiting", str(board.get(item["id"])))
    board.mark_replied(10001, now=now)
    check("主人回话后翻篇", (board.get(item["id"]) or {}).get("status") == "done", str(board.get(item["id"])))
    check("意图快照", "items" in board.snapshot())

    # ---------- 4. Kernel 全链路 ----------
    store = make_store(tmp, "kernel")
    loop = make_loop(now)
    sa = FakeSelfAgency([loop])
    mind = FakeMind([{"text": "把日记整理成一本书", "urge": 0.7, "why": "想留下点东西", "kind": "project",
                      "created_at": now.isoformat(timespec="seconds")}])
    kernel = LifeKernel(store, FakeCfg(), self_agency=sa, llm=FakeLLM({
        "narrative": "今天把挂念接上了。",
        "beliefs": [{"text": "先问一句再等", "confidence": 0.8, "evidence": ["loop1"]}],
        "lessons": [{"text": "别追着问", "applies_to": "proactive"}],
        "open_questions": ["他面试到底怎么样"],
    }), persona={"name": "大肥鱼"})
    kernel.record_message("in", FakeEvent("明天面试，有点紧张"))
    ctx = kernel.before_tick(now, mind=mind)
    check("Kernel 注入上下文", "此刻工作区" in ctx and "明天面试" in ctx, ctx[:120])
    check("Kernel 选中 open loop", (kernel.agency.get("int_" + __import__("hashlib").sha1(
        ("open_loop|明天面试怎么样了|self_agency:loop1").encode()).hexdigest()[:12]) or {}) != {})
    # 直接用当前选中的 item，避免依赖 id 构造
    selected = kernel.agency.select(now)
    check("Kernel 有可选项", bool(selected), str(selected))
    kernel.after_decision({"do": "message", "message": "面试怎么样啦"}, now)
    kernel.after_outcome("message", True, "发出去了", now)
    last = kernel.data.get("last_outcome") or {}
    check("结果回流", last.get("do") == "message" and last.get("ok") is True, str(last))
    check("SelfAgency 已消费", len(sa.data.get("open_loops") or []) == 0, str(sa.data))
    check("事件流有消息", any(e.get("type") == "message.in" for e in kernel.events.recent(10)))

    # ---------- 4b. 意图板接管：只接管安全的“去查”，不越过睡眠边界 ----------
    take_store = make_store(tmp, "takeover")
    take_board = LifeAgency(take_store)
    take_item = take_board.add(
        "curiosity", "把老林那条线的结局弄明白", due_at=(now - timedelta(minutes=1)).isoformat(timespec="seconds"),
        priority=0.9,
    )
    take_kernel = LifeKernel(take_store, FakeCfg(takeover=True), self_agency=FakeSelfAgency([]))
    take_kernel.data["last_selected"] = take_item["id"]
    take = take_kernel.takeover_decision({"do": "none", "skipped": ""}, now)
    check("接管空转去搜索", take.get("do") == "search" and take.get("search"), str(take))
    slept = take_kernel.takeover_decision({"do": "none", "skipped": "她在睡觉"}, now)
    check("睡觉边界不被接管", slept.get("do") == "none", str(slept))

    # ---------- 5. 反思 ----------
    ref = LifeReflector(store, llm=None, events=kernel.events, agency=kernel.agency, enabled=True)
    micro = ref.micro(action="message", item=selected, status="failed", detail="对方没回", now=now)
    check("微反思写入", bool(micro.get("text")), str(micro))
    daily = ref.daily(now, context="今天没什么特别")
    check("每日反思退回本地摘要", bool(daily.get("narrative")), str(daily))
    check("反思快照", "beliefs" in ref.snapshot())

    # 身份层也不能把已经冷却的话题再端回来
    ident = LifeIdentity(store, persona={"name": "大肥鱼"}, self_model=FakeSelfModel())
    block = ident.render(avoid_topics={"权限坑"})
    check("身份不注入冷却话题", "没解开的坑" not in block, block[:160])

    # ---------- 6. 关闭后不产生上下文 ----------
    off_store = make_store(tmp, "off")
    off = LifeKernel(off_store, FakeCfg(enabled=False), self_agency=FakeSelfAgency([make_loop(now)]))
    check("关闭后不注入", off.before_tick(now, mind=mind) == "")
    check("关闭后不写事件", off.events.stats().get("events") == 0, str(off.events.stats()))

    print(f"\n{PASS} passed, {FAIL} failed")
    if FAIL:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
