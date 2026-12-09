"""Dispatcher behaviour that the association actually relies on."""
import unittest

from sacebot.config import Settings
from sacebot.dispatcher import Dispatcher
from sacebot.events import Event
from sacebot.messaging.base import IncomingMessage
from sacebot.messaging.mock import MockAdapter

EVENTS = [
    Event(id="git-workshop", title="کارگاه گیت", date="2026-12-20", time="18:00"),
    Event(id="ai-talk", title="سخنرانی هوش مصنوعی", date="2027-01-10", time="19:00"),
]


def build(**settings_kwargs):
    adapter = MockAdapter()
    settings = Settings(**settings_kwargs)
    return adapter, Dispatcher([adapter], EVENTS, settings)


def message(text: str, user_id: int = 1) -> IncomingMessage:
    return IncomingMessage(adapter="mock", chat_id="c1", text=text, user_id=user_id)


class IcsCommandTests(unittest.TestCase):
    def test_derives_feed_url_from_webhook_base(self):
        adapter, dispatcher = build(webhook_base_url="https://bot.example.ir")
        dispatcher.handle(message("/ics"))
        self.assertEqual(len(adapter.sent), 1)
        self.assertIn("https://bot.example.ir/calendar.ics", adapter.sent[0].text)

    def test_prefers_explicit_url(self):
        adapter, dispatcher = build(
            webhook_base_url="https://bot.example.ir",
            calendar_ics_url="https://sace.example/feed.ics",
        )
        dispatcher.handle(message("/ics"))
        self.assertIn("https://sace.example/feed.ics", adapter.sent[0].text)
        self.assertNotIn("calendar.ics", adapter.sent[0].text)

    def test_explains_when_unconfigured(self):
        adapter, dispatcher = build()
        dispatcher.handle(message("/ics"))
        self.assertIn("تنظیم نشده", adapter.sent[0].text)

    def test_help_mentions_ics(self):
        adapter, dispatcher = build()
        dispatcher.handle(message("/help"))
        self.assertIn("/ics", adapter.sent[0].text)


class BroadcastParsingTests(unittest.TestCase):
    def test_plain_broadcast(self):
        adapter, dispatcher = build(admin_ids=frozenset({1}))
        dispatcher.handle(message("/broadcast سلام به همه"))
        self.assertEqual(adapter.sent[-1].text, "ارسال به ۱ کانال انجام شد.")
        self.assertIn("سلام به همه", adapter.sent[0].text)

    def test_broadcast_addressed_to_bot_drops_the_mention(self):
        # `/broadcast@SaceBot hello` must not send "@SaceBot hello" to the channel.
        adapter, dispatcher = build(admin_ids=frozenset({1}))
        dispatcher.handle(message("/broadcast@SaceBot خبر مهم"))
        bodies = [m.text for m in adapter.sent]
        self.assertIn("خبر مهم", bodies)
        self.assertFalse(any("@SaceBot" in b for b in bodies))

    def test_broadcast_without_body_is_rejected(self):
        adapter, dispatcher = build(admin_ids=frozenset({1}))
        dispatcher.handle(message("/broadcast"))
        self.assertIn("متن خالی است", adapter.sent[-1].text)

    def test_non_admin_is_refused(self):
        adapter, dispatcher = build(admin_ids=frozenset({1}))
        dispatcher.handle(message("/broadcast hello", user_id=999))
        self.assertEqual(len(adapter.sent), 1)
        self.assertIn("فقط ادمین", adapter.sent[0].text)

    def test_empty_admin_list_refuses_everyone(self):
        adapter, dispatcher = build(admin_ids=frozenset())
        dispatcher.handle(message("/broadcast hello", user_id=1))
        self.assertIn("فقط ادمین", adapter.sent[0].text)


if __name__ == "__main__":
    unittest.main()
