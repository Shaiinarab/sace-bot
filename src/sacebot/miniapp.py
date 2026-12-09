"""Mini App helpers shared by the bot and the webhook server.

Implements Bale's documented initData validation:
    secret_key = HMAC_SHA256(bot_token, "WebAppData")
    expected   = hex(HMAC_SHA256(data_check_string, secret_key))
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

MAX_AGE_SECONDS = 24 * 60 * 60


def parse_init_data(raw: str) -> dict[str, str]:
    return dict(parse_qsl(raw, keep_blank_values=True))


def validate_init_data(raw: str, bot_token: str, *, max_age: int = MAX_AGE_SECONDS) -> dict:
    """Return parsed data if the HMAC and auth_date are valid, else raise ValueError."""
    if not raw or not bot_token:
        raise ValueError("missing initData or bot token")
    data = parse_init_data(raw)
    supplied = data.pop("hash", None)
    if not supplied:
        raise ValueError("missing hash")
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
    secret = hmac.new(bot_token.encode(), b"WebAppData", hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, supplied):
        raise ValueError("invalid signature")
    if max_age > 0:
        try:
            auth_date = int(data.get("auth_date", "0"))
        except ValueError:
            raise ValueError("invalid auth_date") from None
        if abs(time.time() - auth_date) > max_age:
            raise ValueError("stale initData")
    return data


def miniapp_url(base: str, *, start_param: str = "") -> str:
    """Deep link that opens the bot's main Mini App without starting a chat."""
    base = base.rstrip("/")
    if not base:
        return ""
    return f"{base}?startapp={start_param}" if start_param else base


def keyboard_button(label: str, url: str) -> dict:
    """A Mini App button valid for both Bale and Telegram."""
    return {"text": label, "web_app": {"url": url}}


def parse_web_app_data(raw: str) -> dict:
    """Mini App sendData payloads are JSON; degrade gracefully to text."""
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {"raw": str(value)}
    except (json.JSONDecodeError, TypeError):
        return {"raw": raw}
