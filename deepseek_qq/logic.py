"""便宜的逻辑前置层：先判断对方在说什么，再让模型回。

不额外调用模型，只用规则做语用/指代/问题类型分析，把结果作为提示注入。
"""

from __future__ import annotations

import re
from typing import Any


def _last_ref(history: list[dict[str, Any]], speaker: str) -> str:
    for item in reversed(history[-12:]):
        if item.get("role") != "user":
            continue
        name = str(item.get("name") or "").strip()
        if name and name != speaker:
            return name
        text = str(item.get("text") or "").strip()
        if text:
            return text[:24]
    return ""


def analyze(
    text: str,
    history: list[dict[str, Any]] | None = None,
    speaker: str = "",
) -> dict[str, Any]:
    value = re.sub(r"\s+", " ", (text or "").strip())
    low = value.lower()
    history = history or []
    result: dict[str, Any] = {
        "core": value[:100],
        "speech_act": "statement",
        "question": "",
        "negation": False,
        "condition": False,
        "comparison": False,
        "causal": False,
        "reference": "",
        "ref_name": "",
    }
    if not value:
        return result

    if re.search(r"[?？]|吗|呢|是不是|有没有|对不对|行不行|好不好|能不能|要不要", value):
        result["speech_act"] = "question"
    if re.search(r"^(?:你)?(?:帮我|给我|去|发|查|写|打开|记住|提醒|告诉|翻译|总结|解释)", value):
        result["speech_act"] = "request"
    if re.search(r"哈哈|笑死|绷不住|狗头|梗|乐死|离谱", low):
        result["speech_act"] = "joke"
    if re.search(r"傻逼|脑残|滚|有病|废物|闭嘴|妈的|操|草", low):
        result["speech_act"] = "insult"

    if re.search(r"谁|哪位|哪个人", value):
        result["question"] = "问人"
    elif re.search(r"什么时候|几点|哪天|多久|多久了", value):
        result["question"] = "问时间"
    elif re.search(r"哪里|哪儿|在哪", value):
        result["question"] = "问地点"
    elif re.search(r"为什么|为啥|怎么会|凭什么", value):
        result["question"] = "问原因"
    elif re.search(r"怎么|如何|咋|怎么办", value):
        result["question"] = "问方式"
    elif re.search(r"什么|啥|哪个|哪些", value):
        result["question"] = "问事物"
    elif result["speech_act"] == "question":
        result["question"] = "是非/选择"

    result["negation"] = bool(re.search(r"不|没|别|未|无|不是|没有|不要", value))
    result["condition"] = bool(re.search(r"如果|要是|的话|只要|除非|万一|假如", value))
    result["comparison"] = bool(re.search(r"比|更|最|不如|一样|差|强|厉害", value))
    result["causal"] = bool(re.search(r"因为|所以|导致|结果|于是|因此", value))

    ref = re.search(r"(他|她|它|这个人|那个人|刚才那个|上面那个|这个|那个)", value)
    if ref:
        result["reference"] = ref.group(1)
        result["ref_name"] = _last_ref(history, speaker)

    # 去掉寒暄/语气词，保留真正的命题
    core = re.sub(r"^(?:那个|就是|话说|其实|所以|然后|诶|哎|喂|在吗)[，,。.!！?？\s]*", "", value)
    core = re.sub(r"[哈嘿呵嗯哦啊呀吧啦嘛]+$", "", core).strip()
    result["core"] = core[:100] or value[:100]
    return result


def prompt_block(info: dict[str, Any]) -> str:
    if not info:
        return ""
    lines = [f"对方这句话的核心：{info.get('core', '')}"]
    act = {
        "question": "在提问",
        "request": "在提要求",
        "joke": "在开玩笑/接梗",
        "insult": "在骂人/挑衅",
        "statement": "在陈述",
    }.get(str(info.get("speech_act")), "在说话")
    lines.append(f"语用：{act}" + (f"，问题类型：{info['question']}" if info.get("question") else ""))
    flags: list[str] = []
    if info.get("negation"):
        flags.append("有否定")
    if info.get("condition"):
        flags.append("有条件")
    if info.get("comparison"):
        flags.append("有比较")
    if info.get("causal"):
        flags.append("有因果")
    if flags:
        lines.append("逻辑点：" + "、".join(flags))
    if info.get("reference"):
        target = info.get("ref_name") or "最近提到的人/事"
        lines.append(f"指代：{info['reference']} 可能指「{target}」；拿不准就按最近上下文理解。")
    lines.append(
        "先直接回应核心，别答非所问；对方在问就先把答案说清楚，再接情绪；"
        "不要把反问当陈述，也不要漏掉否定/条件。"
    )
    return "【逻辑前置】\n" + "\n".join(f"- {line}" for line in lines)
