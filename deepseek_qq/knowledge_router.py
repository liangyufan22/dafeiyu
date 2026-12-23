"""常识与逻辑的三档路由（R1~R13）。

一句话进来先问：这事该不该查？查哪一档？

    A 档（常驻，≤400 字）：防编造红线 + 常用换算 + 今天的日期。写死在代码里，不进配置。
    B 档（按需检索）：本地 SQLite FTS5 常识库（`kb_store.py`），命中率过阈值才注入，≤600 字。
    B+ 档（梗百科）：本地 6792 条梗库，只在“像在问梗”时注入一条，≤600 字。
    C 档（工具）：算数 / 单位 / 日期 / 节假日 / 天气 / 汇率——**能算就别让模型猜**。

依据：
- 方案 `docs/plan-eq-knowledge-1110.md` §3.6 的 R1~R12 路由表
- Zep/Graphiti 的两步检索（先高 recall 拉候选、再 rerank 提 precision）
- Generative Agents 的"检索到才注入"，不把库端上来

纪律（踩过的）：
- **时间敏感的事实永不拿本地库回答**（"今年 GDP 多少"这种，库里都是旧的）
- 命中率不够就**不注入**，宁可不说也别给一条不相干的常识
- 本地算出来的数**原样给她**，并写明"这是工具算的，别再心算"
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from . import calendar_utils, facts_api, kb_store, memewiki, quick_math

# ---- A 档：常驻的一小块（硬上限 400 字，别往里加东西）
RED_LINES = (
    "不确定就说不知道，别编人名、日期、数字；"
    "引用别人的话要能说出是谁说的；算数和换算用工具算完再说；"
    "查不到就说“我去查一下”。"
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
UNIT_LINES = "1斤=500克，1里=500米，1尺≈33.3厘米，1寸≈3.33厘米，1公斤=1000克。"

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "b_min_score": 0.25,
    "b_top": 3,
    "b_max_chars": 600,
    "meme_enabled": True,
    "meme_min_score": 0.55,
    "meme_top": 1,
    "meme_max_chars": 600,
    "a_max_chars": 400,
    "time_sensitive_uses_web": True,
    "note": "常识三档：A 常驻红线/换算、B 本地 FTS5 常识库、C 本地工具（算数/日期/节假日/天气/汇率）",
}

_T = re.compile(r"[1-9０-９]|[零一二三四五六七八九十百千万亿]")
_MATH = re.compile(r"[0-9００-９]\s*[+\-*/×÷^（）()%]|[0-9]\s*[加减乘除]|等于几|算一下|算算|计算")
_UNIT = re.compile(
    r"[0-9.]+\s*(?:斤|公斤|千克|克|两|吨|里|公里|千米|米|厘米|毫米|尺|寸|升|毫升|"
    r"小时|分钟|秒|天|元|块|美元|日元|欧元)"
)
_DATE = re.compile(r"几号|几月|星期几|礼拜几|周几|今天是|明天|昨天|后天|几天后|下周|这个月|今年")
_HOLIDAY = re.compile(r"放假|假期|调休|法定|上班|休息|节假日|过节|公共假期")
_WEATHER = re.compile(r"天气|下雨|下雪|几度|气温|带伞|冷|热不热|冷不冷|阴天|晴")
_FX = re.compile(r"汇率|美元|日元|欧元|英镑|港币|人民币|外汇")
_FACT_WORD = re.compile(
    r"是什么|干什么用|有什么用|在哪|在哪里|属于什么|是谁|是哪|哪年|哪款|哪家|谁|哪国|出生|成立|作者|谁写"
)
_TIME_SENSITIVE = re.compile(r"最新|今年|今年度|目前|现在|今天|刚刚|最近|本季度|上个月")


def _cfg(over: dict[str, Any] | None) -> dict[str, Any]:
    cfg = dict(DEFAULT_CFG)
    if isinstance(over, dict):
        for key, value in over.items():
            if value is not None:
                cfg[key] = value
    return cfg


def a_block(now: datetime | None = None, *, cfg: dict[str, Any] | None = None) -> str:
    """常驻那一小块：红线 + 换算 + 今天几号。"""
    conf = _cfg(cfg)
    if not conf.get("enabled", True):
        return ""
    now = now or datetime.now()
    snap = calendar_utils.date_snapshot(now)
    parts = [
        f"【常识底线】{RED_LINES}",
        f"常用换算：{UNIT_LINES}",
        f"今天：{snap['date']} {snap['weekday']}",
    ]
    text = "\n".join(parts)
    limit = int(conf.get("a_max_chars") or 400)
    return text[:limit]


def _math_answer(text: str) -> dict[str, Any] | None:
    # 口语里的平方/立方，模型经常算错
    power = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*的?\s*(平方|立方)", text)
    if power:
        base = float(power.group(1))
        result = base * base if power.group(2) == "平方" else base * base * base
        expr_txt = f"{power.group(1)}{power.group(2)}"
        answer = quick_math.tidy_number(result)
        return {
            "tier": "C",
            "rule": "R1",
            "tool": "quick_math",
            "answer": answer,
            "block": f"【我算过了】{expr_txt} = {answer}（工具算的，直接用这个数）",
        }
    if not _MATH.search(text):
        return None
    # 只留数字和运算符：'123*45等于几' → '123*45'；口语运算符先换掉
    oral = (
        text.replace("除以", "/").replace("乘以", "*").replace("乘上", "*")
        .replace("减去", "-").replace("加上", "+").replace("乘", "*")
        .replace("除", "/").replace("加", "+").replace("减", "-")
    )
    expr = re.sub(r"[^0-9+\-*/%().]", "", quick_math.norm_expr(oral))
    if not re.search(r"[0-9]", expr) or not re.search(r"[+\-*/%]", expr):
        return None
    try:
        answer = quick_math.tidy_number(quick_math.evaluate(expr))
    except quick_math.MathError:
        return None
    return {
        "tier": "C",
        "rule": "R1",
        "tool": "quick_math",
        "answer": answer,
        "block": f"【我算过了】{expr} = {answer}（这是工具算出来的，直接用这个数，别自己心算）",
    }


_UNIT_ALT = "|".join(
    re.escape(unit)
    for unit in sorted({u for table in quick_math._UNITS.values() for u in table}, key=len, reverse=True)
)
_PAIR = re.compile(rf"(?P<v>[0-9]+(?:\.[0-9]+)?)\s*(?P<u>{_UNIT_ALT})")


def _unit_answer(text: str) -> dict[str, Any] | None:
    if not re.search(r"等于|换成|换算|多少|几|=", text):
        return None
    pairs = [
        (match.group("v"), match.group("u")) for match in _PAIR.finditer(text)
    ]
    if not pairs:
        return None
    raw_value, src = pairs[0]
    rest = _PAIR.sub("", text, count=1)
    targets = [unit for unit in re.findall(_UNIT_ALT, rest) if unit != src]
    if not targets:
        return None
    dst = targets[0]
    try:
        answer = quick_math.convert_text(float(raw_value), src, dst)
    except (quick_math.MathError, ValueError):
        return {
            "tier": "C",
            "rule": "R2",
            "tool": "quick_math",
            "answer": "",
            "block": f"【换算不了】{src} 和 {dst} 不是同一类单位，别硬换。",
        }
    return {
        "tier": "C",
        "rule": "R2",
        "tool": "quick_math",
        "answer": answer,
        "block": f"【换算好了】{answer}（工具算的，直接用）",
    }


def _date_answer(text: str, now: datetime) -> dict[str, Any] | None:
    if not _DATE.search(text):
        return None
    snap = calendar_utils.date_snapshot(now)
    line = f"今天 {snap['date']} {snap['weekday']}"
    if snap.get("holiday"):
        line += f"，是{snap['holiday']}"
    # "几天后""下周"这类算具体日子
    try:
        if "明天" in text:
            line = f"明天是 {(now.date()).fromordinal(now.date().toordinal() + 1).isoformat()}" + (
                f"，{calendar_utils.WEEKDAY_CN[(now.weekday() + 1) % 7]}"
            )
        elif "昨天" in text:
            line = f"昨天是 {(now.date()).fromordinal(now.date().toordinal() - 1).isoformat()}"
    except Exception as exc:  # noqa: BLE001
        _se.handle("knowledge_router.py::_date_answer::1", exc, level="silent")
    return {
        "tier": "C",
        "rule": "R3",
        "tool": "calendar_utils",
        "answer": line,
        "block": f"【日期对过了】{line}（直接用，别猜）",
    }


def _holiday_answer(text: str, now: datetime) -> dict[str, Any] | None:
    if not _HOLIDAY.search(text):
        return None
    if "下一个" in text or "最近" in text or "还有多久" in text or "几天" in text:
        info = facts_api.upcoming_holiday(now.date())
    else:
        info = facts_api.holiday_of(now.date())
    if not info:
        return None
    if not info.get("ok"):
        line = info.get("note") or "这个年份的节假日表我这儿没有"
    elif info.get("is_off"):
        line = f"{info['date']} 是{info.get('name') or '节假日'}（放假）"
    else:
        line = f"{info['date']} 不是法定假日（{info.get('name') or info.get('note') or '正常上班'}）"
    return {
        "tier": "C",
        "rule": "R4",
        "tool": "facts_api",
        "answer": line,
        "block": f"【节假日查过了】{line}（来源：{info.get('source') or 'unknown'}，直接用）",
    }


def _weather_answer(text: str, weather: dict[str, Any] | None) -> dict[str, Any] | None:
    if not _WEATHER.search(text):
        return None
    if not isinstance(weather, dict) or not weather.get("text"):
        return {
            "tier": "C",
            "rule": "R5",
            "tool": "weather",
            "answer": "",
            "block": "【天气】我这边还没拿到实时的，别编温度，就说去查一下。",
        }
    from . import environment

    line = environment.weather_line({"weather": weather})
    return {
        "tier": "C",
        "rule": "R5",
        "tool": "weather",
        "answer": line,
        "block": f"【天气】{line}（实时抓的，直接用）",
    }


_FX_ALIAS = {
    "美元": "USD", "美金": "USD", "日元": "JPY", "日币": "JPY", "欧元": "EUR",
    "英镑": "GBP", "港币": "HKD", "港元": "HKD", "人民币": "CNY", "台币": "TWD",
    "韩元": "KRW", "澳元": "AUD", "加元": "CAD", "新加坡元": "SGD",
}
_FX_AMOUNT = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(?:块|元)?\s*(" + "|".join(_FX_ALIAS) + r")")


def _fx_answer(text: str) -> dict[str, Any] | None:
    if not _FX.search(text):
        return None
    pairs = _FX_AMOUNT.findall(text)
    found_units = re.findall("|".join(_FX_ALIAS), text)
    targets = [code for word, code in _FX_ALIAS.items() if word in text]
    if not pairs:
        return {
            "tier": "C",
            "rule": "R6",
            "tool": "facts_api",
            "answer": "",
            "block": "【汇率】要说清是「多少钱」换「哪种钱」，比如「100美元换多少人民币」。",
        }
    amount, src_word = pairs[0]
    src = _FX_ALIAS.get(src_word, "CNY")
    dst = ""
    for code in targets:
        if code != src:
            dst = code
            break
    if not dst:
        dst = "CNY" if src != "CNY" else "USD"
    info = facts_api.convert_money(float(amount), src, dst)
    if not info.get("ok"):
        return {
            "tier": "C",
            "rule": "R6",
            "tool": "facts_api",
            "answer": "",
            "block": f"【汇率】{info.get('note') or '这会儿查不到汇率'}，别报数字。",
        }
    value = f"{float(info['value']):.2f}".rstrip("0").rstrip(".")
    line = f"{quick_math.tidy_number(float(amount))}{src} ≈ {value}{dst}"
    if info.get("date"):
        line += f"（{info['date']} 的牌价）"
    return {
        "tier": "C",
        "rule": "R6",
        "tool": "facts_api",
        "answer": line,
        "block": f"【汇率换算】{line}（工具查的，直接用）",
    }


def _b_answer(text: str, conf: dict[str, Any]) -> dict[str, Any] | None:
    """R7/R8：本地常识库。命中率过阈值才注入。"""
    if len(text) < 4:
        return None
    hits = kb_store.search(
        text, top=int(conf.get("b_top") or 3), min_score=float(conf.get("b_min_score") or 0.25)
    )
    if not hits:
        return None
    limit = int(conf.get("b_max_chars") or 600)
    lines = ["【查到的常识】（有来源，能用，但别把不相干的那条硬套上来）"]
    used = len(lines[0])
    kept = []
    for hit in hits:
        line = f"- {hit['subject']}｜{hit['relation']}｜{hit['object']}（来源：{hit['source']}）"
        if used + len(line) + 1 > limit:
            break
        lines.append(line)
        used += len(line) + 1
        kept.append(hit)
    if not kept:
        return None
    return {
        "tier": "B",
        "rule": "R8" if _FACT_WORD.search(text) else "R7",
        "tool": "kb",
        "answer": "",
        "block": "\n".join(lines),
        "hits": kept,
    }


def _meme_answer(text: str, conf: dict[str, Any]) -> dict[str, Any] | None:
    """R13：本地梗百科。只在“像在问梗”时注入一条，不碰通用常识库。"""
    if not conf.get("meme_enabled", True):
        return None
    try:
        found = memewiki.lookup(
            text,
            top=int(conf.get("meme_top") or 1),
            min_score=float(conf.get("meme_min_score") or 0.55),
            max_chars=int(conf.get("meme_max_chars") or 600),
        )
    except Exception as exc:  # noqa: BLE001
        _se.handle("knowledge_router.py::_meme_answer::1", exc, level="silent")
        return None
    if not found:
        return None
    return {
        "tier": "B",
        "rule": "R13",
        "tool": "memewiki",
        "answer": "",
        "block": found["block"],
        "hits": found.get("rows", []),
        "why": "梗百科命中",
    }


def lookup(
    text: str,
    *,
    now: datetime | None = None,
    weather: dict[str, Any] | None = None,
    cfg: dict[str, Any] | None = None,
    gates: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """一句话 → 该查什么、查到了什么。没命中返回 tier="none"（**默认不注入任何知识块**）。

    gates 是 `bot.facts`：`calc/convert/holiday/fx` 四个开关以前没人读，关了照样答，
    现在真的能关。
    """
    conf = _cfg(cfg)
    empty = {"tier": "none", "rule": "R12", "block": "", "answer": "", "why": "没有需要查的"}
    if not conf.get("enabled", True):
        return dict(empty, why="知识层关着")
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    if not value:
        return empty
    now = now or datetime.now()

    # R10 在日期之前判：'今年最新的…' 是问事实，不是问今天几号
    if conf.get("time_sensitive_uses_web", True) and _TIME_SENSITIVE.search(value) and _FACT_WORD.search(
        value
    ):
        return {
            "tier": "C",
            "rule": "R10",
            "tool": "web",
            "block": "【这条要查现在的】别用记忆里那条旧的，用搜索的实时结果说，并讲明是刚查的。",
            "answer": "",
            "why": "时间敏感，本地库不可信",
        }

    on = {key: bool((gates or {}).get(key, True)) for key in ("calc", "convert", "fx", "holiday")}
    for handler in (
        (lambda: _math_answer(value)) if on["calc"] else None,
        (lambda: _unit_answer(value)) if on["convert"] else None,
        (lambda: _fx_answer(value)) if on["fx"] else None,
        (lambda: _holiday_answer(value, now)) if on["holiday"] else None,
        lambda: _weather_answer(value, weather),
        lambda: _date_answer(value, now),
    ):
        if handler is None:
            continue
        try:
            found = handler()
        except Exception as exc:  # noqa: BLE001
            found = None
            empty["why"] = f"工具出错：{type(exc).__name__}"
        if found and found.get("block"):
            return found

    found = _meme_answer(value, conf)
    if found:
        return found

    found = _b_answer(value, conf)
    if found:
        return found
    return empty


def panel(*, cfg: dict[str, Any] | None = None, path: str | None = None) -> dict[str, Any]:
    """控制台用：知识库有多少条、A 档多长、阈值多少。"""
    conf = _cfg(cfg)
    data = kb_store.stats(path) if path else kb_store.stats()
    return {
        "ok": True,
        "settings": {
            "enabled": conf.get("enabled"),
            "b_min_score": conf.get("b_min_score"),
            "b_top": conf.get("b_top"),
            "b_max_chars": conf.get("b_max_chars"),
            "meme_enabled": conf.get("meme_enabled"),
            "meme_min_score": conf.get("meme_min_score"),
            "meme_top": conf.get("meme_top"),
            "meme_max_chars": conf.get("meme_max_chars"),
        },
        "index": data,
        "memewiki": memewiki.stats(),
        "a_block": a_block(cfg=conf),
    }