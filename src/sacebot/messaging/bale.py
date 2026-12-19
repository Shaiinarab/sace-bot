"""Bale bot adapter. API shape mirrors Telegram; base URL differs.

Docs: https://docs.bale.ai/ — https://tapi.bale.ai/bot<token>/METHOD
"""
from __future__ import annotations

from .telegram import BOT_COMMANDS
from .telegram_like import TelegramLikeAdapter


class BaleAdapter(TelegramLikeAdapter):
    name = "bale"
    api_base = "https://tapi.bale.ai/bot"

    def set_my_commands(self) -> bool:
        """Bale has one global command list — no scope or language_code."""
        self._call("setMyCommands", {
            "commands": [
                {"command": command, "description": description}
                for command, description in BOT_COMMANDS
            ]
        })
        return True
