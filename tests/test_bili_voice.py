# -*- coding: utf-8 -*-
"""她的 B 站口径：清洗、判定、重写、兜底。

背景：她以前的分享是一段摘录 + 链接，标准的测评稿口气（"值得的地方…一句话…"），
没有她自己。这里把"像不像她说的话"变成可测的判据。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import bili_voice as bv  # noqa: E402

PASS = 0
FAIL = 0

OLD_SHARE = ("刚刷到个星露谷1.6的极品种子372428008，靠春1固定物资和天气抢鱼饵机、沙漠节硬木那套，"
             "不过看着更像给速通老手准备的，新手照抄容易在roll葱和砍树上体力崩盘。"
             "https://www.bilibili.com/video/BV1Qz421y7dh")
GOOD_SHARE = "刚看完那个脚架的，原来后坐力能压这么多，我记下了，你打三角洲试试"

REPORT = """# B站鱼塘 · 2026-10-27（本轮 17:41 起 · 今天第 1 轮）

关键词：`DeepSeek Harness`

---

### BV13WHF6VEf7

**dsh-ntr 发布！让你的 DSH 接入其他 agent，白嫖免费额度**
- UP：禾傀 ｜ 时长 2:13 ｜ 播放 26101

为什么值得：它走的是 ACP 协议入口接别的 agent，不碰平台接口，这点作者讲得很清楚。

### BV1nSJk6BEGd
**我给 DSH 做了个工具管理面板：一键切换场景**
- UP：ouli1242 ｜ 播放 1135

