"""The /calendar.ics route, exercised over real HTTP."""
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import urlopen

from sacebot.config import Settings
from sacebot.dispatcher import Dispatcher
from sacebot.events import Event
from sacebot.messaging.mock import MockAdapter
from sacebot.webhook import Handler

EVENTS = [
    Event(id="git-workshop", title="کارگاه گیت", date="2026-12-20", time="18:00",
          location="سالن سمینار"),
]


class CalendarFeedRouteTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(webhook_secret="test-secret")
        self.dispatcher = Dispatcher([MockAdapter()], EVENTS, self.settings)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.settings = self.settings
        self.server.dispatcher = self.dispatcher
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_feed_is_public_and_well_typed(self):
        # No secret: a calendar client cannot send one, and the payload is the
        # same information /events.json already exposes.
        with urlopen(f"{self.base}/calendar.ics", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("text/calendar", response.headers["Content-Type"])
            body = response.read().decode("utf-8")

        self.assertTrue(body.startswith("BEGIN:VCALENDAR"))
        self.assertTrue(body.endswith("END:VCALENDAR\r\n"))
        self.assertIn("BEGIN:VEVENT", body)
        self.assertIn("DTSTART:20261220T143000Z", body)
        self.assertIn("BEGIN:VALARM", body)

    def test_feed_is_not_cached(self):
        with urlopen(f"{self.base}/calendar.ics", timeout=5) as response:
            self.assertEqual(response.headers["Cache-Control"], "no-store")


if __name__ == "__main__":
    unittest.main()
