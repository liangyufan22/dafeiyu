"""分气泡（2026-11-10 阿明："她讲话老是一大段一大段的"）。

老问题是：她拿逗号把两三件事串成一句，而拆器只认句号，于是整段照发；
能拆的时候还从正中间那个逗号拦腰切断，拆出「晚安晚安，」+「梦里别跑去查考研」。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.brain_util import split_bubbles  # noqa: E402
from deepseek_qq.reply_bubbles import BrainBubblesMixin  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def same_content(parts: list[str], text: str) -> bool:
    return "".join(parts).replace(" ", "") == text.replace(" ", "")


def main() -> int:
    # 1) 只有逗号的长句也要拆（以前整段照发）
    t1 = "爸，DSH都第二天了，你眼睛不酸吗…鱼帮你数着，数着数着就心疼了"
    p1 = split_bubbles(t1, max_parts=4)
    check("逗号串起来的一大段会拆", len(p1) >= 2, str(p1))
    check("拆完一个字都不少", same_content(p1, t1), str(p1))
    check("每条都不到 30 字", all(len(x) <= 30 for x in p1), str([len(x) for x in p1]))

    # 2) 不能从半句话中间切断（老 bug：'晚安晚安，' + '梦里别跑去查考研'）
    t2 = "好耶，终于肯睡了 鱼就不吵你，你钻进被窝我就盯好屏幕 晚安晚安，梦里别跑去查考研 (๑>؂<๑)"
    p2 = split_bubbles(t2, max_parts=4)
    check("不会切出只有四个字的半句", all(len(x) >= 6 for x in p2), str(p2))
    check("空格也当断句", any("晚安晚安" in x for x in p2), str(p2))

    # 3) 短句就是一条，别硬拆
    for short in ("行吧", "嗯嗯。（", "睡了吗"):
        check(f"短句不拆：{short}", split_bubbles(short) == [short])

    # 4) 汇报/清单/代码块整条不拆（拆了就成碎片）
    report = "【这周回顾】10-30 ~ 11-05\n- 我们认识第 13 天\n- 多了 379 条对话\n- 我的心情：平均 +0.09"
    check("汇报清单不拆", split_bubbles(report) == [report])
    code = "改好了：\n```python\nprint(1)\n```"
    check("代码块不拆", split_bubbles(code) == [code])

    # 5) 条数上限真的生效
    many = "第一件事，第二件事，第三件事，第四件事，第五件事，第六件事，第七件事，第八件事"
    p5 = split_bubbles(many, max_parts=2)
    check("max_parts 生效", len(p5) <= 2, str(p5))
    check("合并后内容不少", same_content(p5, many), str(p5))

    # 5.1) 群聊在预分条阶段就不该拆成多条
    fake = BrainBubblesMixin()
    group_ev = SimpleNamespace(is_group=True)
    check("群聊预分条只留一条", fake._attitude_chunks(group_ev, many, {}) == [many])

    # 6) 链接不许被拆断
    t6 = "喂爸爸，那个视频我看了两遍，评论区吵得挺热闹\nhttps://www.bilibili.com/video/BV13oxa6yEPx"
    p6 = split_bubbles(t6, max_parts=4)
    check("链接完整保留", any("BV13oxa6yEPx" in x for x in p6), str(p6))

    # 7) 配置真的调过了（不然代码改了也不生效）
    import _adaptive_fixture
    cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
    bubbles = (cfg.get("bot") or {}).get("bubbles") or {}
    live = _adaptive_fixture.cfg("config.json")
    check("max_chunks >= 3", int(bubbles.get("max_chunks", 0)) >= 3, str(bubbles.get("max_chunks")))
    check("min_chars 放低到 18", int(bubbles.get("min_chars", 99)) <= 18, str(bubbles.get("min_chars")))
    check("单条目标字数 <= 30", int(bubbles.get("max_bubble_chars", 99)) <= 30, str(bubbles.get("max_bubble_chars")))
    check("群里仍然只说一句", int(bubbles.get("group_max", 9)) == 1, str(bubbles.get("group_max")))
    check("私聊愿意分条（>0.35）", float(live.get("bot.humanize.multi_bubble_chance")) > 0.35,
          str(live.get("bot.humanize.multi_bubble_chance")))

    # 8) 人格里写清了"一句一条"
    persona = json.loads(((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json")).read_text(encoding="utf-8"))
    speech = persona.get("speech") or {}
    check("人格长度改成一句一条", "一句" in str(speech.get("length", "")) and "25" in str(speech.get("length", "")),
          str(speech.get("length"))[:60])
    check("人格节奏里写了别用逗号串一段",
          any("逗号" in str(x) for x in (speech.get("rhythm") or [])),
          str(speech.get("rhythm"))[:60])

    print()
    if FAILS:
        print(f"分气泡测试失败 {len(FAILS)} 项：" + "、".join(FAILS))
        return 1
    print("分气泡测试全部通过 [OK]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())