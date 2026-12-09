#!/usr/bin/env python3
"""End-to-end verification of sace-bot's full message loop.

    python3 scripts/verify-live.py                        # offline, no credentials
    python3 scripts/verify-live.py --live                  # real Bale
    python3 scripts/verify-live.py --live --adapter telegram

Offline proves the whole loop without a token: a local fake Bot API receives
what the bot sends, and a real `webhook.Handler` on a real socket receives what
the messenger would POST. So the chain under test is

    update -> HTTP ingress -> secret check -> dispatcher -> adapter -> Bot API

which is every hop that can break in production and none of which the unit
tests reach (they stub the network and call `dispatcher.handle` directly).

`--live` swaps the fake API for the real host and discovers the chat id from
`getUpdates`, so the only thing you supply is the token (`BALE_TOKEN`, or
`TELEGRAM_TOKEN` / `TELEGRAM_BOT_TOKEN` with `--adapter telegram`).

Exit code 0 = every check passed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from sacebot import webhook                            # noqa: E402
from sacebot.config import Settings                    # noqa: E402
from sacebot.dispatcher import Dispatcher              # noqa: E402
from sacebot.events import Event, load_events          # noqa: E402
from sacebot.messaging.bale import BaleAdapter         # noqa: E402
from sacebot.messaging.telegram import TelegramAdapter  # noqa: E402
from sacebot.messaging.base import IncomingMessage, OutgoingMessage  # noqa: E402
from sacebot.messaging.http import ApiError            # noqa: E402
from sacebot.subscribers import Subscriptions          # noqa: E402

OFFLINE_TOKEN = "111111:offline-fake-token"
SECRET = "verify-secret"
ADMIN = "verify-admin-token"

# Live targets. `token_env` accepts several names because hosts disagree: the
# standard is TELEGRAM_TOKEN, but most CI systems export TELEGRAM_BOT_TOKEN.
LIVE_ADAPTERS = {
    "bale": {
        "class": BaleAdapter,
        "host": "tapi.bale.ai",
        "token_envs": ("BALE_TOKEN",),
    },
    "telegram": {
        "class": TelegramAdapter,
        "host": "api.telegram.org",
        "token_envs": ("TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN"),
    },
}

# A proxy env var intercepts 127.0.0.1 on this box; bypass proxies outright.
OPENER = build_opener(ProxyHandler({}))


# ---------------------------------------------------------------------------
# Fake Bale API
# ---------------------------------------------------------------------------

class FakeBale:
    """Stands in for tapi.bale.ai and records every request the bot makes."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail_method: str | None = None
        self.updates: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - stdlib naming
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw or b"{}")
                except json.JSONDecodeError:
                    body = {}
                method = self.path.rsplit("/", 1)[-1]
                outer.calls.append({"method": method, "path": self.path,
                                    "body": body,
                                    "content_type": self.headers.get("content-type", "")})

                if outer.fail_method == method:
                    payload = {"ok": False, "error_code": 401, "description": "Unauthorized"}
                elif method == "getMe":
                    payload = {"ok": True, "result": {"id": 1, "is_bot": True,
                                                      "username": "sace_offline_bot"}}
                elif method == "getUpdates":
                    payload = {"ok": True, "result": outer.updates}
                elif method == "getWebhookInfo":
                    payload = {"ok": True, "result": {"url": ""}}
                else:
                    payload = {"ok": True, "result": {"message_id": len(outer.calls)}}

                data = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def sends(self) -> list[dict]:
        return [c for c in self.calls if c["method"] == "sendMessage"]

    def texts(self) -> list[str]:
        return [str(c["body"].get("text", "")) for c in self.sends()]


# ---------------------------------------------------------------------------
# Real webhook server on a real socket
# ---------------------------------------------------------------------------

