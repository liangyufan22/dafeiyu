# -*- coding: utf-8 -*-
"""群聊话题线测试：只出提示，不碰判断。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import group_topic  # noqa: E402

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
    hist = [
        {"role": "user", "name": "A", "text": "金铲铲这版本上分也太难了"},
        {"role": "user", "name": "B", "text": "金铲铲四费卡根本刷不到"},
        {"role": "assistant", "text": "我也觉得"},
        {"role": "user", "name": "C", "text": "上分还是得看金铲铲阵容"},
    ]
    hint = group_topic.topic_hint(hist)
    check("重复话题能提出来", "金铲铲" in hint, hint)
    check("提示带话题范围", "别突然换" in hint, hint)
    check("不把她自己的话当话题来源",
          "我也觉得" not in group_topic.topic_hint([{"role": "assistant", "text": "我也觉得"}]))
    check("没重复就不硬编", group_topic.topic_hint([{"role": "user", "text": "今天天气不错"}]) == "")
    check("空历史不崩", group_topic.topic_hint([]) == "")
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
