# -*- coding: utf-8 -*-
""""把视频看完"守护（`bili_watch.py`）。

他说："哔站系统是要像人一样去看完整个视频，不只是单纯看个简介。"

以前 `bili_feed.watch()` 一口气把字幕全抓下来丢给模型 → 一眼看完、没有观看过程。
现在有观看会话：分段推进、可续看、**看完（≥95%）才算看完**，没看完不总结也不分享。
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.bili_watch import BiliWatch  # noqa: E402
from deepseek_qq.brain_ticks import BrainTicksMixin  # noqa: E402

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


class FakeCfg:
    def __init__(self, conf=None):
        self.conf = conf or {"bot": {"bili_watch": {"max_minutes_per_tick": 5}}}

    def get(self, key, default=None):
        node = self.conf
        for part in str(key).split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


VIDEO = {"bvid": "BV1xx411c7mD", "title": "三角洲行动 新版本压枪", "author": "老王",
         "duration": "15:00", "source": "rank:game"}
SUB = "第一段 讲后坐力。" * 40 + "第二段 讲身法。" * 40 + "第三段 讲意识。" * 40


print("== 一、开始看：会话能存能续 ==")
tmp = Path(tempfile.mkdtemp())
w = BiliWatch(tmp, FakeCfg())
t0 = datetime(2026, 10, 29, 10, 0)
s = w.start(VIDEO, subtitles=SUB, danmaku=["这枪真香", "学到了"], comments=["有用", "收藏了"],
            total_minutes=15, now=t0)
check("会话记了标题和时长", s["title"].startswith("三角洲") and s["total_minutes"] == 15)
check("一开始进度是 0", w.progress() == 0)
check("watching() 为真", w.watching() is True)

print("== 二、分段推进：一次看不完 ==")
step1 = w.advance(t0 + timedelta(minutes=5))
check("第 1 轮没看完", step1["done"] is False, str(step1))
check("第 1 轮进度 ≈ 33%", 25 <= step1["pct"] <= 40, str(step1["pct"]))
check("第 1 轮只拿到这一段字幕（不是全文）", len(step1["read"]) < len(SUB),
      f"{len(step1['read'])}/{len(SUB)}")
check("这一轮读到的确实有点内容", "后坐力" in step1["read"] or "身法" in step1["read"])
check("还在看，所以有 current", w.watching() is True)

w2 = BiliWatch(tmp, FakeCfg())
check("换了实例也接着上一轮（落盘了）", w2.watching() and w2.progress() == step1["pct"],
      f"{w2.progress()} vs {step1['pct']}")

step2 = w.advance(t0 + timedelta(minutes=10))
check("第 2 轮进度更高", step2["pct"] > step1["pct"], f"{step1['pct']}->{step2['pct']}")
check("第 2 轮还没看完", step2["done"] is False)

print("== 三、看完：交出完整材料 ==")
step3 = w.advance(t0 + timedelta(minutes=20))
check("第 3 轮看完了", step3["done"] is True, str(step3))
check("进度 100%", w.progress() == 100)
fin = w.finish()
check("finish 给了完整字幕", len(fin.get("material") or "") > 200, str(len(fin.get("material") or "")))
check("带上了弹幕", fin.get("danmaku") == ["这枪真香", "学到了"])
check("带上了评论", fin.get("comments") == ["有用", "收藏了"])
check("记了看了几轮", int(fin.get("rounds") or 0) >= 2)
check("这条是第一次看完", int(fin.get("viewings") or 0) == 1, str(fin.get("viewings")))
check("finish 之后就不在看这条了", w.watching() is False)
check("看完了有记录（面板能看）", bool(w.status().get("finished")))
s2 = w.start(VIDEO, subtitles=SUB, total_minutes=15, now=t0 + timedelta(minutes=30))
check("同一条重新开始记第 2 次", int(s2.get("viewings") or 0) == 2, str(s2.get("viewings")))
w.drop("测试清理")

print("== 四、看不下去：如实记一笔 ==")
w3 = BiliWatch(Path(tempfile.mkdtemp()), FakeCfg())
t1 = datetime(2026, 10, 29, 12, 0)
w3.start({**VIDEO, "bvid": "BV1yy411c7mE"}, subtitles=SUB, total_minutes=30, now=t1)
w3.advance(t1 + timedelta(minutes=3))
gone = w3.drop("太吵了")
check("drop 记了看到多少", 0 < int(gone.get("pct") or 0) < 100, str(gone))
check("drop 之后没在看了", w3.watching() is False)
check("drop 有记录", bool(w3.status().get("dropped")))

print("== 五、和主循环接上：没看完不总结，看完才总结 ==")


class FakeStore:
    def __init__(self):
        self.state = {"thoughts": []}

    def add_thought(self, text):
        self.state["thoughts"].append(text)


class FakeFeed:
    """假 B 站：给一条 20 分钟的视频，字幕和弹幕都齐。"""

    def __init__(self):
        self.learn = type("L", (), {"minutes_of": staticmethod(lambda d: 20.0)})()

    def browse(self, interests, want=4):
        return {"videos": [{**VIDEO, "bvid": "BV1zz411c7mF"}], "sources": ["hot"]}

    def watch(self, video, comment_limit=8):
        return {"video": video, "material": SUB, "from_subtitle": True,
                "comments": ["好看"], "comments_text": "· 好看",
                "danmaku": ["哈哈", "牛"], "danmaku_text": "哈哈、牛"}


class Stub:
    _bili_watch_step = BrainTicksMixin._bili_watch_step
    _note_feed_row = BrainTicksMixin._note_feed_row
    _feed_interests = lambda self: ["三角洲"]

    def __init__(self):
        self.store = FakeStore()
        self.bili_feed = FakeFeed()
        self.bili_watch = BiliWatch(Path(tempfile.mkdtemp()), FakeCfg({"bot": {"bili_watch": {"max_minutes_per_tick": 5}}}))


stub = Stub()
t2 = datetime(2026, 10, 29, 14, 0)
r1 = stub._bili_watch_step(t2)
check("第一步：开看并且还没看完", r1.get("ok") and r1.get("pending") is True, str(r1)[:120])
check("没看完没有 learned（不总结、不分享）", "learned" not in r1 or not r1.get("learned"))
check("写了一句'正在看'的念头（会进提示词）",
      any("正在看" in t for t in stub.store.state["thoughts"]), str(stub.store.state["thoughts"]))
check("状态里记了正在看什么", bool(stub.store.state.get("bili_watching")))
r2 = stub._bili_watch_step(t2 + timedelta(minutes=6))
check("接着看，进度涨了", (r2.get("pct") or 0) > (r1.get("pct") or 0), f"{r1.get('pct')}->{r2.get('pct')}")
# 一轮最多看 max_minutes_per_tick（这里是 5 分钟），20 分钟的视频得看好几轮才看得完
r3 = r2
waited = 10
for i in range(12):
    r3 = stub._bili_watch_step(t2 + timedelta(minutes=12 + 6 * i))
    if not r3.get("pending"):
        break
check("多轮之后看完了（不是一眼看完）", r3.get("pending") is False,
      f"pct={r3.get('pct')} rounds={(stub.bili_watch.status().get('current') or {}).get('rounds')}")
check("确实花了好几轮", waited > 0 and (r3.get("pct") or 0) >= 95, str(r3.get('pct')))
learned = r3.get("learned") or {}
check("看完才给材料", bool(learned.get("material")))
check("材料里带弹幕", "弹幕里在说" in str(learned.get("material")))
check("材料里带评论", "评论区" in str(learned.get("material")))
check("标了 complete（写记忆时按'看完了'写）", learned.get("complete") is True)
check("看完清掉了 bili_watching", not stub.store.state.get("bili_watching"))

print(f"\n看完视频测试全部通过 [OK] （{PASS} 项）" if FAIL == 0 else f"\n失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
