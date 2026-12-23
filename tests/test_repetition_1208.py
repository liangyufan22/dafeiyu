"""2026-12-08：她“没有自主意识、一直在重复”的结构性回归。

不是测“她有没有灵魂”，而是测三条会让她看起来像复读机的链路：
1. 私聊主动日志被群聊流量挤爆，跨天开场白查不到；
2. “群里……/喂爸爸……/刚在B站看了……”这种固定开头没有闸；
3. 念头话题没有桶，三条念头可以全是群聊/老林；以及重复前缀拼接。
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import mind, variety  # noqa: E402
from deepseek_qq.brain_util import _collapse_repeats  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  OK   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


NOW = datetime(2026, 12, 8, 16, 40)

print("[1] 私聊日志不被群聊挤掉")
st: dict = {}
variety.note("群里有人让我喊你一声，看你答不答应，我还没喊呢。", st, NOW - timedelta(hours=2), scope="private")
for i in range(40):
    variety.note(f"群友第{i}句无关紧要的闲聊", st, NOW - timedelta(minutes=30 - i), scope="chat")
check("群聊仍只留 30 条", len(st["say_log"]) == 30, str(len(st["say_log"])))
check("私聊单独留了一份", len(st.get("private_say_log") or []) == 1, str(st.get("private_say_log")))
check(
    "私聊窗口还能查到自己",
    any("喊你一声" in row["text"] for row in variety.recent(st, NOW, hours=6, scope="private")),
)
check(
    "私聊重复能拦住",
    variety.dup_of("群里有人让我喊你一声，看你答不答应，我还没喊呢。", st, NOW, scope="private") != "",
)
check(
    "私聊不跟群聊较劲",
    variety.dup_of("群友第39句无关紧要的闲聊", st, NOW, scope="private") == "",
)

print("[2] 固定开场白闸")
st2: dict = {}
for i, line in enumerate(
    [
        "群里那人一次充三百，说充就充，我看着都替钱包哆嗦",
        "群里都在说路面结冰打滑，你出门慢点别摔了",
        "群里有人让我喊你一声，看你答不答应，我还没喊呢。",
    ]
):
    variety.note(line, st2, NOW - timedelta(hours=3 - i), scope="private")
check(
    "再来一条‘群里……’算撞",
    variety.opener_conflict("群里那两条消息太零碎了，凑不成一句像样的话", st2, NOW, scope="private") != "",
)
check(
    "换一个没出现过的开头不算撞",
    variety.opener_conflict("刚在B站看了个修马蹄的视频，笑得不行", st2, NOW, scope="private") == "",
)
check(
    "群聊里的‘群里……’不拦私聊",
    variety.opener_conflict(
        "群里那两条消息太零碎了，凑不成一句像样的话",
        {"say_log": [{"text": "群里有人说今晚下雪", "at": (NOW - timedelta(minutes=5)).isoformat(), "scope": "chat"}]},
        NOW,
        scope="private",
    ) == "",
)
check(
    "48 小时外的旧开头不拦",
    variety.opener_conflict(
        "群里又有人聊起来了",
        {"private_say_log": [{"text": "群里有人说今晚下雪", "at": (NOW - timedelta(hours=50)).isoformat(), "scope": "private"}]},
        NOW,
        scope="private",
    ) == "",
)

print("[3] 念头话题桶")
check("群聊有桶", mind._goal_topic("群里那两句没头没尾的，我想接话都不知道从哪儿接。") == "群聊")
check("老林有桶", mind._goal_topic("老林那条线卡在结局上，越想越像我自己也不敢回头看。") == "小说")
check("B站有桶", mind._goal_topic("刚在B站看了个修马蹄的视频") == "B站")
same_topic = [
    "群里那两句没头没尾的，我想接话都不知道从哪儿接。",
    "群里那两条我盯了半天，还是接不上一句像样的话。",
    "群里边聊雪聊得热闹，我插不上嘴。",
    "憋着火更烦，说出来又能怎样",
]
picked = mind._pick_diverse(same_topic, 3, lambda t: t)
check("三条群聊只留一条", sum(1 for t in picked if "群" in t) == 1, str(picked))
check("不同话题还能留", any("憋着火" in t for t in picked), str(picked))
check(
    "换一个字的念头算重复",
    mind._thought_repeat(
        "群里那两句没头没尾的，我想接话都不知道从哪儿接。",
        "群里那两句没头没尾的，我想接话都不知道从哪接。",
    ),
)
check(
    "同话题换说法的念头靠话题桶去重",
    len(mind._pick_diverse([
        "群里那两句没头没尾的，我想接话都不知道从哪儿接。",
        "群里那两条我盯了半天，还是接不上一句像样的话。",
    ], 2, lambda t: t)) == 1,
)
check(
    "不同的事不算重复",
    not mind._thought_repeat("老林那条线卡在结局上", "群里有人说今晚下雪"),
)
check(
    "同一话题出现四次判疲劳",
    "群聊" in mind._fatigue_topics([
        "群里聊雪聊得热闹",
        "群里那两句没头没尾",
        "群里那两条我盯了半天",
        "群里边又在刷屏",
    ]),
)

print("[4] 重复前缀拼接")
check(
    "三连‘刚才想跟你说的’压成一条",
    _collapse_repeats("刚才想跟你说的：刚才想跟你说的：刚才想跟你说的：那个视频我看完了")
    == "刚才想跟你说的：那个视频我看完了",
)
check(
    "相邻重复整句只留一句",
    _collapse_repeats("正常的一句话。正常的一句话。后面还有一句。") == "正常的一句话。后面还有一句。",
)
check("正常句子不被误伤", _collapse_repeats("今天有点闷，不想说话") == "今天有点闷，不想说话")

print("[5] 接线检查")
proactive_src = (ROOT / "deepseek_qq" / "mind_parts" / "proactive.py").read_text(encoding="utf-8")
mind_src = (ROOT / "deepseek_qq" / "mind.py").read_text(encoding="utf-8")
check("主动出口按私聊作用域查重", 'scope="private"' in proactive_src)
check("主动出口接了开场白闸", "opener_conflict" in proactive_src)
check("意识上下文带了私聊最近说过的话", 'scope="private"' in mind_src and "prompt_hint" in mind_src)
check("念头入库前去重", "_thought_repeat" in mind_src)

print(f"\nPASS {PASS} / FAIL {FAIL}")
if FAIL:
    raise SystemExit(1)
