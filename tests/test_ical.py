"""Tests for the iCalendar feed (RFC 5545)."""
import unittest
from datetime import datetime, timezone

from sacebot.events import Event
from sacebot.ical import (build_calendar, escape_text, event_duration, fold_line,
                          vevent)


def make_event(**overrides) -> Event:
    base = dict(
        id="git-workshop",
        title="کارگاه گیت و گیت هاب",
        date="2026-12-20",
        time="18:00",
        kind="کارگاه",
        location="سالن سمینار",
        description="آشنایی عملی با گیت.",
    )
    base.update(overrides)
    return Event(**base)


class EscapeTests(unittest.TestCase):
    def test_escapes_specials(self):
        self.assertEqual(escape_text("a,b;c\\d"), "a\\,b\\;c\\\\d")

    def test_escapes_newlines(self):
        self.assertEqual(escape_text("one\ntwo"), "one\\ntwo")
        self.assertEqual(escape_text("one\r\ntwo"), "one\\ntwo")

    def test_backslash_escaped_once(self):
        # A naive order would turn "\n" into "\\n" then escape the backslash again.
        self.assertEqual(escape_text("\\n"), "\\\\n")


class FoldTests(unittest.TestCase):
    def test_short_line_untouched(self):
        self.assertEqual(fold_line("SUMMARY:hi"), "SUMMARY:hi")

    def test_long_persian_line_folds_within_octets(self):
        line = "DESCRIPTION:" + ("آزمون " * 40)
        folded = fold_line(line)
        for physical in folded.split("\r\n"):
            self.assertLessEqual(len(physical.encode("utf-8")), 75)

    def test_fold_never_splits_a_codepoint(self):
        folded = fold_line("X:" + "پ" * 200)
        # Round-tripping through utf-8 must not raise, and unfurling restores input.
        self.assertEqual(folded.replace("\r\n ", ""), "X:" + "پ" * 200)

    def test_continuation_lines_start_with_a_space(self):
        folded = fold_line("X:" + "ب" * 100)
        for physical in folded.split("\r\n")[1:]:
            self.assertTrue(physical.startswith(" "))


class StampTests(unittest.TestCase):
    def test_tehran_time_is_converted_to_utc(self):
        lines = vevent(make_event())
        self.assertIn("DTSTART:20261220T143000Z", lines)

    def test_dtstamp_is_utc(self):
        lines = vevent(make_event(), stamp=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc))
        self.assertIn("DTSTAMP:20261209T120000Z", lines)


class EventShapeTests(unittest.TestCase):
    def test_has_begin_and_end(self):
        lines = vevent(make_event())
        self.assertEqual(lines[0], "BEGIN:VEVENT")
        self.assertEqual(lines[-1], "END:VEVENT")

    def test_uid_is_stable_when_the_date_moves(self):
        before = next(l for l in vevent(make_event(date="2026-12-20")) if l.startswith("UID:"))
        after = next(l for l in vevent(make_event(date="2027-01-05")) if l.startswith("UID:"))
        self.assertEqual(before, after)

    def test_alarms_are_written(self):
        lines = vevent(make_event())
        self.assertIn("TRIGGER:-PT1440M", lines)
        self.assertIn("TRIGGER:-PT60M", lines)
        self.assertEqual(sum(1 for l in lines if l == "BEGIN:VALARM"), 2)

    def test_location_and_url_optional(self):
        without = vevent(make_event(location="", url=""))
        self.assertFalse(any(l.startswith("LOCATION:") for l in without))
        self.assertFalse(any(l.startswith("URL:") for l in without))


class DurationTests(unittest.TestCase):
    def test_default_when_end_missing(self):
        self.assertEqual(event_duration(make_event()).total_seconds(), 90 * 60)

    def test_explicit_end_is_honoured(self):
        self.assertEqual(event_duration(make_event(end="20:00")).total_seconds(), 120 * 60)

    def test_end_before_start_falls_back_to_default(self):
        self.assertEqual(event_duration(make_event(end="17:00")).total_seconds(), 90 * 60)

    def test_garbage_end_falls_back_to_default(self):
        self.assertEqual(event_duration(make_event(end="nope")).total_seconds(), 90 * 60)


class CalendarTests(unittest.TestCase):
    def test_wrapper_and_crlf(self):
        body = build_calendar([make_event()])
        self.assertTrue(body.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(body.endswith("END:VCALENDAR\r\n"))
        # Every line terminator is CRLF, never a bare LF: the two counts must match.
        self.assertEqual(body.count("\r\n"), body.count("\n"))
        self.assertNotIn("\n\n", body)

    def test_events_sorted_by_start(self):
        late = make_event(id="late", date="2027-03-01")
        early = make_event(id="early", date="2026-12-20")
        body = build_calendar([late, early])
        self.assertLess(body.index("کارگاه گیت و گیت هاب\r\n"), len(body))
        # Both summaries are identical here, so compare the DTSTART order instead.
        self.assertLess(body.index("20261220T143000Z"), body.index("20270301T143000Z"))

    def test_empty_calendar_still_valid(self):
        body = build_calendar([])
        self.assertIn("BEGIN:VCALENDAR", body)
        self.assertIn("END:VCALENDAR", body)
        self.assertNotIn("BEGIN:VEVENT", body)


if __name__ == "__main__":
    unittest.main()
