"""`/programs` — the chat surface of the hub manifest.

The route reads the hub at request time, so it must survive the hub being
unreachable. A chat command that raises produces a silent 400 from Telegram and a
traceback in the log; the user sees nothing at all. Hence the explicit failure test.
"""
import json
import tempfile
import unittest
from pathlib import Path

from sacebot.config import Settings
from sacebot.dispatcher import Dispatcher
from sacebot.messaging.base import IncomingMessage
from sacebot.messaging.mock import MockAdapter

MANIFEST = {
    "version": "0.4.0",
    "files": [
        "02-workshops/path-ai.md",
        "02-workshops/path-iot-embedded.md",
        "02-workshops/README.md",
    ],
    "communities": [],
    "four_year_roadmap": {},
}


def build(hub_source_url: str):
    adapter = MockAdapter()
    settings = Settings(hub_source_url=hub_source_url, sources_offline=True)
    return adapter, Dispatcher([adapter], [], settings)


def message(text: str = "/programs") -> IncomingMessage:
    return IncomingMessage(adapter="mock", chat_id="c1", text=text, user_id=1)


class ProgramsRouteTests(unittest.TestCase):
    def test_lists_titles_and_derived_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps(MANIFEST), encoding="utf-8")
            docs = Path(tmp) / "02-workshops"
            docs.mkdir()
            (docs / "path-ai.md").write_text("# AI\n\nbody\n", encoding="utf-8")
            (docs / "path-iot-embedded.md").write_text(
                "# IoT & Embedded\n\nbody\n", encoding="utf-8")
            adapter, dispatcher = build(f"file://{path}")
            dispatcher.handle(message())
        self.assertEqual(len(adapter.sent), 1)
        text = adapter.sent[0].text
        self.assertIn("AI", text)
        # Titles come from the GitHub/checkout document headings, not a title map.
        self.assertIn("IoT & Embedded", text)
        self.assertNotIn("README", text)
        # A `file://` hub has no web base, so no links are printed. Asserted
        # rather than ignored: a broken base would otherwise hide behind titles
        # that look right. URL building for a real base is covered in
        # test_sources.ProgramTests.
        self.assertNotIn("http", text)

    def test_unreachable_hub_is_a_message_not_a_crash(self):
        adapter, dispatcher = build("file:///nonexistent/manifest.json")
        dispatcher.handle(message())  # must not raise
        self.assertEqual(len(adapter.sent), 1)
        self.assertIn("در دسترس نیست", adapter.sent[0].text)

    def test_empty_hub_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps({"files": []}), encoding="utf-8")
            adapter, dispatcher = build(f"file://{path}")
            dispatcher.handle(message())
        self.assertIn("مسیری در درگاه ثبت نشده", adapter.sent[0].text)

    def test_help_advertises_the_command(self):
        adapter, dispatcher = build("")
        dispatcher.handle(message("/help"))
        self.assertIn("/programs", adapter.sent[0].text)


if __name__ == "__main__":
    unittest.main()
