"""易变事实：法定节假日 / 汇率（带缓存，失败显式说，绝不静默编）。

为什么要有这个：`calendar_utils.py` 里那张节假日表只写死到 **2027 年**，
2028 元旦起查表会返回"不是节假日"——那是**静默答错**，比不答更糟。

这里的纪律：
1. 先读当天/当年的缓存文件，命中就直接用，一次网络都不发；
2. 缓存里没有才去 API（timor 节假日 10000 次/IP/24h；frankfurter 免 key）；
3. 还是拿不到 → 退 `calendar_utils` 的旧表，但**必须把"表只到 2027"说出来**；
4. 任何异常都不许变成"编一个答案"。

零第三方依赖（urllib），所有网络调用都有 timeout，且能被测试打桩。
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

try:  # 老表兜底；导入失败也不许炸（这个模块要能在任何场合 import）
    from . import calendar_utils
except Exception:  # noqa: BLE001
    calendar_utils = None  # type: ignore[assignment]

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
TIMOR_YEAR = "https://timor.tech/api/holiday/year/{year}"
FX_URL = "https://api.frankfurter.app/latest"
LAST_YEAR_IN_TABLE = 2027  # calendar_utils.HOLIDAYS 覆盖到的最后一年


def _get_json(url: str, timeout: float = 8.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


def _read_cache(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _write_cache(path: Path, data: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        _se.handle("facts_api.py::_write_cache::1", exc, level="silent")


# ------------------------------------------------------------------ 节假日


def _parse_timor(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """timor 的 holiday 是 {"01-01": {"holiday": true, "name": "元旦", ...}}。"""
    out: dict[str, dict[str, Any]] = {}
    holidays = data.get("holiday")
    if not isinstance(holidays, dict):
        return out
    for key, item in holidays.items():
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        is_off = bool(item.get("holiday"))
        # 调休上班日 timor 也给，但 holiday=false / name 里带"补班"
        out[str(key)] = {"name": name or ("补班" if not is_off else "假日"), "off": is_off}
    return out


def holiday_table(year: int, *, data_dir: Path | str = "data", fetch: bool = True) -> dict[str, Any]:
    """整年节假日：{"source": ..., "days": {"2027-01-01": {...}}, "note": ""}。"""
    cache = Path(data_dir) / "festivals" / f"{year}.json"
    cached = _read_cache(cache)
    if cached.get("days"):
        return {"source": "cache", "days": cached["days"], "note": ""}
    if fetch:
        try:
            data = _get_json(TIMOR_YEAR.format(year=year))
            days = _parse_timor(data)
            if days:
                _write_cache(
                    cache,
                    {
                        "year": year,
                        "fetched_at": datetime.now().isoformat(timespec="seconds"),
                        "days": days,
                    },
                )
                return {"source": "timor", "days": days, "note": ""}
        except Exception as exc:  # noqa: BLE001
            _se.handle("facts_api.py::holiday_table::1", exc, level="silent")
    return {
        "source": "none",
        "days": {},
        "note": f"拿不到 {year} 年的节假日表（我这儿的表只到 {LAST_YEAR_IN_TABLE} 年）",
    }


def holiday_of(when: date | str | None = None, *, data_dir: Path | str = "data",
               fetch: bool = True) -> dict[str, Any]:
    """某天是不是节假日：{"ok", "date", "is_off", "name", "note"}。

    `ok=False` 的意思是"我确实不知道"，调用方必须把 note 说出来，
    **不许**当成"这天不是节假日"。
    """
    if when is None:
        day = datetime.now().date()
    elif isinstance(when, date):
        day = when
    else:
        from . import quick_math

        day = quick_math.parse_date(str(when))

    key = day.isoformat()
    table = holiday_table(day.year, data_dir=data_dir, fetch=fetch)
    days = table.get("days") or {}
    if key in days:
        item = days[key]
        return {
            "ok": True,
            "date": key,
            "is_off": bool(item.get("off")),
            "name": str(item.get("name") or ""),
            "note": "",
            "source": table.get("source", ""),
        }

    # 缓存/接口都没覆盖这一年 → 退旧表，但把"只到 2027"讲清楚
    if table.get("source") == "none" or not days:
        fallback = ""
        if calendar_utils is not None:
            fallback = calendar_utils.HOLIDAYS.get(key, "")
        if day.year <= LAST_YEAR_IN_TABLE:
            return {
                "ok": True,
                "date": key,
                "is_off": bool(fallback),
                "name": fallback,
                "note": "",
                "source": "内置表",
            }
        return {
            "ok": False,
            "date": key,
            "is_off": False,
            "name": "",
            "note": f"我这儿只有到 {LAST_YEAR_IN_TABLE} 年的节假日表，{day.year} 年的还不知道",
            "source": "内置表",
        }

    # 表覆盖了这一年，但这天不是节假日（正常工作日/周末）
    return {"ok": True, "date": key, "is_off": False, "name": "", "note": "",
            "source": table.get("source", "")}


def upcoming_holiday(when: date | None = None, *, data_dir: Path | str = "data",
                     days: int = 60, fetch: bool = True) -> dict[str, Any]:
    """接下来 days 天内最近的假日（找不到返回 {}）。"""
    start = when or datetime.now().date()
    for offset in range(0, max(1, days) + 1):
        day = start + timedelta(days=offset)
        info = holiday_of(day, data_dir=data_dir, fetch=fetch)
        if info.get("ok") and info.get("is_off") and info.get("name"):
            return {**info, "in_days": offset}
    return {}


# ------------------------------------------------------------------ 汇率

_FX_CACHE_HOURS = 12


def fx_rates(base: str = "CNY", *, data_dir: Path | str = "data",
             now: datetime | None = None, fetch: bool = True) -> dict[str, Any]:
    """汇率（1 base = ? 各币种）。{"ok", "base", "rates", "date", "note"}。"""
    stamp = now or datetime.now()
    cache = Path(data_dir) / "cache" / f"fx_{base}.json"
    cached = _read_cache(cache)
    if cached.get("rates") and cached.get("at"):
        try:
            age = (stamp - datetime.fromisoformat(str(cached["at"]))).total_seconds()
        except Exception:  # noqa: BLE001
            age = 1e9
        if 0 <= age < _FX_CACHE_HOURS * 3600:
            return {
                "ok": True,
                "base": base,
                "rates": cached["rates"],
                "date": cached.get("date", ""),
                "note": "",
                "source": "cache",
            }
    if fetch:
        try:
            url = FX_URL + "?" + urllib.parse.urlencode({"from": base})
            data = _get_json(url)
            rates = data.get("rates") or {}
            if rates:
                payload = {
                    "base": base,
                    "rates": rates,
                    "date": str(data.get("date") or ""),
                    "at": stamp.isoformat(timespec="seconds"),
                }
                _write_cache(cache, payload)
                return {"ok": True, "base": base, "rates": rates,
                        "date": payload["date"], "note": "", "source": "frankfurter"}
        except Exception as exc:  # noqa: BLE001
            _se.handle("facts_api.py::fx_rates::1", exc, level="silent")
    if cached.get("rates"):
        return {"ok": True, "base": base, "rates": cached["rates"],
                "date": cached.get("date", ""), "note": "这是上次查的汇率，可能不是今天的",
                "source": "cache"}
    return {"ok": False, "base": base, "rates": {}, "date": "",
            "note": "查不到今天的汇率（网络没通）", "source": "none"}


def convert_money(amount: float, src: str, dst: str, *, data_dir: Path | str = "data",
                  fetch: bool = True) -> dict[str, Any]:
    """金额换算：走 fx_rates，跨 CNY 需要两步。"""
    src, dst = str(src).upper().strip(), str(dst).upper().strip()
    if src == dst:
        return {"ok": True, "value": float(amount), "note": ""}
    # frankfurter 只支持以某币为基准一次，统一先换成 CNY 再换出去
    first = fx_rates("CNY", data_dir=data_dir, fetch=fetch)
    if not first.get("ok"):
        return {"ok": False, "value": None, "note": first.get("note", "汇率查不到")}
    rates = first.get("rates") or {}
    to_cny = 1.0 if src == "CNY" else (1.0 / float(rates[src])) if src in rates else None
    from_cny = 1.0 if dst == "CNY" else float(rates.get(dst) or 0) or None
    if not to_cny or not from_cny:
        return {"ok": False, "value": None, "note": f"我这儿没有 {src}→{dst} 的汇率"}
    return {
        "ok": True,
        "value": float(amount) * to_cny * from_cny,
        "date": first.get("date", ""),
        "note": "",
    }


def summary(*, data_dir: Path | str = "data") -> dict[str, Any]:
    fest = Path(data_dir) / "festivals"
    years = sorted(p.stem for p in fest.glob("*.json")) if fest.exists() else []
    return {
        "last_year_in_table": LAST_YEAR_IN_TABLE,
        "holiday_cache_years": years,
        "fx_cache_hours": _FX_CACHE_HOURS,
    }