"""Shared implementation for the Telegram-shaped Bale and Telegram Bot APIs."""
from __future__ import annotations

import logging

from .base import Adapter, IncomingMessage, OutgoingMessage
from .http import ApiError, check_api_result, request_json

log = logging.getLogger(__name__)


class TelegramLikeAdapter(Adapter):
    """Implements getUpdates / sendMessage / webhook for both Bale and Telegram."""

    name = "telegram-like"
    api_base = ""
    supports_updates = True

    def __init__(self, token: str, *, default_chat_id: str = "", timeout: int = 15):
        if not token:
            raise ValueError(f"{self.name}: token is required")
        self.token_set = True
        self.api_base = self.api_base.rstrip("/")
        self.url = f"{self.api_base}{token}"
        self.default_chat_id = default_chat_id
        self.timeout = timeout

    def _call(self, method: str, payload: dict | None = None):
        # POST, explicitly. `request_json` defaults to GET, and a GET carrying a
        # JSON body is not something the Bot API reads: the parameters are simply
        # ignored, so `sendMessage` reaches the server with no chat_id and no text.
        # The failure looks like a validation error from the API rather than a bug
        # here, which is why it survived.
        response = request_json(
            f"{self.url}/{method}", method="POST", payload=payload, timeout=self.timeout
        )
        return check_api_result(response)

    @staticmethod
    def parse_update(adapter_name: str, update: dict) -> IncomingMessage | None:
        update_id = update.get("update_id")
        callback = update.get("callback_query")
        if callback:
            cb_message = callback.get("message") or {}
            chat = cb_message.get("chat") or {}
            sender = callback.get("from") or {}
            return IncomingMessage(
                adapter=adapter_name,
                chat_id=str(chat.get("id") or ""),
                user_id=sender.get("id"),
                update_id=update_id,
                callback_id=str(callback.get("id") or ""),
                callback_data=str(callback.get("data") or ""),
                callback_message_id=cb_message.get("message_id"),
                raw=update,
            )
        # Inline mode: the query lives outside any chat. Answering it produces
        # results the user can send into *any* chat, without adding the bot.
        inline = update.get("inline_query")
        if inline:
            sender = inline.get("from") or {}
            return IncomingMessage(
                adapter=adapter_name,
                chat_id="",
                user_id=sender.get("id"),
                update_id=update_id,
                inline_query_id=str(inline.get("id") or ""),
                inline_query=str(inline.get("query") or ""),
                inline_offset=str(inline.get("offset") or ""),
                raw=update,
            )
        message = update.get("message") or update.get("edited_message")
        if not message:
            return None
        chat = message.get("chat") or {}
        sender = message.get("from") or {}
        web_app = message.get("web_app_data") or {}
        return IncomingMessage(
            adapter=adapter_name,
            chat_id=str(chat.get("id") or ""),
            text=str(message.get("text") or ""),
            user_id=sender.get("id"),
            update_id=update_id,
            web_app_data=str(web_app.get("data") or ""),
            init_data=str(web_app.get("init_data") or ""),
            raw=update,
        )

    def get_updates(self, offset: int | None = None, timeout: int = 0) -> list[IncomingMessage]:
        payload: dict = {"timeout": max(0, timeout)}
        if offset is not None:
            payload["offset"] = offset
        result = self._call("getUpdates", payload)
        if not isinstance(result, list):
            log.warning("%s: unexpected getUpdates result type", self.name)
            return []
        messages = [self.parse_update(self.name, item) for item in result]
        return [m for m in messages if m is not None]

    def send_message(self, message: OutgoingMessage) -> bool:
        payload: dict = {"chat_id": message.chat_id, "text": message.text}
        if message.inline_keyboard:
            payload["reply_markup"] = {"inline_keyboard": message.inline_keyboard}
        elif message.reply_keyboard:
            payload["reply_markup"] = {
                "keyboard": message.reply_keyboard,
                "resize_keyboard": True,
            }
        if message.parse_mode:
            payload["parse_mode"] = message.parse_mode
        self._call("sendMessage", payload)
        return True

    def answer_callback(self, callback_id: str, text: str = "") -> bool:
        self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})
        return True

    def set_my_settings(self, settings: dict) -> bool:
        """Bot API 10.5 (Telegram) / Bale: change bot settings from code.

        Callers pass only the fields the messenger understands; unspecified
        settings stay unchanged.
        """
        self._call("setMySettings", settings)
        return True

    def answer_inline_query(self, query_id: str, results: list[dict], *,
                            cache_time: int = 0, next_offset: str = "") -> bool:
        """Bot API inline mode: answer a query typed in any chat (@bot ...).

        `cache_time=0` is deliberate — event times change, and a cached answer
        would hand a student a stale workshop date.
        """
        if not query_id:
            return False
        payload = {
            "inline_query_id": query_id,
            "results": results,
            "cache_time": max(0, cache_time),
            "is_personal": True,
        }
        if next_offset:
            payload["next_offset"] = next_offset
        self._call("answerInlineQuery", payload)
        return True

    def edit_message_text(self, chat_id: str, message_id: int, text: str,
                          inline_keyboard: list[list[dict]] | None = None) -> bool:
        """Update the message a callback button came from instead of spamming a new one."""
        payload = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if inline_keyboard:
            payload["reply_markup"] = {"inline_keyboard": inline_keyboard}
        self._call("editMessageText", payload)
        return True

    def answer_web_app_query(self, query_id: str, text: str) -> bool:
        """Bot API 6.7+: let a Mini App send a chosen event into the chat."""
        if not query_id:
            return False
        self._call("answerWebAppQuery", {
            "web_app_query_id": query_id,
            "result": {"type": "article", "id": "event", "title": "رویداد انجمن",
                       "input_message_content": {"message_text": text}},
        })
        return True

    def set_webhook(self, url: str, secret: str = "") -> bool:
        payload = {"url": url}
        if secret and self.name == "telegram":
            payload["secret_token"] = secret
        self._call("setWebhook", payload)
        return True

    def get_webhook_info(self) -> dict:
        result = self._call("getWebhookInfo")
        return result if isinstance(result, dict) else {}

    def get_me(self) -> dict:
        result = self._call("getMe")
        return result if isinstance(result, dict) else {}

    def to_incoming(self, update: dict) -> IncomingMessage | None:
        return self.parse_update(self.name, update)
