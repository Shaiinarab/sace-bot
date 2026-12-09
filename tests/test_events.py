import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from sacebot.clock import TEHRAN
from sacebot.events import (due_reminders, format_digest, format_reminder,
                            load_events, upcoming)
from sacebot.config import ROOT


class EventTests(unittest.TestCase):
    def test_load_from_repo_config(self):
        events = load_events(ROOT / "config" / "events.json")
        self.assertEqual(len(events), 3)
        self.assertTrue(all(e.id for e in events))
        self.assertLess(events[0].start(), events[1].start())

    def test_malformed_records_are_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps({"events": [
                {"title": "no date"},
                {"id": "ok", "title": "خوب", "date": "2026-12-20"},
                "not a dict",
            ]}), encoding="utf-8")
            events = load_events(path)
        self.assertEqual([e.id for e in events], ["ok"])

    def test_upcoming_and_reminders(self):
        events = load_events(ROOT / "config" / "events.json")
        now = datetime(2026, 12, 19, 17, 0, tzinfo=TEHRAN)
        soon = upcoming(events, now=now, days=2)
        self.assertEqual([e.id for e in soon], ["git-workshop"])

        # 24h reminder for the 20 Dec 18:00 event becomes due at 19 Dec 18:00.
        tick = datetime(2026, 12, 19, 18, 2, tzinfo=TEHRAN)
        due = due_reminders(events, now=tick, leads=(1440, 60), window_minutes=10)
        self.assertEqual([(e.id, lead) for e, lead in due], [("git-workshop", 1440)])

        # The window closes after 10 minutes so the same reminder is not re-fired.
        late = datetime(2026, 12, 19, 18, 20, tzinfo=TEHRAN)
        self.assertEqual(due_reminders(events, now=late, window_minutes=10), [])

    def test_persian_formatting(self):
        events = load_events(ROOT / "config" / "events.json")
        digest = format_digest([events[0]], days=7)
        self.assertIn("۲۹ آذر ۱۴۰۵", digest)
        self.assertIn("کارگاه گیت", digest)
        reminder = format_reminder(events[0], 1440)
        self.assertIn("یادآوری", reminder)


if __name__ == "__main__":
    unittest.main()
