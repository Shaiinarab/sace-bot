"""Tests for `sacebot.api` — the shared programme feed from `sace-api`.

All offline: inline iCalendar text plus `file://` URLs, the same convention the
rest of this suite follows. The fixture mirrors what the worker really emits
(all-day `DTSTART;VALUE=DATE`, a folded Persian title, `CATEGORIES:SACE,<kind>`),
so a change on the producing side breaks these tests instead of surprising a
student at the deadline.
"""
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from sacebot.api import (FeedError, SharedEvent, merge_shared, parse_ics,
                         shared_events, to_event, unfold, unescape_text)
from sacebot.events import Event
from sacebot.ical import build_calendar
from sacebot.sources import SourceError

FEED = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//SACE//sace-api//FA\r\n"
    "CALSCALE:GREGORIAN\r\n"
    "METHOD:PUBLISH\r\n"
    "X-WR-CALNAME:SACE\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:build-complete@sace\r\n"
    "DTSTAMP:20261213T000000Z\r\n"
    "DTSTART;VALUE=DATE:20270105\r\n"
    "DTEND;VALUE=DATE:20270106\r\n"
    "SUMMARY:پایان ساخت: هر مسیر یک خروجی قابل نمایش\r\n"
    "DESCRIPTION:۱۵ دی ۱۴۰۵ — همهٔ مرحله‌ها یک خروجی داشته باشند\r\n"
    "CATEGORIES:SACE,deadline\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:circle-01@sace\r\n"
    "DTSTART:20261222T143000Z\r\n"
    "DTEND:20261222T160000Z\r\n"
    "SUMMARY:حلقهٔ ساخت — جلسهٔ صفر\r\n"
    "DESCRIPTION:تعیین هدف شخصی هر عضو\r\n"
    "CATEGORIES:SACE,circle\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


class UnfoldTests(unittest.TestCase):
    def test_joins_folded_lines(self):
        folded = "SUMMARY:x\r\n  continued\r\nDESCRIPTION:y"
        self.assertEqual(unfold(folded), ["SUMMARY:x continued", "DESCRIPTION:y"])

    def test_tab_continuation(self):
        self.assertEqual(unfold("A:b\r\n\tc"), ["A:bc"])

    def test_ignores_blank_lines(self):
        self.assertEqual(unfold("A:b\r\n\r\nC:d"), ["A:b", "C:d"])


class UnescapeTests(unittest.TestCase):
    def test_escapes(self):
        self.assertEqual(unescape_text(r"a\,b\;c\\d"), "a,b;c\\d")

    def test_newline_escape(self):
        self.assertEqual(unescape_text(r"one\ntwo"), "one\ntwo")

    def test_literal_backslash_n_is_not_a_newline(self):
        # A single pass: `\\n` is a backslash followed by "n", not a newline.
        self.assertEqual(unescape_text(r"\\n"), "\\n")


class ParseTests(unittest.TestCase):
    def test_reads_both_events_sorted(self):
        events = parse_ics(FEED)
        self.assertEqual([e.uid for e in events], ["circle-01@sace", "build-complete@sace"])

    def test_all_day_event(self):
        build = next(e for e in parse_ics(FEED) if e.uid == "build-complete@sace")
        self.assertTrue(build.all_day)
        self.assertEqual(build.start, date(2027, 1, 5))
        self.assertIn("پایان ساخت", build.summary)

    def test_timed_event_converts_to_tehran(self):
        circle = next(e for e in parse_ics(FEED) if e.uid == "circle-01@sace")
        self.assertFalse(circle.all_day)
        self.assertEqual(circle.start_utc, datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc))
        # 14:30 UTC is 18:00 in Tehran (+03:30).
        self.assertEqual(to_event(circle).time, "18:00")

    def test_kind_skips_the_feed_marker(self):
        kinds = {e.uid: e.kind for e in parse_ics(FEED)}
        self.assertEqual(kinds["build-complete@sace"], "deadline")
        self.assertEqual(kinds["circle-01@sace"], "circle")

    def test_all_day_flag_is_detected(self):
        flags = {e.uid: e.all_day for e in parse_ics(FEED)}
        self.assertTrue(flags["build-complete@sace"])
        self.assertFalse(flags["circle-01@sace"])

    def test_empty_feed_is_an_error(self):
        with self.assertRaises(FeedError):
            parse_ics("   ")

    def test_non_calendar_text_is_an_error(self):
        with self.assertRaises(FeedError):
            parse_ics("just some notes")

    def test_event_without_dtstart_is_an_error(self):
        broken = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:x@sace\r\nSUMMARY:s\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
        with self.assertRaises(FeedError):
            parse_ics(broken)

    def test_duplicate_uid_is_an_error(self):
        block = ("BEGIN:VEVENT\r\nUID:dup@sace\r\nDTSTART;VALUE=DATE:20270105\r\n"
                 "SUMMARY:s\r\nEND:VEVENT\r\n")
        broken = "BEGIN:VCALENDAR\r\n" + block + block + "END:VCALENDAR\r\n"
        with self.assertRaises(FeedError):
            parse_ics(broken)

    def test_truncated_feed_is_an_error(self):
        with self.assertRaises(FeedError):
            parse_ics("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:x\r\nDTSTART;VALUE=DATE:20270105\r\nSUMMARY:s\r\n")