class LocalWebhook:
    def __init__(self, settings: Settings, dispatcher: Dispatcher) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), webhook.Handler)
        self.server.settings = settings          # type: ignore[attr-defined]
        self.server.dispatcher = dispatcher      # type: ignore[attr-defined]
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def post(self, path: str, body: dict | None = None, *, secret: str | None = SECRET,
             raw_body: bytes | None = None) -> tuple[int, dict]:
        headers = {"Content-Type": "application/json"}
        if secret is not None:
            headers["X-Bot-Secret"] = secret
        data = raw_body if raw_body is not None else json.dumps(body).encode()
        request = Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                          headers=headers, method="POST")
        try:
            with OPENER.open(request, timeout=15) as response:
                return response.status, _json(response.read())
        except HTTPError as exc:
            return exc.code, _json(exc.read())
        except URLError as exc:
            return 0, {"error": str(exc.reason)}

    def get(self, path: str) -> tuple[int, str]:
        request = Request(f"http://127.0.0.1:{self.port}{path}", method="GET")
        try:
            with OPENER.open(request, timeout=15) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")


def _json(raw: bytes) -> dict:
    try:
        value = json.loads(raw or b"{}")
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        return {}


# ---------------------------------------------------------------------------
# Bale update shapes
# ---------------------------------------------------------------------------

def message_update(update_id: int, chat_id: str, text: str, user_id: int = 7001) -> dict:
    return {"update_id": update_id, "message": {
        "message_id": update_id, "date": int(time.time()),
        "chat": {"id": int(chat_id), "type": "private"}
        if str(chat_id).lstrip("-").isdigit() else {"id": chat_id, "type": "private"},
        "from": {"id": user_id, "is_bot": False, "first_name": "Verify"},
        "text": text}}


def callback_update(update_id: int, chat_id: str, data: str, user_id: int = 7001) -> dict:
    chat = {"id": int(chat_id)} if str(chat_id).lstrip("-").isdigit() else {"id": chat_id}
    return {"update_id": update_id, "callback_query": {
        "id": f"cb{update_id}", "from": {"id": user_id, "first_name": "Verify"},
        "message": {"message_id": update_id, "chat": chat},
        "chat_instance": "1", "data": data}}


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append((name, bool(ok), detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}"
              + (f"  — {detail}" if detail and not ok else ""))
        return bool(ok)

    def ok(self) -> bool:
        return all(ok for _, ok, _ in self.rows)

    def summary(self) -> None:
        passed = sum(1 for _, ok, _ in self.rows if ok)
        print(f"\n{passed}/{len(self.rows)} checks passed")
        if not self.ok():
            print("FAILURES:")
            for name, ok, detail in self.rows:
                if not ok:
                    print(f"  - {name}" + (f": {detail}" if detail else ""))


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------

def build(adapter: BaleAdapter, events: list[Event], state_dir: Path) -> tuple[Settings, Dispatcher]:
    settings = Settings(
        state_dir=state_dir,
        announce_chat_id="announce-channel",
        webhook_secret=SECRET,
        admin_panel_token=ADMIN,
        admin_ids=frozenset({7001}),
    )
    subs = Subscriptions(state_dir / "subscribers.json")
    return settings, Dispatcher([adapter], events, settings, subs)


