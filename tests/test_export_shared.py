"""`sacebot export-ics` must publish the shared milestones as well as local ones.

Two properties matter more than the happy path and are tested as such:

* the feed is read *before* the file is written, so an unreachable feed leaves the
  previously published calendar untouched instead of replacing it with a shorter,
  deadline-free one;
* a local record still wins an id clash, because a typed date is a decision.
"""
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sacebot.cli import cmd_export_ics

FEED = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//SACE//sace-api//FA\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:build-complete@sace\r\n"
    "DTSTART;VALUE=DATE:20270105\r\n"
    "SUMMARY:پایان ساخت: هر مسیر یک خروجی قابل نمایش\r\n"
    "CATEGORIES:SACE,deadline\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:release@sace\r\n"
    "DTSTART;VALUE=DATE:20270209\r\n"
    "SUMMARY:انتشار عمومی مسیرها\r\n"
    "CATEGORIES:SACE,release\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)

LOCAL = """{
  "events": [
    {
      "id": "git-workshop",
      "title": "کارگاه گیت",
      "date": "2026-12-20",
      "time": "18:00",
      "kind": "کارگاه",
      "location": "سالن سمینار"
    },
    {
      "id": "build-complete@sace",
      "title": "پایان ساخت (تاریخ محلی)",
      "date": "2027-01-07",
      "time": "10:00",
      "kind": "مهلت"
    }
  ]
}
"""


def uids(body: str) -> list[str]:
    return re.findall(r"^UID:(.+?)\r?$", body, flags=re.MULTILINE)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.events = self.tmp / "events.json"
        self.events.write_text(LOCAL, encoding="utf-8")
        self.feed = self.tmp / "sace.ics"
        self.feed.write_text(FEED, encoding="utf-8")
        self.out = self.tmp / "calendar.ics"

    def tearDown(self):
        self._tmp.cleanup()

    def settings(self, url: str) -> SimpleNamespace:
        return SimpleNamespace(
            events_path=self.events,
            sace_api_url=url,
            sources_cache_dir=self.tmp / "cache",
            sources_ttl_seconds=0,
            sources_offline=False,
        )

    def run_export(self, url: str) -> int:
        return cmd_export_ics(SimpleNamespace(out=str(self.out)), self.settings(url))

    def test_shared_milestones_reach_the_published_calendar(self):
        self.assertEqual(self.run_export(f"file://{self.feed}"), 0)
        body = self.out.read_bytes().decode("utf-8")
        self.assertIn("UID:build-complete@sace", body)
        self.assertIn("UID:release@sace", body)
        self.assertIn("انتشار عمومی مسیرها", body)
        # A purely local event keeps its hashed UID: changing it would orphan the
        # entry every current subscriber already has.
        self.assertRegex(body, r"UID:[0-9a-f]{16}@sace-bot")

    def test_no_feed_configured_exports_local_events_only(self):
        self.assertEqual(self.run_export(""), 0)
        body = self.out.read_text(encoding="utf-8")
        self.assertEqual(len(uids(body)), 2)
        self.assertIn("کارگاه گیت", body)
        self.assertNotIn("انتشار عمومی مسیرها", body)

    def test_a_deadline_is_published_as_an_all_day_entry(self):
        """Otherwise the milestone books a 90-minute slot at midnight."""
        self.assertEqual(self.run_export(f"file://{self.feed}"), 0)
        body = self.out.read_text(encoding="utf-8")
        self.assertIn("DTSTART;VALUE=DATE:20270209", body)
        self.assertNotIn("DTSTART:20270208T2030", body)

    def test_local_date_wins_the_clash(self):
        self.assertEqual(self.run_export(f"file://{self.feed}"), 0)
        body = self.out.read_text(encoding="utf-8")
        self.assertIn("DTSTART:20270107T063000Z", body)  # 10:00 Tehran, not the feed's date
        self.assertIn("تاریخ محلی", body)
        self.assertEqual(len(uids(body)), 3)  # no duplicate entry for the milestone

    def test_unreadable_feed_leaves_the_previous_file_alone(self):
        self.out.write_text("PREVIOUS", encoding="utf-8")
        self.assertEqual(self.run_export(f"file://{self.tmp}/missing.ics"), 1)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "PREVIOUS")

    def test_missing_file_is_not_created_on_failure(self):
        self.assertEqual(self.run_export(f"file://{self.tmp}/missing.ics"), 1)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
