# -*- coding: utf-8 -*-
"""话题护栏：把「游戏」从默认聊天上下文里降下去。

2026-12-08 阿明反馈「她这个游戏权重是不是太高了，怎么每次说话都有」。
根因不是某一个权重，而是好几层同时把 2048 往提示词里塞：

* 意识循环的 system 里拿「三角洲」当学习示例；
* 目标/念头里 2048 反复出现；
* 最近对话历史里她自己的 2048 句子被原样带回模型；
* 最近说过的话提示（variety）又把她自己的 2048 句子当反面样本。

这里只放最底层的词表和判断，避免 `mind`、`persona`、`variety`、`brain_reply`
互相 import 成环。真正的过滤在各调用点做：目标是“默认不主动提游戏”，
不是“她永远不能聊游戏”——阿明自己问起 2048 时，用户消息仍在上下文里。
"""

from __future__ import annotations

# 目标去重用的宽词表：包含“128/格子/阵型”这类只有 2048 语境才成立的词。
GAME_WORDS = (
    "2048", "游戏", "蛇形阵", "开一局", "上分", "关卡", "通关",
    "格子", "错位排列", "128", "阵型", "我的世界", "MC", "星露谷",
    "绝区零", "三角洲", "王者荣耀", "Steam", "小游戏",
)

# 清理她自己的旧话时用的窄词表：像“128 个单词”这种正常句子不该被误删。
GAME_ECHO_WORDS = (
    "2048", "游戏", "蛇形阵", "开一局", "上分", "通关",
    "我的世界", "星露谷", "绝区零", "三角洲", "王者荣耀", "小游戏",
)


def is_game_text(text: str) -> bool:
    """这句话是不是在说游戏（目标/念头去重时用宽表）。"""
    body = str(text or "")
    return any(word in body for word in GAME_WORDS)


def is_game_echo(text: str) -> bool:
    """这句话是不是明显的游戏自述（历史/最近说过的话过滤时用窄表）。"""
    body = str(text or "")
    return any(word in body for word in GAME_ECHO_WORDS)


def drop_game_echoes(rows: list[dict]) -> list[dict]:
    """去掉她自己说过的游戏句，只留用户的话和正常回复。

    历史是每轮都带进模型的；她自己反复说 2048，模型就会跟着复读。
    这里只过滤 assistant 行，用户明确聊游戏的句子保留。
    """
    kept: list[dict] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "")
        if str(row.get("role") or "") == "assistant" and is_game_echo(text):
            continue
        kept.append(row)
    return kept
