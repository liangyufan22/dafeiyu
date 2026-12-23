# -*- coding: utf-8 -*-
"""好友聊天进记忆的测试：人物画像 → 统一记忆的个人分区。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain_ticks import BrainTicksMixin  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakePeople:
    def __init__(self, profile: dict | None) -> None:
        self.profile = profile

    def get(self, qq):
        return self.profile


class FakeStore:
    def __init__(self, profile: dict | None, history: list[dict] | None = None) -> None:
        self.people = FakePeople(profile)
        self._history = history or []

    def history(self, qq, limit=6):
        return self._history[-limit:]


class FakeHub:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def person_scope(self, qq):
        return f"person:{qq}"

    def remember(self, scope, kind, text, **kw):
        self.calls.append((scope, kind, text, kw))
        return (kind, "id")


def stub(profile, history=None):
    s = type("S", (), {})()
    s.store = FakeStore(profile, history)
    s.memory_hub = FakeHub()
    s.owner_qq = 10001
    return s


def main() -> int:
    print("== 有人物画像时要写进个人记忆 ==")
    s = stub({"name": "小王", "impression": "爱开玩笑", "relation": "普通群友",
              "facts": ["在某市上班", "喜欢跑步"]},
             [{"role": "user", "text": "今天跑了五公里"}, {"role": "assistant", "text": "厉害啊"}])
    ok = BrainTicksMixin._friend_memory_sync(s, 20002)
    check("返回成功", ok is True)
    # 2026-11-06：以前这里断言的 kind 是 "semantic"/"episodic"，而记忆中枢只认
    # fact/episode，于是好友档案整条链路静默丢弃（person 库 43 个目录 29 个空壳）。
    # 现在写入端用规范名，记忆中枢也会把旧名归一化。
    check("写了人物事实", any(c[1] == "fact" for c in s.memory_hub.calls), str(s.memory_hub.calls))
    sem = [c for c in s.memory_hub.calls if c[1] == "fact"][0]
    check("写在该人的分区", sem[0] == "person:20002", sem[0])
    check("带名字", "小王" in sem[2], sem[2])
    check("带印象", "爱开玩笑" in sem[2], sem[2])
    check("带事实", "在某市上班" in sem[2], sem[2])
    check("记了来源", sem[3].get("source") == "好友聊天", str(sem[3]))
    check("也写了最近聊到", any(c[1] == "episode" for c in s.memory_hub.calls), str(s.memory_hub.calls))

    print("== 没有画像/没有记忆中枢时不炸 ==")
    empty = stub({})
    check("空画像返回 False", BrainTicksMixin._friend_memory_sync(empty, 20003) is False)
    check("也没乱写", not empty.memory_hub.calls, str(empty.memory_hub.calls))

    no_hub = stub({"name": "小李", "facts": ["爱看剧"]})
    no_hub.memory_hub = None
    check("没中枢返回 False", BrainTicksMixin._friend_memory_sync(no_hub, 20004) is False)

    print("== 接在人物记忆整理之后 ==")
    src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
    check("people_tick 里调了", "_friend_memory_sync(qq, now)" in src)
    check("失败不影响主流程", "好友聊天写进记忆失败" in src)

    print("== 控制台新卡片 ==")
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    check("有鱼塘卡片", "B站 · 鱼塘" in html)
    check("有刷一轮按钮", "pondRun" in html)
    check("书架 UI 已删", "书架" not in html)
    check("学习开关已删", "learningToggle" not in html)
    check("长列表滚动", ".card .list { max-height" in html)
    server = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
    for ep in ("/api/pond", "/api/pond/run", "/api/pond/report", "/api/pond/tools"):
        check(f"接口 {ep}", ep in server)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"好友聊天进记忆 + 控制台更新测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
