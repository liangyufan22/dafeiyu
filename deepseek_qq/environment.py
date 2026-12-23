"""本地时间、日期、学期和天气快照。

默认使用通用坐标；可用环境变量 QQBOT_WEATHER_LAT / QQBOT_WEATHER_LON 改成自己所在城市。
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import datetime

WMO = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "有雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "强阵雨", 82: "暴雨",
    85: "阵雪", 86: "强阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷暴",
}

WEEKDAYS = "一二三四五六日"


def fetch_weather(timeout: float = 12.0) -> dict:
    """当前城市天气；无 key，失败时抛异常，不编造。"""
    lat = float(os.environ.get("QQBOT_WEATHER_LAT", "35.0"))
    lon = float(os.environ.get("QQBOT_WEATHER_LON", "105.0"))
    params = urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "Asia/Shanghai",
            "forecast_days": 1,
        }
    )
    url = "https://api.open-meteo.com/v1/forecast?" + params
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    current = data.get("current") or {}
    daily = data.get("daily") or {}
    code = int(current.get("weather_code") or 0)
    high = (daily.get("temperature_2m_max") or [None])[0]
    low = (daily.get("temperature_2m_min") or [None])[0]
    rain = (daily.get("precipitation_probability_max") or [None])[0]
    return {
        "text": WMO.get(code, "天气不明"),
        "temp": round(float(current.get("temperature_2m") or 0), 1),
        "feels": round(float(current.get("apparent_temperature") or 0), 1),
        "humidity": int(current.get("relative_humidity_2m") or 0),
        "wind": round(float(current.get("wind_speed_10m") or 0), 1),
        "high": None if high is None else round(float(high), 1),
        "low": None if low is None else round(float(low), 1),
        "rain_chance": None if rain is None else int(rain),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }


def snapshot(now: datetime | None = None, weather: dict | None = None) -> dict:
    now = now or datetime.now()
    return {
        "date": now.date().isoformat(),
        "weekday": "周" + WEEKDAYS[now.weekday()],
        "time": now.strftime("%H:%M"),
        "city": "本机",
        "weather": weather or {},
    }


def weather_line(env: dict) -> str:
    weather = (env or {}).get("weather") or {}
    if not weather:
        return ""
    parts = [str(weather.get("text") or "天气不明")]
    if weather.get("temp") is not None:
        parts.append(f"{weather['temp']}℃")
    if weather.get("high") is not None and weather.get("low") is not None:
        parts.append(f"最高{weather['high']}℃/最低{weather['low']}℃")
    if weather.get("rain_chance") is not None:
        parts.append(f"降雨概率{weather['rain_chance']}%")
    return "，".join(parts)
