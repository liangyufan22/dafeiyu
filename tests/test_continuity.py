# -*- coding: utf-8 -*-
"""跨会话交接卡：换一段会话，她还是同一个人，但不复读。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import continuity  # noqa: E402
from _adaptive_fixture import cfg as _adaptive_cfg  # noqa: E402

# 交接卡的间隔/半衰期由 adaptive 现算；没有系统状态时它会明确返回空串。
_adaptive_cfg()

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def main() -> int:
    now = datetime(2026, 11, 23, 9, 0, 0)
    store = SimpleNamespace(state={})
    history = [
        {"role": "user", "text": "今天实验课烧了块板子，老师让我重做"},
        {"role": "assistant", "text": "啊？人没事吧"},
        {"role": "user", "text": "人没事，就是明天要交"},
        {"role": "assistant", "text": "那你今晚还得赶一版？"},
    ]
    card = continuity.remember(
        store, 123, history, "嗯", "那你今晚还得赶一版？",
        now, name="阿明", call="爸爸", mood="有点心疼",
    )
    check("能生成交接卡", bool(card))
    check("记下具体的事，不记‘嗯’", "明天要交" in str((card or {}).get("topic")), str(card))
    check("记下她最后问的那句", "今晚还得赶一版" in str((card or {}).get("next_ask")), str(card))

    fresh = continuity.opening_note(store, 123, now + timedelta(minutes=30))
    check("刚聊完不重复开场", fresh == "", fresh)
    later = continuity.opening_note(store, 123, now + timedelta(hours=2))
    check("隔两小时会接上次", "明天要交" in later and "今晚还得赶一版" in later, later)
    check("当天会说今天早些时候", "今天早些时候" in later, later)
    check("会认出是谁", "阿明" in later and "爸爸" in later, later)
    check("明确要求别重新自我介绍", "不要重新自我介绍" in later, later)
    next_day = continuity.opening_note(store, 123, now + timedelta(days=1))
    check("隔天会说昨天", "昨天" in next_day, next_day)
    future = continuity.opening_note(store, 123, now - timedelta(hours=2))
    check("时钟回拨不硬接", future == "", future)
    too_old = continuity.opening_note(store, 123, now + timedelta(days=30))
    check("太久以前的事不硬接", too_old == "", too_old)

    store2 = SimpleNamespace(state={})
    continuity.remember(store2, 7, [], "明天面试", "先睡一觉吧", now, name="小夏", call="姐姐")
    check("这一轮没问就不硬塞旧问题", (store2.state["continuity"]["7"] or {}).get("next_ask") == "")
    note2 = continuity.opening_note(store2, 7, now + timedelta(hours=2))
    check("没问句也能只接话题", "明天面试" in note2, note2)

    # 只留最近 8 个聊天对象
    store3 = SimpleNamespace(state={})
    for i in range(12):
        continuity.remember(
            store3, 1000 + i,
            [{"role": "user", "text": f"第{i}件事"}],
            f"第{i}件事", "嗯", now + timedelta(minutes=i),
        )
    check("交接卡只留 8 个人", len(store3.state["continuity"]) <= continuity.MAX_OWNERS,
          str(len(store3.state["continuity"])))

    src = (ROOT / "deepseek_qq" / "brain_reply.py").read_text(encoding="utf-8")
    check("主人私聊才注入交接卡", "if is_owner and not event.is_group" in src)
    check("为主人私聊写交接卡", "continuity.remember(" in src and "if is_owner:" in src)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
