"""Transport-agnostic message types and adapter contract."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class IncomingMessage:
    adapter: str
    chat_id: str
    text: str = ""
    user_id: int | None = None
    update_id: int | None = None
    callback_id: str = ""
    callback_data: str = ""
    web_app_data: str = ""
    init_data: str = ""
    raw: dict = field(default_factory=dict, repr=False, compare=False)

    @property
    def is_callback(self) -> bool:
        return bool(self.callback_id)


@dataclass(frozen=True)
class OutgoingMessage:
    chat_id: str
    text: str
    inline_keyboard: list[list[dict]] | None = None
    reply_keyboard: list[list[dict]] | None = None
    parse_mode: str = ""


class Adapter(ABC):
    """One file per messenger. Adding a messenger = adding one Adapter."""

    name: str = "base"
    supports_updates: bool = False

    @abstractmethod
    def send_message(self, message: OutgoingMessage) -> bool:
        ...

    def get_updates(self, offset: int | None = None, timeout: int = 0) -> list[IncomingMessage]:
        return []

    def answer_callback(self, callback_id: str, text: str = "") -> bool:
        return True

    def set_webhook(self, url: str, secret: str = "") -> bool:
        return False

    def get_webhook_info(self) -> dict:
        return {}

    def close(self) -> None:
        pass
