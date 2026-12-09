"""Eitaa (eitaayar) one-way announcer. Not an interactive bot adapter.

Endpoint documented by eitaayar: https://eitaayar.ir/api/TOKEN/sendMessage
The token is only ever placed in the request URL and is never logged.
"""
from __future__ import annotations

import logging
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .base import Adapter, OutgoingMessage

log = logging.getLogger(__name__)
API_BASE = "https://eitaayar.ir/api"


class EitaaAdapter(Adapter):
    name = "eitaa"
    supports_updates = False

    def __init__(self, token: str, chat_id: str = "", timeout: int = 15):
        if not token:
            raise ValueError("eitaa: token is required")
        self._token = token
        self.default_chat_id = chat_id
        self.timeout = timeout

    def send_message(self, message: OutgoingMessage) -> bool:
        chat_id = message.chat_id or self.default_chat_id
        if not chat_id:
            log.error("eitaa: no chat id configured (EITAA_CHAT_ID)")
            return False
        query = urlencode({"chat_id": chat_id, "text": message.text})
        request = Request(f"{API_BASE}/{self._token}/sendMessage?{query}", method="GET")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = response.read(500).decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - keep the bot alive on network errors
            log.error("eitaa: send failed (%s)", type(exc).__name__)
            return False
        if "error" in body.lower() or "خطا" in body:
            log.error("eitaa: send rejected: %s", body[:200])
            return False
        return True
