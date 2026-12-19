"""Tests for `sacebot.sources` — all offline, by construction.

Every test here uses `file://` or a pre-seeded cache directory. Nothing touches
the network: a test that needs GitHub Pages to be up is a test that fails for a
reason unrelated to the code, and this bot is meant to run on a phone with bad
connectivity.

The important assertions are the *negative* ones — that a wrong Gregorian date,
a slot inside the blackout, and a manifest that contradicts its own file count
are all reported. Those are the failures that would otherwise reach a chat.
"""
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from sacebot import sources
from sacebot.sources import (Proposal, SourceError, base_url, is_blackout,
                             programs, proposals, read_source, schedule_rows,
                             upcoming, verify_calendar, verify_cross,
                             verify_manifest)

HUB = {
    "version": "0.4.0",
    "file_count_excluding_manifest": 3,
    "files": [
        "02-workshops/path-ai.md",
        "02-workshops/path-iot-embedded.md",
        "02-workshops/path-ce-english.md",
    ],
    "communities": [{"id": "ai", "doc": "08-communities/ai-agents.md"}],
    "four_year_roadmap": {"doc": "07-roadmap/README.md", "sideways": "07-roadmap/sideways.md"},
}

CALENDAR = {
    "schema_version": "1.0.0",
    "updated_at": "2026-12-12",
    "policy": {"blackout_periods": [
        {"id": "winter", "start": "1405-10-15", "end": "1406-01-15"},
    ]},
    "events": [
        {
            "id": "online-a",
            "title": "جلسه الف",
            "status": "proposed-unconfirmed",
            "date": None,
            "proposed_slots": [
                {"jalali": "1405-09-23", "gregorian": "2026-12-14",
                 "start_local": "18:00", "weekday_fa": "دوشنبه"},
            ],
        },
        {"id": "cancelled", "title": "لغو", "status": "cancelled",
         "proposed_slots": [{"jalali": "1405-09-24", "gregorian": "2026-12-15",
                             "start_local": "10:00"}]},
    ],
    "schedule": [
        {"id": "git-workshop", "date_jalali": "1405-09-29",
         "date_gregorian": "2026-12-20"},
    ],
}


def write_json(directory: Path, name: str, payload: dict) -> str:
    path = directory / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return f"file://{path}"


class ReadSourceTests(unittest.TestCase):
    def test_reads_file_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            url = write_json(Path(tmp), "hub.json", HUB)
            self.assertEqual(read_source(url)["version"], "0.4.0")

    def test_reads_bare_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hub.json"
            path.write_text(json.dumps(HUB), encoding="utf-8")
            self.assertEqual(read_source(str(path))["version"], "0.4.0")

    def test_rejects_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(SourceError):
                read_source(f"file://{path}")

    def test_rejects_non_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "list.json"
            path.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(SourceError):
                read_source(f"file://{path}")

    def test_missing_file_is_a_source_error_not_a_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SourceError):
                read_source(f"file://{tmp}/nope.json")

    def test_empty_url_rejected(self):
        with self.assertRaises(SourceError):
            read_source("")

    def test_offline_without_cache_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SourceError):
                read_source("https://example.invalid/manifest.json",
                            cache_dir=Path(tmp) / "cache", offline=True)

    def test_offline_uses_a_warm_cache(self):
        """A cached copy is the whole point: no network, still a usable answer."""
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            cache_dir.mkdir()
            url = "https://example.invalid/manifest.json"
            cache = sources._cache_path(cache_dir, url)
            cache.write_text(json.dumps(HUB), encoding="utf-8")
            document = read_source(url, cache_dir=cache_dir, offline=True,
                                   ttl_seconds=3600)
            self.assertEqual(document["version"], "0.4.0")

    def test_stale_cache_raises_when_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            cache_dir.mkdir()
            url = "https://example.invalid/manifest.json"
            cache = sources._cache_path(cache_dir, url)
            cache.write_text(json.dumps(HUB), encoding="utf-8")
            # Pretend the cache is two hours old against a 15-minute TTL.
            old = datetime.now(timezone.utc).timestamp() - 7200
            import os
            os.utime(cache, (old, old))
            with self.assertRaises(SourceError):
                read_source(url, cache_dir=cache_dir, offline=True, ttl_seconds=900)

    def test_base_url(self):
        self.assertEqual(
            base_url("https://example.github.io/sace-hub/manifest.json"),
            "https://example.github.io/sace-hub")
        self.assertEqual(base_url("file:///tmp/x.json"), "")


