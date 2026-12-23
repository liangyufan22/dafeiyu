# -*- coding: utf-8 -*-
"""跨聊天串联的离线单测：私聊/群聊同一话题收成回声，且不跨群泄露私聊。"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.memory import Store  # noqa: E402
from deepseek_qq.life_events import LifeEventLog  # noqa: E402
from deepseek_qq.cross_chat import CrossChatBoard  # noqa: E402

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
    def __init__(self, **kwargs):
        self.conf = {"enabled": True, "hours": 24, "max_threads": 8, "refresh_minutes": 10}
        self.conf.update(kwargs)

    def get(self, dotted: str, default=None):
        if dotted == "bot.cross_chat":
            return self.conf
        return default


class FakeBank:
    def __init__(self):
        self.facts = []

    def add_fact(self, text, **kwargs):
        self.facts.append((text, kwargs))
        return True


class FakeScope:
    def __init__(self):
        self.bank = FakeBank()


class FakeHub:
    def __init__(self):
        self.scope = FakeScope()

    def owner_scope(self):
        return self.scope


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        store = Store(tmp / "data")
        store.state["owner_qq"] = 10001
        events = LifeEventLog(tmp / "data", enabled=True)
        now = datetime(2026, 12, 9, 15, 0, 0)

        events.append(
            "message.in", source="qq.private:10001", actor="owner",
            text="期末复习好烦，今天又没看完", privacy="private",
            meta={"direction": "in", "user_id": 10001, "group_id": 0},
            now=now,
        )
        events.append(
            "message.in", source="qq.group:900100002", actor="qq:20002",
            text="群里也在说期末，老师划重点了吗", privacy="group",
            meta={"direction": "in", "user_id": 20002, "group_id": 900100002},
            now=now,
        )
        events.append(
            "message.in", source="qq.group:900100002", actor="qq:20002",
            text="期末复习资料我发群文件了", privacy="group",
            meta={"direction": "in", "user_id": 20002, "group_id": 900100002},
            now=now,
        )
        # 另一个主人的私聊不能进主人的跨聊天板
        events.append(
            "message.in", source="qq.private:99999", actor="qq:99999",
            text="我这边也在期末复习", privacy="private",
            meta={"direction": "in", "user_id": 99999, "group_id": 0},
            now=now,
        )

        board = CrossChatBoard(store, FakeCfg(), events=events, memory_hub=FakeHub())
        data = board.refresh(now, force=True)

        threads = data.get("threads") or []
        check("识别到跨聊天话题", len(threads) == 1, str(data))
        thread = threads[0] if threads else {}
        check("话题归到期末/考试", thread.get("topic") == "期末/考试", str(thread))
        check("同时覆盖私聊和群聊", len(thread.get("scopes") or []) == 2, str(thread))
        check("别人的私聊不进来", "private:99999" not in (thread.get("scopes") or []), str(thread))
        check("私聊标签存在", "私聊" in (thread.get("scope_labels") or []), str(thread))
        check("群标签存在", any(x.startswith("群") for x in (thread.get("scope_labels") or [])), str(thread))

        private_text = board.render_for_private()
        check("主人侧能看到串联卡", "【跨聊天串联" in private_text and "期末/考试" in private_text, private_text)
        check("主人侧不逐字复述私聊", "期末复习好烦" not in private_text, private_text)
        facts = board.memory_hub.scope.bank.facts
        check("写了主人侧摘要事实", any("私聊、群聊" in t for t, _ in facts), str(facts))
        check("摘要事实不含私聊原文", all("期末复习好烦" not in t for t, _ in facts), str(facts))

        group_text = board.render_for_group(900100002)
        check("群聊侧不出现跨私聊话题", "期末/考试" not in group_text, group_text)

        # 只在同一个群里反复出现，才允许给这个群看“本群重复话题”
        for i in range(3):
            events.append(
                "message.in", source="qq.group:888888", actor="qq:30003",
                text=f"代码又报错了 {i}", privacy="group",
                meta={"direction": "in", "user_id": 30003, "group_id": 888888},
                now=now,
            )
        data2 = board.refresh(now, force=True)
        group2 = board.render_for_group(888888)
        check("本群重复话题可见", "代码/项目" in group2, group2)
        check("别的群拿不到本群话题", "代码/项目" not in board.render_for_group(900100002), board.render_for_group(900100002))
        check("状态快照可读", data2.get("at") == "2026-12-09T15:00:00", str(data2.get("at")))

    print(f"\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
