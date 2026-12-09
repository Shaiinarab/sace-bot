"""Webhook + Mini App server using only the stdlib http.server.

Cloud stage: put this behind HTTPS on port 443 (Bale supports 443 and 88 only).
Local stage: useful with a tunnel for development; polling is simpler on Mint.
"""
from __future__ import annotations

import hmac
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import admin, sync
from .clock import gregorian_to_jalali
from .config import ROOT, Settings
from .dispatcher import Dispatcher
from .events import Event
from .ical import build_calendar
from .miniapp import validate_init_data

log = logging.getLogger(__name__)
MAX_BODY = 1_000_000
CSP = "frame-src 'self' https://*.bale.ai https://web.telegram.org;"
ICAL_TYPE = "text/calendar; charset=utf-8"


class Handler(BaseHTTPRequestHandler):
    server_version = "SaceBot/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def settings(self) -> Settings:
        return self.server.settings  # type: ignore[attr-defined]

    @property
    def dispatcher(self) -> Dispatcher:
        return self.server.dispatcher  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:
        # Never log URLs: a secret may be in the query string.
        log.info("%s %s", self.command, fmt % args)

    def _send(self, code: int, body: str, content_type: str = "application/json; charset=utf-8",
              extra_headers: dict[str, str] | None = None) -> None:
        payload = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        # Intentionally no X-Frame-Options: Bale web Mini Apps run in an iframe.
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, code: int, obj: dict) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _headers(self) -> dict[str, str]:
        return {key.lower(): value for key, value in self.headers.items()}

    def _admin_ok(self) -> bool:
        """Fail closed: no ADMIN_PANEL_TOKEN means the panel is closed, not open."""
        if not admin.token_of(self.settings):
            return False
        cookie = ""
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "sace_admin":
                cookie = value
        return admin.allowed(self.settings, self._headers(), cookie)

    def _authorized(self) -> bool:
        expected = self.settings.webhook_secret
        if not expected:
            log.error("webhook request rejected: WEBHOOK_SECRET is not configured")
            return False
        query = parse_qs(urlsplit(self.path).query)
        supplied = (self.headers.get("X-Bot-Secret")
                    or query.get("secret", [""])[0]
                    or self.headers.get("X-Telegram-Bot-Api-Secret-Token", ""))
        return hmac.compare_digest(supplied, expected)

    def _body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length <= 0 or length > MAX_BODY:
            return None
        try:
            value = json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) else None

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/health":
            self._json(200, {
                "ok": True,
                "adapters": [a.name for a in self.dispatcher.adapters],
                "events": len(self.dispatcher.events),
                "subscribers": self.dispatcher.subscribers.count(),
                "admin_panel": "open" if admin.token_of(self.settings) else "closed",
            })
            return

        if path in ("/admin", "/admin/"):
            if not admin.token_of(self.settings):
                self._json(503, {"ok": False, "error": "admin_panel_disabled",
                                 "hint": "set ADMIN_PANEL_TOKEN to enable"})
                return
            self._send(200, admin.render_page(self.settings), "text/html; charset=utf-8")
            return

        if path == "/admin/api/events":
            if not self._admin_ok():
                self._json(401, {"ok": False, "error": "unauthorized"})
                return
            self._json(200, {"events": admin.list_events(self.settings.events_path)})
            return

        if path == "/admin/api/stats":
            if not self._admin_ok():
                self._json(401, {"ok": False, "error": "unauthorized"})
                return
            events = self.dispatcher.events
            bridges = sync.build_bridges(ROOT, events)
            drift = [r[0] for r in sync.check(bridges, events) if r[1] in ("drift", "missing")]
            self._json(200, {
                "events": len(events),
                "subscribers": self.dispatcher.subscribers.count(),
                "topics": self.dispatcher.subscribers.topics(),
                "feed": "in sync" if not drift else "needs publish: " + ", ".join(drift),
            })
            return
        if path in ("/", "/index.html"):
            page = ROOT / "web" / "index.html"
            if not page.exists():
                self._send(404, "web/index.html not found", "text/plain; charset=utf-8")
                return
            self._send(200, page.read_text(encoding="utf-8"), "text/html; charset=utf-8")
            return
        if path == "/events.json":
            self._json(200, {"events": [_web_event(e) for e in self.dispatcher.events]})
            return
        if path in ("/calendar.ics", "/calendar.ics/"):
            # Public on purpose: the whole point of the feed is that a student can
            # subscribe from Google/Apple Calendar, which cannot send a secret.
            # It exposes only what the events.json endpoint already exposes.
            body = build_calendar(self.dispatcher.events)
            self._send(200, body, ICAL_TYPE, {
                "Content-Disposition": 'inline; filename="sace.ics"',
            })
            return
        self._json(404, {"ok": False})

    def do_DELETE(self) -> None:
        path = urlsplit(self.path).path
        if path.startswith("/admin/api/events/"):
            if not self._admin_ok():
                self._json(401, {"ok": False, "error": "unauthorized"})
                return
            event_id = path.removeprefix("/admin/api/events/").strip("/")
            from urllib.parse import unquote
            removed = admin.delete(self.settings.events_path, unquote(event_id))
            self.dispatcher.reload_events()
            self._json(200 if removed else 404, {"ok": removed})
            return
        self._json(404, {"ok": False})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path

        if path.startswith("/admin/api/"):
            if not self._admin_ok():
                self._json(401, {"ok": False, "error": "unauthorized"})
                return
            self._admin_post(path)
            return
        if path.startswith("/webhook/"):
            if not self._authorized():
                self._json(401, {"ok": False})
                return
            name = path.removeprefix("/webhook/").strip("/")
            adapter = next((a for a in self.dispatcher.adapters if a.name == name), None)
            if adapter is None or not hasattr(adapter, "to_incoming"):
                self._json(404, {"ok": False})
                return
            update = self._body()
            if update is None:
                self._json(400, {"ok": False})
                return
            incoming = adapter.to_incoming(update)  # type: ignore[attr-defined]
            if incoming is None:
                self._json(200, {"ok": True, "ignored": True})
                return
            self.dispatcher.handle(incoming)
            self._json(200, {"ok": True})
            return
        if path == "/miniapp/data":
            # Auth here is the HMAC-signed initData, NOT the webhook secret: a
            # browser cannot hold a server secret. Requiring WEBHOOK_SECRET made
            # this endpoint impossible for its only real caller to use.
            payload = self._body()
            if not payload:
                self._json(400, {"ok": False})
                return
            token = self.settings.bale_token or self.settings.telegram_token
            try:
                data = validate_init_data(str(payload.get("init_data", "")), token)
            except ValueError:
                self._json(401, {"ok": False, "reason": "invalid initData"})
                return
            self._json(200, {"ok": True, "user": data.get("user", "")})
            return
        self._json(404, {"ok": False})

    def _admin_post(self, path: str) -> None:
        # Publishing carries no body — an empty POST is the normal case. Parsing
        # JSON before this branch turned the panel's "publish" button into an
        # invalid_json error.
        if path == "/admin/api/publish":
            events = self.dispatcher.events
            written = [name for name, status in
                       sync.sync(sync.build_bridges(ROOT, events), events)
                       if status == "written"]
            self._json(200, {"ok": True, "written": written})
            return

        payload = self._body()
        if payload is None:
            self._json(400, {"ok": False, "error": "invalid_json"})
            return

        if path == "/admin/api/events":
            try:
                result = admin.upsert(self.settings.events_path, payload)
            except admin.ValidationError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
                return
            self.dispatcher.reload_events()
            self._json(201 if result["created"] else 200,
                       {"ok": True, **result})
            return

        if path == "/admin/api/broadcast":
            text = str(payload.get("text") or "").strip()
            if not text:
                self._json(400, {"ok": False, "error": "متن خالی است"})
                return
            self._json(200, {"ok": True, "sent": self.dispatcher.broadcast(text)})
            return

        self._json(404, {"ok": False})


def _web_event(event: Event) -> dict:
    start = event.start()
    jy, jm, jd = gregorian_to_jalali(start.year, start.month, start.day)
    return {
        "id": event.id, "title": event.title,
        "date": event.date, "time": event.time, "kind": event.kind,
        "track": event.topic, "status": event.status,
        "location": event.location, "url": event.url,
        "description": event.description, "end": event.end,
        "jalali": f"{jd}/{jm}/{jy}",
    }


def run_server(settings: Settings, dispatcher: Dispatcher, *, host: str, port: int) -> None:
    server = ThreadingHTTPServer((host, port), Handler)
    server.settings = settings  # type: ignore[attr-defined]
    server.dispatcher = dispatcher  # type: ignore[attr-defined]
    log.info("webhook server listening on %s:%s", host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