class ToEventTests(unittest.TestCase):
    def test_maps_onto_the_bot_event_model(self):
        build = next(e for e in parse_ics(FEED) if e.uid == "build-complete@sace")
        event = to_event(build, url="https://example.test/v1/calendar.ics")
        self.assertIsInstance(event, Event)
        self.assertEqual(event.id, "build-complete@sace")
        self.assertEqual(event.uid, "build-complete@sace")
        self.assertEqual(event.date, "2027-01-05")
        self.assertEqual(event.kind, "مهلت")  # the feed's English slug, translated
        self.assertEqual(event.status, "confirmed")
        self.assertEqual(event.url, "https://example.test/v1/calendar.ics")
        self.assertTrue(event.all_day)

    def test_a_file_source_is_not_published_as_the_event_url(self):
        build = next(e for e in parse_ics(FEED) if e.uid == "build-complete@sace")
        self.assertEqual(to_event(build, url="file:///tmp/sace.ics").url, "")

    def test_description_carries_the_persian_date(self):
        build = next(e for e in parse_ics(FEED) if e.uid == "build-complete@sace")
        self.assertIn("۱۵ دی ۱۴۰۵", to_event(build).description)

    def test_all_day_events_say_so(self):
        """00:00 is a deadline, not a midnight meeting."""
        build = next(e for e in parse_ics(FEED) if e.uid == "build-complete@sace")
        self.assertIn("تمام روز", to_event(build).description)
        circle = next(e for e in parse_ics(FEED) if e.uid == "circle-01@sace")
        self.assertNotIn("تمام روز", to_event(circle).description)

    def test_reemitting_keeps_the_upstream_uid(self):
        """Subscribing to both feeds must not show the milestone twice."""
        build = next(e for e in parse_ics(FEED) if e.uid == "build-complete@sace")
        body = build_calendar([to_event(build)])
        self.assertIn("UID:build-complete@sace", body)
        self.assertNotIn("@sace-bot", body.split("BEGIN:VEVENT")[1].split("END:VEVENT")[0])


class MergeTests(unittest.TestCase):
    def test_feed_events_are_added(self):
        shared = shared_events_from_feed()
        local = [Event(id="local-1", title="محلی", date="2026-12-20", time="18:00")]
        result = merge_shared(local, shared)
        self.assertEqual(result.added, 2)
        self.assertEqual(result.kept_local, 0)
        self.assertEqual(len(result.merged), 3)

    def test_local_wins_on_an_id_clash(self):
        shared = shared_events_from_feed()
        clash = Event(id="build-complete@sace", title="تاریخ محلی", date="2027-01-07", time="10:00")
        result = merge_shared([clash], shared)
        self.assertEqual(result.kept_local, 1)
        chosen = next(e for e in result.merged if e.id == "build-complete@sace")
        self.assertEqual(chosen.title, "تاریخ محلی")
        self.assertEqual(result.added, 1)  # only the circle event was new

    def test_a_local_override_keeps_the_upstream_uid(self):
        """A corrected date must update the existing entry, not add a second one."""
        shared = shared_events_from_feed()
        clash = Event(id="build-complete@sace", title="تاریخ محلی", date="2027-01-07", time="10:00")
        chosen = next(e for e in merge_shared([clash], shared).merged
                      if e.id == "build-complete@sace")
        self.assertEqual(chosen.uid, "build-complete@sace")

    def test_merged_is_sorted(self):
        shared = shared_events_from_feed()
        local = [Event(id="late", title="دیر", date="2027-03-01", time="10:00")]
        starts = [e.start() for e in merge_shared(local, shared).merged]
        self.assertEqual(starts, sorted(starts))

    def test_summary_is_persian_and_counts(self):
        result = merge_shared([], shared_events_from_feed())
        self.assertIn("۲", result.summary_fa())


def shared_events_from_feed() -> list[Event]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sace.ics"
        path.write_text(FEED, encoding="utf-8")
        return shared_events(f"file://{path}")


class FileSourceTests(unittest.TestCase):
    def test_reads_a_file_url(self):
        events = shared_events_from_feed()
        self.assertEqual([e.id for e in events], ["circle-01@sace", "build-complete@sace"])
        self.assertEqual([e.all_day for e in events], [False, True])

    def test_missing_file_is_a_source_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SourceError):
                shared_events(f"file://{tmp}/nope.ics")

    def test_offline_without_cache_is_a_source_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SourceError):
                shared_events("https://example.invalid/calendar.ics",
                              cache_dir=Path(tmp) / "cache", offline=True)


if __name__ == "__main__":
    unittest.main()
