"""Command handling, shared by polling and webhook transports."""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable

from .actions_feed import ActionsStatus, fetch_runs, format_status
from .clock import fa_number
from .config import Settings
from .events import (Event, due_reminders, format_digest, format_event,
                     format_reminder, reminder_key, upcoming)
from .messaging.base import Adapter, IncomingMessage, OutgoingMessage
from .miniapp import keyboard_button, miniapp_url, parse_web_app_data
from .state import update_json
from .subscribers import WILDCARD, Subscriptions

log = logging.getLogger(__name__)

HELP = """🤖 ربات انجمن علمی مهندسی کامپیوتر

از دکمه‌های زیر استفاده کنید (دستورها: هم کار می‌کنند):
/start — شروع و منوی اصلی
/events — رویدادهای پیش رو
/next — نزدیک‌ترین رویداد
/calendar — تقویم در مینی‌اپ
/ics — اشتراک در تقویم گوشی
/status — وضعیت ربات
/programs — مسیرهای یادگیری درگاه (خوانده‌شده از manifest درگاه)
/subscribe — انتخاب موضوع‌های مورد علاقه
/mytracks — موضوع‌های من
/stop — قطع اشتراک
/help — همین راهنما

برای ادمین: /broadcast <متن>"""

START = """سلام! 👋
من ربات انجمن هستم. رویدادها و یادآورها را در اختیارت می‌گذارم.
برای ادامه یکی از دکمه‌های زیر را بزن."""


