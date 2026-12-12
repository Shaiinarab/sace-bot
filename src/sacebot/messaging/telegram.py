"""Telegram bot adapter (secondary channel).

Features that exist only on Telegram (inline mode, command menu, menu button)
live here rather than in the shared Telegram-shaped base, so Bale never receives
a parameter its API does not understand.
"""
from __future__ import annotations

from .telegram_like import TelegramLikeAdapter

# One source for the command menu shown by clients. Keep in sync with
# dispatcher.HELP and the command table in README.md.
BOT_COMMANDS: tuple[tuple[str, str], ...] = (
    ("start", "شروع و معرفی ربات"),
    ("events", "رویدادهای پیش رو"),
    ("next", "نزدیکترین رویداد"),
    ("calendar", "باز کردن تقویم"),
    ("ics", "اشتراک در تقویم گوشی"),
    ("subscribe", "انتخاب موضوعهای مورد علاقه"),
    ("unsubscribe", "حذف یک موضوع"),
    ("mytracks", "موضوعهای من"),
    ("stop", "قطع کامل اشتراک"),
    ("help", "راهنما"),
    ("ping", "بررسی سلامت ربات"),
    ("status", "وضعیت GitHub Actions"),
)


class TelegramAdapter(TelegramLikeAdapter):
    name = "telegram"
    api_base = "https://api.telegram.org/bot"

    def set_my_commands(self, language_code: str = "") -> bool:
        """Register the command menu clients show next to the input box.

        Called once at deploy time (``sacebot setup-bot``), not on every update:
        it is a setting, not a message.
        """
        payload: dict = {
            "commands": [
                {"command": command, "description": description}
                for command, description in BOT_COMMANDS
            ]
        }
        if language_code:
            payload["language_code"] = language_code
        self._call("setMyCommands", payload)
        return True

    def set_chat_menu_button(self, url: str = "") -> bool:
        """Point the persistent menu button at the Mini App (Bot API 6.0+).

        With no URL, restore the plain command button — a half-configured menu
        button that opens a dead link is worse than the default.
        """
        if url:
            button = {"type": "web_app", "text": "تقویم انجمن",
                      "web_app": {"url": url}}
        else:
            button = {"type": "commands"}
        self._call("setChatMenuButton", {"menu_button": button})
        return True
