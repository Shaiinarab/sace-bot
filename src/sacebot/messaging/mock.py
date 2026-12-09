"""Offline adapter for development, tests and `doctor` (no network, no tokens)."""
from __future__ import annotations

from .base import Adapter, IncomingMessage, OutgoingMessage


class MockAdapter(Adapter):
    name = "mock"
    supports_updates = True

    def __init__(self, updates: list[IncomingMessage] | None = None):
        self.default_chat_id = "dry-run"
        self.sent: list[OutgoingMessage] = []
        self.answers: list[tuple[str, str]] = []
        self._updates = list(updates or [])

    def feed(self, message: IncomingMessage) -> None:
        self._updates.append(message)

    def get_updates(self, offset: int | None = None, timeout: int = 0) -> list[IncomingMessage]:
        start = offset or 0
        return [m for m in self._updates if (m.update_id or 0) >= start]

    def send_message(self, message: OutgoingMessage) -> bool:
        self.sent.append(message)
        return True

    def answer_callback(self, callback_id: str, text: str = "") -> bool:
        self.answers.append((callback_id, text))
        return True
