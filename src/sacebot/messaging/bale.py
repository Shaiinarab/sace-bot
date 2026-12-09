"""Bale bot adapter. API shape mirrors Telegram; base URL differs.

Docs: https://docs.bale.ai/ — https://tapi.bale.ai/bot<token>/METHOD
"""
from __future__ import annotations

from .telegram_like import TelegramLikeAdapter


class BaleAdapter(TelegramLikeAdapter):
    name = "bale"
    api_base = "https://tapi.bale.ai/bot"
