"""Tehran time, Jalali (Persian calendar) conversion and Persian numerals.

Stdlib only. Works in Termux, on Linux Mint and in any cloud container.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    TEHRAN: tzinfo = ZoneInfo("Asia/Tehran")
except ZoneInfoNotFoundError:  # pragma: no cover - very old Python / minimal image
    TEHRAN = timezone(timedelta(hours=3, minutes=30), "Asia/Tehran(+0330)")

_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
MONTHS_FA = (
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
)
WEEKDAYS_FA = ("دوشنبه", "سهشنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه")


def fa_number(value: object) -> str:
    """Convert ASCII digits in a string to Persian digits."""
    return str(value).translate(_FA)


def now_tehran() -> datetime:
    return datetime.now(TEHRAN)


def parse_local(date_str: str, time_str: str = "00:00") -> datetime:
    """Parse an ISO date (YYYY-MM-DD) and optional HH:MM in Tehran time."""
    d = date.fromisoformat(date_str)
    hh, mm = (int(p) for p in time_str.split(":")[:2])
    return datetime.combine(d, time(hh, mm), tzinfo=TEHRAN)


_GREGORIAN_MONTH_OFFSETS = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)


def gregorian_to_jalali(year: int, month: int, day: int) -> tuple[int, int, int]:
    """Return (jalali_year, jalali_month, jalali_day) for a Gregorian date.

    The classic day-count algorithm (12053 days = 33 Persian years). Verified
    against Nowruz dates in tests/test_clock.py; accurate for 1206-1498 SH.
    """
    gy2 = year + 1 if month > 2 else year
    days = (
        355666
        + 365 * year
        + (gy2 + 3) // 4
        - (gy2 + 99) // 100
        + (gy2 + 399) // 400
        + day
        + _GREGORIAN_MONTH_OFFSETS[month - 1]
    )
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd_out = 1 + days % 31
    else:
        days -= 186
        jm = 7 + days // 30
        jd_out = 1 + days % 30
    return jy, jm, jd_out


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> tuple[int, int, int]:
    """Return (gy, gm, gd) for a Solar Hijri date.

    Inverse of :func:`gregorian_to_jalali`; the standard 33-year cycle algorithm.
    Needed because the association's calendar policy states its blackout windows
    in Jalali while event data is stored as ISO Gregorian.
    """
    jy += 1595
    days = -355668 + (365 * jy) + ((jy // 33) * 8) + (((jy % 33) + 3) // 4) + jd
    days += (jm - 1) * 31 if jm < 7 else ((jm - 7) * 30) + 186

    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365

    gd = days + 1
    leap = (gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0
    month_lengths = (0, 31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    gm = 0
    while gm < 13 and gd > month_lengths[gm]:
        gd -= month_lengths[gm]
        gm += 1
    return gy, gm, gd


def format_jalali_iso(value: date | datetime) -> str:
    """`YYYY-MM-DD` in Solar Hijri — the form the association calendar stores."""
    jy, jm, jd = gregorian_to_jalali(value.year, value.month, value.day)
    return f"{jy:04d}-{jm:02d}-{jd:02d}"


def format_jalali(value: date | datetime, with_month: bool = True,
                  with_weekday: bool = False) -> str:
    """Persian date string, e.g. «۱۸ آذر ۱۴۰۵» or «دوشنبه ۱۸ آذر ۱۴۰۵»."""
    jy, jm, jd = gregorian_to_jalali(value.year, value.month, value.day)
    parts: list[str] = []
    if with_weekday:
        parts.append(WEEKDAYS_FA[value.weekday()])
    parts.append(fa_number(jd))
    if with_month:
        parts.append(MONTHS_FA[jm - 1])
    parts.append(fa_number(jy))
    return " ".join(parts)


def format_clock(value: datetime) -> str:
    return fa_number(f"{value.hour:02d}:{value.minute:02d}")
