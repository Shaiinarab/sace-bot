#!/usr/bin/env python3
"""Point the Telegram Worker and the Bale Worker at their own webhook routes.

Usage:
    python3 scripts/setup-webhooks.py
        Uses TELEGRAM_WORKER_URL + BALE_WORKER_URL from .env (or --telegram-url /
        --bale-url), falling back to the old WORKER_URL + /webhook/<messenger>.
    python3 scripts/setup-webhooks.py --url https://sace-bot.example.workers.dev

Reads tokens and the webhook secret from .env. Prints only success/failure —
never a token, and never a URL that contains the Bale secret.
Telegram is called directly by default. If direct access fails, set
TELEGRAM_PROXY (for example socks5h://127.0.0.1:10808 on an Iran connection
without TUN VPN); the script falls back to direct when the proxy fails.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from sacebot.config import _read_env_file  # noqa: E402

COMMANDS = (
    ("start", "شروع و معرفی ربات"),
    ("events", "رویدادهای پیش رو"),
    ("next", "نزدیک‌ترین رویداد"),
    ("calendar", "باز کردن تقویم"),
    ("ics", "اشتراک در تقویم گوشی"),
    ("topics", "همه موضوع‌ها: مسیرها، بوت‌کمپ‌ها، رویدادهای پیشنهادی"),
    ("programs", "فهرست مسیرهای یادگیری"),
    ("bootcamps", "فهرست بوت‌کمپ‌ها"),
    ("subscribe", "دنبال کردن موضوع‌ها"),
    ("unsubscribe", "حذف یک موضوع"),
    ("mytracks", "موضوع‌های من"),
    ("stop", "قطع کامل اشتراک"),
    ("help", "راهنما"),
    ("ping", "بررسی سلامت ربات"),
    ("status", "وضعیت ربات"),
)
APIS = {
    "bale": "https://tapi.bale.ai/bot",
    "telegram": "https://api.telegram.org/bot",
}


def call_direct(base: str, token: str, method: str, payload: dict) -> tuple[bool, str]:
    request = urllib.request.Request(
        f"{base}{token}/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json", "accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.load(response)
        if data.get("ok"):
            return True, "ok"
        return False, str(data.get("description") or "unknown API error")[:120]
    except Exception as exc:  # noqa: BLE001 — report the type, never the URL/token
        return False, type(exc).__name__


def call_telegram(token: str, method: str, payload: dict, proxy: str = "") -> tuple[bool, str]:
    """Generate curl config on stdin so the token never appears in argv."""
    url = f"{APIS['telegram']}{token}/{method}"
    config = [
        f'url = "{url}"',
        'request = "POST"',
        'header = "content-type: application/json"',
        f'data = \'{json.dumps(payload, ensure_ascii=False)}\'',
        "silent",
        "show-error",
        "max-time = 25",
    ]
    command = ["curl", "--config", "-"]
    if proxy:
        command += ["--proxy", proxy]
    try:
        result = subprocess.run(command, input="\n".join(config) + "\n",
                                text=True, capture_output=True, timeout=35)
        if not (result.stdout or "").strip():
            return False, "CurlFailed"
        data = json.loads(result.stdout)
        if data.get("ok"):
            return True, "ok"
        return False, str(data.get("description") or "unknown API error")[:120]
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="", help="legacy shared Worker base URL")
    parser.add_argument("--telegram-url", default="", help="Telegram Worker base URL")
    parser.add_argument("--bale-url", default="", help="Bale Worker base URL")
    args = parser.parse_args(argv)

    values = _read_env_file(ROOT / ".env")
    secret = values.get("WEBHOOK_SECRET", "").strip()
    if not secret:
        print("WEBHOOK_SECRET missing — refusing to register an open webhook", file=sys.stderr)
        return 2
    legacy = (args.url or values.get("WORKER_URL", "")).strip().rstrip("/")
    urls = {
        "telegram": (args.telegram_url or values.get("TELEGRAM_WORKER_URL", "") or legacy).strip().rstrip("/"),
        "bale": (args.bale_url or values.get("BALE_WORKER_URL", "") or legacy).strip().rstrip("/"),
    }
    proxy = values.get("TELEGRAM_PROXY", "").strip()

    ok = True
    for name in ("bale", "telegram"):
        base = urls[name]
        if not base.startswith("https://"):
            print(f"{name}: skipped (no HTTPS Worker URL)", file=sys.stderr)
            ok = False
            continue
        token = values.get("BALE_TOKEN" if name == "bale" else "TELEGRAM_TOKEN", "").strip()
        if not token:
            print(f"{name}: skipped (no token)")
            continue
        dedicated = bool(values.get(f"{name.upper()}_WORKER_URL") or args.__dict__.get(f"{name}_url"))
        route = "/webhook" if dedicated or args.url else f"/webhook/{name}"
        payload = {"url": f"{base}{route}"}
        if name == "bale":
            # Bale has no secret_token parameter; the secret rides in the URL.
            payload["url"] += f"?secret={secret}"
            good, detail = call_direct(APIS[name], token, "setWebhook", payload)
            if not good:
                good, detail = call_direct(APIS[name], token, "setWebhook", payload)
        else:
            payload["secret_token"] = secret
            payload["allowed_updates"] = ["message", "edited_message", "callback_query", "inline_query"]
            good, detail = call_telegram(token, "setWebhook", payload, proxy)
            if not good and proxy:
                good, detail = call_telegram(token, "setWebhook", payload, "")
        print(f"{name}: webhook {'ok' if good else 'failed — ' + detail}")
        ok = ok and good

        if name == "telegram" and good:
            menu = {"commands": [{"command": c, "description": d} for c, d in COMMANDS]}
            for lang in ("", "fa"):
                p = dict(menu)
                if lang:
                    p["language_code"] = lang
                good_m, _ = call_telegram(token, "setMyCommands", p, proxy)
                ok = ok and good_m
            print(f"telegram: command menu {'ok' if ok else 'partial'}")
        if name == "bale" and good:
            menu = {"commands": [{"command": c, "description": d} for c, d in COMMANDS]}
            good_m, detail_m = call_direct(APIS[name], token, "setMyCommands", menu)
            ok = ok and good_m
            print(f"bale: command menu {'ok' if good_m else 'failed — ' + detail_m}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
