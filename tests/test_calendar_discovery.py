"""Where the association calendar is found, whatever the workspace layout.

Regression: the bot used to resolve the calendar as `root.parent / "association" /
"SACE-calendar"`. That is correct only while the bot sits directly under `Uni/`. After
the 2026-12-10 regroup it lives at `Uni/association/sace-bot`, so the fixed path became
`Uni/association/association/SACE-calendar` and `sync` reported the bridge as "skipped"
instead of failing — a silent drift, not a crash.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from sacebot.sync import find_calendar


class FindCalendarTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _calendar(self, relative: str) -> Path:
        path = self.ws / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"events": []}\n', encoding="utf-8")
        return path

    def test_finds_sibling_under_association(self) -> None:
        """Current layout: Uni/association/{sace-bot,SACE-calendar}."""
        expected = self._calendar("association/SACE-calendar/calendar.json")
        bot = self.ws / "association" / "sace-bot"
        bot.mkdir(parents=True)
        self.assertEqual(find_calendar(bot), expected)

    def test_finds_calendar_one_level_up(self) -> None:
        """Older layout: the bot sat at Uni/sace-bot, the calendar deeper."""
        expected = self._calendar("association/SACE-calendar/calendar.json")
        bot = self.ws / "sace-bot"
        bot.mkdir(parents=True)
        self.assertEqual(find_calendar(bot), expected)

    def test_falls_back_without_raising(self) -> None:
        """No calendar on disk must not crash sync; it returns the path to create."""
        bot = self.ws / "association" / "sace-bot"
        bot.mkdir(parents=True)
        found = find_calendar(bot)
        # Lowercase on purpose: the directory is `sace-calendar`. This asserted
        # `SACE-calendar`, which is why the casing bug survived — the fallback and
        # the test agreed with each other and both disagreed with the filesystem.
        self.assertEqual(found, bot.parent / "association" / "sace-calendar" / "calendar.json")
        self.assertFalse(found.exists())

    def test_finds_lowercase_sibling(self) -> None:
        """Regression: `sace-calendar` must be found, not skipped as `SACE-calendar`."""
        expected = self._calendar("association/sace-calendar/calendar.json")
        bot = self.ws / "association" / "sace-bot"
        bot.mkdir(parents=True)
        self.assertEqual(find_calendar(bot), expected)


if __name__ == "__main__":
    unittest.main()
