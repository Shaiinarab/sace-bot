"""Reminder ticks: firing, targeting and the dedupe guarantee.

`run_reminders` takes an injected `now` so a reminder can be proven to fire
without waiting for a real clock — otherwise the only way to test it is to skip
the test.
"""
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from sacebot.config import Settings
from sacebot.dispatcher import Dispatcher
from sacebot.events import Event, due_reminders, format_reminder, reminder_key
from sacebot.messaging.base import OutgoingMessage
from sacebot.subscribers import Subscriptions


class RecordingAdapter:
    name = "bale"
    # `broadcast` reads the announce channel from the adapter, not from settings,
    # so the recorder has to carry one the way a real adapter does.
    default_chat_id = "channel"

    def __init__(self):
        self.sent: list[OutgoingMessage] = []

    def send_message(self, message):
        self.sent.append(message)
        return True


def make_event(**overrides) -> Event:
    base = dict(id="e1", title="کارگاه گیت", date="2027-05-01", time="18:00",
                kind="کارگاه", location="کلاس ۲", track="AI", end="")
    base.update(overrides)
    return Event(**base)


class ReminderTickTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self.adapter = RecordingAdapter()
        self.event = make_event()
        self.settings = Settings(
            state_dir=self.state,
            announce_chat_id="channel",
            reminder_minutes=(1440, 60),
            reminder_window_minutes=10,
        )
        subs = Subscriptions(self.state / "subscribers.json")
        subs.subscribe("bale", "ai-fan", "AI")
        subs.subscribe("bale", "art-fan", "هنر")
        self.dispatcher = Dispatcher([self.adapter], [self.event], self.settings, subs)

    def tearDown(self):
        self.tmp.cleanup()

    def test_due_reminders_fires_inside_the_window_only(self):
        start = self.event.start()
        self.assertEqual(len(due_reminders([self.event], now=start - timedelta(minutes=1440))), 1)
        self.assertEqual(due_reminders([self.event], now=start - timedelta(minutes=2000)), [])

    def test_reminder_reaches_channel_and_matching_subscriber_only(self):
        fired = self.dispatcher.run_reminders(
            now=self.event.start() - timedelta(minutes=1440))
        self.assertEqual(fired, 1)
        chats = [m.chat_id for m in self.adapter.sent]
        self.assertIn("channel", chats, "the announce channel must always get it")
        self.assertIn("ai-fan", chats, "the AI subscriber asked for this")
        self.assertNotIn("art-fan", chats, "a different track must not be woken up")

    def test_second_tick_does_not_resend(self):
        now = self.event.start() - timedelta(minutes=1440)
        self.assertEqual(self.dispatcher.run_reminders(now=now), 1)
        sent_first = len(self.adapter.sent)
        self.assertEqual(self.dispatcher.run_reminders(now=now), 0)
        self.assertEqual(len(self.adapter.sent), sent_first, "dedupe state must hold")

    def test_dedupe_survives_a_restart(self):
        now = self.event.start() - timedelta(minutes=1440)
        self.assertEqual(self.dispatcher.run_reminders(now=now), 1)
        # A new dispatcher on the same state dir is what a cron restart looks like.
        again = Dispatcher([self.adapter], [self.event], self.settings,
                           Subscriptions(self.state / "subscribers.json"))
        self.assertEqual(again.run_reminders(now=now), 0)

    def test_reminder_text_names_the_event_and_the_lead(self):
        text = format_reminder(self.event, 1440)
        self.assertIn(self.event.title, text)
        self.assertIn("فردا", text)
        self.assertIn(self.event.location, text)

    def test_reminder_key_is_stable(self):
        self.assertEqual(reminder_key(self.event, 60), reminder_key(self.event, 60))
        self.assertNotEqual(reminder_key(self.event, 60), reminder_key(self.event, 1440))


if __name__ == "__main__":
    unittest.main()
