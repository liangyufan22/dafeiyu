"""确定性算数 / 单位换算 / 日期差（0 token，不调模型）。

为什么要有这个：全仓原来没有任何求值器，四则运算全靠模型心算，问"1380×7 加 260"这种
问题它会给出一个"看起来像"的数。这里只做三件**必须对**的事：

1. `evaluate("1380*7+260")` —— `ast` 白名单求值，**绝不用 eval**；
2. `convert(3, "斤", "克")` —— 静态换算表，缺因子就返回 None（让她问，不让她猜）；
3. `date_gap("2026-11-10", "2026-11-17")` / `weekday_of(...)` —— 走 datetime。

纪律：这个模块不许 import llm / requests / store，纯函数，可单测。
"""

from __future__ import annotations

import ast
import re
from datetime import date, datetime, timedelta
from typing import Any

# 只允许这些节点。Constant 只放行 int/float（字符串/None 都不行）。
_ALLOWED_BINOPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a ** b,
}
_ALLOWED_UNARY = {ast.UAdd: lambda a: a, ast.USub: lambda a: -a}

MAX_EXPR_CHARS = 120
MAX_POW = 64          # 2**10000 这种别算了
MAX_ABS_RESULT = 1e18


class MathError(ValueError):
    """算不了（不是"算错了"）：上层据此回答"这个我算不了"而不是编一个数。"""


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise MathError("只支持数字")
        return float(node.value)
    if isinstance(node, ast.BinOp):
        op = _ALLOWED_BINOPS.get(type(node.op))
        if op is None:
            raise MathError("只支持加减乘除、取余、整除和乘方")
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_POW:
            raise MathError("指数太大了")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise MathError("不能除以零")
        return op(left, right)
    if isinstance(node, ast.UnaryOp):
        op = _ALLOWED_UNARY.get(type(node.op))
        if op is None:
            raise MathError("只支持正负号")
        return op(_eval_node(node.operand))
    raise MathError("表达式里有我看不懂的东西")


def norm_expr(text: str) -> str:
    """把口语里的符号换成 Python 运算符（×÷－ ＋ 全角括号等）。"""
    value = str(text or "")
    table = {
        "×": "*", "x": "*", "X": "*", "✕": "*", "＊": "*",
        "÷": "/", "／": "/",
        "＋": "+", "－": "-", "—": "-", "−": "-", "–": "-",
        "（": "(", "）": ")", "％": "%", "＾": "^", "^": "**",
        "，": ",", " ": "", "\u3000": "",
    }
    for old, new in table.items():
        value = value.replace(old, new)
    return value.strip()


def evaluate(expr: str) -> float:
    """算一个四则表达式。失败抛 MathError。"""
    raw = norm_expr(expr)
    if not raw:
        raise MathError("空表达式")
    if len(raw) > MAX_EXPR_CHARS:
        raise MathError("表达式太长了")
    if not re.fullmatch(r"[0-9+\-*/%().]+", raw):
        raise MathError("只支持数字和运算符")
    try:
        tree = ast.parse(raw, mode="eval")
    except SyntaxError as exc:
        raise MathError(f"表达式写不成：{exc.msg}") from exc
    result = _eval_node(tree)
    if abs(result) > MAX_ABS_RESULT:
        raise MathError("结果太大了")
    return result


def tidy_number(value: float) -> str:
    """给用户看的数字：整数不带 .0，小数最多留 6 位且去掉尾零。"""
    if value != value or value in (float("inf"), float("-inf")):
        raise MathError("结果不是一个正常的数")
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    out = f"{value:.6f}".rstrip("0").rstrip(".")
    return out or "0"


def evaluate_text(text: str) -> str:
    """算给人看的一句话结果（只给数字，别加解释——解释由她来说）。"""
    return tidy_number(evaluate(text))


