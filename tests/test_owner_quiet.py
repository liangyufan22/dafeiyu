# -*- coding: utf-8 -*-
"""主人嫌主动消息刷屏：把话听进去，而不是当普通聊天回。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import deepseek_qq.brain_handlers  # noqa: E402,F401  先解开 brain_handlers -> handlers.chat 的循环导入
from deepseek_qq.handlers.chat import ChatHandlers  # noqa: E402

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
    yes = ["鱼话好多", "你话真多", "鱼消息太多了", "别主动发了", "少刷屏", "鱼太吵了", "安静点", "闭嘴吧"]
    no = ["他话好多", "我今天话好多", "这电影太吵了", "我刚吃完饭"]
    for text in yes:
        check(f"命中：{text}", bool(ChatHandlers.OWNER_QUIET.search(text)))
    for text in no:
        check(f"不误伤：{text}", not ChatHandlers.OWNER_QUIET.search(text))

    src = Path(ROOT / "deepseek_qq" / "handlers" / "chat.py").read_text(encoding="utf-8")
    check("真写进静默状态", "owner_proactive_mute" in src)
    check("静默有到期时间", "hours=6" in src)
    check("主号也受显式静默", "primary=(uid == primary)" in Path(ROOT / "deepseek_qq" / "reply" / "context.py").read_text(encoding="utf-8"))
    deliver_src = Path(ROOT / "deepseek_qq" / "reply" / "deliver.py").read_text(encoding="utf-8")
    check("主动直发也看本人静默", "_owner_proactive_ready_for" in deliver_src)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
