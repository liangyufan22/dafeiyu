# -*- coding: utf-8 -*-
"""`/话术` 命令接线：能出报告、不调模型、不改历史。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.brain_commands import BrainCommandsCore  # noqa: E402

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


class Store:
    def __init__(self):
        self.state = {}

    def history(self, uid, limit=100):
        now = datetime.now()
        today = now.replace(hour=9, minute=0, second=0, microsecond=0)
        yesterday = (now - timedelta(days=1)).replace(hour=20, minute=0, second=0, microsecond=0)
        return [
            {"role": "assistant", "text": "姐姐～鱼刚看完修车视频，你最近在忙啥呀，蹭蹭",
             "ts": yesterday.isoformat(timespec="seconds"), "proactive": True},
            {"role": "assistant", "text": "行，那我先吃口饭，等会儿再弄。",
             "ts": today.isoformat(timespec="seconds"), "proactive": False},
        ]


def main() -> int:
    obj = SimpleNamespace(store=Store(), owner_qq=10001,
                          cfg={"bot": {"proactive": {"max_per_day": 6}}})
    obj._handle_command = BrainCommandsCore._handle_command.__get__(obj, type(obj))
    event = SimpleNamespace(user_id=10001)
    out = obj._handle_command("/话术", event)
    check("命令有输出", isinstance(out, str) and "最近" in out, str(out))
    check("认出主动模板", "主动模板" in out, str(out))
    out2 = obj._handle_command("/话术 例子", event)
    check("例子模式带原句", "修车" in out2, out2)
    check("不改状态", obj.store.state == {})
    out2b = obj._handle_command("/话术 今天", event)
    check("今天只算新消息", "最近 1 句" in out2b, out2b)
    out2c = obj._handle_command("/话术 主动", event)
    check("主动只看主动消息", "最近 1 句" in out2c and "主动模板 1 条" in out2c, out2c)

    obj._save_state = lambda: None
    out3 = obj._handle_command("/主动 关", event)
    check("主动关有确认", "6 小时" in out3, out3)
    out4 = obj._handle_command("/主动", event)
    check("主动状态显示静默", "静默到" in out4, out4)
    out5 = obj._handle_command("/主动 开", event)
    check("主动开恢复", "恢复" in out5, out5)
    check("主动开清掉静默", obj.store.state.get("owner_proactive_mute", {}).get("10001") is None,
          str(obj.store.state))
    out6 = obj._handle_command("/主动", event)
    check("主动开着时显示今日次数", "今天" in out6 and "开着" in out6, out6)
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
