# -*- coding: utf-8 -*-
"""出口整形与内务静默：state_lines / outlet_polish / 不许把系统日志当聊天发。

跑法：
    python tests/test_outlet_polish.py

2026-11-16 为什么加这个测试：
实测主人私聊 1806 条里有 39 条是系统播报（其中「我自己改了程序：看了 N 步没动手」
重复 34 次、`【这周回顾】` 列表 4+ 次、`模型请求失败` 外泄）。这两类问题
都是"出口没管住"，所以用测试把出口行为钉死。
"""

from __future__ import annotations

import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import outlet_polish as op  # noqa: E402
from deepseek_qq import state_lines  # noqa: E402
from _adaptive_fixture import cfg as _adaptive_cfg  # noqa: E402

# 出口整形概率由 adaptive 现算；没有系统状态就保持原句。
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
    print("== 状态话术：查表、不连续重复、不带技术词 ==")
    state_lines.reset()
    seq = [state_lines.pick("fixing") for _ in range(40)]
    check("40 次无相邻重复", all(a != b for a, b in zip(seq, seq[1:])), str(seq[:5]))
    BAD = ("步", "文件", "回滚", "只读", "程序", "代码", "日志", "模型", "重试", "配置")
    bad = [w for kind in state_lines.POOL for w in state_lines.POOL[kind] if any(b in w for b in BAD)]
    check("状态话术不含技术词", not bad, str(bad))
    check("长度都 ≤8 字", all(len(w) <= 8 for v in state_lines.POOL.values() for w in v))
    check("未知类型有兜底", state_lines.pick("没有这个类型") == "嗯")

    print("== 称呼：重复开头就剥掉 ==")
    check("上条同开头剥称呼", op.strip_repeat_lead("爸爸，我困了", "爸爸，") == "我困了")
    check("不同开头不动", op.strip_repeat_lead("爸爸，我困了", "喂，你") == "爸爸，我困了")
    check("只有称呼不剥成空", op.strip_repeat_lead("爸爸，", "爸爸，") == "爸爸，")
    r = random.Random(0)
    moved = [op.maybe_move_lead("爸爸，我困了", r) for _ in range(30)]
    check("有一半挪到句尾", any(x == "我困了，爸爸" for x in moved))
    check("也有一半不动", any(x == "爸爸，我困了" for x in moved))

    print("== 标点：聊天不写文章 ==")
    s = op.police_punct("我看了岭南印象园、中心湖——还有樱花", random.Random(1))
    check("顿号被收掉", "、" not in s, s)
    check("破折号被收掉", "——" not in s, s)
    check("条尾逗号删掉", not op.police_punct("你好，").endswith("，"))

    print("== 颜文字：概率门 + 不误判普通括号 ==")
    check("keep=0 全删",
          all("｡" not in op.kaomoji_gate("好耶 (｡•́︿•̀｡)", keep_chance=0.0, rng=random.Random(i))
              for i in range(5)))
    check("keep=1 保留",
          all("｡" in op.kaomoji_gate("好耶 (｡•́︿•̀｡)", keep_chance=1.0, rng=random.Random(i))
              for i in range(3)))
    check("普通括号不算颜文字",
          op.kaomoji_gate("这个（真的）不错", keep_chance=0.0) == "这个（真的）不错")

    print("== 半截链接兜底（2026-11-16 QQ 截图实锤）==")
    check("孤儿 http 被抹掉",
          op.strip_broken_url("我有点无语。\nhttp") == "我有点无语。",
          repr(op.strip_broken_url("我有点无语。\nhttp")))
    check("孤儿 https:// 也被抹掉",
          op.strip_broken_url("说完了\nhttps://") == "说完了")
    check("完整链接不动",
          "bilibili.com" in op.strip_broken_url("看这个 https://www.bilibili.com/video/BV1xx"))
    check("polish 过一遍也不留 http",
          "http" not in op.polish("我有点无语。\nhttp", guard=op.DupGuard(), rng=random.Random(3)))
    # 2026-11-17 补：裸 https / 只有域名 / b23 短链残段，QQ 里同样显示成半截
    check("孤儿裸 https 抹掉",
          op.strip_broken_url("说完了\nhttps") == "说完了")
    check("只有域名的半截链接抹掉",
          op.strip_broken_url("说完了\nhttps://www.bilibili.com") == "说完了")
    check("裸域名也抹掉",
          op.strip_broken_url("说完了\nwww.bilibili.com") == "说完了")
    check("b23 短链残段抹掉",
          op.strip_broken_url("说完了\nb23.tv/ab") == "说完了")
    check("带路径的完整链接必须保留（发我看看）",
          "BV1tTs76ZEFj" in op.strip_broken_url("发我看看 https://www.bilibili.com/video/BV1tTs76ZEFj"))
    check("正文中间的链接不碰",
          op.strip_broken_url("看看 https://www.bilibili.com/video/BV1tTs76ZEFj 谢了").endswith("谢了"))

    print("== 链接与技术词检测 ==")
    check("识别裸链接", op.has_url("看这个 https://www.bilibili.com/video/BV1xx411c7mD"))
    check("识别 BV 号", op.has_url("BV1xx411c7mD 这个好看"))
    check("普通话不误判链接", not op.has_url("我在看鲸鱼"))
    check("识别技术词", op.has_tech("我改了一下配置"))
    check("普通话不误判技术词", not op.has_tech("我吃了饭"))

    print("== 精确去重 ==")
    g = op.DupGuard()
    check("第一次不算重复", not g.is_dup("还在改着呢"))
    g.note("还在改着呢")
    check("标点不同也算重复", g.is_dup("还在改着呢。"))
    check("不同句不算重复", not g.is_dup("我饿了"))
    check("太短的句子不算重复（好/嗯本来就会重复）", not g.is_dup("好"))

    print("== 一次过 polish ==")
    guard = op.DupGuard()
    out1 = op.polish("爸爸，我看了个修老唱片的、挺有意思——(｡•́︿•̀｡)", prev_prefix="爸爸，",
                     guard=guard, rng=random.Random(7))
    check("polish 后没有顿号/破折号", "、" not in out1 and "——" not in out1, out1)
    check("polish 后不带颜文字（随机 0 概率）",
          op.polish("好耶 (｡•́︿•̀｡)", guard=op.DupGuard(), rng=random.Random(1)) != "好耶 (｡•́︿•̀｡)")
    check("同句二次进 polish 判重", op.polish(out1, guard=guard, rng=random.Random(7)) == "")
    check("polish 不会返回空（有内容时）", bool(op.polish("在呢", guard=op.DupGuard())))

    print("== 主链路出口整形（_outlet_polish_chunks） ==")
    from deepseek_qq.reply_bubbles import BrainBubblesMixin

    class _Mixin:
        owner_qq = 10001
        _outlet_polish_chunks = BrainBubblesMixin._outlet_polish_chunks

    class _Event:
        is_group = False
        user_id = 10001

    m = _Mixin()
    out = m._outlet_polish_chunks(["爸爸，我困了", "爸爸，那我去睡了"], _Event())
    check("两个气泡都还在", len(out) == 2, str(out))
    check("第一条还带称呼", "爸" in out[0], out[0])
    check("第二条不再以「爸爸」开头", not out[1].startswith("爸爸"), out[1])

    out2 = m._outlet_polish_chunks(["还在改着呢", "还在改着呢"], _Event())
    check("同一批里重复的只留一条", len(out2) == 1, str(out2))

    # 第一条永远发（宁可重复也不能哑巴）
    out3 = m._outlet_polish_chunks(["还在改着呢"], _Event())
    check("单条重复也照发（不装死）", out3 == ["还在改着呢"], str(out3))
    # 短句不能被当成复读吞掉（多气泡第 2 条起最容易中招）
    out4 = m._outlet_polish_chunks(["好呀好呀", "好"], _Event())
    check("两个字的短句不被吞", len(out4) == 2, str(out4))

    print("== 内务静默：源码里不许再拼施工日志 ==")
    mind = (ROOT / "deepseek_qq" / "brain_mind.py").read_text(encoding="utf-8")
    check("brain_mind 不再有「我自己改了程序：」模板", "我自己改了程序：{summary" not in mind)
    check("brain_mind 走 state_lines 查表", "state_lines.pick" in mind)
    self_part = (ROOT / "deepseek_qq" / "mind_parts" / "self.py").read_text(encoding="utf-8")
    check("接错线不再把报错原文发出去", "接错线了（" not in self_part)
    check("接错线走 state_lines 查表", "state_lines.pick" in self_part)
    life = (ROOT / "deepseek_qq" / "ticks" / "life.py").read_text(encoding="utf-8")
    # 里程碑通知（outbound.send(line, kind="growth")）是合理的，不该动；
    # 这里只钉"周报正文不许被发出去"。
    check("周报不再发消息", "outbound.send(report" not in life and "report[:300]" not in life)
    deliver = (ROOT / "deepseek_qq" / "reply" / "deliver.py").read_text(encoding="utf-8")
    check("_send_plain 有错误话术拦截", "looks_like_error_text" in deliver)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"出口整形与内务静默测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
