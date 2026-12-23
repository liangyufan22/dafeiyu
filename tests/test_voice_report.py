# -*- coding: utf-8 -*-
"""说话体检报告测试：只统计，不调模型、不改历史。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import voice_report  # noqa: E402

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
    rows = [
        {"role": "user", "text": "你在干嘛"},
        {"role": "assistant", "text": "姐姐～鱼刚看完修车视频，你最近在忙啥呀，蹭蹭 (´-ω-`)"},
        {"role": "assistant", "text": "姐姐～鱼刚听人唱歌，你最近在忙啥呀，蹭蹭"},
        {"role": "assistant", "text": "行，那我先吃口饭，等会儿再弄。"},
    ]
    data = voice_report.summarize(rows)
    check("只统计她说的", data["total"] == 3, str(data["total"]))
    check("认出主动模板两条", data["proactive"] == 2, str(data["proactive"]))
    check("重复开头统计", data["prefixes"][0][0].startswith("姐姐"), str(data["prefixes"]))
    check("重复尾巴统计", any("蹭" in t for t, _ in data["tails"]), str(data["tails"]))
    report = voice_report.format_report(data, examples=True)
    check("报告不空", "最近 3 句" in report, report)
    check("报告带例子", "最该改的几句" in report and "修车" in report, report)
    check("报告给结论", "主动消息别每条都问对方在干嘛" in report, report)
    check("空历史兜底", voice_report.format_report(voice_report.summarize([])) == "最近还没有能统计的发言。")

    dated = [
        {"role": "assistant", "text": "姐姐～昨天那句，你最近忙啥呀，蹭蹭",
         "ts": "2026-11-22T20:00:00", "proactive": True},
        {"role": "assistant", "text": "鱼刚整理完桌面，手有点凉。",
         "ts": "2026-11-23T09:00:00", "proactive": False},
        {"role": "assistant", "text": "刚翻牌六对全翻对，一次都没记错。",
         "ts": "2026-11-23T10:00:00", "proactive": True},
    ]
    today = voice_report.summarize(dated, since="2026-11-23T00:00:00")
    check("今天只算新消息", today["total"] == 2, str(today["total"]))
    active = voice_report.summarize(dated, only_proactive=True)
    check("主动只看 proactive", active["total"] == 2, str(active["total"]))
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