def offline_checks(report: Report) -> None:
    fake = FakeBale()
    adapter = BaleAdapter(OFFLINE_TOKEN, default_chat_id="announce-channel")
    adapter.url = f"http://127.0.0.1:{fake.port}/bot{OFFLINE_TOKEN}"

    with tempfile.TemporaryDirectory() as tmp:
        events = load_events(Settings().events_path)
        if not events:
            events = [Event(id="v", title="آزمون", date="2027-06-01",
                            time="18:00", kind="کارگاه", track="AI")]
        settings, dispatcher = build(adapter, events, Path(tmp))
        server = LocalWebhook(settings, dispatcher)
        chat = "424242"
        try:
            print("  ingress:")
            status, _ = server.post("/webhook/bale", message_update(1, chat, "/start"),
                                    secret=None)
            report.check("webhook rejects a request with no secret", status == 401,
                         f"got {status}")

            status, _ = server.post("/webhook/bale", message_update(2, chat, "/start"),
                                    secret="wrong")
            report.check("webhook rejects a wrong secret", status == 401, f"got {status}")

            status, _ = server.post("/webhook/bale", raw_body=b"{not json")
            report.check("webhook rejects malformed JSON", status == 400, f"got {status}")

            status, _ = server.post("/webhook/unknown", message_update(3, chat, "/start"))
            report.check("unknown adapter is a 404", status == 404, f"got {status}")

            print("\n  commands (through the real HTTP surface):")
            before = len(fake.sends())
            status, _ = server.post("/webhook/bale", message_update(4, chat, "/subscribe"))
            report.check("/subscribe accepted", status == 200, f"got {status}")
            keyboards = [s for s in fake.sends()[before:]
                         if isinstance(s["body"].get("reply_markup"), dict)]
            report.check("/subscribe replies with a topic keyboard", bool(keyboards),
                         "no inline_keyboard message was sent")

            status, _ = server.post("/webhook/bale", callback_update(5, chat, "sub:AI"))
            report.check("callback accepted", status == 200, f"got {status}")
            sub = dispatcher.subscribers.get("bale", chat)
            report.check("callback registered the AI subscription",
                         sub is not None and "AI" in sub.tracks,
                         f"stored={sub.tracks if sub else None}")

            before = len(fake.sends())
            server.post("/webhook/bale", message_update(6, chat, "/mytracks"))
            report.check("/mytracks lists AI",
                         any("AI" in t for t in fake.texts()[before:]))

            print("\n  scheduled reminder (real dedupe path):")
            target = next((e for e in dispatcher.events if e.topic == "AI"),
                          dispatcher.events[-1])
            fire_at = target.start() - timedelta(minutes=1440)
            before = len(fake.sends())
            fired = dispatcher.run_reminders(now=fire_at)
            report.check("reminder fires when due", fired >= 1, f"fired={fired}")

            sent = fake.sends()[before:]
            chats = {str(s["body"].get("chat_id")) for s in sent}
            report.check("reminder reaches the announce channel",
                         "announce-channel" in chats, f"chats={sorted(chats)}")
            report.check("reminder reaches the subscriber's own chat",
                         chat in chats, f"chats={sorted(chats)}")
            report.check("reminder text carries the event title",
                         any(target.title in str(s["body"].get("text", "")) for s in sent))

            again = dispatcher.run_reminders(now=fire_at)
            report.check("a second tick does not resend (dedupe holds)", again == 0,
                         f"fired again={again}")

            print("\n  unsubscribe:")
            server.post("/webhook/bale", callback_update(7, chat, "unsub:AI"))
            sub = dispatcher.subscribers.get("bale", chat)
            report.check("callback unsubscribes", sub is None or "AI" not in sub.tracks,
                         f"stored={sub.tracks if sub else None}")

            print("\n  public surfaces:")
            status, body = server.get("/calendar.ics")
            report.check("calendar.ics is served", status == 200 and "BEGIN:VCALENDAR" in body,
                         f"status={status}")
            report.check("calendar.ics has one VEVENT per event",
                         body.count("BEGIN:VEVENT") == len(dispatcher.events),
                         f"{body.count('BEGIN:VEVENT')} vs {len(dispatcher.events)}")
            status, body = server.get("/health")
            report.check("/health reports the subscriber count", status == 200
                         and "subscribers" in body, f"status={status}")
            status, _ = server.get("/admin")
            report.check("admin panel is served when a token is set", status == 200,
                         f"got {status}")

            print("\n  wire contract:")
            sends = fake.sends()
            report.check("the bot actually sent messages", len(sends) > 0)
            if sends:
                report.check(
                    "every call is POST /bot<token>/METHOD",
                    all(s["path"].startswith(f"/bot{OFFLINE_TOKEN}/") for s in sends))
                report.check("sendMessage carries chat_id and text",
                             all(s["body"].get("chat_id") and s["body"].get("text")
                                 for s in sends))
                report.check("bodies declare JSON content type",
                             all("application/json" in s["content_type"] for s in sends
                                 if s["body"]))
                buttons = keyboards[0]["body"]["reply_markup"]["inline_keyboard"] \
                    if keyboards else []
                report.check("inline keyboard is rows of {text, callback_data}",
                             bool(buttons) and isinstance(buttons[0], list)
                             and "callback_data" in buttons[0][0])
                report.check("no empty message was sent",
                             all(str(s["body"].get("text", "")).strip() for s in sends))

            print("\n  credential hygiene:")
            fake.fail_method = "sendMessage"
            try:
                BaleAdapter(OFFLINE_TOKEN).send_message(
                    OutgoingMessage(chat_id="1", text="x"))
                report.check("API failure raises ApiError", False, "no exception")
            except ApiError as exc:
                report.check("API failure raises ApiError", True)
                report.check("the error does not leak the token",
                             OFFLINE_TOKEN not in str(exc), str(exc)[:60])
            finally:
                fake.fail_method = None
        finally:
            server.stop()
            fake.stop()


