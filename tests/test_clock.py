import unittest
from datetime import date

from sacebot.clock import (fa_number, format_jalali, gregorian_to_jalali,
                           parse_local, TEHRAN)


class ClockTests(unittest.TestCase):
    def test_nowruz_dates(self):
        cases = {
            "2022-03-21": (1401, 1, 1),
            "2024-03-20": (1403, 1, 1),
            "2025-03-21": (1404, 1, 1),
            "2026-03-21": (1405, 1, 1),
        }
        for iso, expected in cases.items():
            with self.subTest(iso=iso):
                y, m, d = map(int, iso.split("-"))
                self.assertEqual(gregorian_to_jalali(y, m, d), expected)

    def test_today(self):
        self.assertEqual(gregorian_to_jalali(2026, 12, 9), (1405, 9, 18))
        self.assertEqual(format_jalali(date(2026, 12, 9)), "۱۸ آذر ۱۴۰۵")

    def test_weekday_and_digits(self):
        # 2026-12-09 is a Wednesday = چهارشنبه
        self.assertEqual(format_jalali(date(2026, 12, 9), with_weekday=True),
                         "چهارشنبه ۱۸ آذر ۱۴۰۵")
        self.assertEqual(fa_number("2026"), "۲۰۲۶")

    def test_local_timezone(self):
        moment = parse_local("2026-12-20", "18:00")
        self.assertEqual(moment.tzinfo, TEHRAN)
        self.assertEqual(moment.hour, 18)


if __name__ == "__main__":
    unittest.main()
