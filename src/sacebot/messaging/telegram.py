"""Telegram bot adapter (secondary channel)."""
from __future__ import annotations

from .telegram_like import TelegramLikeAdapter


class TelegramAdapter(TelegramLikeAdapter):
    name = "telegram"
    api_base = "https://api.telegram.org/bot"
