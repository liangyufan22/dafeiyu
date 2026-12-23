"""把“现在几点、白天还是黑夜”整理成模型能直接用的提示。"""

from __future__ import annotations

from datetime import datetime


def period(now: datetime) -> tuple[str, str]:
    """返回（时段名，白天/黑夜）。"""
    hour = now.hour
    if 0 <= hour < 5:
        return "凌晨", "深夜"
    if 5 <= hour < 7:
        return "清晨", "白天"
    if 7 <= hour < 11:
        return "上午", "白天"
    if 11 <= hour < 13:
        return "中午", "白天"
    if 13 <= hour < 17:
        return "下午", "白天"
    if 17 <= hour < 19:
        return "傍晚", "白天"
    if 19 <= hour < 23:
        return "晚上", "黑夜"
    return "深夜", "黑夜"


def greeting(now: datetime) -> str:
    name, _ = period(now)
    return {
        "凌晨": "夜深了",
        "清晨": "早",
        "上午": "上午好",
        "中午": "中午好",
        "下午": "下午好",
        "傍晚": "傍晚好",
        "晚上": "晚上好",
        "深夜": "夜深了",
    }[name]


def hint(now: datetime, weekday: str = "") -> str:
    """时间只给一行背景。

    2026-11-07 之前这里还写着"这个点通常困/刚下课/该吃饭了"，
    实测她把这句当成话头直接念出来（"这个点你该睡了吧"）。
    同时也不再写"不要每条都报时间"这种带关键词的否定句——反而像在提醒她说。
    """
    name, light = period(now)
    clock = now.strftime("%H:%M")
    day = weekday or ("周" + "一二三四五六日"[now.weekday()])
    return f"【时间背景】{now:%Y年%m月%d日} {day} {clock}，{name}（{light}）。时间只是背景。"
