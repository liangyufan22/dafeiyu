"""brain_reply 的小工具（2026-11-15 第 5 批整块搬出）：句子相似度、被踢群识别、休息信号。"""
from __future__ import annotations


def _text_close(a: str, b: str) -> bool:
    """两句话是不是在说同一件事（去标点后包含关系，或整句相似度 ≥0.72）。"""
    import re as _re

    def clean(text: str) -> str:
        return _re.sub(r"[\s，。、！？~～…,.!?\"'“”‘’()（）\[\]【】:：;；-]", "", str(text or ""))

    left, right = clean(a), clean(b)
    if not left or not right:
        return False
    if left in right or right in left:
        return True
    # "说好下周六去看海啊" vs "我们说好下周六去看海，别忘了"：差的是语气词，不是事情
    import difflib

    return difflib.SequenceMatcher(None, left, right).ratio() >= 0.72


# 发送失败时判断"是不是被移出群了"：命中就记下来，以后不再往这个群发
_KICKED_PATTERNS = ("被移出该群", "已被移出", "移出该群", "被踢出", "踢出该群", "你不在该群", "群不存在")


def _looks_kicked(err: str) -> bool:
    return any(p in (err or "") for p in _KICKED_PATTERNS)


# 她说"要睡/关屏/别刷了"这类话 → B站系统该收敛（别接着开新视频刷）
_REST_WORDS = ("要睡", "去睡", "睡觉", "睡了", "午睡", "晚睡", "关屏", "关手机",
               "关平板", "休息", "不看了", "别刷", "眯一会", "眯会儿", "躺平", "躺下")


def _looks_rest(text: str) -> bool:
    return any(p in (text or "") for p in _REST_WORDS)


def _gist(text: str, size: int = 2) -> set[str]:
    """粗糙的 2-gram 集合，用来判断两句话"是不是一个意思"。"""
    body = "".join(ch for ch in str(text or "") if ch.strip())
    if len(body) < size:
        return {body} if body else set()
    return {body[i:i + size] for i in range(len(body) - size + 1)}


def _same_gist(a: str, b: str, *, ratio: float = 0.5, ignore: str = "") -> bool:
    """两句话的 2-gram 重合度到 0.5 就算"重复"（给两个人各写稿时用）。

    `ignore` 是共同的事实底稿：两个人各写一句必然都包含同一件事的描述
    （"便签插件敲完了"），那部分不算"重复"，真正要比的是**说法**。
    """
    ga, gb = _gist(a), _gist(b)
    if ignore:
        shared = _gist(ignore)
        ga, gb = ga - shared, gb - shared
    if not ga or not gb:
        return False
    return len(ga & gb) / float(min(len(ga), len(gb))) >= ratio
