# -*- coding: utf-8 -*-
"""B 站"看得到内容"守护测试：时长解析 / 视频笔记落地 / 他丢链接时当场看。

背景（阿明 2026-10-30 报的）："她只能看简介以及弹幕，看不了视频内容"。
实测出来的四个真因，这个文件把它们钉住：
1. `bili_video_info` 的 `duration` 是**秒**，被当 "MM:SS" 解析成 0 → 观看时长永远退化成 8 分钟；
2. 看完只往记忆里留一句要点，字幕全文不留 → 过两天问细节她只能说"没存原话"；
3. 他把视频链接/BV 号丢过来时她**没有任何入口**去读这条；
4. 每轮"看到的那段"算出来就被丢掉 → 对她自己来说"在看视频"也是空的。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.bili_learn import BiliLearn  # noqa: E402
from deepseek_qq.brain_media import BrainMediaMixin  # noqa: E402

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
    def __init__(self, feed: dict | None = None):
        self.feed = feed if feed is not None else {"on_demand_chars": 2000}

    def get(self, key, default=None):
        if key == "bot.bili_feed":
            return self.feed
        return default


class FakeLearn:
    """不碰 MCP 的 BiliLearn 替身。"""

    def __init__(self, data: dict | None = None, ok: bool = True):
        self.data = data or {}
        self.ok = ok
        self.asked: list[str] = []

    def available(self) -> bool:
        return self.ok

    def look(self, bvid: str, force: bool = False, **kw):
        self.asked.append(bvid)
        return dict(self.data, bvid=bvid)


class FakeBrain(BrainMediaMixin):
    def __init__(self, learn, feed: dict | None = None):
        self.bili_learn = learn
        self.cfg = FakeCfg(feed)


def main() -> int:
    # ---------------------------------------------------------------- 时长解析
    check("纯秒数 → 分钟（6 分钟的老 bug 现场）", BiliLearn.minutes_of(360) == 6.0,
          str(BiliLearn.minutes_of(360)))
    check("字符串秒数也认（'360'）", BiliLearn.minutes_of("360") == 6.0,
          str(BiliLearn.minutes_of("360")))
    check("MM:SS 老格式照旧", abs(BiliLearn.minutes_of("13:16") - (13 + 16 / 60)) < 1e-6,
          str(BiliLearn.minutes_of("13:16")))
    check("HH:MM:SS 老格式照旧", abs(BiliLearn.minutes_of("1:02:03") - 62.05) < 1e-6,
          str(BiliLearn.minutes_of("1:02:03")))
    check("'N分钟' 认", BiliLearn.minutes_of("5分钟") == 5.0)
    check("'N秒' 认", BiliLearn.minutes_of("90秒") == 1.5)
    check("浮点秒数认", abs(BiliLearn.minutes_of(217.5) - 3.625) < 1e-6)
    check("空值仍是 0（不炸）", BiliLearn.minutes_of("") == 0.0 and BiliLearn.minutes_of(None) == 0.0)
    check("8 分钟不再是万能默认值：360 秒 ≠ 8", BiliLearn.minutes_of(360) != 8.0)

    # ---------------------------------------------------------------- 视频笔记
    with tempfile.TemporaryDirectory() as tmp:
        learn = BiliLearn(ROOT / ".dsh" / "bili-duty", notes_dir=Path(tmp) / "bili_notes",
                          note_chars=20000)
        bvid = "BV1qFVgzgEV5"
        check("没看过 → note 是空字典", learn.note(bvid) == {})
        note = learn.save_note(bvid, title="中文已死", author="某某",
                               minutes=6.0, subtitle="七巧板实验" * 100)
        saved = learn.note(bvid)
        check("笔记已落盘", saved.get("title") == "中文已死" and saved.get("author") == "某某",
              str(saved)[:120])
        check("字幕全文进笔记（不是一句要点）", "七巧板实验" in str(saved.get("subtitle") or ""))
        check("带 saved_at 时间戳", bool(saved.get("saved_at")))
        check("save_note 返回合并后的字典", note.get("bvid") == bvid)
        learn.save_note(bvid, comments=["好看"])
        again = learn.note(bvid)
        check("二次 save_note 是合并、不丢旧字段",
              again.get("title") == "中文已死" and again.get("comments") == ["好看"])
        check("notes() 列得出刚存的这条",
              any(r.get("bvid") == bvid for r in learn.notes()), str(learn.notes()))
        check("非 BV 号不建文件", learn.note_path("hello") is None)
        # 有缓存就不必再问 MCP（look 的缓存分支不碰网络）
        cached = learn.look(bvid)
        check("look() 命中缓存且标 cached", cached.get("cached") is True and cached.get("ok") is True,
              str({k: cached.get(k) for k in ("ok", "cached")}))
        check("缓存里也记得自己有字幕（否则会说成'只看到简介'）",
              cached.get("from_subtitle") is True, str(cached.get("from_subtitle")))
        # 只有简介的老笔记：缓存分支不能谎称有字幕
        learn.save_note("BV1me4WzhE8x", title="无字幕的", description="只有简介而已")
        old = learn.look("BV1me4WzhE8x")
        check("只存了简介的笔记不会伪造字幕", old.get("subtitle") == "" and
              old.get("from_subtitle") is False, str(old.get("from_subtitle")))

    # ---------------------------------------------------------------- 认出链接
    brain = FakeBrain(FakeLearn())
    check("从一句话里认出 BV 号",
          brain._bili_bvid_in("看这个 BV1me4WzhE8x 挺好笑的") == "BV1me4WzhE8x")
    check("没有视频就是空串", brain._bili_bvid_in("今天吃什么") == "")
    check("普通链接不误认", brain._bili_bvid_in("https://example.com/a") == "")

    # ---------------------------------------------------------------- 当场看完
    learn = FakeLearn({
        "ok": True, "title": "中文已死", "author": "某某UP", "minutes": 6.0,
        "subtitle": "他说七巧板拼不出正方形，是因为人脑先看见整体。",
        "from_subtitle": True, "danmaku": ["哈哈哈", "真的假的"], "comments": ["说得对"],
        "description": "简介",
    })
    brain = FakeBrain(learn)
    block = brain._bili_on_demand("帮我看看 https://www.bilibili.com/video/BV1qFVgzgEV5 讲了啥")
    check("她真的去读了这条", learn.asked == ["BV1qFVgzgEV5"], str(learn.asked))
    check("提示词里带上标题", "中文已死" in block, block[:80])
    check("提示词里带上**字幕原文**", "七巧板拼不出正方形" in block, block[:200])
    check("提示词里带上弹幕", "哈哈哈" in block)
    check("明确说这是她刚看过记下的（压住'我没看过'）",
          "你刚看过这条 B 站视频" in block and "都是你刚看过自己记下的" in block)
    check("没有视频的对话不产生块", brain._bili_on_demand("今天吃什么") == "")

    # 没字幕 → 明确说只看到简介，而不是假装看过
    learn2 = FakeLearn({"ok": True, "title": "无字幕", "author": "", "minutes": 0,
                        "subtitle": "", "from_subtitle": False, "description": "只有简介",
                        "danmaku": [], "comments": []})
    block2 = FakeBrain(learn2)._bili_on_demand("BV1me4WzhE8x 呢")
    check("无字幕时说明只看到简介", "只看到简介" in block2 and "只有简介" in block2, block2[:120])

    # 通道不可用 → 不硬编块
    check("B 站通道不可用就不硬答",
          FakeBrain(FakeLearn(ok=False))._bili_on_demand("BV1me4WzhE8x") == "")

    # 截断
    long_learn = FakeLearn({"ok": True, "title": "长视频", "subtitle": "啊" * 9000,
                            "from_subtitle": True, "minutes": 30})
    brain3 = FakeBrain(long_learn, feed={"on_demand_chars": 500})
    block3 = brain3._bili_on_demand("BV1qFVgzgEV5")
    check("按 on_demand_chars 截断（不撑爆提示词）", len(block3) <= 501 and block3.endswith("…"),
          str(len(block3)))

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
