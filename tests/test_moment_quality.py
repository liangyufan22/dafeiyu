# -*- coding: utf-8 -*-
"""说说的质量辅助测试：去重、时间窗、素材提取。"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.moment_quality import (  # noqa: E402
    day_material,
    learning_material,
    publish_window,
    similarity,
    too_similar,
    tokens,
    unbacked_moment_claim,
    window_due,
)
from _adaptive_fixture import cfg as _adaptive_cfg  # noqa: E402

# 去重阈值/发布窗口现在由 adaptive 现算；绑定固定假状态再测。
_adaptive_cfg()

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


def main() -> int:
    print("== 分词与相似度 ==")
    check("二字切分有内容", len(tokens("今天在图书馆坐了一下午")) > 3, str(len(tokens("今天在图书馆坐了一下午"))))
    check("同一句相似度为 1", abs(similarity("在图书馆坐了一下午", "在图书馆坐了一下午") - 1.0) < 1e-6)
    check("完全不同的句子相似度低", similarity("去打了三把排位", "买了两斤砂糖橘") < 0.15,
          str(similarity("去打了三把排位", "买了两斤砂糖橘")))

    print("== 去重判定 ==")
    recent = ["今天在图书馆坐了一下午，效率还行", "晚饭吃了云吞面，汤很鲜"]
    dup, score = too_similar("今天又在图书馆坐了一下午，效率还行", recent)
    check("改了几个字也算重复", dup is True, f"{dup} {score:.2f}")
    dup2, score2 = too_similar("跑去操场走了三圈，风挺大", recent)
    check("换了件事就不算重复", dup2 is False, f"{dup2} {score2:.2f}")

    print("== 发布时间窗 ==")
    base = datetime(2026, 10, 27, 12, 0)
    target = publish_window(base, "21:30", 2.5)
    check("目标时刻落在窗口里", target.hour >= 21, str(target))
    check("同一天结果稳定", publish_window(base, "21:30", 2.5) == target)
    check("窗口内不会永远卡在 21:30", target != base.replace(hour=21, minute=30, second=0, microsecond=0),
          str(target))
    check("没到窗口不触发", window_due(datetime(2026, 10, 27, 20, 0), "21:30", 2.5) is False)
    check("过了窗口就触发", window_due(datetime(2026, 10, 27, 23, 59), "21:30", 2.5) is True)
    other_day = publish_window(datetime(2026, 10, 28, 12, 0), "21:30", 2.5)
    check("换一天可能是另一个时刻（有随机性但可复现）",
          publish_window(datetime(2026, 10, 28, 12, 0), "21:30", 2.5) == other_day)

    print("== 素材提取 ==")
    state = {
        "mood": {"label": "轻快", "valence": 0.3, "energy": 0.8},
        "environment": {"weekday": "周二", "weather": {"text": "晴", "temp": 28}},
        "bili_learn_log": [
            {"topic": "星露谷", "title": "双排种植详解", "summary": "讲了1.6版双排布局更省地"},
            {"topic": "压枪", "title": "压枪教学", "summary": ""},
        ],
    }
    day = day_material(state)
    check("心情进素材", "轻快" in day, day)
    check("天气进素材", "晴" in day, day)
    learned = learning_material(state)
    check("学习内容进素材", "双排种植" in learned, learned)
    check("只有标题也能用", "压枪教学" in learned, learned)
    check("没有学习记录时为空", learning_material({}) == "")
    check("没有心情时也不炸", day_material({}) == "")

    print("== 说说里的无来源经历 ==")
    material = "- 在B站看到《“从来就没有上帝，只有无产阶级”》：一首把《国际歌》旋律接上打工人自嘲叙事的改编歌，最后把活下来称作烂奇迹"
    bad = "刚想再放那烂奇迹，才发现浏览器卡在一个没加载着的网页。人还在，声音先掉了半截"
    hit = unbacked_moment_claim(bad, material, viewings=1)
    check("浏览器/电脑状态会被抓", "浏览器" in hit, str(hit))
    check("再放/重看会被抓", any("再放" in x for x in hit), str(hit))
    good = "刚看完那首歌，烂奇迹这句戳得我鼻子一酸"
    check("有真实学习素材的看完放行", unbacked_moment_claim(good, material, viewings=1) == [],
          str(unbacked_moment_claim(good, material, viewings=1)))
    twice = "刚二刷完那歌，烂奇迹这句戳得我鼻子一酸"
    check("只有一遍时二刷会被抓", unbacked_moment_claim(twice, material, viewings=1) != [],
          str(unbacked_moment_claim(twice, material, viewings=1)))
    check("确实两遍时二刷放行", unbacked_moment_claim(twice, material, viewings=2) == [],
          str(unbacked_moment_claim(twice, material, viewings=2)))

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"说说质量测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