把"换个活儿就得重配一遍工具"抽成了"场景"。
"""


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeLLM:
    """只会回预设句子的假模型，用来测重写与重试。"""

    def __init__(self, *replies: str):
        self.replies = list(replies)
        self.prompts: list[str] = []
        self.purposes: list[str] = []

    def chat(self, messages, **kwargs):
        self.prompts.append(str(messages[-1]["content"]))
        self.purposes.append(str(kwargs.get("purpose") or ""))
        if not self.replies:
            return ""
        return self.replies.pop(0)


class BoomLLM:
    def chat(self, *a, **kw):
        raise RuntimeError("中转站 400")


def main() -> int:
    print("== 清洗：把稿子味去掉 ==")
    cleaned = bv.clean("- **值得的地方**：三件治的都是琐事\n一句话：不是新玩具，是把订阅榨干")
    check("列表符号没了", not cleaned.startswith("-"), cleaned)
    check("加粗号没了", "**" not in cleaned)
    check("小标题没了", "值得的地方：" not in cleaned and "一句话：" not in cleaned, cleaned)
    check("内容留下了", "订阅榨干" in cleaned, cleaned)
    body, links = bv.split_link(OLD_SHARE)
    check("链接被摘出来", links and links[0].startswith("https://www.bilibili.com/video/BV"), str(links))
    check("正文里没有链接", "http" not in body, body)
    check("整段 Markdown 标题行会被丢掉", bv.clean("## 标题\n真的内容在这") == "真的内容在这")
    check("引号会被剥掉", bv.clean("“我刚看完这条”") == "我刚看完这条")

    print("== 截断 ==")
    cut = bv.clip("这条我看了两遍觉得挺上头尤其那个后坐力倍率还能再叠", 12)
    check("在标点处断", cut.endswith("…") or cut.endswith("。"), cut)
    check("不超长太多", len(cut) <= 13, f"{len(cut)} {cut}")
    check("本来够短就不动", bv.clip("短句。", 20) == "短句。")

    print("== 判定：什么叫又长又臭 ==")
    v = bv.judge(OLD_SHARE, 60)
    check("老那种分享判不合格", v["ok"] is False, str(v))
    check("指出太长", any("太长" in p for p in v["problems"]), str(v["problems"]))
    check("指出没有她自己", any("自己" in p for p in v["problems"]), str(v["problems"]))
    check("好句子能过", bv.judge(GOOD_SHARE, 60)["ok"] is True, str(bv.judge(GOOD_SHARE, 60)))
    analyst = "这条值得看，UP主讲了三个维度：后坐力、稳定、晃动。我记下了"
    check("测评词会被抓出来", any("分析稿" in p for p in bv.judge(analyst, 100)["problems"]),
          str(bv.judge(analyst, 100)["problems"]))
    with_list = "我看到三点：\n- 后坐力\n- 稳定\n- 晃动"
    check("分点会被抓出来", "有列表" in bv.judge(with_list, 200)["problems"])
    two_links = "我看了 https://a.com/x 和 https://b.com/y 都挺逗"
    check("多个链接会被抓出来", any("链接" in p for p in bv.judge(two_links, 200)["problems"]))
    check("空句子不合格", bv.judge("   ", 60)["ok"] is False)
    check("只有一遍时二刷判不合格",
          bv.judge("刚二刷完那歌，烂奇迹这句戳得我鼻子一酸", 60, viewings=1)["ok"] is False)
    check("确实两遍时二刷可放行",
          bv.judge("刚二刷完那歌，烂奇迹这句戳得我鼻子一酸", 60, viewings=2)["ok"] is True)

    print("== 语气素材 ==")
    tone = bv.tone_bits({"mood": "轻快", "drive": "好奇的劲儿上来了", "thought": "想搞明白脚架",
                         "owner_name": "阿明", "closeness": 0.62, "recent_topic": "三角洲"})
    check("心情进得去", "轻快" in tone, tone)
    check("驱力进得去", "好奇" in tone, tone)
    check("念头进得去", "脚架" in tone, tone)
    check("亲密关系会说出来", "亲近" in tone, tone)
    check("空状态不炸", bv.tone_bits(None) == "")

    print("== 提示词 ==")
    prompt = bv.share_prompt({"mood": "有点丧", "topic": "三角洲"}, {"title": "脚架怎么压"}, {"summary": "后坐力降一半"}, 60)
    check("写了字数上限", "60" in prompt, prompt[:80])
    check("要求有她自己的反应", "反应" in prompt)
    check("禁了测评词", "值得" in prompt and "要点" in prompt)
    check("给了说话样本", "我记下了" in prompt)
    check("带上视频标题", "脚架怎么压" in prompt)
    check("带上她此刻的情绪", "有点丧" in prompt)
    check("告诉她只完整看过一遍", "观看事实" in prompt and "第一遍" in prompt)

    print("== 生成分享 ==")
    ok = bv.make_share(FakeLLM("刚看完那个脚架的，原来后坐力能压一半，你打三角洲试试"), {}, {"bvid": "BV1abc12345"}, {})
    check("合格就采用", ok["ok"] is True, str(ok))
    check("长度受控", len(ok["text"]) <= 60, f"{len(ok['text'])} {ok['text']}")
    check("链接另外给", ok["link"] == "https://www.bilibili.com/video/BV1abc12345", ok["link"])
    check("正文里没有链接", "http" not in ok["text"])
    check("一次就够，不重复调用", ok["tries"] == 1, str(ok["tries"]))

    dup_watch = FakeLLM("喂爸爸，刚二刷完那歌，烂奇迹这句戳得我鼻子一酸",
                        "刚看完那歌，烂奇迹这句戳得我鼻子一酸")
    fixed = bv.make_share(dup_watch, {}, {"bvid": "BV1x"}, {"viewings": 1})
    check("二刷会被打回重写", "二刷" not in fixed["text"], fixed["text"])
    check("改完仍是她自己说的", fixed["ok"] is True, str(fixed))

    retry = FakeLLM(OLD_SHARE, "刚看完那个脚架的，后坐力真能压一半，我服")
    out = bv.make_share(retry, {}, {"bvid": "BV1x"}, {})
    check("第一遍不合格会重写", out["ok"] is True and out["tries"] == 2, str(out))
    check("重写时换了提示（都带样本）", len(retry.prompts) == 2, str(len(retry.prompts)))

    bad = bv.make_share(FakeLLM(OLD_SHARE, OLD_SHARE), {}, {"bvid": "BV1x"}, {"summary": "脚架能降后坐力"})
    check("两遍都不行就用兜底", bad["ok"] is False, str(bad))
    check("兜底也不长", len(bad["text"]) <= 70, f"{len(bad['text'])} {bad['text']}")
    check("兜底仍有她自己在", bv.has_self(bad["text"]), bad["text"])
    check("兜底也带链接", bad["link"].endswith("BV1x"))

    none = bv.make_share(None, {}, {"bvid": "BV1y"}, {})
    check("没模型也不崩", none["text"] and none["link"].endswith("BV1y"))

    boom = bv.make_share(BoomLLM(), {}, {"title": "脚架"}, {})
    check("模型报错也走兜底", boom["text"], str(boom))

    print("== 学完回一句 ==")
    lllm = FakeLLM("原来脚架后坐力能降一半，我有点想看第二遍测试怎么做的")
    learn = bv.make_learn_reply(
        lllm, {"mood": "轻快"}, "三角洲 后坐力", {"title": "脚架实测", "bvid": "BV1z"},
        {"summary": "脚架对后坐力有约 0.5 倍优化"})
    check("学完的话合格", learn["ok"] is True, str(learn))
    check("不超过 90 字", len(learn["text"]) <= 90, str(len(learn["text"])))
    check("提示词里问了她的感觉", "感觉" in lllm.prompts[0])
    fb = bv.make_learn_reply(None, {}, "三角洲", {"title": "脚架实测"}, {"summary": "脚架降后坐力"})
    check("没模型时给一句话", fb["text"] and "脚架" in fb["text"], str(fb))

    print("== 鱼塘报一句 ==")
    pllm = FakeLLM("刷完一轮，那个接入别的 agent 的我看得最起劲，回头你也试试")
    line = bv.make_pond_line(pllm, {"mood": "好奇"},
                             {"title": "dsh-ntr 发布", "why": "走 ACP 入口"})
    check("鱼塘那句合格", line["ok"] is True, str(line))
    check("不超过 70 字", len(line["text"]) <= 70, str(len(line["text"])))
    check("提示词禁止念数据", "播放量" in pllm.prompts[0])

    print("== 报告解析 ==")
    items = bv.pick_from_report(REPORT)
    check("能从报告里挑出条目", len(items) == 2, str(len(items)))
    check("带上 BV", items[0]["bvid"] == "BV13WHF6VEf7", str(items[0]))
    check("带上链接", items[0]["link"].startswith("https://www.bilibili.com/video/"))
    check("带上标题", "dsh-ntr" in items[0]["title"], items[0]["title"])
    check("带上它写的理由", "ACP" in items[0]["why"], items[0]["why"])
    check("空报告不炸", bv.pick_from_report("") == [])
    check("限制条数", len(bv.pick_from_report(REPORT, limit=1)) == 1)

    print("== 状态与工具（别念长清单）==")
    tools = ["bili_search", "bili_subtitle", "bili_like", "bili_reply", "bili_send_dynamic",
             "bili_memory_append", "bili_hot_videos"]
    summary = bv.tool_summary(tools)
    check("说了总数", "7" in summary, summary)
    check("不再把工具名一个个念", "bili_search" not in summary, summary)
    check("给了看全部的入口", "/b站 工具 全部" in summary, summary)
    state = {"bili_check_credential": {"logged_in": True, "uid": "900100007", "username": "大肥鱼布丁"},
             "bili_unread_messages": {"at": 2, "reply": 1}}
    line = bv.status_line(state)
    check("状态压成一句", "\n" not in line, line)
    check("带昵称", "大肥鱼布丁" in line, line)
    check("带未读", "@2" in line and "评论1" in line, line)
    check("没登录也说得清", "还没登录" in bv.status_line({}), bv.status_line({}))

    print("== 接线（别把话说回模板里）==")
    ticks_src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
    cmds_src = (ROOT / "deepseek_qq" / "brain_commands.py").read_text(encoding="utf-8")
    check("分享走 bili_voice", "make_share(" in ticks_src)
    check("分享会记下当次判定", "bili_voice_last" in ticks_src)
    check("/去学 的回复走 bili_voice", "make_learn_reply(" in cmds_src)
    check("/去学 也记一句", "bili_voice_last" in cmds_src)
    check("鱼塘刷完用她的口吻", "make_pond_line(" in (ROOT / "deepseek_qq" / "brain_memory.py").read_text(encoding="utf-8"))
    # _send_plain 内部已经记过历史，后面再 append 一条就会重复
    dup = []
    lines = ticks_src.splitlines()
    for i, line in enumerate(lines[:-1]):
        if "_send_plain(" in line and "append_history(" in lines[i + 1]:
            dup.append(i + 1)
    check("分享只记一条历史（不重复 append）", not dup, str(dup))

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