class Dispatcher:
    def __init__(self, adapters: Iterable[Adapter], events: list[Event], settings: Settings,
                 subscribers: Subscriptions | None = None,
                 actions_status: Callable[[], ActionsStatus] | None = None):
        self.adapters = list(adapters)
        self.events = events
        self.settings = settings
        # Injectable so tests never touch the network; fetch_runs never raises.
        self.actions_status = actions_status or (lambda: fetch_runs())
        self.subscribers = subscribers or Subscriptions(
            settings.state_dir / "subscribers.json")

    # ---------- outbound helpers ----------

    def _adapter(self, name: str) -> Adapter | None:
        return next((a for a in self.adapters if a.name == name), None)

    def reply(self, incoming: IncomingMessage, text: str,
              inline_keyboard: list[list[dict]] | None = None) -> None:
        adapter = self._adapter(incoming.adapter)
        if not adapter:
            log.warning("no adapter named %s for reply", incoming.adapter)
            return
        adapter.send_message(OutgoingMessage(
            chat_id=incoming.chat_id, text=text, inline_keyboard=inline_keyboard,
        ))

    def broadcast(self, text: str,
                  inline_keyboard: list[list[dict]] | None = None) -> int:
        sent = 0
        for adapter in self.adapters:
            chat_id = getattr(adapter, "default_chat_id", "")
            if not chat_id:
                log.warning("%s: no announce chat configured, skipping", adapter.name)
                continue
            if adapter.send_message(OutgoingMessage(
                chat_id=chat_id, text=text, inline_keyboard=inline_keyboard,
            )):
                sent += 1
        return sent

    # ---------- keyboards ----------

    def _event_keyboard(self, events: list[Event]) -> list[list[dict]]:
        rows = [[{"text": f"📌 {e.title[:40]}", "callback_data": f"ev:{e.id[:40]}"}]
                for e in events[:8]]
        if self.settings.web_app_url:
            rows.append([keyboard_button("📅 باز کردن تقویم", self.settings.web_app_url)])
        return rows

    def _handle_inline(self, incoming: IncomingMessage) -> None:
        """Answer a Telegram inline query with upcoming events.

        Inline mode is the one Bot API feature that reaches students who have
        never opened the bot: they type ``@sace_bot python`` in any chat. The
        result sends a normal message, so no extra button has to be pressed.
        """
        adapter = self._adapter(incoming.adapter)
        if not adapter or not hasattr(adapter, "answer_inline_query"):
            return
        query = incoming.inline_query.strip().casefold()
        events = upcoming(self.events, days=3650, limit=50)
        if query:
            events = [e for e in events if query in " ".join(str(part or "") for part in (
                e.title, e.kind, e.topic, e.location, e.description
            )).casefold()]
        results = [{
            "type": "article",
            "id": f"ev:{e.id[:40]}",
            "title": e.title[:60],
            "description": f"{e.date} · {e.kind or ''}"[:120],
            "input_message_content": {"message_text": format_event(e, detailed=True)},
        } for e in events[:10]]
        if not results:
            results = [{
                "type": "article",
                "id": "empty",
                "title": "هیچ رویدادی یافت نشد",
                "input_message_content": {
                    "message_text": "هیچ رویدادی با این عبارت یافت نشد. "
                                    "فهرست رویدادها را با /events ببینید."
                },
            }]
        adapter.answer_inline_query(incoming.inline_query_id, results)

    # ---------- inbound ----------

    def handle(self, incoming: IncomingMessage) -> None:
        if incoming.is_inline:
            self._handle_inline(incoming)
            return
        if incoming.is_callback:
            self._handle_callback(incoming)
            return
        if incoming.web_app_data:
            self._handle_web_app_data(incoming)
            return

        text = (incoming.text or "").strip()
        if not text:
            return
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        handlers = {
            "/start": self._cmd_start,
            "/help": self._cmd_help,
            "/events": self._cmd_events,
            "/next": self._cmd_next,
            "/calendar": self._cmd_calendar,
            "/ics": self._cmd_ics,
            "/subscribe": self._cmd_subscribe,
            "/unsubscribe": self._cmd_unsubscribe,
            "/mytracks": self._cmd_mytracks,
            "/stop": self._cmd_stop,
            "/ping": self._cmd_ping,
            "/status": self._cmd_status,
            "/programs": self._cmd_programs,
            "/broadcast": self._cmd_broadcast,
        }
        handler = handlers.get(command)
        if handler:
            handler(incoming, text)
        elif text.startswith("/"):
            self.reply(incoming, "دستور نامشخص است. /help را ببینید.")
        else:
            self.reply(incoming, "برای دیدن دستورها /help را بفرستید.")

    def _cmd_programs(self, incoming: IncomingMessage, text: str) -> None:
        """List the hub's learning paths.

        Read from the hub manifest rather than a hardcoded list: a path added to
        the portal should appear here without a bot release, and a path removed
        should stop being advertised. Failures are reported as a plain message —
        a chat command must never surface a traceback.
        """
        from .sources import (SourceError, base_url, programs, read_doc_titles,
                              read_source)

        try:
            manifest = read_source(
                self.settings.hub_source_url,
                ttl_seconds=self.settings.sources_ttl_seconds,
                cache_dir=self.settings.sources_cache_dir,
                offline=self.settings.sources_offline,
            )
        except SourceError as exc:
            self.reply(incoming, f"فهرست مسیرها در دسترس نیست: {exc}")
            return

        # The manifest lives on raw main (Pages 404s), but the links students
        # follow must be the rendered Pages roadmaps. A file:// source has no
        # web base, so offline tests keep printing titles only.
        if self.settings.hub_source_url.startswith(("http://", "https://")):
            base = self.settings.hub_pages_url
        else:
            base = base_url(self.settings.hub_source_url)
        titles = read_doc_titles(
            manifest,
            self.settings.hub_source_url,
            ttl_seconds=self.settings.sources_ttl_seconds,
            cache_dir=self.settings.sources_cache_dir,
            offline=self.settings.sources_offline,
        )
        items = programs(manifest, base, titles)
        if not items:
            self.reply(incoming, "مسیری در درگاه ثبت نشده است.")
            return

        lines = ["مسیرهای یادگیری درگاه:"]
        for program in items:
            lines.append(f"• {program.title} — {program.url}" if program.url
                         else f"• {program.title}")
        self.reply(incoming, "\n".join(lines))

    def _handle_callback(self, incoming: IncomingMessage) -> None:
        adapter = self._adapter(incoming.adapter)
        data = incoming.callback_data
        if adapter:
            adapter.answer_callback(incoming.callback_id, "دریافت شد")
        if data.startswith("ev:"):
            event_id = data[3:]
            event = next((e for e in self.events if e.id == event_id), None)
            text = (format_event(event, detailed=True) if event
                    else "این رویداد یافت نشد.")
            message_id = incoming.callback_message_id
            if event and message_id and adapter and hasattr(adapter, "edit_message_text"):
                # The button lives on an existing message. Editing it keeps the
                # chat readable instead of stacking a new card per tap.
                adapter.edit_message_text(incoming.chat_id, message_id, text)
            else:
                self.reply(incoming, text)
        elif data.startswith("cal:"):
            action = data.split(":", 1)[1]
            handler = getattr(self, f"_cmd_{action}", None)
            if action in {"start", "help", "events", "next", "calendar", "ics",
                          "programs", "status", "subscribe", "unsubscribe", "mytracks"} and handler:
                handler(incoming, "")
            else:
                self.reply(incoming, "درخواست نامشخص.")
        elif data.startswith("sub:"):
            self._apply_subscribe(incoming, data[4:])
        elif data.startswith("unsub:"):
            self._apply_unsubscribe(incoming, data[6:])
        else:
            self.reply(incoming, "درخواست نامشخص.")

    def _handle_web_app_data(self, incoming: IncomingMessage) -> None:
        payload = parse_web_app_data(incoming.web_app_data)
        action = payload.get("action", "hello")
        if action == "events":
            self._cmd_events(incoming, "")
        else:
            name = str(payload.get("name") or "").strip()
            greeting = f"سلام {name} 👋\n" if name else ""
            self.reply(incoming, greeting + "دادههای مینیاپ دریافت شد. از /events استفاده کنید.")

    def _menu_keyboard(self) -> list[list[dict]]:
        keyboard = [
            [{"text": "📅 رویدادهای پیش رو", "callback_data": "cal:events"},
             {"text": "⏭ نزدیک‌ترین رویداد", "callback_data": "cal:next"}],
            [{"text": "🔔 اشتراک موضوع‌ها", "callback_data": "cal:subscribe"},
             {"text": "📋 موضوع‌های من", "callback_data": "cal:mytracks"}],
            [{"text": "🧭 مسیرهای یادگیری", "callback_data": "cal:programs"},
             {"text": "📲 اشتراک تقویم گوشی", "callback_data": "cal:ics"}],
            [{"text": "ℹ️ راهنما", "callback_data": "cal:help"}],
        ]
        if self.settings.web_app_url:
            keyboard[3].append(keyboard_button("🌐 باز کردن تقویم", self.settings.web_app_url))
        return keyboard

    def _cmd_start(self, incoming, _text: str) -> None:
        self.reply(incoming, START, self._menu_keyboard())

    def _cmd_help(self, incoming, _text: str) -> None:
        self.reply(incoming, HELP, self._menu_keyboard())

    def _cmd_events(self, incoming, _text: str) -> None:
        events = upcoming(self.events, days=self.settings.digest_days)
        digest = format_digest(events, days=self.settings.digest_days)
        self.reply(incoming, digest, self._event_keyboard(events))

    def _cmd_next(self, incoming, _text: str) -> None:
        events = upcoming(self.events, days=3650, limit=1)
        if not events:
            self.reply(incoming, "رویداد بعدی ثبت نشده است.")
        else:
            self.reply(incoming, format_event(events[0], detailed=True))

    def _cmd_calendar(self, incoming, _text: str) -> None:
        if self.settings.web_app_url:
            self.reply(incoming, "تقویم ریسپانسیو را باز کنید:",
                       [[keyboard_button("📅 باز کردن تقویم", self.settings.web_app_url)]])
        else:
            self.reply(incoming, "WEB_APP_URL تنظیم نشده است. تقویم روی هاست ثابت قابل استفاده است.")

    def _cmd_ping(self, incoming, _text: str) -> None:
        self.reply(incoming, f"🏓 سالم است — {fa_number(len(self.events))} رویداد بارگذاری شده.")

    def _cmd_status(self, incoming, _text: str) -> None:
        try:
            status = self.actions_status()
        except Exception as exc:  # noqa: BLE001 - fetch_runs never raises; belt and braces
            log.warning("actions status failed: %s", type(exc).__name__)
            self.reply(incoming, "خواندن وضعیت Actions ناموفق بود.")
            return
        self.reply(incoming, format_status(status))

    def _cmd_ics(self, incoming, _text: str) -> None:
        """Hand out the calendar subscription link.

        This is the durable path: a subscription keeps working when the bot is
        offline, so it is worth surfacing next to /events rather than hidden.
        """
        url = self.calendar_feed_url()
        if not url:
            self.reply(incoming,
                       "آدرس فید تقویم تنظیم نشده است. ادمین باید WEBHOOK_BASE_URL "
                       "یا CALENDAR_ICS_URL را تنظیم کند.")
            return
        self.reply(incoming, (
            "📆 اشتراک در تقویم انجمن\n\n"
            f"{url}\n\n"
            "این لینک را یک‌بار در Google Calendar یا تقویم آیفون باز کنید "
            "(Add calendar → From URL). "
            "یادآورها از خود تقویم گوشی می‌آیند، نه از این ربات."
        ))

    # ---------- subscriptions ----------

    def reload_events(self) -> int:
        """Re-read the canonical file after the admin panel changed it."""
        from .events import load_events
        self.events = load_events(self.settings.events_path)
        return len(self.events)

    def topics(self) -> list[str]:
        """Distinct subscription topics, in event order (so it reads chronologically)."""
        seen: list[str] = []
        for event in self.events:
            if event.topic not in seen:
                seen.append(event.topic)
        return seen

    def _cmd_subscribe(self, incoming, text: str) -> None:
        argument = text.strip().split(None, 1)
        if len(argument) == 1:
            choices = self.topics()
            if not choices:
                self.reply(incoming, "هنوز موضوعی برای اشتراک ثبت نشده است.")
                return
            rows = [[{"text": f"🔔 {topic}", "callback_data": f"sub:{topic}"}]
                    for topic in choices[:10]]
            rows.append([{"text": "📣 همه رویدادها", "callback_data": f"sub:{WILDCARD}"}])
            self.reply(incoming,
                       "کدام موضوع‌ها را دنبال می‌کنید؟ (می‌توانید چند تا انتخاب کنید)",
                       rows)
            return
        self._apply_subscribe(incoming, argument[1].strip())

    def _apply_subscribe(self, incoming, topic: str) -> None:
        topic = topic.strip()
        if not topic:
            self.reply(incoming, "موضوع خالی است.")
            return
        known = set(self.topics())
        if topic != WILDCARD and known and topic not in known:
            self.reply(incoming, "این موضوع ثبت نشده است. /subscribe را بزنید.")
            return
        sub = self.subscribers.subscribe(incoming.adapter, incoming.chat_id, topic)
        label = "همه رویدادها" if topic == WILDCARD else topic
        self.reply(incoming,
                   f"✅ افزود شد: {label}\n\nموضوع‌های شما: {', '.join(sub.tracks)}")

    def _cmd_unsubscribe(self, incoming, text: str) -> None:
        parts = text.strip().split(None, 1)
        sub = self.subscribers.get(incoming.adapter, incoming.chat_id)
        if sub is None or not (sub.tracks or sub.events):
            self.reply(incoming, "شما هیچ اشتراکی ندارید.")
            return
        if len(parts) == 1:
            rows = [[{"text": f"✖️ {topic}", "callback_data": f"unsub:{topic}"}]
                    for topic in sub.tracks[:10]]
            self.reply(incoming, "کدام مورد حذف شود؟", rows)
            return
        self._apply_unsubscribe(incoming, parts[1].strip())

    def _apply_unsubscribe(self, incoming, topic: str) -> None:
        sub = self.subscribers.unsubscribe(incoming.adapter, incoming.chat_id, topic)
        remaining = ", ".join(sub.tracks) if sub and sub.tracks else "(هیچ)"
        self.reply(incoming, f"حذف شد: {topic}\n\nباقی‌مانده: {remaining}")

    def _cmd_mytracks(self, incoming, _text: str) -> None:
        sub = self.subscribers.get(incoming.adapter, incoming.chat_id)
        if sub is None or not (sub.tracks or sub.events):
            self.reply(incoming, "هنوز مشترک چیزی نیستید. /subscribe را بزنید.")
            return
        lines = ["🔔 موضوع‌های شما:", ""]
        for topic in sub.tracks:
            label = "همه رویدادها" if topic == WILDCARD else topic
            lines.append(f"• {label}")
        for event_id in sub.events:
            event = next((e for e in self.events if e.id == event_id), None)
            lines.append(f"• رویداد: {event.title if event else event_id}")
        self.reply(incoming, "\n".join(lines))

    def _cmd_stop(self, incoming, _text: str) -> None:
        existed = self.subscribers.remove(incoming.adapter, incoming.chat_id)
        self.reply(incoming,
                   "اشتراک شما حذف شد." if existed else "اشتراکی برای حذف نبود.")

    # ---------- targeted delivery ----------

    def notify_event(self, event: Event, text: str,
                     inline_keyboard: list[list[dict]] | None = None) -> int:
        """Send to the announce channel **and** to every matching subscriber.

        The channel is the megaphone; subscribers are the ones who asked for this
        specific track. Both run, because the channel is how people discover the
        association and subscriptions are how they stay.
        """
        sent = self.broadcast(text, inline_keyboard)
        for sub in self.subscribers.recipients(event.topic, event.id):
            adapter = self._adapter(sub.adapter)
            if adapter is None:
                continue
            if adapter.send_message(OutgoingMessage(
                chat_id=sub.chat_id, text=text, inline_keyboard=inline_keyboard,
            )):
                sent += 1
        return sent

    def calendar_feed_url(self) -> str:
        """Prefer an explicit URL, else derive one from the webhook base."""
        explicit = getattr(self.settings, "calendar_ics_url", "")
        if explicit:
            return explicit
        base = self.settings.webhook_base_url
        return f"{base}/calendar.ics" if base else ""

    def _cmd_broadcast(self, incoming, text: str) -> None:
        if incoming.user_id not in self.settings.admin_ids:
            self.reply(incoming, "فقط ادمینها میتوانند پیام همگانی بفرستند.")
            return
        body = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""
        if not body:
            self.reply(incoming, "متن خالی است. نمونه: /broadcast سلام به همه")
            return
        count = self.broadcast(body)
        self.reply(incoming, f"ارسال به {fa_number(count)} کانال انجام شد.")

    # ---------- scheduled reminders ----------

    def run_reminders(self, now: datetime | None = None) -> int:
        """Send reminders that fell due in this tick; returns how many fired.

        `now` exists so verification can prove a reminder really fires without
        waiting for a real clock to reach it. Production callers omit it.
        """
        state_path = self.settings.state_dir / "reminders.json"
        due = due_reminders(
            self.events,
            now=now,
            leads=self.settings.reminder_minutes,
            window_minutes=self.settings.reminder_window_minutes,
        )
        if not due:
            return 0
        pending = {reminder_key(event, lead): (event, lead) for event, lead in due}
        fresh: list[str] = []

        def mutate(current):
            sent = set(current.get("sent", [])) if isinstance(current, dict) else set()
            fresh.extend(key for key in pending if key not in sent)
            sent.update(fresh)
            return {"sent": sorted(sent)[-2000:]}

        # The lock in update_json covers read -> mutate -> write, so two ticks
        # (cron + poller) cannot both decide to send the same reminder.
        update_json(state_path, {"sent": []}, mutate)
        for key in fresh:
            event, lead = pending[key]
            # Targeted: a student who subscribed to one track is not woken for a
            # workshop they never signed up for.
            self.notify_event(event, format_reminder(event, lead))
        return len(fresh)
