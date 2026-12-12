"""Actions feed: API parsing, feed-file ingest, and the /status bot command."""
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from sacebot.actions_feed import (
    ActionsStatus,
    WorkflowRun,
    feed_events_as_events,
    fetch_runs,
    format_status,
    ingest_payload,
    load_feed,
    parse_feed_event,
)
from sacebot.cli import cmd_actions
from sacebot.config import Settings
from sacebot.dispatcher import Dispatcher
from sacebot.events import Event
from sacebot.messaging.base import IncomingMessage
from sacebot.messaging.mock import MockAdapter
from sacebot.messaging.telegram import BOT_COMMANDS

RUN_PAYLOAD = {
    "id": 42,
    "path": ".github/workflows/notify.yml",
    "name": "notify",
    "status": "completed",
    "conclusion": "success",
    "event": "schedule",
    "head_branch": "master",
    "head_sha": "abc1234deadbeef",
    "html_url": "https://github.com/Shaiinarab/sace-bot/actions/runs/42",
    "created_at": "2026-12-11T06:00:00Z",
    "updated_at": "2026-12-11T06:01:30Z",
}


class FetchRunsTests(unittest.TestCase):
    def test_parses_runs_from_fake_transport(self):
        def transport(method, url, headers, timeout):
            self.assertEqual(method, "GET")
            self.assertIn("actions/workflows/notify.yml/runs", url)
            return {"total_count": 1, "workflow_runs": [RUN_PAYLOAD]}

        status = fetch_runs(token="", transport=transport)
        self.assertEqual(status.error, "")
        self.assertEqual(status.total_count, 1)
        latest = status.latest
        self.assertIsNotNone(latest)
        self.assertEqual(latest.workflow, "notify.yml")
        self.assertTrue(latest.ok)
        self.assertEqual(latest.duration_seconds(), 90.0)
        self.assertEqual(status.success_rate(), 1.0)

    def test_http_error_becomes_error_status_not_exception(self):
        def transport(method, url, headers, timeout):
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

        status = fetch_runs(token="", transport=transport)
        self.assertIn("404", status.error)
        self.assertEqual(status.runs, ())

    def test_network_error_becomes_error_status_not_exception(self):
        def transport(method, url, headers, timeout):
            raise urllib.error.URLError("no route to host")

        status = fetch_runs(token="", transport=transport)
        self.assertTrue(status.error)
        self.assertEqual(status.runs, ())


class FormatStatusTests(unittest.TestCase):
    def test_renders_latest_run(self):
        status = ActionsStatus(
            repo="Shaiinarab/sace-bot",
            workflow="notify.yml",
            runs=(WorkflowRun(
                id=42, workflow="notify.yml", name="notify", status="completed",
                conclusion="success", event="schedule", branch="master",
                sha="abc1234", html_url="",
                created_at=datetime(2026, 12, 11, 6, 0, tzinfo=timezone.utc),
                updated_at=datetime(2026, 12, 11, 6, 1, tzinfo=timezone.utc),
            ),),
            total_count=1,
        )
        text = format_status(
            status, now=datetime(2026, 12, 11, 6, 5, tzinfo=timezone.utc))
        self.assertIn("Shaiinarab/sace-bot", text)
        self.assertIn("notify.yml", text)

    def test_error_status_is_honest(self):
        status = ActionsStatus(repo="Shaiinarab/sace-bot", workflow="notify.yml",
                               error="HTTP 404")
        self.assertIn("HTTP 404", format_status(status))


class ParseFeedEventTests(unittest.TestCase):
    def test_valid_payload(self):
        event = parse_feed_event({"title": "کارگاه", "date": "2027-01-05"})
        self.assertIsNotNone(event)
        self.assertEqual(event.title, "کارگاه")
        self.assertEqual(event.date, "2027-01-05")

    def test_missing_title_or_bad_date_is_dropped(self):
        self.assertIsNone(parse_feed_event({"date": "2027-01-05"}))
        self.assertIsNone(parse_feed_event({"title": "x", "date": "05/01/2027"}))
        self.assertIsNone(parse_feed_event("not a dict"))


