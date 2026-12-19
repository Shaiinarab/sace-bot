"""Telegram Bot API features beyond sendMessage.

Inline mode, the command menu, the Mini App menu button and in-place callback
edits are what let a bot be useful without an always-on host or a chat the
student had to open first. These tests pin the exact wire shape because every
one of these calls is POST-with-JSON and a wrong field is silently ignored by
the API.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sacebot import cli
from sacebot.config import Settings
from sacebot.dispatcher import Dispatcher
from sacebot.events import Event
from sacebot.messaging import telegram_like
from sacebot.messaging.base import IncomingMessage, OutgoingMessage
from sacebot.messaging.telegram import BOT_COMMANDS, TelegramAdapter
from sacebot.messaging.telegram_like import TelegramLikeAdapter

TOKEN = "123456:test-token"
EVENT = Event(id="py", title="Python workshop", date="2027-01-15", time="18:00",
              kind="workshop", description="intro to pytest")


def capture():
    calls = []

    def fake(url, *, method="GET", payload=None, timeout=15, retries=3):
        calls.append({"url": url, "method": method, "payload": payload})
        return {"ok": True, "result": True}

    return calls, patch.object(telegram_like, "request_json", fake)


def inline_update(query: str = "python", query_id: str = "iq-1") -> dict:
    return {"update_id": 1, "inline_query": {
        "id": query_id, "from": {"id": 7}, "query": query, "offset": "",
    }}


def event_callback(message_id: int = 11) -> dict:
    return {"update_id": 2, "callback_query": {
        "id": "cb-1", "from": {"id": 7}, "data": "ev:py",
        "message": {"message_id": message_id, "chat": {"id": 7}},
    }}


class RecordingTelegram(TelegramAdapter):
    """Telegram adapter that records feature calls instead of using the network."""

    def __init__(self, token: str = TOKEN, **kwargs):
        super().__init__(token, **kwargs)
        self.inline_answers: list[tuple] = []
        self.edits: list[tuple] = []
        self.sent: list[OutgoingMessage] = []

    def answer_inline_query(self, query_id, results, **kwargs):
        self.inline_answers.append((query_id, results, kwargs))
        return True

    def answer_callback(self, callback_id, text=""):
        # The dispatcher always dismisses the spinner; a recording adapter
        # must not turn that into a real HTTPS call.
        return True

    def edit_message_text(self, chat_id, message_id, text, inline_keyboard=None):
        self.edits.append((chat_id, message_id, text))
        return True

    def send_message(self, message):
        self.sent.append(message)
        return True


class BotApiWireTests(unittest.TestCase):
    def test_answer_inline_query_payload(self):
        calls, patcher = capture()
        with patcher:
            TelegramAdapter(TOKEN).answer_inline_query("iq-1", [
                {"type": "article", "id": "1", "title": "x",
                 "input_message_content": {"message_text": "x"}},
            ])
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["url"],
                         f"https://api.telegram.org/bot{TOKEN}/answerInlineQuery")
        body = calls[0]["payload"]
        self.assertEqual(body["inline_query_id"], "iq-1")
        self.assertEqual(body["cache_time"], 0,
                         "cached event answers would show a stale workshop date")
        self.assertTrue(body["is_personal"])

    def test_inline_query_without_id_is_a_noop(self):
        calls, patcher = capture()
        with patcher:
            self.assertFalse(TelegramAdapter(TOKEN).answer_inline_query("", []))
        self.assertEqual(calls, [])

    def test_set_my_commands_registers_default_and_persian(self):
        calls, patcher = capture()
        with patcher:
            adapter = TelegramAdapter(TOKEN)
            adapter.set_my_commands()
            adapter.set_my_commands("fa")
        self.assertEqual(calls[0]["url"],
                         f"https://api.telegram.org/bot{TOKEN}/setMyCommands")
        self.assertNotIn("language_code", calls[0]["payload"])
        self.assertEqual(calls[1]["payload"]["language_code"], "fa")
        names = [c["command"] for c in calls[0]["payload"]["commands"]]
        self.assertEqual(names, [name for name, _ in BOT_COMMANDS])
        self.assertTrue(all(c["description"] for c in calls[0]["payload"]["commands"]))

    def test_menu_button_points_to_mini_app_and_can_be_reset(self):
        calls, patcher = capture()
        with patcher:
            adapter = TelegramAdapter(TOKEN)
            adapter.set_chat_menu_button("https://example.test/app")
            adapter.set_chat_menu_button("")
        first = calls[0]["payload"]["menu_button"]
        self.assertEqual(first["type"], "web_app")
        self.assertEqual(first["web_app"]["url"], "https://example.test/app")
        self.assertEqual(calls[1]["payload"]["menu_button"], {"type": "commands"},
                         "no URL must restore the safe default, not open a dead link")

    def test_edit_message_text_payload(self):
        calls, patcher = capture()
        with patcher:
            TelegramAdapter(TOKEN).edit_message_text(
                "7", 11, "جزئیات", [[{"text": "بازگشت", "callback_data": "cal:events"}]])
        body = calls[0]["payload"]
        self.assertEqual(calls[0]["url"],
                         f"https://api.telegram.org/bot{TOKEN}/editMessageText")
        self.assertEqual(body["chat_id"], "7")
        self.assertEqual(body["message_id"], 11)
        self.assertEqual(body["reply_markup"]["inline_keyboard"][0][0]["callback_data"],
                         "cal:events")

    def test_answer_web_app_query_payload(self):
        calls, patcher = capture()
        with patcher:
            TelegramAdapter(TOKEN).answer_web_app_query("waq-1", "رویداد")
        body = calls[0]["payload"]
        self.assertEqual(body["web_app_query_id"], "waq-1")
        self.assertEqual(body["result"]["input_message_content"]["message_text"], "رویداد")
        self.assertEqual(body["result"]["type"], "article")


class InlineModeTests(unittest.TestCase):
    def test_inline_query_is_parsed(self):
        incoming = TelegramLikeAdapter.parse_update("telegram", inline_update())
        self.assertTrue(incoming.is_inline)
        self.assertEqual(incoming.inline_query_id, "iq-1")
        self.assertEqual(incoming.inline_query, "python")
        self.assertFalse(incoming.is_callback)

    def test_callback_carries_its_message_id(self):
        incoming = TelegramLikeAdapter.parse_update("telegram", event_callback(99))
        self.assertEqual(incoming.callback_message_id, 99)

    def test_dispatch_answers_with_matching_events(self):
        adapter = RecordingTelegram()
        dispatcher = Dispatcher([adapter], [EVENT],
                                Settings(adapters=("telegram",)))
        dispatcher.handle(TelegramLikeAdapter.parse_update("telegram", inline_update("python")))
        self.assertEqual(len(adapter.inline_answers), 1)
        query_id, results, _ = adapter.inline_answers[0]
        self.assertEqual(query_id, "iq-1")
        self.assertEqual(results[0]["title"], "Python workshop")
        self.assertIn("Python workshop", results[0]["input_message_content"]["message_text"])
        self.assertEqual(adapter.sent, [], "an inline answer is not a channel message")

    def test_dispatch_always_returns_at_least_one_result(self):
        adapter = RecordingTelegram()
        dispatcher = Dispatcher([adapter], [EVENT], Settings(adapters=("telegram",)))
        dispatcher.handle(TelegramLikeAdapter.parse_update("telegram", inline_update("nope")))
        results = adapter.inline_answers[0][1]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], "empty")

    def test_event_callback_edits_in_place(self):
        adapter = RecordingTelegram()
        dispatcher = Dispatcher([adapter], [EVENT], Settings(adapters=("telegram",)))
        dispatcher.handle(TelegramLikeAdapter.parse_update("telegram", event_callback(11)))
        self.assertEqual(len(adapter.edits), 1)
        self.assertEqual(adapter.edits[0][1], 11)
        self.assertIn("Python workshop", adapter.edits[0][2])
        self.assertEqual(adapter.sent, [])

    def test_callback_without_message_id_falls_back_to_a_new_message(self):
        adapter = RecordingTelegram()
        dispatcher = Dispatcher([adapter], [EVENT], Settings(adapters=("telegram",)))
        incoming = IncomingMessage(adapter="telegram", chat_id="7",
                                   callback_id="cb-1", callback_data="ev:py")
        dispatcher.handle(incoming)
        self.assertEqual(adapter.edits, [])
        self.assertEqual(len(adapter.sent), 1)


class SetupBotCommandTests(unittest.TestCase):
    def test_registers_menu_and_button(self):
        class Recorder(TelegramAdapter):
            def __init__(self):
                super().__init__(TOKEN)
                self.calls = []

            def set_my_commands(self, language_code=""):
                self.calls.append(("commands", language_code))
                return True

            def set_chat_menu_button(self, url=""):
                self.calls.append(("menu", url))
                return True

            def set_my_settings(self, settings):
                self.calls.append(("settings", settings))
                return True

        recorder = Recorder()
        settings = Settings(adapters=("telegram",), telegram_token=TOKEN,
                            web_app_url="https://example.test/app")
        with patch.object(cli, "context", return_value=([recorder], [], None)):
            code = cli.cmd_setup_bot(SimpleNamespace(menu_url=""), settings)
        self.assertEqual(code, 0)
        self.assertEqual(recorder.calls, [
            ("commands", ""), ("commands", "fa"), ("menu", "https://example.test/app"),
            ("settings", {"supports_inline_queries": True, "can_join_groups": True}),
        ])

    def test_no_telegram_adapter_fails_closed(self):
        code = cli.cmd_setup_bot(SimpleNamespace(menu_url=""), Settings(adapters=("bale",)))
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
