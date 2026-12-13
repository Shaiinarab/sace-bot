"""Event store (JSON file) + upcoming/reminder selection and Persian formatting."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .clock import TEHRAN, fa_number, format_clock, format_jalali, parse_local

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    id: str
    title: str
    date: str  # ISO Gregorian, YYYY-MM-DD
    time: str = "00:00"  # Tehran local time
    kind: str = "رویداد"
    location: str = ""
    url: str = ""
    description: str = ""
    end: str = ""  # optional "HH:MM" Tehran time; default duration applies when blank
    # Track is what a student subscribes to. Falling back to `kind` means every
    # existing event file keeps working without being rewritten.
    track: str = ""
    # `status` mirrors the association calendar's vocabulary. "confirmed" means a
    # real date is set; anything else is a proposal and must not be announced as
    # a certainty.
    status: str = "confirmed"
    # The UID this event already has in another calendar feed (e.g. one served by
    # sace-api). Preserving it means a student subscribed to both feeds sees one
    # entry that updates, not two entries for the same milestone.
    uid: str = ""
    # A deadline or a release concerns a whole day and has no start clock time.
    # `ical.vevent` writes a DATE instead of a timestamp for these, so it does not
    # land in a student's calendar as a 90-minute meeting at midnight.
    all_day: bool = False

    @property
    def topic(self) -> str:
        """The subscription key for this event."""
        return (self.track or self.kind or "رویداد").strip()

    def start(self) -> datetime:
        return parse_local(self.date, self.time)

    @property
    def key(self) -> str:
        return f"{self.id}:{self.date}:{self.time}"


def load_events(path: Path) -> list[Event]:
    """Load events from JSON. Malformed records are skipped, not fatal."""
    if not path.exists():
        log.warning("events file not found: %s", path)
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.error("cannot read events file %s: %s", path, type(exc).__name__)
        return []
    records = payload.get("events", payload) if isinstance(payload, dict) else payload
    if not isinstance(records, list):
        log.error("events file must contain a list")
        return []

    events: list[Event] = []
    seen: set[str] = set()
    for index, item in enumerate(records):
        if not isinstance(item, dict):
            continue
        try:
            event = Event(
                id=str(item.get("id") or f"evt-{index}"),
                title=str(item["title"]),
                date=str(item["date"]),
                time=str(item.get("time") or "00:00"),
                kind=str(item.get("kind") or "رویداد"),
                location=str(item.get("location") or ""),
                url=str(item.get("url") or ""),
                description=str(item.get("description") or ""),
                end=str(item.get("end") or ""),
                track=str(item.get("track") or ""),
                status=str(item.get("status") or "confirmed"),
            )
            event.start()  # validate date/time eagerly
        except (KeyError, ValueError) as exc:
            log.warning("skipping event #%s: %s", index, type(exc).__name__)
            continue
        if event.id in seen:
            log.warning("skipping duplicate event id %s", event.id)
            continue
        seen.add(event.id)
        events.append(event)
    return sorted(events, key=lambda e: e.start())


def upcoming(events: list[Event], *, now: datetime | None = None,
             days: int = 7, limit: int = 20) -> list[Event]:
    now = now or datetime.now(TEHRAN)
    if now.tzinfo is None:
        now = now.replace(tzinfo=TEHRAN)
    end = now + timedelta(days=days)
    return [e for e in events if now <= e.start() <= end][:limit]


def due_reminders(events: list[Event], *, now: datetime | None = None,
                  leads: tuple[int, ...] = (1440, 60),
                  window_minutes: int = 10) -> list[tuple[Event, int]]:
    """Return (event, lead_minutes) whose reminder became due in this tick.

    A time window tolerates a poller that skips a tick. Persist the returned
    keys in state/reminders.json so a message is never sent twice.
    """
    now = now or datetime.now(TEHRAN)
    if now.tzinfo is None:
        now = now.replace(tzinfo=TEHRAN)
    end = now + timedelta(minutes=window_minutes)
    out: list[tuple[Event, int]] = []
    for event in events:
        start = event.start()
        for lead in leads:
            due = start - timedelta(minutes=lead)
            if due <= now < due + timedelta(minutes=window_minutes):
                out.append((event, lead))
    return out


def reminder_key(event: Event, lead: int) -> str:
    return f"{event.key}:{lead}"


def format_event(event: Event, *, detailed: bool = False) -> str:
    start = event.start()
    lines = [
        f"📌 {event.title}",
        f"🗓 {format_jalali(start, with_weekday=True)} — {format_clock(start)}",
    ]
    if event.location:
        lines.append(f"📍 {event.location}")
    if detailed and event.description:
        lines.append(f"📝 {event.description}")
    if event.url:
        lines.append(f"🔗 {event.url}")
    return "\n".join(lines)


def format_digest(events: list[Event], *, days: int = 7) -> str:
    if not events:
        return f"📭 رویدادی در {fa_number(days)} روز آینده ثبت نشده است."
    header = f"📅 تقویم انجمن — رویدادهای {fa_number(days)} روز آینده"
    blocks = [header, ""]
    for event in events:
        blocks.append(format_event(event))
        blocks.append("")
    return "\n".join(blocks).strip()


def format_reminder(event: Event, lead: int) -> str:
    # Keep the wording plain and useful; Persian digits in the countdown.
    if lead >= 1440:
        noun = "فردا"
    elif lead >= 60:
        noun = f"حدود {fa_number(lead // 60)} ساعت قبل"
    else:
        noun = f"حدود {fa_number(lead)} دقیقه قبل"
    return f"⏰ یادآوری ({noun})\n\n{format_event(event, detailed=True)}"