class ProgramTests(unittest.TestCase):
    def test_derives_paths_from_the_manifest(self):
        titles = {
            "02-workshops/path-ai.md": "AI",
            "02-workshops/path-ce-english.md": "CE English",
            "02-workshops/path-iot-embedded.md": "IoT & Embedded",
        }
        items = programs(HUB, "https://example.github.io/sace-hub", titles)
        self.assertEqual([p.id for p in items], ["ai", "ce-english", "iot-embedded"])
        self.assertEqual(items[0].title, "AI")
        self.assertEqual(items[1].title, "CE English")
        self.assertEqual(items[2].title, "IoT & Embedded")
        self.assertEqual(items[0].url,
                         "https://example.github.io/sace-hub/docs/02-workshops/path-ai/")

    def test_reads_titles_from_the_documents_not_a_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "02-workshops").mkdir()
            (root / "02-workshops" / "path-ai.md").write_text(
                "# AI\n\ntext\n", encoding="utf-8")
            (root / "02-workshops" / "path-iot-embedded.md").write_text(
                "# IoT & Embedded\n\ntext\n", encoding="utf-8")
            (root / "02-workshops" / "path-ce-english.md").write_text(
                "# CE English\n\ntext\n", encoding="utf-8")
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(HUB), encoding="utf-8")
            titles = sources.read_doc_titles(HUB, f"file://{manifest_path}")
            items = programs(HUB, titles=titles)
        self.assertEqual([p.title for p in items], ["AI", "CE English", "IoT & Embedded"])

    def test_falls_back_to_slug_when_documents_are_missing(self):
        items = programs(HUB)
        self.assertEqual(items[0].title, "Ai")
        self.assertEqual(items[0].url, "")

    def test_ignores_non_path_entries(self):
        manifest = {"files": ["02-workshops/README.md", "07-roadmap/README.md",
                              "02-workshops/path-ai.md"]}
        self.assertEqual([p.id for p in programs(manifest)], ["ai"])

    def test_no_url_without_a_base(self):
        self.assertEqual(programs(HUB)[0].url, "")


class ManifestTests(unittest.TestCase):
    def test_clean_manifest_has_no_problems(self):
        self.assertEqual(verify_manifest(HUB), [])

    def test_count_mismatch_is_reported(self):
        manifest = dict(HUB, file_count_excluding_manifest=99)
        problems = verify_manifest(manifest)
        self.assertTrue(any("declares 99" in p for p in problems), problems)

    def test_no_learning_paths_is_reported(self):
        problems = verify_manifest({"files": ["README.md"],
                                    "file_count_excluding_manifest": 1})
        self.assertTrue(any("path-" in p for p in problems), problems)


class CalendarTests(unittest.TestCase):
    def test_clean_calendar_has_no_problems(self):
        self.assertEqual(verify_calendar(CALENDAR), [])

    def test_wrong_gregorian_is_reported(self):
        broken = json.loads(json.dumps(CALENDAR))
        broken["events"][0]["proposed_slots"][0]["gregorian"] = "2026-12-15"
        problems = verify_calendar(broken)
        self.assertTrue(any("is 2026-12-14, not 2026-12-15" in p for p in problems), problems)

    def test_slot_inside_blackout_is_reported(self):
        broken = json.loads(json.dumps(CALENDAR))
        broken["events"][0]["proposed_slots"][0].update(
            jalali="1405-10-20", gregorian="2027-01-10")
        problems = verify_calendar(broken)
        self.assertTrue(any("winter" in p for p in problems), problems)

    def test_confirmed_event_with_slots_is_reported(self):
        broken = json.loads(json.dumps(CALENDAR))
        broken["events"][0]["status"] = "confirmed"
        problems = verify_calendar(broken)
        self.assertTrue(any("already confirmed" in p for p in problems), problems)

    def test_schedule_date_mismatch_is_reported(self):
        broken = json.loads(json.dumps(CALENDAR))
        broken["schedule"][0]["date_gregorian"] = "2026-12-21"
        problems = verify_calendar(broken)
        self.assertTrue(any("git-workshop" in p for p in problems), problems)

    def test_missing_blackout_policy_is_reported(self):
        problems = verify_calendar({"events": [], "policy": {}})
        self.assertTrue(any("blackout" in p for p in problems), problems)

    def test_proposals_skips_cancelled_events(self):
        self.assertEqual([p.event_id for p in proposals(CALENDAR)], ["online-a"])

    def test_schedule_rows(self):
        self.assertEqual([r["id"] for r in schedule_rows(CALENDAR)], ["git-workshop"])

    def test_is_blackout_boundaries(self):
        self.assertEqual(is_blackout(CALENDAR, "1405-10-15"), "winter")
        self.assertEqual(is_blackout(CALENDAR, "1406-01-15"), "winter")
        self.assertEqual(is_blackout(CALENDAR, "1405-10-14"), "")
        self.assertEqual(is_blackout(CALENDAR, "1406-01-16"), "")

    def test_upcoming_is_gregorian_window(self):
        slot = upcoming(CALENDAR, days=7, today=date(2026, 12, 12))
        self.assertEqual(len(slot), 1)
        self.assertIsInstance(slot[0], Proposal)
        self.assertEqual(upcoming(CALENDAR, days=1, today=date(2026, 12, 12)), [])


class CrossTests(unittest.TestCase):
    def test_referenced_docs_must_exist_in_files(self):
        problems = verify_cross(HUB, CALENDAR)
        self.assertEqual(len(problems), 3, problems)  # communities + 2 roadmap docs
        self.assertTrue(all("not listed in the manifest" in p for p in problems))

    def test_clean_when_refs_are_registered(self):
        hub = dict(HUB, files=HUB["files"] + ["08-communities/ai-agents.md",
                                              "07-roadmap/README.md",
                                              "07-roadmap/sideways.md"])
        hub["file_count_excluding_manifest"] = len(hub["files"])
        self.assertEqual(verify_cross(hub, CALENDAR), [])

    def test_track_labels_are_not_treated_as_slugs(self):
        """Regression: a Persian label was once compared to a learning-path id."""
        calendar = dict(CALENDAR, schedule=[{
            "id": "git-workshop", "track": "مهندسی نرم‌افزار",
            "date_jalali": "1405-09-29", "date_gregorian": "2026-12-20"}])
        self.assertEqual(verify_calendar(calendar), [])


if __name__ == "__main__":
    unittest.main()
