import unittest

from sacebot.config import ROOT, Settings
from sacebot.dispatcher import Dispatcher
from sacebot.events import load_events
from sacebot.messaging.base import IncomingMessage
from sacebot.messaging.mock import MockAdapter


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.adapter = MockAdapter()
        self.settings = Settings(admin_ids=frozenset({42}), digest_days=60,
                                 web_app_url="https://example.org/app")
        self.events = load_events(ROOT / "config" / "events.json")
        self.dispatcher = Dispatcher([self.adapter], self.events, self.settings)

    def send(self, text, user_id=1):
        self.dispatcher.handle(IncomingMessage(
            adapter="mock", chat_id="c1", text=text, user_id=user_id,
        ))

    def test_start_and_help(self):
        self.send("/start")
        self.send("/help")
        self.assertEqual(len(self.adapter.sent), 2)
        self.assertIn("سلام", self.adapter.sent[0].text)
        self.assertIn("/events", self.adapter.sent[1].text)

    def test_events_and_next(self):
        self.send("/events")
        self.assertIn("تقویم انجمن", self.adapter.sent[-1].text)
        self.assertIsNotNone(self.adapter.sent[-1].inline_keyboard)
        self.send("/next")
        self.assertIn("کارگاه گیت", self.adapter.sent[-1].text)

    def test_callback_is_answered(self):
        self.dispatcher.handle(IncomingMessage(
            adapter="mock", chat_id="c1", callback_id="q1", callback_data="ev:git-workshop",
        ))
        self.assertEqual(self.adapter.answers, [("q1", "دریافت شد")])
        self.assertIn("کارگاه گیت", self.adapter.sent[-1].text)

    def test_web_app_data(self):
        self.dispatcher.handle(IncomingMessage(
            adapter="mock", chat_id="c1",
            web_app_data='{"action":"hello","name":"Shai"}',
        ))
        self.assertIn("Shai", self.adapter.sent[-1].text)

    def test_broadcast_admin_gate(self):
        self.send("/broadcast پیام همگانی", user_id=1)
        self.assertIn("فقط ادمین", self.adapter.sent[-1].text)
        self.send("/broadcast پیام همگانی", user_id=42)
        self.assertIn("ارسال به", self.adapter.sent[-1].text)
        self.assertIn("پیام همگانی", [m.text for m in self.adapter.sent])

    def test_unknown_command(self):
        self.send("/nonexistent")
        self.assertIn("دستور نامشخص", self.adapter.sent[-1].text)


if __name__ == "__main__":
    unittest.main()
