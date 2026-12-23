# -*- coding: utf-8 -*-
"""「她自己决定找谁聊」的回归测试。

要守住的三件事：
1. 不是定时问候——没有由头就不开口；
2. 有礼貌——同一个人不骚扰、连着两次没回就不找、她累/生气就不找；
3. 真接进系统——调度、回话钩子、控制台、命令都在。

跑：$env:PYTHONUTF8='1'; python -X utf8 tests/test_friend_initiative.py
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.friend_initiative import DEFAULTS, FriendInitiative  # noqa: E402

PASS = 0
FAIL = 0


def check(ok: bool, label: str) -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok  {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label}")


class Cfg(dict):
    def get(self, key, default=None):  # noqa: A003 - 点号路径
        node = self
        for part in str(key).split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node


class FakeStore:
    def __init__(self, history=None, state=None, history_dir=None):
        self._history = history or {}
        self.state = state or {}
        self.history_dir = Path(history_dir) if history_dir else None

    def history(self, qq, limit=18):
        return list(self._history.get(int(qq), []))[-limit:]

    def history_count(self, qq):
        return len(self._history.get(int(qq), []))


class FakePlans:
    def __init__(self, plans=None):
        self._plans = {str(k): dict(v) for k, v in (plans or {}).items()}
        self.saved = 0

    def all(self):
        return self._plans

    def get(self, qq):
        return self._plans.setdefault(str(int(qq)), {"name": "", "chat_enabled": True})

    def chat_enabled(self, qq):
        return bool(self.get(qq).get("chat_enabled", True))

    def save(self):
        self.saved += 1


def msg(role, text, ts):
    return {"role": role, "text": text, "ts": ts.isoformat(timespec="seconds")}


def build(tmp: Path, *, history=None, state=None, plans=None, cfg=None, rows=()):
    # 真 Store 的候选人来自 data/history/*.jsonl，这里也落一份，别只放在内存里
    hdir = tmp / "history"
    hdir.mkdir(parents=True, exist_ok=True)
    for qq, items in (history or {}).items():
        import json as _json

        text = "".join(_json.dumps(m, ensure_ascii=False) + "\n" for m in items)
        (hdir / f"{int(qq)}.jsonl").write_text(text, encoding="utf-8")
    store = FakeStore(history, state, hdir)
    obj = FriendInitiative(
        tmp,
        Cfg(cfg or {"bot.friend_initiative": dict(DEFAULTS)}),
        FakePlans(plans),
        None,
        None,
        store,
    )
    if rows:
        text = "".join(__import__("json").dumps(r, ensure_ascii=False) + "\n" for r in rows)
        obj.path.write_text(text, encoding="utf-8")
        obj._cache = None
    return obj, store


NOW = datetime(2026, 11, 6, 15, 0, 0)


print("[1] 有由头才算——上次问的话没接完")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    hist = {
        111: [
            msg("user", "今天面试完了，累", NOW - timedelta(hours=30)),
            msg("assistant", "那后来那个主管问你什么了？", NOW - timedelta(hours=29)),
        ]
    }
    obj, _ = build(tmp, history=hist, cfg={"bot": {"friend_initiative": {**DEFAULTS, "follow_unfinished": True}}})
    cands = obj.candidates(NOW)
    one = [c for c in cands if c["qq"] == 111]
    check(len(one) == 1, "30 小时没说话的人进了候选")
    check(one[0]["reason"] == "unfinished", "由头是「上次的问句没接」")
    check("主管" in one[0]["detail"], "由头里带着原话")
    cands_same = obj.candidates(NOW + timedelta(hours=1))
    check(len(cands_same) == 1, "换个时间也稳定出候选")
    # 11-06 阿明说"别老追着之前的事不放"：默认不再拿旧话头当由头，要显式打开才用
    plain, _ = build(tmp, history=hist)
    check([c for c in plain.candidates(NOW) if c["qq"] == 111] == [], "默认不追旧话头（新默认）")

print("[2] 刚聊过的人不找")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    hist = {
        222: [
            msg("user", "在吗", NOW - timedelta(hours=1)),
            msg("assistant", "在呀，怎么了？", NOW - timedelta(hours=1)),
        ]
    }
    obj, _ = build(tmp, history=hist)
    check(obj.candidates(NOW) == [], "1 小时前才聊过 → 不进候选")

print("[3] 同一个人几天内不重复找")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    hist = {
        333: [
            msg("user", "我明天考试", NOW - timedelta(hours=40)),
            msg("assistant", "复习到哪了？", NOW - timedelta(hours=39)),
        ]
    }
    rows = [
        {
            "at": (NOW - timedelta(hours=2)).isoformat(timespec="seconds"),
            "date": NOW.date().isoformat(),
            "qq": 333,
            "name": "阿三",
            "reason": "share",
            "detail": "今天看到一朵云像鱼",
            "replied": True,
        }
    ]
    share = {"mind": {"thoughts": ["今天看到一朵云像鱼"]}}
    obj, _ = build(tmp, history=hist, rows=rows, state=share)
    # 11-06 起 per_friend_days=1：同一天不再找同一个人
    check(obj.candidates(NOW) == [], "今天找过 → 当天不再找他")
    later = obj.candidates(NOW + timedelta(days=3))
    check(len(later) == 1, "隔了几天又能再想他")

print("[4] 连着两次没回就不再找他")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    hist = {
        444: [
            msg("user", "嗯", NOW - timedelta(hours=80)),
            msg("assistant", "你那边下雨了吗？", NOW - timedelta(hours=79)),
        ]
    }
    rows = [
        {
            "at": (NOW - timedelta(days=6)).isoformat(timespec="seconds"),
            "date": (NOW - timedelta(days=6)).date().isoformat(),
            "qq": 444,
            "name": "小四",
            "reason": "memory",
            "detail": "想起你说要搬家",
            "replied": False,
        },
        {
            "at": (NOW - timedelta(days=3)).isoformat(timespec="seconds"),
            "date": (NOW - timedelta(days=3)).date().isoformat(),
            "qq": 444,
            "name": "小四",
            "reason": "memory",
            "detail": "想起你说要搬家",
            "replied": False,
        },
    ]
    obj, _ = build(tmp, history=hist, rows=rows)
    check(obj.unanswered(444) == 2, "记着两次没回")
    check(obj.candidates(NOW) == [], "两次没回 → 不再打扰")

print("[5] 他回了一句，计数清零")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    rows = [
        {
            "at": (NOW - timedelta(days=5)).isoformat(timespec="seconds"),
            "date": (NOW - timedelta(days=5)).date().isoformat(),
            "qq": 555,
            "name": "小五",
            "reason": "memory",
            "detail": "他之前说过要考试",
            "replied": False,
        }
    ]
    obj, _ = build(tmp, history={}, rows=rows)
    check(obj.unanswered(555) == 1, "先有一笔没回")
    check(obj.note_replied(555, NOW) is True, "他回话了，能标记上")
    check(obj.unanswered(555) == 0, "标记之后计数器清零")
    check(obj.rows()[0]["replied"] is True, "账本里留下已回标记")
    check(obj.note_replied(999) is False, "没记过的人不会瞎标")

print("[6] 她的状态会否决这次主动")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    hist = {
        666: [
            msg("user", "今天好累", NOW - timedelta(hours=40)),
            msg("assistant", "忙完了吗？", NOW - timedelta(hours=39)),
        ]
    }
    state = {"mind": {"thoughts": ["今天看到一朵云像鱼"]}}
    obj, _ = build(tmp, history=hist, state=state)
    gate = float(obj.settings()["need_score"])
    tired = obj.candidates(NOW, drives={"levels": {"rest": 0.95, "affiliation": 0.1}})
    check(tired == [] or tired[0]["score"] < gate, "她累到不行 → 分数压到门槛以下")
    angry = obj.candidates(NOW, attitude={"anger": 60, "warmth": 0.2})
    check(angry == [] or angry[0]["score"] < gate, "她在生气 → 不找人")
    warm = obj.candidates(NOW, drives={"levels": {"affiliation": 0.8, "rest": 0.1}})
    check(warm and warm[0]["score"] >= gate, "想有人陪的时候分数过门槛")
    check(obj.decide(NOW, drives={"levels": {"affiliation": 0.8, "rest": 0.1}}) is not None,
          "想有人陪 → 决定开口")
    check(obj.decide(NOW, attitude={"anger": 70, "warmth": 0.1}) is None,
          "生气 → 决定不开口")

print("[7] 安静时段 / 频次上限")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    obj, _ = build(tmp)
    check("安静" in obj.blocked_reason(datetime(2026, 11, 6, 3, 0)), "凌晨 3 点不主动")
    check(obj.blocked_reason(NOW) == "", "下午 3 点可以")
    rows = [
        {
            "at": (NOW - timedelta(minutes=20)).isoformat(timespec="seconds"),
            "date": NOW.date().isoformat(),
            "qq": 777,
            "name": "七七",
            "reason": "own_news",
            "detail": "想说说",
            "replied": False,
        }
    ]
    obj2, _ = build(tmp, rows=rows)
    check("缓一缓" in obj2.blocked_reason(NOW), "刚找过人 → 要缓一缓")
    many = [
        {
            "at": (NOW - timedelta(hours=5 - i)).isoformat(timespec="seconds"),
            "date": NOW.date().isoformat(),
            "qq": 800 + i,
            "name": f"友{i}",
            "reason": "own_news",
            "detail": "想说说",
            "replied": True,
        }
        for i in range(int(DEFAULTS["per_day"]))
    ]
    obj3, _ = build(tmp, rows=many)
    check("够多了" in obj3.blocked_reason(NOW), f"一天够 {DEFAULTS['per_day']} 个就不再找")

print("[8] 只关她聊天的人不会被找")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    hist = {
        888: [
            msg("user", "你好", NOW - timedelta(hours=40)),
            msg("assistant", "你好呀，最近怎么样？", NOW - timedelta(hours=39)),
        ]
    }
    obj, _ = build(tmp, history=hist, plans={888: {"name": "八八", "chat_enabled": False}})
    check(obj.candidates(NOW) == [], "被关掉的好友不进候选")

print("[9] 说实话：账本为空时不会凭空找人")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    obj, _ = build(tmp)
    check(obj.candidates(NOW) == [], "没有任何聊天记录 → 一个候选都没有")
    check(obj.decide(NOW) is None, "没有由头就不开口")
    check(obj.recent() == [], "账本空着")

print("[10] 系统接线（读源码，不跑真网络）")
sched = (ROOT / "deepseek_qq" / "scheduler.py").read_text(encoding="utf-8") + (
            ROOT / "deepseek_qq" / "ticks_table.py").read_text(encoding="utf-8")
check('"friend_initiative"' in sched, "调度器排了这个任务")
check("friend_initiative_tick" in sched, "调度调用的是新 tick")
import _srchelper
handlers = _srchelper.combine(ROOT / "deepseek_qq" / "brain_handlers.py")
check("note_replied" in handlers, "好友回话会清掉没回计数")
server = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
check("/api/friend-initiative" in server, "控制台有接口")
cmds = (ROOT / "deepseek_qq" / "brain_commands.py").read_text(encoding="utf-8")
check("找谁聊" in cmds, "命令 /找谁聊 在")
check("_cmd_friend_block" in cmds, "/别找他 在")
ticks = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
check("def friend_initiative_tick" in ticks, "tick 方法在 brain_ticks")
check(ticks.count("_compose_friend_message(") >= 3,
      "定时问候和自主找人共用同一套生成（不重复写两遍）")
brain = (ROOT / "deepseek_qq" / "brain.py").read_text(encoding="utf-8")
check("self.friend_initiative = FriendInitiative(" in brain, "brain 里建了实例")
mind = (ROOT / "deepseek_qq" / "mind.py").read_text(encoding="utf-8")
check("def note_event" in mind, "mind 能记她做过的事")

import json  # noqa: E402

cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
check("friend_initiative" in cfg["bot"], "配置里有这一块")
check(isinstance(cfg["bot"]["friend_initiative"].get("enabled"), bool),
      "开关在（2026-12-17 按主人要求：只准主动找两位主人，此项已关）")
check(cfg["bot"].get("friend_daily", {}).get("enabled") is False,
      "老的定时群发默认关掉（由她自己决定）")

# 控制台面板别写成 self.brain（Handler 上只有 self.app.brain）——这个 bug 真踩过
idx = server.index("def _friend_initiative_panel")
block = server[idx: idx + 4000]
check("self.app.brain" in block, "面板用的是 self.app.brain")
check("self.brain" not in block.replace("self.app.brain", ""), "面板里没有裸的 self.brain")
check("_note_bad_response" in server, "接口失败会往日志记一条，面板弹「请求失败」能查")

web = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
check('id="view-initiative"' in web, "控制台有「想找谁」视图")
check("async function loadInitiative" in web, "面板有加载函数")
check('initiative: "social"' in web, "视图归到社交分组")
check('["initiative", "想找谁"]' in web, "子导航里有入口")
check('if (name === "initiative") loadInitiative();' in web, "切视图会加载")

print()
print(f"PASS {PASS} / FAIL {FAIL}")
sys.exit(1 if FAIL else 0)