# ---------------------------------------------------------------------------
# Live
# ---------------------------------------------------------------------------

def discover_chat(adapter, report: Report, timeout: int = 60, app: str = "Bale") -> str:
    """Find a chat id from getUpdates, so only the token is required."""
    deadline = time.time() + timeout
    announced = False
    while time.time() < deadline:
        try:
            updates = adapter.get_updates(timeout=5)
        except ApiError as exc:
            report.check("getUpdates readable", False, str(exc))
            return ""
        for message in updates:
            if message.chat_id:
                report.check("chat id discovered from getUpdates", True)
                return message.chat_id
        if not announced:
            print(f"        no chat yet — open the bot in {app} and send /start "
                  f"(waiting {timeout}s)…")
            announced = True
        time.sleep(2)
    report.check("chat id discovered from getUpdates", False,
                 "nothing arrived; send /start to the bot and re-run")
    return ""


def transport_probe(adapter, report: Report) -> None:
    """Prove the API actually reads our request body, without delivering anything.

    Chat id "1" belongs to nobody, so the call must fail. The *kind* of failure is
    the signal: a well-formed POST is rejected with "chat not found", while the
    old GET-with-JSON-body bug made the API reject it for having no chat_id at
    all. That distinction is the regression this check exists to catch.
    """
    try:
        adapter.send_message(OutgoingMessage(chat_id="1", text="sace transport probe"))
    except ApiError as exc:
        detail = str(exc).lower()
        missing = any(marker in detail for marker in (
            "chat_id is empty", "chat id is empty", "chat_id not specified",
            "text is empty", "message text is empty", "query is too old",
        ))
        if missing:
            report.check("sendMessage reaches the API with its parameters", False,
                         f"API saw an incomplete request: {exc}")
        else:
            report.check("sendMessage reaches the API with its parameters", True,
                         "rejected the made-up chat id, as expected")
    except OSError as exc:
        report.check("sendMessage reaches the API with its parameters", False, str(exc))
    else:
        report.check("sendMessage reaches the API with its parameters", False,
                     "the API accepted chat id 1; refusing to treat that as a pass")


def _resolve_token(spec: dict, settings: Settings) -> tuple[str, str]:
    """Return (token, source). Env wins over .env, which is what operators expect."""
    for name in spec["token_envs"]:
        value = os.environ.get(name, "").strip()
        if value:
            return value, name
    stored = {
        "bale": settings.bale_token,
        "telegram": settings.telegram_token,
    }
    token = (stored.get(spec["class"].name) or "").strip()
    if token:
        wanted = " or ".join(spec["token_envs"])
        return token, f"{wanted} (from .env)"
    return "", ""


