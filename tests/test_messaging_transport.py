"""The wire contract for the Telegram-shaped APIs (Bale + Telegram).

These assertions exist because a wrong HTTP verb is invisible to every other
test in this suite: the dispatcher is exercised with a MockAdapter, so nothing
else ever looks at the outgoing request.
"""
import unittest
from unittest.mock import patch

from sacebot.messaging import telegram_like
from sacebot.messaging.bale import BaleAdapter
from sacebot.messaging.base import OutgoingMessage
from sacebot.messaging.telegram import TelegramAdapter

TOKEN = "123456:test-token"


def capture():
    """Patch request_json in the adapter module and record the call."""
    calls = []

    def fake(url, *, method="GET", payload=None, timeout=15, retries=3):
        calls.append({"url": url, "method": method, "payload": payload, "timeout": timeout})
        return {"ok": True, "result": {"message_id": 1}}

    return calls, patch.object(telegram_like, "request_json", fake)


class WireContractTests(unittest.TestCase):
    def test_send_message_uses_post(self):
        calls, patcher = capture()
        with patcher:
            BaleAdapter(TOKEN).send_message(OutgoingMessage(chat_id="42", text="سلام"))
        self.assertEqual(calls[0]["method"], "POST",
                         "a GET with a JSON body is ignored by the Bot API")

    def test_send_message_payload_shape(self):
        calls, patcher = capture()
        with patcher:
            BaleAdapter(TOKEN).send_message(OutgoingMessage(
                chat_id="42", text="سلام",
                inline_keyboard=[[{"text": "AI", "callback_data": "sub:AI"}]],
            ))
        body = calls[0]["payload"]
        self.assertEqual(body["chat_id"], "42")
        self.assertEqual(body["text"], "سلام")
        self.assertEqual(body["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "sub:AI")

    def test_reply_keyboard_uses_resize(self):
        calls, patcher = capture()
        with patcher:
            BaleAdapter(TOKEN).send_message(OutgoingMessage(
                chat_id="42", text="x", reply_keyboard=[[{"text": "A"}]]))
        self.assertTrue(calls[0]["payload"]["reply_markup"]["resize_keyboard"])

    def test_get_updates_uses_post(self):
        calls, patcher = capture()
        with patcher:
            BaleAdapter(TOKEN).get_updates(offset=7, timeout=5)
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["payload"]["offset"], 7)

    def test_get_me_uses_post_and_sends_no_payload(self):
        calls, patcher = capture()
        with patcher:
            BaleAdapter(TOKEN).get_me()
        self.assertEqual(calls[0]["method"], "POST")
        self.assertIsNone(calls[0]["payload"])

    def test_answer_callback_uses_post(self):
        calls, patcher = capture()
        with patcher:
            BaleAdapter(TOKEN).answer_callback("cb1", "ok")
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["payload"]["callback_query_id"], "cb1")

    def test_url_is_bot_token_method(self):
        calls, patcher = capture()
        with patcher:
            BaleAdapter(TOKEN).send_message(OutgoingMessage(chat_id="1", text="x"))
        self.assertEqual(calls[0]["url"], f"https://tapi.bale.ai/bot{TOKEN}/sendMessage")

    def test_telegram_uses_its_own_base(self):
        calls, patcher = capture()
        with patcher:
            TelegramAdapter(TOKEN).get_me()
        self.assertEqual(calls[0]["url"], f"https://api.telegram.org/bot{TOKEN}/getMe")
        self.assertEqual(TelegramAdapter(TOKEN).name, "telegram")

    def test_webhook_secret_only_for_telegram(self):
        # Bale has no secret_token parameter; sending it would be ignored at best.
        calls, patcher = capture()
        with patcher:
            TelegramAdapter(TOKEN).set_webhook("https://example.test/hook", "s3cret")
        self.assertEqual(calls[0]["payload"]["secret_token"], "s3cret")
        self.assertEqual(calls[0]["method"], "POST")

        calls2, patcher2 = capture()
        with patcher2:
            BaleAdapter(TOKEN).set_webhook("https://example.test/hook", "s3cret")
        self.assertNotIn("secret_token", calls2[0]["payload"])

    def test_token_never_appears_in_the_payload(self):
        # The token belongs in the URL path only; echoing it into a body would put
        # it in every server-side request log twice.
        calls, patcher = capture()
        with patcher:
            BaleAdapter(TOKEN).send_message(OutgoingMessage(chat_id="1", text="x"))
        self.assertNotIn(TOKEN, str(calls[0]["payload"]))

    def test_missing_token_is_rejected_at_construction(self):
        with self.assertRaises(ValueError):
            BaleAdapter("")


if __name__ == "__main__":
    unittest.main()