# ---------------------------------------------------------------- 单位换算
# 全部折成基准单位再换算。重量基准=克，长度=米，面积=平方米，体积=升，时间=秒。
_UNITS: dict[str, dict[str, float]] = {
    "重量": {
        "克": 1.0, "g": 1.0, "公斤": 1000.0, "千克": 1000.0, "kg": 1000.0,
        "斤": 500.0, "两": 50.0, "吨": 1_000_000.0, "t": 1_000_000.0,
        "磅": 453.59237, "lb": 453.59237, "盎司": 28.3495231, "oz": 28.3495231,
    },
    "长度": {
        "米": 1.0, "m": 1.0, "厘米": 0.01, "cm": 0.01, "毫米": 0.001, "mm": 0.001,
        "公里": 1000.0, "千米": 1000.0, "km": 1000.0, "里": 500.0,
        "尺": 1 / 3, "寸": 1 / 30, "丈": 10 / 3,
        "英寸": 0.0254, "寸(inch)": 0.0254, "ft": 0.3048, "英尺": 0.3048,
        "码": 0.9144, "英里": 1609.344, "海里": 1852.0,
    },
    "面积": {
        "平方米": 1.0, "平米": 1.0, "平方厘米": 0.0001, "平方公里": 1_000_000.0,
        "亩": 666.6666667, "公顷": 10_000.0, "平方英尺": 0.09290304,
    },
    "体积": {
        "升": 1.0, "l": 1.0, "毫升": 0.001, "ml": 0.001, "立方分米": 1.0,
        "立方厘米": 0.001, "立方米": 1000.0,
        "加仑": 3.785411784, "品脱": 0.473176473,
    },
    "时间": {
        "秒": 1.0, "s": 1.0, "分钟": 60.0, "min": 60.0, "小时": 3600.0,
        "h": 3600.0, "天": 86400.0, "周": 604800.0,
    },
}
_ALIASES = {"公斤": "千克", "g": "克", "kg": "千克", "米": "米", "寸(inch)": "英寸"}


def unit_kind(unit: str) -> str:
    key = str(unit or "").strip().lower()
    for kind, table in _UNITS.items():
        if key in table:
            return kind
    return ""


def convert(value: float, unit_from: str, unit_to: str) -> float:
    """换算；不同量纲/不认识的单位一律抛 MathError（不许瞎对）。"""
    src = str(unit_from or "").strip().lower()
    dst = str(unit_to or "").strip().lower()
    kind = unit_kind(src)
    if not kind or kind != unit_kind(dst):
        raise MathError("这两个单位不是一回事")
    table = _UNITS[kind]
    return float(value) * table[src] / table[dst]


def convert_text(value: float, unit_from: str, unit_to: str) -> str:
    result = convert(value, unit_from, unit_to)
    return f"{tidy_number(value)}{unit_from} = {tidy_number(result)}{unit_to}"


# ------------------------------------------------------------------ 温度
_TEMP_TO_C = {"℃": lambda v: v, "c": lambda v: v, "摄氏度": lambda v: v, "度": lambda v: v,
              "℉": lambda v: (v - 32) * 5 / 9, "f": lambda v: (v - 32) * 5 / 9, "华氏度": lambda v: (v - 32) * 5 / 9,
              "k": lambda v: v - 273.15, "开尔文": lambda v: v - 273.15}
_TEMP_FROM_C = {"℃": lambda v: v, "c": lambda v: v, "摄氏度": lambda v: v, "度": lambda v: v,
                "℉": lambda v: v * 9 / 5 + 32, "f": lambda v: v * 9 / 5 + 32, "华氏度": lambda v: v * 9 / 5 + 32,
                "k": lambda v: v + 273.15, "开尔文": lambda v: v + 273.15}


def convert_temp(value: float, unit_from: str, unit_to: str) -> float:
    src, dst = str(unit_from).strip().lower(), str(unit_to).strip().lower()
    if src not in _TEMP_TO_C or dst not in _TEMP_FROM_C:
        raise MathError("这两个温度单位我认不全")
    return _TEMP_FROM_C[dst](_TEMP_TO_C[src](float(value)))


# ------------------------------------------------------------------ 日期
def parse_date(text: str) -> date:
    """认 2026-11-10 / 2026/11/10 / 11月10日（按今年）。"""
    value = str(text or "").strip()
    m = re.search(r"(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})", value)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(\d{1,2})月(\d{1,2})[日号]?", value)
    if m:
        today = datetime.now().date()
        return date(today.year, int(m.group(1)), int(m.group(2)))
    raise MathError("看不出是哪一天")


def date_gap(a: str | date, b: str | date) -> int:
    """b - a 的天数（正数=以后）。"""
    da = a if isinstance(a, date) else parse_date(a)
    db = b if isinstance(b, date) else parse_date(b)
    return (db - da).days


def weekday_of(when: str | date) -> str:
    d = when if isinstance(when, date) else parse_date(when)
    return ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][d.weekday()]


def days_later(days: int, base: datetime | None = None) -> str:
    start = (base or datetime.now()).date()
    return (start + timedelta(days=int(days))).isoformat()


def summary() -> dict[str, Any]:
    """控制台/子系统页看的自述。"""
    return {
        "units": {kind: len(table) for kind, table in _UNITS.items()},
        "max_expr_chars": MAX_EXPR_CHARS,
        "module": "quick_math",
    }