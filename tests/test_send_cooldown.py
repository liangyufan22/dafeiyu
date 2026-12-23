# -*- coding: utf-8 -*-
"""「发不出去就凉一会儿」的回归测试。

11-15 发现：她上午连着给同一个朋友发了 15 次，全部 `EventChecker Failed`
（QQ 那边偶发风控），日志刷满、人也没收到。要守住：

1. 偶发失败会记账，连着两次就先把这个人从候选里摘掉；
2. 凉够 6 小时还能再试（不是永久拉黑）；
3. 发出去了就把失败记账清掉；
4. 真接线在 `ticks/social.py` 的发送失败分支里。

跑：$env:PYTHONUTF8='1'; python -X utf8 tests/test_send_cooldown.py
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ 一起拼进来

import json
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
        self.state = state if state is not None else {}
        self.history_dir = Path(history_dir) if history_dir else None

    def history(self, qq, limit=18):
        return list(self._history.get(int(qq), []))[-limit:]

    def history_count(self, qq):
        return len(self._history.get(int(qq), []))


class FakePlans:
    def __init__(self):
        self._plans = {}

    def all(self):
        return self._plans

    def get(self, qq):
        return self._plans.setdefault(str(int(qq)), {"name": "", "chat_enabled": True})

    def chat_enabled(self, qq):
        return bool(self.get(qq).get("chat_enabled", True))

    def save(self):
        return None


def msg(role, text, ts):
    return {"role": role, "text": text, "ts": ts.isoformat(timespec="seconds")}


NOW = datetime(2026, 11, 15, 15, 0, 0)


def build(tmp: Path, *, state=None):
    """造一个只有 111 一个好友、有现成由头、状态可注入的实例。"""
    hist = {
        111: [
            msg("user", "今天练车累死了", NOW - timedelta(hours=40)),
            msg("assistant", "练完记得吃饭", NOW - timedelta(hours=39)),
        ]
    }
    hdir = tmp / "history"
    hdir.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in hist[111])
    (hdir / "111.jsonl").write_text(text, encoding="utf-8")
    store = FakeStore(hist, state if state is not None else {}, hdir)
    obj = FriendInitiative(
        tmp, Cfg({"bot.friend_initiative": dict(DEFAULTS)}), FakePlans(), None, None, store
    )
    # 由头固定成"她手边的事"，免得测试依赖真实分享箱
    obj._share_hook = lambda now: ("share", "刚玩了会儿音游，手都酸了")
    obj._own_news_hook = lambda now: None
    obj._memory_hook = lambda qq, now: None
    obj._unfinished_hook = lambda qq: None
    return obj, store


def picked(obj, now=NOW) -> list[int]:
    return [int(c["qq"]) for c in obj.candidates(now)]


print("[1] 基线：没失败过时他会进候选")
with tempfile.TemporaryDirectory() as td:
    obj, store = build(Path(td))
    check(111 in picked(obj), "正常情况 111 在候选里")
    check(obj.send_fails(NOW) == {}, "没失败过就没有记账")

print("[2] 失败一次：记账但不摘人")
with tempfile.TemporaryDirectory() as td:
    obj, store = build(Path(td))
    row = obj.mark_send_failed(111, why="EventChecker Failed", now=NOW)
    check(row.get("count") == 1, "第一次失败 count=1")
    check(111 in obj.send_fails(NOW), "失败记账里有他")
    check(111 in picked(obj), "只失败一次还照常找他（可能是偶发）")

print("[3] 连着失败两次：先摘出去")
with tempfile.TemporaryDirectory() as td:
    obj, store = build(Path(td))
    obj.mark_send_failed(111, why="EventChecker Failed", now=NOW - timedelta(minutes=5))
    row = obj.mark_send_failed(111, why="EventChecker Failed", now=NOW)
    check(row.get("count") == 2, "第二次 count=2")
    check(111 not in picked(obj), "连着失败两次 → 这一轮不找他")
    check(111 not in picked(obj, NOW + timedelta(hours=5)), "5 小时后仍在凉着")
    check(111 in picked(obj, NOW + timedelta(hours=7)), "过了 6 小时可以再试一次")

print("[4] 发出去了就清账")
with tempfile.TemporaryDirectory() as td:
    obj, store = build(Path(td))
    obj.mark_send_failed(111, now=NOW - timedelta(minutes=6))
    obj.mark_send_failed(111, now=NOW)
    obj.note_send_ok(111)
    check(obj.send_fails(NOW) == {}, "发成功后记账清空")
    check(111 in picked(obj), "清账之后他又是候选")

print("[5] 状态缺失/坏形状不许抛")
with tempfile.TemporaryDirectory() as td:
    obj, store = build(Path(td))
    store.state = None
    try:
        obj.mark_send_failed(111, now=NOW)
        obj.note_send_ok(111)
        ok1 = True
    except Exception as exc:  # noqa: BLE001
        ok1 = False
        print("   异常：", exc)
    check(ok1, "store.state 是 None 时两个记账函数不抛")
    store.state = {"friend_send_fails": "坏数据"}
    try:
        obj.mark_send_failed(111, now=NOW)
        obj.send_fails(NOW)
        ok2 = True
    except Exception as exc:  # noqa: BLE001
        ok2 = False
        print("   异常：", exc)
    check(ok2, "记账被写成非字典时不抛")

print("[6] 真接线：发送失败走 mark_send_failed、成功走 note_send_ok")
src = _srchelper.combine(ROOT / "deepseek_qq" / "ticks" / "social.py")
check("mark_send_failed" in src, "ticks/social.py 里接了 mark_send_failed")
check("note_send_ok" in src, "ticks/social.py 里接了 note_send_ok")
check("SEND_FAILS_TO_SKIP" in src, "失败阈值用的是 friend_initiative 的常量")
fi_src = (ROOT / "deepseek_qq" / "friend_initiative.py").read_text(encoding="utf-8")
check("SEND_FAIL_HOURS = 6.0" in fi_src, "凉 6 小时（不是永久拉黑）")
check("SEND_FAILS_TO_SKIP = 2" in fi_src, "阈值 2 次")

print()
print(f"PASS {PASS}  FAIL {FAIL}")
sys.exit(1 if FAIL else 0)
