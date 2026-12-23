# -*- coding: utf-8 -*-
"""文本统计小工具：中文字数、句子数、平均句长。

独立模块，不被 brain/server 依赖，可单独调用：

    from deepseek_qq.text_stats import stats
    stats("你好。今天天气不错！")  # {'chars': 8, 'sentences': 2, 'avg_len': 4.0}
"""

from __future__ import annotations

import re

__all__ = ["stats", "count_chars", "split_sentences"]

# 中文（含扩展 A）字符范围
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
# 句子分隔符：。！？
_SENT_SPLIT = re.compile(r"[。！？]+")


def count_chars(text: str) -> int:
    """数中文字符个数（只算汉字，标点/数字/字母不计）。"""
    if not isinstance(text, str):
        return 0
    return len(_CJK.findall(text))


def split_sentences(text: str) -> list[str]:
    """按 。！？ 切句，去掉空段。没有标点但有内容时算一句。"""
    if not isinstance(text, str):
        return []
    parts = [p.strip() for p in _SENT_SPLIT.split(text)]
    parts = [p for p in parts if p]
    return parts


def stats(text: str) -> dict:
    """统计文本：chars 中文字数、sentences 句子数、avg_len 平均句长。

    avg_len = chars / sentences，保留两位小数；没有句子时为 0.0。
    非法输入（None、非字符串）按空文本处理，不抛异常。
    """
    if not isinstance(text, str):
        text = ""
    chars = count_chars(text)
    sentences = len(split_sentences(text))
    avg_len = round(chars / sentences, 2) if sentences else 0.0
    return {"chars": chars, "sentences": sentences, "avg_len": avg_len}