def live_checks(report: Report, chat_arg: str, adapter_name: str = "bale",
                wait: int = 60) -> None:
    spec = LIVE_ADAPTERS[adapter_name]
    settings = Settings.load()
    token, source = _resolve_token(spec, settings)
    if not token:
        wanted = " or ".join(spec["token_envs"])
        report.check(f"{wanted} is available", False,
                     f"put {wanted}=... in sace-bot/.env")
        return
    print(f"        token source: {source}, host {spec['host']}")
    report.check("token is configured", True, source)

    adapter = spec["class"](token, default_chat_id=settings.announce_chat_id or "",
                            timeout=20)
    try:
        me = adapter.get_me()
    except ApiError as exc:
        report.check("getMe succeeds (the token is valid)", False, str(exc))
        return
    username = me.get("username", "?")
    report.check("getMe succeeds (the token is valid)", True)

    transport_probe(adapter, report)

    chat = chat_arg or discover_chat(adapter, report, timeout=wait,
                                     app=adapter_name.title())
    if not chat:
        return
    print(f"        bot @{username}, chat {chat}")

    with tempfile.TemporaryDirectory() as tmp:
        local = Settings(state_dir=Path(tmp), announce_chat_id=settings.announce_chat_id,
                         webhook_secret=SECRET, admin_panel_token=ADMIN,
                         admin_ids=settings.admin_ids)
        # The live adapter keeps its default chat; the announce channel is a real
        # chat here, so a subscriber and the channel can be the same id safely.
        dispatcher = Dispatcher([adapter], load_events(settings.events_path), local,
                                Subscriptions(Path(tmp) / "subscribers.json"))

        def incoming(text: str = "", callback_data: str = "") -> IncomingMessage:
            return IncomingMessage(adapter=adapter_name, chat_id=chat, text=text,
                                   user_id=7001,
                                   callback_id="cb" if callback_data else "",
                                   callback_data=callback_data)

        print("\n  commands (real messages — watch the chat):")
        report.check("/subscribe sent", _try(lambda: dispatcher.handle(incoming("/subscribe"))))
        report.check("sub:AI sent", _try(lambda: dispatcher.handle(incoming(callback_data="sub:AI"))))
        report.check("/mytracks sent", _try(lambda: dispatcher.handle(incoming("/mytracks"))))
        report.check("/ics sent", _try(lambda: dispatcher.handle(incoming("/ics"))))

        print("\n  scheduled reminder:")
        events = dispatcher.events
        if events:
            target = next((e for e in events if e.topic == "AI"), events[-1])
            fired = 0
            try:
                fired = dispatcher.run_reminders(now=target.start() - timedelta(minutes=1440))
            except ApiError as exc:
                print(f"        API error: {exc}")
            report.check("reminder delivered", fired >= 1, f"fired={fired}")
            again = dispatcher.run_reminders(now=target.start() - timedelta(minutes=1440))
            report.check("reminder is not resent", again == 0, f"fired={again}")
        report.check("/stop sent", _try(lambda: dispatcher.handle(incoming("/stop"))))

        print("\n  inbound (needs a public URL, optional):")
        base = settings.webhook_base_url
        if base and settings.webhook_secret:
            try:
                request = Request(f"{base}/webhook/{adapter_name}",
                                  data=json.dumps(message_update(9001, chat, "/help")).encode(),
                                  headers={"Content-Type": "application/json",
                                           "X-Bot-Secret": settings.webhook_secret},
                                  method="POST")
                with OPENER.open(request, timeout=20) as response:
                    report.check("public webhook accepts a real update",
                                 response.status == 200, f"got {response.status}")
            except (HTTPError, URLError) as exc:
                report.check("public webhook accepts a real update", False, str(exc))
        else:
            print("        skipped — set WEBHOOK_BASE_URL + WEBHOOK_SECRET to test ingress")

    print(f"\n  Open the chat with @{username} in {adapter_name.title()}: you should have received the topic"
          "\n  keyboard, a subscription confirmation, /mytracks, the /ics link,"
          "\n  a reminder for the event, and an unsubscribe confirmation.")


def _try(fn) -> bool:
    try:
        fn()
        return True
    except ApiError as exc:
        print(f"        API error: {exc}")
        return False
    except Exception as exc:  # noqa: BLE001 - report, do not explode
        print(f"        {type(exc).__name__}: {exc}")
        return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true",
                        help="use the real Bot API (reads the token from env or .env)")
    parser.add_argument("--adapter", default="bale", choices=sorted(LIVE_ADAPTERS),
                        help="which messenger to verify (default: bale)")
    parser.add_argument("--chat", default="",
                        help="chat id to send to (omitted: discovered from getUpdates)")
    parser.add_argument("--wait", type=int, default=60,
                        help="seconds to wait for a /start before giving up (default: 60)")
    args = parser.parse_args()

    report = Report()
    if args.live:
        target = f"LIVE ({LIVE_ADAPTERS[args.adapter]['host']}, {args.adapter})"
    else:
        target = "OFFLINE (fake Bot API + real webhook)"
    print(f"sace-bot loop verification — {target}")
    print()

    if args.live:
        live_checks(report, args.chat, args.adapter, args.wait)
    else:
        offline_checks(report)

    report.summary()
    return 0 if report.ok() else 1


if __name__ == "__main__":
    sys.exit(main())
