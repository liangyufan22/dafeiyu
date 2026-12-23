# -*- coding: utf-8 -*-
"""主动消息总闸：mind/旧 tick/B站分享/补发都必须过间隔和每日上限。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.outbound import Outbound  # noqa: E402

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


class FakeCfg:
    def __init__(self, proactive: dict) -> None:
        self.proactive = proactive

    def get(self, key: str, default=None):
        if key == "bot.proactive":
            return self.proactive
        return default


def make(now: datetime, state: dict, proactive: dict | None = None) -> Outbound:
    p = {"enabled": True, "min_gap_minutes": 20, "max_per_day": 10,
         "quiet_hours": []}
    if proactive:
        p.update(proactive)
    store = SimpleNamespace(state=state)
    brain = SimpleNamespace(cfg=FakeCfg(p), store=store, _sleep_active=lambda now: False)
    return Outbound(brain)


def main() -> int:
    noon = datetime(2026, 11, 23, 12, 0)
    out = make(noon, {})
    check("正常白天可发", out.check(noon)[0])

    out = make(noon, {"last_proactive_at": (noon - timedelta(minutes=5)).isoformat()})
    ok, why = out.check(noon)
    check("刚说过 5 分钟被挡", not ok and "20" in why, why)

    out = make(noon, {"last_proactive_at": (noon - timedelta(minutes=30)).isoformat()})
    check("过了 30 分钟可发", out.check(noon)[0])

    out = make(noon, {"daily": {"proactive": 10}})
    ok, why = out.check(noon)
    check("每日 10 次到顶被挡", not ok and "10" in why, why)

    out = make(noon, {"daily": {"proactive": 9}})
    check("第 10 次还能发", out.check(noon)[0])

    out = make(noon, {}, {"enabled": False})
    check("主动关闭时挡住", not out.check(noon)[0])

    mind_src = Path(ROOT / "deepseek_qq" / "brain_mind.py").read_text(encoding="utf-8")
    check("意识循环不重复记主动次数", 'store.bump("proactive"' not in mind_src)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
