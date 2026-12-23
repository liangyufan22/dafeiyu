"""④ 名片闸：模型写回来的印象/关系/事实，先过一道过滤再入库。

以前是 `str(...)[:60]` 直接写进 people.json —— 脏话、手机号、整段复述、
纯 emoji、"暂无" 这类空话都会进去当名片。
"""
from __future__ import annotations

import re

MAX_FACT = 100
MAX_IMPRESSION = 60
MAX_RELATION = 40

# 明显的脏话（只挡会让人看了不舒服的，不做道德审查）
_BAD_WORDS = (
    "操你", "草你", "操他", "妈的", "他妈的", "傻逼", "煞笔", "傻B", "智障",
    "吃屎", "去死", "滚你", "贱人", "婊子", "狗东西", "杂种",
)
# 隐私：这类东西一律不许进名片（跟 privacy_lens 的硬拦一致）
_PRIVATE_RE = re.compile(
    r"(\d{11})|(\d{3,4}[-\s]?\d{7,8})|([\w.+-]+@[\w-]+\.[\w.]+)|(\d{9,})"
)
_NAME_RE = re.compile(r"(李明|李强)")
# 空话/占位
_EMPTY_RE = re.compile(r"^(暂无|无|空|未知|null|none|n/?a|没有|不知道|不清楚)[。.!！]*$", re.I)
# 整段复述：出现"他说""她说"这种转述体，说明不像印象
_HEARSAY_RE = re.compile(r"(他说|她说|对方说|跟我说|聊天里说)")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_WS_RE = re.compile(r"\s+")
_ONLY_PUNCT_RE = re.compile(r"^[\W_]+$", re.U)


def clean_text(raw: object, limit: int) -> str:
    """压空白、去控制符、截长度。"""
    text = _CTRL_RE.sub(" ", str(raw or ""))
    text = _WS_RE.sub(" ", text).strip(" \t,，。；;：:")
    if limit > 0:
        text = text[:limit]
    return text.strip()


def reject_reason(text: str, *, kind: str = "fact") -> str:
    """能不能当名片用；能用返回 ""，不能用返回原因。"""
    value = str(text or "").strip()
    if not value:
        return "empty"
    # 先判"空话/纯标点"，再判长度 —— 否则"无"会被当成 too_short 而不是 placeholder
    if _EMPTY_RE.match(value):
        return "placeholder"
    if _ONLY_PUNCT_RE.match(value):
        return "punct_only"
    if len(value) < 2:
        return "too_short"
    if _PRIVATE_RE.search(value) or _NAME_RE.search(value):
        return "private"
    if any(word in value for word in _BAD_WORDS):
        return "dirty"
    if kind != "fact" and _HEARSAY_RE.search(value):
        return "hearsay"
    return ""


def gate(raw: object, limit: int, *, kind: str = "fact") -> str:
    """洗一遍再判；不过关返回 ""。"""
    text = clean_text(raw, limit)
    return "" if reject_reason(text, kind=kind) else text


def gate_list(items, limit: int, *, kind: str = "fact", max_items: int = 3) -> list[str]:
    """先全过一遍闸再去重截断 —— 先切片的话，"暂无"占掉的名额会把好句子挤没。"""
    out: list[str] = []
    for item in list(items or []):
        text = gate(item, limit, kind=kind)
        if text and text not in out:
            out.append(text)
        if len(out) >= max_items:
            break
    return out
