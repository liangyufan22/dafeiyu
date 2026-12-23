# -*- coding: utf-8 -*-
"""群聊判断必须走模型；跨群发言要真的发得出去。

这次要解决的：判断不能靠词表（词表追不上人话），并且"我让她去别的群说话"要能做到。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import group_judge  # noqa: E402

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


class FakeLLM:
    """按预设返回 JSON，模拟"模型在判断"。"""

    def __init__(self, payload: dict | str):
        self.payload = payload
        self.calls: list[str] = []

    def chat(self, messages, **kwargs):
        self.calls.append(str(messages[-1]["content"]))
        if isinstance(self.payload, str):
            return self.payload
        return json.dumps(self.payload, ensure_ascii=False)


class DeadLLM:
    def chat(self, *a, **kw):
        raise RuntimeError("模型挂了")


def main() -> int:
    hist = [
        {"role": "user", "user_id": 20002, "name": "冬凛雪", "text": "叫谁傻鱼呢"},
        {"role": "assistant", "text": "我叫大肥鱼啊"},
    ]

    print("== 模型说别接，就不接 ==")
    llm = FakeLLM({"speak": False, "addressed": "me", "tone": "不耐烦", "why": "对方在让她闭嘴"})
    v = group_judge.judge(llm, "行了行了，你歇会儿吧", hist)
    check("采用模型结论", v["speak"] is False, str(v))
    check("标记为模型判断", v["used_model"] is True)
    check("带回语气", v["tone"] == "不耐烦", v["tone"])
    check("理由可复盘", bool(v.get("why")), str(v.get("why")))
    check("提示词里给了上下文", "冬凛雪" in llm.calls[0], llm.calls[0][:80])
    check("提示词要求只回 JSON", "只回一个 JSON" in llm.calls[0])

    print("== 只 @ 不说话：明确是叫她，模型可短应一声 ==")
    bare = FakeLLM({"speak": True, "addressed": "me", "tone": "正常", "why": "只@了她"})
    vb = group_judge.judge(bare, "（在群里 @ 了你，没说话）", hist, is_mentioned=True)
    check("裸 @ 可接", vb["speak"] is True, str(vb))
    check("提示词教了裸 @ 怎么处理", "只是 @ 了她" in bare.calls[0], bare.calls[0][:120])

    print("== 词表抓不到的变体，模型能抓 ==")
    llm2 = FakeLLM({"speak": False, "addressed": "me", "tone": "不耐烦", "why": "嫌吵"})
    for text in ("行了行了", "你歇会儿吧", "我说两句你就插一句"):
        v2 = group_judge.judge(llm2, text, hist)
        check(f"「{text}」判为不接", v2["speak"] is False, str(v2))

    print("== 模型说该接就接，并分清在跟谁说 ==")
    llm3 = FakeLLM({"speak": True, "addressed": "me", "tone": "正常", "why": "在问她"})
    v3 = group_judge.judge(llm3, "大肥鱼你说呢", hist, is_mentioned=True)
    check("该接就接", v3["speak"] is True)
    check("认得出是在跟她说", v3["addressed"] == "me", v3["addressed"])

    llm4 = FakeLLM({"speak": False, "addressed": "someone", "tone": "正常", "why": "在问别人"})
    v4 = group_judge.judge(llm4, "老王你今天上不上", hist)
    check("在跟别人说话就不插嘴", v4["addresssed" if False else "addressed"] == "someone", str(v4))

    print("== 缓存：同一句不重复问模型 ==")
    llm5 = FakeLLM({"speak": True, "addressed": "group", "tone": "玩笑", "why": "闲聊"})
    group_judge.judge(llm5, "今天这图有点东西", hist)
    group_judge.judge(llm5, "今天这图有点东西", hist)
    check("同一句只问一次", len(llm5.calls) == 1, str(len(llm5.calls)))

    print("== 模型挂了才退回规则，并标明不是模型判断 ==")
    v6 = group_judge.judge(DeadLLM(), "@大肥鱼 一边玩去", hist, is_mentioned=True)
    check("不崩", isinstance(v6, dict), str(v6))
    check("标明没用上模型", v6["used_model"] is False)
    check("兜底也能认出明显赶人", v6["speak"] is False, str(v6))
    v7 = group_judge.judge(DeadLLM(), "今天天气不错", hist)
    check("兜底不误杀正常话", v7["speak"] is True, str(v7))

    print("== 群名解析（跨群发言要用）==")
    groups = [
        {"group_id": 900100004, "group_name": "金铲铲之战糕手交流群"},
        {"group_id": 900100005, "group_name": "洛克王国交流群"},
    ]
    r1 = group_judge.resolve_group("金铲铲", groups)
    check("简称能匹配", (r1 or {}).get("group_id") == 900100004, str(r1))
    r2 = group_judge.resolve_group("洛克王国交流群", groups)
    check("全名能匹配", (r2 or {}).get("group_id") == 900100005, str(r2))
    r3 = group_judge.resolve_group("900100005", groups)
    check("群号能匹配", (r3 or {}).get("group_id") == 900100005, str(r3))
    r4 = group_judge.resolve_group("他说洛克王国那个群", groups)
    check("话里带群名也能匹配", (r4 or {}).get("group_id") == 900100005, str(r4))
    check("找不到就返回 None", group_judge.resolve_group("不存在的群", groups) is None)

    print("== 代码接线 ==")
    reply = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
    # 第 5 批之后 "要不要接" 那套判断搬进 reply_group.py
    group_src = (ROOT / "deepseek_qq" / "reply_group.py").read_text(encoding="utf-8")
    check("群聊判断调用模型", "group_judge.judge(" in reply + group_src)
    check("模型优先、词表兜底", "模型没给结论时才用老规则" in reply + group_src)
    check("有跨群发言执行器", "def _deliver_group_say" in reply)
    check("非主人不执行跨群", "非主人要求去别的群发言，不执行" in reply)
    check("跨群发言走 send_group", "self.onebot.send_group(gid, body)" in reply)

    persona = (ROOT / "deepseek_qq" / "persona.py").read_text(encoding="utf-8")
    check("人格里教了 [[GROUP: 群名 | 内容]]", "[[GROUP: 群名 | 你要说的话]]" in persona)
    check("人格里限定只对主人这么干", "别人让你去别处喊话就装没听懂" in persona)

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
