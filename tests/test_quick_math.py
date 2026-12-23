"""确定性算数 / 单位换算 / 日期的守护测试（quick_math）。

阿明 2026-11-10：「补齐常识与逻辑判断」。现在全仓没有求值器，四则运算全靠模型心算
——这是"算错数"的头号来源。这里守三件事：

1. 只认白名单节点，`__import__`/变量/属性/函数调用一律拒绝（不许有 eval 的味道）；
2. 换算对的就是对的，缺因子/跨量纲必须抛错（让她问，不让她猜）；
3. 日期差/星期几走 datetime。
"""

from __future__ import annotations

import sys
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import quick_math as qm  # noqa: E402


class TestEvaluate(unittest.TestCase):
    def test_basic_four_ops(self):
        self.assertEqual(qm.evaluate("1+2"), 3)
        self.assertEqual(qm.evaluate("1380*7+260"), 9920)
        self.assertEqual(qm.evaluate("(12+3)*4"), 60)
        self.assertEqual(qm.evaluate("100/8"), 12.5)
        self.assertEqual(qm.evaluate("10//3"), 3)
        self.assertEqual(qm.evaluate("10%3"), 1)
        self.assertEqual(qm.evaluate("2**10"), 1024)

    def test_float_precision(self):
        self.assertAlmostEqual(qm.evaluate("0.1+0.2"), 0.3, places=9)

    def test_fullwidth_and_symbols(self):
        self.assertEqual(qm.evaluate("3×4"), 12)
        self.assertEqual(qm.evaluate("12÷4"), 3)
        self.assertEqual(qm.evaluate("（1+2）×3"), 9)
        self.assertEqual(qm.evaluate("2^3"), 8)

    def test_unary_minus(self):
        self.assertEqual(qm.evaluate("-5+3"), -2)
        self.assertEqual(qm.evaluate("-(2+3)"), -5)

    def test_reject_import_and_calls(self):
        for bad in (
            "__import__('os').system('ls')",
            "open('x')",
            "1+abs(-2)",
            "foo",
            "a+1",
            "(1).real",
            "[1,2][0]",
        ):
            with self.assertRaises(qm.MathError):
                qm.evaluate(bad)

    def test_reject_string_and_none(self):
        for bad in ("'abc'", "None", "True"):
            with self.assertRaises(qm.MathError):
                qm.evaluate(bad)

    def test_reject_division_by_zero(self):
        for bad in ("1/0", "1//0", "1%0"):
            with self.assertRaises(qm.MathError):
                qm.evaluate(bad)

    def test_reject_too_long_and_too_big(self):
        with self.assertRaises(qm.MathError):
            qm.evaluate("1+" * 100 + "1")
        with self.assertRaises(qm.MathError):
            qm.evaluate("2**100000")
        with self.assertRaises(qm.MathError):
            qm.evaluate("9" * 40)

    def test_syntax_error_is_math_error(self):
        with self.assertRaises(qm.MathError):
            qm.evaluate("1+")

    def test_tidy_number(self):
        self.assertEqual(qm.tidy_number(3.0), "3")
        self.assertEqual(qm.tidy_number(3.5), "3.5")
        self.assertEqual(qm.tidy_number(1 / 3), "0.333333")
        self.assertEqual(qm.tidy_number(-0.0), "0")

    def test_evaluate_text(self):
        self.assertEqual(qm.evaluate_text("1380*7+260"), "9920")
        self.assertEqual(qm.evaluate_text("1/4"), "0.25")


class TestUnits(unittest.TestCase):
    def test_weight(self):
        self.assertEqual(qm.convert(3, "斤", "克"), 1500)
        self.assertEqual(qm.convert(1, "公斤", "斤"), 2)
        self.assertAlmostEqual(qm.convert(1, "磅", "克"), 453.59237, places=5)
        self.assertEqual(qm.convert(500, "克", "斤"), 1)

    def test_length(self):
        self.assertEqual(qm.convert(1, "公里", "米"), 1000)
        self.assertEqual(qm.convert(1, "里", "米"), 500)
        self.assertAlmostEqual(qm.convert(3, "尺", "米"), 1.0, places=6)
        self.assertAlmostEqual(qm.convert(1, "英寸", "厘米"), 2.54, places=6)

    def test_area_volume_time(self):
        self.assertAlmostEqual(qm.convert(1, "亩", "平方米"), 666.6666667, places=4)
        self.assertEqual(qm.convert(1, "立方米", "升"), 1000)
        self.assertEqual(qm.convert(90, "分钟", "小时"), 1.5)

    def test_cross_kind_rejected(self):
        with self.assertRaises(qm.MathError):
            qm.convert(1, "斤", "米")

    def test_unknown_unit_rejected(self):
        with self.assertRaises(qm.MathError):
            qm.convert(1, "斤", "光年")

    def test_temperature(self):
        self.assertAlmostEqual(qm.convert_temp(100, "℃", "℉"), 212, places=6)
        self.assertAlmostEqual(qm.convert_temp(32, "℉", "℃"), 0, places=6)
        self.assertAlmostEqual(qm.convert_temp(0, "℃", "K"), 273.15, places=6)
        with self.assertRaises(qm.MathError):
            qm.convert_temp(1, "℃", "斤")

    def test_convert_text(self):
        self.assertEqual(qm.convert_text(3, "斤", "克"), "3斤 = 1500克")


class TestDates(unittest.TestCase):
    def test_parse_iso_and_slash(self):
        self.assertEqual(qm.parse_date("2026-11-10"), date(2026, 11, 10))
        self.assertEqual(qm.parse_date("2026/11/10"), date(2026, 11, 10))

    def test_parse_month_day_uses_this_year(self):
        got = qm.parse_date("11月10日")
        self.assertEqual((got.month, got.day), (11, 10))
        self.assertEqual(got.year, datetime.now().year)

    def test_parse_bad(self):
        with self.assertRaises(qm.MathError):
            qm.parse_date("后天下午")

    def test_date_gap(self):
        self.assertEqual(qm.date_gap("2026-11-10", "2026-11-17"), 7)
        self.assertEqual(qm.date_gap("2026-11-17", "2026-11-10"), -7)

    def test_weekday(self):
        # 2026-11-10 是星期二
        self.assertEqual(qm.weekday_of("2026-11-10"), "周二")

    def test_days_later(self):
        base = datetime(2026, 11, 10, 9, 0)
        self.assertEqual(qm.days_later(7, base=base), "2026-11-17")

    def test_summary_shape(self):
        info = qm.summary()
        self.assertEqual(info["module"], "quick_math")
        self.assertIn("重量", info["units"])


if __name__ == "__main__":
    unittest.main(verbosity=2)