class IngestTests(unittest.TestCase):
    def test_dedupes_by_id_and_roundtrips(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "actions_feed.json"
            payload = {"id": "evt-1", "title": "کارگاه گیت", "date": "2027-01-05"}
            first = ingest_payload(payload, path)
            second = ingest_payload(payload, path)
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            feed = load_feed(path)
            self.assertEqual(len(feed), 1)
            self.assertEqual(feed[0].id, "evt-1")

    def test_malformed_payload_is_not_stored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "actions_feed.json"
            self.assertIsNone(ingest_payload({"nope": 1}, path))
            self.assertEqual(load_feed(path), [])

    def test_feed_events_are_proposed(self):
        from sacebot.actions_feed import parse_feed_event as parse

        feed_event = parse({"id": "e1", "title": "پیشنهاد", "date": "2027-02-01"})
        self.assertIsNotNone(feed_event)
        events = feed_events_as_events([feed_event])
        self.assertEqual(len(events), 1)
        self.assertIsInstance(events[0], Event)
        self.assertEqual(events[0].status, "proposed")


def build_dispatcher(actions_status):
    adapter = MockAdapter()
    settings = Settings()
    events = [Event(id="e1", title="رویداد", date="2026-12-20", time="18:00")]
    dispatcher = Dispatcher([adapter], events, settings,
                            actions_status=actions_status)
    return adapter, dispatcher


def message(text):
    return IncomingMessage(adapter="mock", chat_id="c1", text=text, user_id=1)


class StatusCommandTests(unittest.TestCase):
    def test_status_replies_with_formatted_actions_status(self):
        status = ActionsStatus(repo="Shaiinarab/sace-bot", workflow="notify.yml",
                               error="HTTP 404 (مخزن یا ورک‌فلو یافت نشد)")
        adapter, dispatcher = build_dispatcher(lambda: status)
        dispatcher.handle(message("/status"))
        self.assertEqual(len(adapter.sent), 1)
        self.assertIn("Shaiinarab/sace-bot", adapter.sent[-1].text)
        self.assertIn("404", adapter.sent[-1].text)

    def test_status_never_raises_into_the_dispatcher(self):
        def boom():
            raise RuntimeError("network exploded")

        adapter, dispatcher = build_dispatcher(boom)
        dispatcher.handle(message("/status"))
        self.assertEqual(len(adapter.sent), 1)
        self.assertIn("ناموفق", adapter.sent[-1].text)

    def test_help_and_command_menu_mention_status(self):
        adapter, dispatcher = build_dispatcher(lambda: ActionsStatus(
            repo="r", workflow="w"))
        dispatcher.handle(message("/help"))
        self.assertIn("/status", adapter.sent[-1].text)
        self.assertIn(("status", "وضعیت GitHub Actions"), BOT_COMMANDS)


class ActionsCliTests(unittest.TestCase):
    def test_cmd_actions_prints_status_and_returns_zero(self):
        status = ActionsStatus(repo="Shaiinarab/sace-bot", workflow="notify.yml",
                               total_count=0)
        args = mock.Mock(repo="Shaiinarab/sace-bot", workflow="notify.yml", all=False)
        with mock.patch("sacebot.cli.fetch_runs", return_value=status), \
                mock.patch("sacebot.cli.fetch_workflows", return_value=[]):
            self.assertEqual(cmd_actions(args, Settings()), 0)

    def test_cmd_actions_returns_one_on_error(self):
        status = ActionsStatus(repo="Shaiinarab/sace-bot", workflow="notify.yml",
                               error="HTTP 404")
        args = mock.Mock(repo="Shaiinarab/sace-bot", workflow="notify.yml", all=False)
        with mock.patch("sacebot.cli.fetch_runs", return_value=status), \
                mock.patch("sacebot.cli.fetch_workflows", return_value=[]):
            self.assertEqual(cmd_actions(args, Settings()), 1)


if __name__ == "__main__":
    unittest.main()
