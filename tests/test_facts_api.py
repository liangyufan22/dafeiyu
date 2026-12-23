"""易变事实（节假日 / 汇率）的守护测试（facts_api）。

为什么要有这个：`calendar_utils.py` 的节假日表只写死到 2027 年，2028 元旦起
查表会返回"不是节假日"——**静默答错**。这里守三件事：

1. 缓存优先，命中就一次网络都不发；
2. 拿不到时 `ok=False` + 一句人话 note（不许把"不知道"说成"不是"）；
3. 越过年份要显式说"我这儿只有到 2027 年的表"。

测试全程**不联网**：所有网络调用都传 `fetch=False` 或打桩。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import facts_api as fa  # noqa: E402


def _tmp() -> Path:
    return Path(tempfile.mkdtemp(prefix="facts-"))


class TestHoliday(unittest.TestCase):
    def test_cache_hit_offline(self):
        tmp = _tmp()
        (tmp / "festivals").mkdir(parents=True)
        (tmp / "festivals" / "2027.json").write_text(
            '{"year": 2027, "days": {"2027-01-01": {"name": "元旦", "off": true},'
            ' "2027-02-06": {"name": "春节", "off": true}}}',
            encoding="utf-8",
        )
        info = fa.holiday_of(date(2027, 1, 1), data_dir=tmp, fetch=False)
        self.assertTrue(info["ok"])
        self.assertTrue(info["is_off"])
        self.assertEqual(info["name"], "元旦")

    def test_cache_says_not_holiday(self):
        tmp = _tmp()
        (tmp / "festivals").mkdir(parents=True)
        (tmp / "festivals" / "2027.json").write_text(
            '{"year": 2027, "days": {"2027-01-01": {"name": "元旦", "off": true}}}',
            encoding="utf-8",
        )
        info = fa.holiday_of(date(2027, 3, 3), data_dir=tmp, fetch=False)
        self.assertTrue(info["ok"])
        self.assertFalse(info["is_off"])
        self.assertEqual(info["name"], "")

    def test_out_of_range_explicit(self):
        tmp = _tmp()
        info = fa.holiday_of(date(2030, 1, 1), data_dir=tmp, fetch=False)
        self.assertFalse(info["ok"])
        self.assertIn("2027", info["note"])
        self.assertIn("2030", info["note"])

    def test_in_range_fallback_to_builtin_table(self):
        tmp = _tmp()
        info = fa.holiday_of(date(2027, 1, 1), data_dir=tmp, fetch=False)
        self.assertTrue(info["ok"])
        self.assertTrue(info["is_off"])
        self.assertEqual(info["name"], "元旦")

    def test_parse_string_date(self):
        tmp = _tmp()
        info = fa.holiday_of("2026-10-01", data_dir=tmp, fetch=False)
        self.assertTrue(info["ok"])
        self.assertTrue(info["is_off"])

    def test_upcoming_holiday(self):
        tmp = _tmp()
        found = fa.upcoming_holiday(date(2026, 12, 20), data_dir=tmp, days=20, fetch=False)
        self.assertTrue(found.get("ok"))
        self.assertEqual(found.get("name"), "元旦")
        self.assertEqual(found.get("in_days"), 12)

    def test_parse_timor_shape(self):
        data = {
            "code": 0,
            "holiday": {
                "01-01": {"holiday": True, "name": "元旦", "date": "2027-01-01"},
                "02-06": {"holiday": True, "name": "春节"},
                "02-13": {"holiday": False, "name": "春节后补班", "after": True},
            },
        }
        days = fa._parse_timor(data)
        self.assertTrue(days["01-01"]["off"])
        self.assertEqual(days["01-01"]["name"], "元旦")
        self.assertFalse(days["02-13"]["off"])

    def test_parse_timor_junk(self):
        self.assertEqual(fa._parse_timor({}), {})
        self.assertEqual(fa._parse_timor({"holiday": "oops"}), {})


class TestFx(unittest.TestCase):
    def test_cache_fresh(self):
        tmp = _tmp()
        (tmp / "cache").mkdir(parents=True)
        now = datetime(2026, 11, 10, 12, 0)
        (tmp / "cache" / "fx_CNY.json").write_text(
            '{"base": "CNY", "rates": {"USD": 0.14}, "date": "2026-11-10",'
            ' "at": "2026-11-10T09:00:00"}',
            encoding="utf-8",
        )
        got = fa.fx_rates("CNY", data_dir=tmp, now=now, fetch=False)
        self.assertTrue(got["ok"])
        self.assertAlmostEqual(got["rates"]["USD"], 0.14)
        self.assertEqual(got["source"], "cache")

    def test_cache_stale_and_offline(self):
        tmp = _tmp()
        (tmp / "cache").mkdir(parents=True)
        now = datetime(2026, 11, 10, 12, 0)
        (tmp / "cache" / "fx_CNY.json").write_text(
            '{"base": "CNY", "rates": {"USD": 0.14}, "date": "2026-11-01",'
            ' "at": "2026-11-01T09:00:00"}',
            encoding="utf-8",
        )
        got = fa.fx_rates("CNY", data_dir=tmp, now=now, fetch=False)
        self.assertTrue(got["ok"])
        self.assertIn("上次", got["note"])

    def test_no_cache_offline(self):
        tmp = _tmp()
        got = fa.fx_rates("CNY", data_dir=tmp, fetch=False)
        self.assertFalse(got["ok"])
        self.assertIn("查不到", got["note"])

    def test_convert_same_currency(self):
        got = fa.convert_money(100, "CNY", "CNY", fetch=False)
        self.assertTrue(got["ok"])
        self.assertEqual(got["value"], 100)

    def test_convert_via_cny(self):
        tmp = _tmp()
        (tmp / "cache").mkdir(parents=True)
        now = datetime(2026, 11, 10, 12, 0)
        (tmp / "cache" / "fx_CNY.json").write_text(
            '{"base": "CNY", "rates": {"USD": 0.14, "JPY": 20.0}, "date": "2026-11-10",'
            ' "at": "2026-11-10T09:00:00"}',
            encoding="utf-8",
        )
        got = fa.convert_money(100, "USD", "CNY", data_dir=tmp, fetch=False)
        self.assertTrue(got["ok"])
        self.assertAlmostEqual(got["value"], 100 / 0.14, places=4)
        got2 = fa.convert_money(14, "USD", "JPY", data_dir=tmp, fetch=False)
        self.assertAlmostEqual(got2["value"], 14 / 0.14 * 20.0, places=4)

    def test_convert_unknown_currency(self):
        tmp = _tmp()
        (tmp / "cache").mkdir(parents=True)
        now = datetime(2026, 11, 10, 12, 0)
        (tmp / "cache" / "fx_CNY.json").write_text(
            '{"base": "CNY", "rates": {"USD": 0.14}, "date": "2026-11-10",'
            ' "at": "2026-11-10T09:00:00"}',
            encoding="utf-8",
        )
        got = fa.convert_money(10, "USD", "XYZ", data_dir=tmp, fetch=False)
        self.assertFalse(got["ok"])
        self.assertIn("汇率", got["note"])


class TestSummary(unittest.TestCase):
    def test_summary(self):
        info = fa.summary(data_dir=_tmp())
        self.assertEqual(info["last_year_in_table"], 2027)
        self.assertEqual(info["holiday_cache_years"], [])

    def test_last_year_matches_calendar_utils(self):
        from deepseek_qq import calendar_utils

        years = sorted({k[:4] for k in calendar_utils.HOLIDAYS})
        self.assertEqual(int(years[-1]), fa.LAST_YEAR_IN_TABLE)


if __name__ == "__main__":
    unittest.main(verbosity=2)