"""Telegram as a first-class channel, not just "the other api_base".

The Bale tests already cover the shared wire contract. What they cannot cover is
everything that is specific to running Telegram *as a channel*: which env var
supplies the token, which header carries the webhook secret, and whether a real
Telegram-shaped update survives ingress and reaches the dispatcher.

Run: PYTHONPATH=src python3 -m unittest tests.test_telegram_channel -v
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from sacebot.config import Settings
from sacebot.dispatcher import Dispatcher
from sacebot.messaging import build_adapters
from sacebot.messaging.mock import MockAdapter
from sacebot.messaging.telegram import TelegramAdapter
from sacebot.messaging.telegram_like import TelegramLikeAdapter
from sacebot.webhook import Handler

SECRET = "telegram-test-secret"


def telegram_message(text: str = "/help", chat_id: int = 424242) -> dict:
    """A payload shaped exactly like the one api.telegram.org posts."""
    return {
        "update_id": 88112233,
        "message": {
            "message_id": 10,
            "from": {"id": 424242, "is_bot": False, "first_name": "Student"},
            "chat": {"id": chat_id, "type": "private"},
            "date": 1765300000,
            "text": text,
        },
    }


def telegram_callback(data: str = "sub:AI", chat_id: int = 424242) -> dict:
    return {
        "update_id": 88112234,
        "callback_query": {
            "id": "cb-telegram-1",
            "from": {"id": 424242, "is_bot": False},
            "data": data,
            "message": {"message_id": 11, "chat": {"id": chat_id, "type": "private"}},
        },
    }


class TelegramTokenConfigTests(unittest.TestCase):
    """Hosts disagree on the variable name, so both must be understood."""

    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in
                       ("TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN", "ADAPTERS")}
        for key in self._saved:
            os.environ.pop(key, None)
        # Settings.load() falls back to ROOT/.env when a var is absent from the
        # process env, so popping the environment is NOT isolation: a real
        # TELEGRAM_TOKEN in the local .env silently wins over the alias under
        # test. Load from an empty temp file instead (env still wins over file).
        self._tmpdir = tempfile.TemporaryDirectory()
        self.empty_env = os.path.join(self._tmpdir.name, "empty.env")
        open(self.empty_env, "w", encoding="utf-8").close()
        original_load = Settings.load

        def isolated_load(env_file=None):
            return original_load(self.empty_env)

        self.env_file = mock.patch.object(Settings, "load", side_effect=isolated_load)
        self.env_file.start()

    def tearDown(self):
        self.env_file.stop()
        self._tmpdir.cleanup()
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_reads_the_common_bot_token_name(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "123:abc"
        self.assertEqual(Settings.load().telegram_token, "123:abc")

    def test_canonical_name_wins_over_the_alias(self):
        os.environ["TELEGRAM_TOKEN"] = "canonical"
        os.environ["TELEGRAM_BOT_TOKEN"] = "alias"
        self.assertEqual(Settings.load().telegram_token, "canonical")

    def test_missing_credential_names_the_accepted_variables(self):
        settings = Settings(adapters=("telegram",))
        missing = settings.missing_credentials()
        self.assertEqual(len(missing), 1)
        self.assertIn("TELEGRAM_TOKEN", missing[0])
        self.assertIn("TELEGRAM_BOT_TOKEN", missing[0])

    def test_configured_telegram_has_no_missing_credentials(self):
        self.assertEqual(Settings(adapters=("telegram",), telegram_token="1:x").missing_credentials(), [])


class TelegramRegistryTests(unittest.TestCase):
    def test_telegram_adapter_is_built_from_settings(self):
        adapters = build_adapters(Settings(adapters=("telegram",), telegram_token="123:abc"))
        self.assertEqual([a.name for a in adapters], ["telegram"])
        self.assertIsInstance(adapters[0], TelegramAdapter)

    def test_both_channels_can_run_side_by_side(self):
        adapters = build_adapters(Settings(
            adapters=("bale", "telegram"),
            bale_token="9:bale",
            telegram_token="123:tg",
        ))
        self.assertEqual(sorted(a.name for a in adapters), ["bale", "telegram"])

    def test_channel_without_a_token_is_skipped_not_fatal(self):
        # A missing secondary token must not take the primary channel down.
        adapters = build_adapters(Settings(adapters=("bale", "telegram"), bale_token="9:bale"))
        self.assertEqual([a.name for a in adapters], ["bale"])


class TelegramUpdateParsingTests(unittest.TestCase):
    def test_message_update_from_telegram(self):
        incoming = TelegramLikeAdapter.parse_update("telegram", telegram_message("/mytracks"))
        self.assertEqual(incoming.adapter, "telegram")
        self.assertEqual(incoming.chat_id, "424242")
        self.assertEqual(incoming.text, "/mytracks")
        self.assertEqual(incoming.user_id, 424242)
        self.assertEqual(incoming.update_id, 88112233)

    def test_callback_query_from_telegram(self):
        incoming = TelegramLikeAdapter.parse_update("telegram", telegram_callback("sub:SYS"))
        self.assertEqual(incoming.adapter, "telegram")
        self.assertEqual(incoming.callback_id, "cb-telegram-1")
        self.assertEqual(incoming.callback_data, "sub:SYS")
        self.assertEqual(incoming.chat_id, "424242")

    def test_edited_message_is_not_dropped(self):
        update = telegram_message("/events")
        update["edited_message"] = update.pop("message")
        incoming = TelegramLikeAdapter.parse_update("telegram", update)
        self.assertEqual(incoming.text, "/events")

    def test_unrelated_update_is_ignored(self):
        self.assertIsNone(TelegramLikeAdapter.parse_update("telegram", {"update_id": 1}))


class TelegramWebhookIngressTests(unittest.TestCase):
    """api.telegram.org authenticates with its own header, not X-Bot-Secret."""

    def setUp(self):
        self.settings = Settings(webhook_secret=SECRET)
        self.adapter = _RecordingTelegram()
        self.dispatcher = Dispatcher([self.adapter], [], self.settings)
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

    def _post(self, path: str, payload: dict, headers: dict[str, str]):
        request = Request(f"{self.base}{path}", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json", **headers},
                          method="POST")
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            code, body = exc.code, json.loads(exc.read() or b"{}")
            exc.close()
            return code, body

    def test_native_telegram_secret_header_is_accepted(self):
        status, body = self._post("/webhook/telegram", telegram_message(),
                                  {"X-Telegram-Bot-Api-Secret-Token": SECRET})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(self.adapter.sent), 1)
        self.assertEqual(self.adapter.sent[0].chat_id, "424242")

    def test_wrong_telegram_secret_is_rejected(self):
        status, _ = self._post("/webhook/telegram", telegram_message(),
                               {"X-Telegram-Bot-Api-Secret-Token": "wrong"})
        self.assertEqual(status, 401)
        self.assertEqual(self.adapter.sent, [])

    def test_missing_secret_is_rejected(self):
        status, _ = self._post("/webhook/telegram", telegram_message(), {})
        self.assertEqual(status, 401)

    def test_callback_query_is_answered_and_persisted(self):
        status, body = self._post("/webhook/telegram", telegram_callback("sub:AI"),
                                  {"X-Telegram-Bot-Api-Secret-Token": SECRET})
        self.assertEqual(status, 200, body)
        subscriber = self.dispatcher.subscribers.get("telegram", "424242")
        self.assertIsNotNone(subscriber, "the tap should have created a subscriber")
        self.assertIn("AI", subscriber.tracks)
        self.assertEqual(self.dispatcher.subscribers.topics().get("AI"), 1)
        self.assertTrue(self.adapter.answers, "the spinner must be dismissed")

    def test_unregistered_adapter_is_a_404(self):
        # /webhook/telegram must not resolve when only bale is configured.
        other = Dispatcher([MockAdapter()], [], self.settings)
        self.server.dispatcher = other
        status, _ = self._post("/webhook/telegram", telegram_message(),
                               {"X-Telegram-Bot-Api-Secret-Token": SECRET})
        self.assertEqual(status, 404)


class _RecordingTelegram(MockAdapter):
    """MockAdapter that parses updates the way the real adapter does."""

    name = "telegram"

    def to_incoming(self, update):
        return TelegramLikeAdapter.parse_update("telegram", update)


if __name__ == "__main__":
    unittest.main()
