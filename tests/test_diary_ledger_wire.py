# -*- coding: utf-8 -*-
"""日记 / 约定账本接进主脑后的联动测试（不连网、不碰真 data/）。

跑：$env:PYTHONUTF8='1'; python -X utf8 tests/test_diary_ledger_wire.py
"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import brain_reply, brain_ticks, diary, life_ledger  # noqa: E402

PASS = 0
FAIL = 0


def check(ok: bool, label: str) -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ OK ] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label}")


class Cfg:
    def __init__(self, over: dict | None = None) -> None:
        self.nodes = {
            "bot.diary": {"enabled": True, "hour": 22, "min_gap_hours": 20,
                          "inject_days": 3, "inject_chars": 500},
            "bot.life_ledger": {"enabled": True, "context_items": 4,
                                "context_days": 7, "expire_days": 60},
        }
        for key, value in (over or {}).items():
            self.nodes[key] = value

    def get(self, key: str, default=None):
        return self.nodes.get(key, default)


class FakeLLM:
    """日记 compose 会先试 llm(prompt, system=..., max_tokens=...)。"""

    def __init__(self, text: str = "今天他一直在忙，我把那半碗白米饭吃完了，等他回来再要一碗。") -> None:
        self.text = text
        self.calls = 0

    def __call__(self, prompt, system=None, max_tokens=None, **kw):
        self.calls += 1
        return self.text

    def chat(self, *a, **k):  # 兼容另一种调用风格
        self.calls += 1
        return self.text


class FakeBrain(brain_ticks.BrainTicksMixin, brain_reply.BrainReplyMixin):
    def __init__(self, root: Path, cfg=None, llm=None) -> None:
        self.cfg = cfg or Cfg()
        self.diary = diary.Diary(root, self.cfg)
        self.ledger = life_ledger.Ledger(root, self.cfg)
        self.store = SimpleNamespace(
            state={},
            history=lambda *a, **k: [],
            bank=SimpleNamespace(facts=[{"text": "他喜欢白米饭"}], episodes=[{"text": "昨晚一起看了B站"}]),
        )
        self.persona = {"name": "大肥鱼"}
        self.owner_qq = 10001
        self.owner_name = "阿明"
        self.llm = llm or FakeLLM()
        self.sent: list[tuple] = []

    def _send_plain(self, user_id, text, proactive=False, kind=""):
        self.sent.append((user_id, text, kind))
        return True

    def _one_liner(self, guide, fallback, max_chars=60):
        return fallback

    def _save_state(self):
        pass


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="diarywire-"))
    brain = FakeBrain(tmp)

    print("== [1] 还没写日记时注入是空的 ==")
    check(brain._diary_block() == "", "没日记不注入")
    check(brain._ledger_context(datetime(2026, 10, 31, 15, 0)) == "", "空账本不注入")

    print("== [2] 到点写日记（凌晨补昨天那篇）==")
    night = datetime(2026, 11, 1, 3, 20)
    out = brain.diary_tick(night)
    check(out.get("written") is True, f"凌晨 3 点补写昨天（{out}）")
    check(brain.diary.has("2026-10-31"), "落到 10-31 这一天")
    check(brain.diary.get("2026-10-31").get("text", "").startswith("今天他一直在忙"), "正文落盘")
    again = brain.diary_tick(night + timedelta(minutes=30))
    check(again.get("written") is False, "同一天不会写第二篇")
    noon = datetime(2026, 11, 1, 14, 0)
    brain2 = FakeBrain(tmp, llm=FakeLLM("第二天的事。"))
    check(brain2.diary_tick(noon).get("written") is False, "白天不到点不写")

    print("== [3] 写完就能注入 ==")
    block = brain._diary_block(datetime(2026, 11, 1, 4, 0))
    check("日记" in block, "注入带标题")
    check("今天他一直在忙" in block or "白米饭" in block, "带日记正文")

    print("== [4] 从聊天里记账 ==")
    added = brain._ledger_capture("对了，我们说好下周六去看海，别忘了", datetime(2026, 10, 31, 15, 0))
    check(len(added) >= 1, f"抽出一条（{added and added[0].get('text')}）")
    check(any("看海" in str(i.get("text") or "") for i in added), "内容是看海那件事")
    dup = brain._ledger_capture("说好下周六去看海啊", datetime(2026, 10, 31, 15, 5))
    check(dup == [], "重复说一遍不再记")
    none = brain._ledger_capture("今天天气不错", datetime(2026, 10, 31, 15, 6))
    check(none == [], "闲聊不记账")

    print("== [5] 账本就位后注入 ==")
    ctx = brain._ledger_context(datetime(2026, 10, 31, 15, 0))
    check("约定" in ctx or "日子" in ctx, f"有账本块（{ctx[:40]}）")

    print("== [6] 到日子提醒一次就好 ==")
    sent = brain.ledger_tick(datetime(2026, 11, 7, 9, 0))
    check(sent.get("reminded") == 1, f"提醒了一次（{brain.sent and brain.sent[0][1]}）")
    check(brain.sent and brain.sent[0][2] == "ledger", "走外发闸的 ledger 类")
    before = len(brain.sent)
    brain.ledger_tick(datetime(2026, 11, 7, 9, 30))
    check(len(brain.sent) == before, "同一天不再重复提醒")

    print("== [7] 关掉开关就什么都不做 ==")
    off = FakeBrain(tmp / "off", cfg=Cfg({"bot.diary": {"enabled": False},
                                         "bot.life_ledger": {"enabled": False}}))
    check(off.diary_tick(datetime(2026, 11, 2, 23, 0)).get("written") is False, "日记关了不写")
    off.ledger.add("promise", "说好的事", due="2026-11-02")
    check(off.ledger_tick(datetime(2026, 11, 2, 9, 0)).get("reminded") == 0, "账本关了不提醒")
    check(off.sent == [], "一句都没发")

    print("== [8] 坏模块不影响聊天 ==")
    broken = FakeBrain(tmp / "broken")
    broken.diary = SimpleNamespace(recent_context=lambda **k: (_ for _ in ()).throw(RuntimeError("boom")))
    broken.ledger = SimpleNamespace(
        context=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
        from_text=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    check(broken._diary_block() == "", "日记炸了返回空")
    check(broken._ledger_context(datetime.now()) == "", "账本炸了返回空")
    check(broken._ledger_capture("说好明天吃饭") == [], "记账炸了返回空")

    print()
    print(f"PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())