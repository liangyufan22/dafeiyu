"""日期感知：星期、月份、季节、中国法定节假日。"""

from __future__ import annotations

from datetime import datetime, timedelta

# 中国法定节假日（2025-2027）：日期 -> 节日名
# 调休补班日也标出来
HOLIDAYS: dict[str, str] = {
    # 2025
    "2025-01-01": "元旦",
    "2025-01-28": "春节", "2025-01-29": "春节", "2025-01-30": "春节",
    "2025-01-31": "春节", "2025-02-01": "春节", "2025-02-02": "春节",
    "2025-02-03": "春节", "2025-02-04": "春节",
    "2025-04-04": "清明", "2025-04-05": "清明", "2025-04-06": "清明",
    "2025-05-01": "劳动节", "2025-05-02": "劳动节", "2025-05-03": "劳动节",
    "2025-05-04": "劳动节", "2025-05-05": "劳动节",
    "2025-05-31": "端午", "2025-06-01": "端午", "2025-06-02": "端午",
    "2025-10-01": "国庆", "2025-10-02": "国庆", "2025-10-03": "国庆",
    "2025-10-04": "国庆", "2025-10-05": "国庆", "2025-10-06": "国庆",
    "2025-10-07": "国庆", "2025-10-08": "国庆",
    # 2026
    "2026-01-01": "元旦",
    "2026-02-16": "春节", "2026-02-17": "春节", "2026-02-18": "春节",
    "2026-02-19": "春节", "2026-02-20": "春节", "2026-02-21": "春节",
    "2026-02-22": "春节",
    "2026-04-04": "清明", "2026-04-05": "清明", "2026-04-06": "清明",
    "2026-05-01": "劳动节", "2026-05-02": "劳动节", "2026-05-03": "劳动节",
    "2026-05-04": "劳动节", "2026-05-05": "劳动节",
    "2026-06-19": "端午", "2026-06-20": "端午", "2026-06-21": "端午",
    "2026-09-25": "中秋", "2026-09-26": "中秋", "2026-09-27": "中秋",
    "2026-10-01": "国庆", "2026-10-02": "国庆", "2026-10-03": "国庆",
    "2026-10-04": "国庆", "2026-10-05": "国庆", "2026-10-06": "国庆",
    "2026-10-07": "国庆", "2026-10-08": "国庆",
    # 2027
    "2027-01-01": "元旦",
    "2027-02-06": "春节", "2027-02-07": "春节", "2027-02-08": "春节",
    "2027-02-09": "春节", "2027-02-10": "春节", "2027-02-11": "春节",
    "2027-02-12": "春节",
    "2027-04-05": "清明", "2027-04-06": "清明", "2027-04-07": "清明",
    "2027-05-01": "劳动节", "2027-05-02": "劳动节", "2027-05-03": "劳动节",
    "2027-05-04": "劳动节", "2027-05-05": "劳动节",
    "2027-06-09": "端午", "2027-06-10": "端午", "2027-06-11": "端午",
    "2027-09-15": "中秋", "2027-09-16": "中秋", "2027-09-17": "中秋",
    "2027-10-01": "国庆", "2027-10-02": "国庆", "2027-10-03": "国庆",
    "2027-10-04": "国庆", "2027-10-05": "国庆", "2027-10-06": "国庆",
    "2027-10-07": "国庆", "2027-10-08": "国庆",
}

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

MONTH_SEASON = {
    1: "冬天", 2: "冬天尾巴", 3: "春天", 4: "春天", 5: "初夏",
    6: "夏天", 7: "夏天", 8: "夏天", 9: "秋天", 10: "秋天",
    11: "深秋", 12: "冬天",
}


def date_snapshot(now: datetime | None = None) -> dict:
    """返回今天的日期感知：星期、季节、是否节假日、心情影响系数。"""
    now = now or datetime.now()
    today = now.date()
    key = today.isoformat()
    weekday = today.weekday()  # 0=周一

    holiday = HOLIDAYS.get(key, "")
    # 昨天/明天是不是节假日（节前/节后效应）
    yesterday = (today - timedelta(days=1)).isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    eve_holiday = HOLIDAYS.get(yesterday, "")
    next_holiday = HOLIDAYS.get(tomorrow, "")

    is_weekend = weekday >= 5
    is_holiday = bool(holiday)
    is_off = is_weekend or is_holiday  # 今天是不是不用上课

    # 心情影响系数
    v_delta = 0.0
    e_delta = 0.0
    hints = []

    if weekday == 0 and not is_holiday:
        v_delta -= 0.02
        hints.append("周一，他一早就有课")
    elif weekday == 4 and not is_holiday:
        v_delta += 0.01
        hints.append("周五，明天放假了")
    elif weekday == 6 and not is_holiday:
        v_delta -= 0.01
        hints.append("周日晚上，他明天又要上课")

    if is_holiday:
        v_delta += 0.03
        e_delta += 0.02
        hints.append(f"今天是{holiday}")
    elif next_holiday:
        v_delta += 0.02
        hints.append(f"明天就是{next_holiday}了")
    elif eve_holiday:
        v_delta -= 0.01
        hints.append(f"刚过完{eve_holiday}，有点不想上班")

    if is_off and not is_holiday:
        hints.append("周末，不用早起")

    season = MONTH_SEASON.get(today.month, "")
    month_cn = f"{today.month}月"

    return {
        "date": key,
        "weekday": WEEKDAY_CN[weekday],
        "weekday_num": weekday,
        "month": month_cn,
        "season": season,
        "holiday": holiday,
        "is_off": is_off,
        "v_delta": v_delta,
        "e_delta": e_delta,
        "hints": hints,
    }


def date_hint_text(snap: dict) -> str:
    """生成给 LLM 的日期提示文本。"""
    parts = [f"今天是{snap['month']}{snap['weekday']}，{snap['season']}"]
    if snap.get("holiday"):
        parts.append(f"今天是{snap['holiday']}")
    if snap.get("hints"):
        parts.append("；".join(snap["hints"]))
    return "，".join(parts) + "。"
