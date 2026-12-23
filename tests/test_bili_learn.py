# -*- coding: utf-8 -*-
"""她去 B 站学习的回归：时长解析、挑视频、三行解析、通道不可用时的降级。

跑法：
    python tests/test_bili_learn.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.bili_learn import BiliLearn  # noqa: E402
from deepseek_qq.brain_ticks import _parse_three_lines  # noqa: E402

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
    print("== 时长解析 ==")
    cases = {"16:33": 16.55, "1:02:03": 62.05, "19:1": 19 + 1 / 60, "": 0.0, "abc": 0.0}
    for text, want in cases.items():
        got = BiliLearn.minutes_of(text)
        check(f"「{text}」→ {want:.2f}", abs(got - want) < 0.05, f"实际 {got:.2f}")

    print("== 挑视频：优先有简介、播放不虚、长度合适 ==")
    learn = BiliLearn(Path.home() / ".dsh" / "bili-duty")
    videos = [
        {"bvid": "BV1", "title": "太长", "duration": "2:00:00", "play": 5000, "description": "x" * 200},
        {"bvid": "BV2", "title": "太短", "duration": "0:30", "play": 5000, "description": "x" * 200},
        {"bvid": "BV3", "title": "刚好", "duration": "12:30", "play": 12000, "description": "这条讲了压枪的核心" },
        {"bvid": "BV4", "title": "没简介", "duration": "8:00", "play": 12000, "description": ""},
    ]
    picked = learn.pick(videos)
    check("跳过太长太短，挑中间的", picked and picked["bvid"] == "BV3", str(picked and picked.get("bvid")))
    only_long = learn.pick([{"bvid": "BV9", "title": "只有超长", "duration": "2:30:00", "play": 1, "description": ""}])
    check("全都超长时退回第一条", only_long and only_long["bvid"] == "BV9", str(only_long))
    check("空列表返回 None", learn.pick([]) is None)

    print("== 三行解析 ==")
    sample = "要点：这条讲双排种植的布局\n想法：原来效率差在株距上，我一直种太密了\n改进：想给自己加个作物收益速查"
    parsed = _parse_three_lines(sample)
    check("要点解析出来", "双排种植" in parsed["summary"], parsed["summary"])
    check("想法解析出来", "株距" in parsed["insight"], parsed["insight"])
    check("改进解析出来", "速查" in parsed["idea"], parsed["idea"])

    chatty = "好的，我看了：\n- 要点：讲了压枪\n- 想法：原来要按枪型练\n- 改进：无"
    parsed2 = _parse_three_lines(chatty)
    check("带列表符号也认", "压枪" in parsed2["summary"], parsed2["summary"])
    check("「无」不当成想法", parsed2["idea"] == "", parsed2["idea"])

    plain = "这条视频讲了星露谷春天种土豆最划算，夏天换蓝莓。"
    parsed3 = _parse_three_lines(plain)
    check("没按格式来也能兜住", "土豆" in parsed3["summary"], parsed3["summary"])

    print("== 通道不可用时体面降级 ==")
    gone = BiliLearn(Path("Z:/not-a-real-pond"))
    check("available 为假", gone.available() is False)
    out = gone.learn("不管什么话题")
    check("learn 返回 ok=False 而不是抛异常", out.get("ok") is False, str(out))
    check("错误说明能看懂", "不可用" in str(out.get("error")), str(out.get("error")))
    gone.close()

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"B站学习测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
