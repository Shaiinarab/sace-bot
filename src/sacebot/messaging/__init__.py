"""Adapter registry: adding a messenger means adding one module + one import here."""
from __future__ import annotations

import logging

from ..config import Settings
from .base import Adapter, IncomingMessage, OutgoingMessage
from .bale import BaleAdapter
from .eitaa import EitaaAdapter
from .mock import MockAdapter
from .telegram import TelegramAdapter

log = logging.getLogger(__name__)


def build_adapters(settings: Settings) -> list[Adapter]:
    if settings.dry_run:
        return [MockAdapter()]
    adapters: list[Adapter] = []
    for name in settings.adapters:
        if name == "bale" and settings.bale_token:
            adapters.append(BaleAdapter(settings.bale_token, default_chat_id=settings.announce_chat_id))
        elif name == "telegram" and settings.telegram_token:
            adapters.append(TelegramAdapter(settings.telegram_token, default_chat_id=settings.announce_chat_id))
        elif name == "eitaa" and settings.eitaa_token:
            adapters.append(EitaaAdapter(settings.eitaa_token, settings.eitaa_chat_id))
        elif name == "mock":
            adapters.append(MockAdapter())
        else:
            log.warning("adapter '%s' skipped: missing token or unknown name", name)
    if not adapters:
        log.warning("no usable adapters — use ADAPTERS=mock for offline testing")
    return adapters


__all__ = [
    "Adapter", "IncomingMessage", "OutgoingMessage",
    "BaleAdapter", "TelegramAdapter", "EitaaAdapter", "MockAdapter",
    "build_adapters",
]
