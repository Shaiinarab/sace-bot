"""RFC 5545 (iCalendar) export — subscribe-once calendar for the association.

Why this exists: a bot message is seen once and scrolled past. An ICS feed is
subscribed once and then lives inside the student's own calendar, where the
reminder actually fires. It also needs no account, no API key and no service,
which is the same constraint the rest of this project works under.

Design decisions that matter:

* Times are emitted in **UTC** (`DTSTART:...Z`), not with a `TZID=`. A
  `TZID` reference is only valid if the file also carries a matching
  `VTIMEZONE` block, and a wrong block makes the whole feed silently wrong.
  UTC with a trailing `Z` is unambiguous and every client accepts it.
* Lines are folded at **75 octets**, not 75 characters. Persian text is UTF-8,
  so most characters are 2 bytes; folding per character produces lines that
  violate the spec and get rejected by stricter parsers (Google, Apple).
* Every `VEVENT` carries a `VALARM`, so the reminder comes from the phone's
  calendar rather than from a process that has to be running.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha1

from .clock import TEHRAN
from .events import Event

PRODID = "-//SACE//sace-bot//FA"
CAL_NAME = "تقویم انجمن علمی مهندسی کامپیوتر"
DEFAULT_DURATION_MINUTES = 90
LINE_OCTETS = 75

# Reminders written into each event, in minutes before the start. These fire from
# the *client's* calendar app, so they work even when this bot is switched off.
DEFAULT_ALARMS = (1440, 60)


def escape_text(value: str) -> str:
    r"""Escape a TEXT value: backslash, semicolon, comma and newlines.

    Order matters — the backslash must be escaped first, otherwise the escapes
    inserted for the other characters get escaped again.
    """
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def fold_line(line: str) -> str:
    """Fold a content line at 75 octets, never splitting a codepoint.

    The first physical line may hold 75 octets; each continuation line holds 74
    plus its mandatory leading space.
    """
    if len(line.encode("utf-8")) <= LINE_OCTETS:
        return line

    chunks: list[str] = []
    current: list[str] = []
    size = 0
    limit = LINE_OCTETS
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > limit:
            chunks.append("".join(current))
            current = [char]
            size = width
            limit = LINE_OCTETS - 1  # room for the leading space
        else:
            current.append(char)
            size += width
    if current:
        chunks.append("".join(current))
    return "\r\n ".join(chunks)


def _utc_stamp(value: datetime) -> str:
    """`YYYYMMDDTHHMMSSZ` in UTC. Naive values are treated as Tehran time."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=TEHRAN)
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _uid(event: Event) -> str:
    """A stable UID, so re-importing updates an event instead of duplicating it.

    Built from the id, not from the date: moving a workshop should move the
    entry on the calendar, not create a second one. An event that arrived from
    another feed keeps that feed's UID — otherwise subscribing to both feeds
    shows the same milestone twice under two identities.
    """
    if event.uid:
        return event.uid
    digest = sha1(event.id.encode("utf-8")).hexdigest()[:16]
    return f"{digest}@sace-bot"


def event_duration(event: Event) -> timedelta:
    """End time from an optional `end` ("HH:MM") field, else a sane default."""
    end_time = getattr(event, "end", "") or ""
    if end_time:
        try:
            hh, mm = (int(part) for part in end_time.split(":")[:2])
            end = event.start().replace(hour=hh, minute=mm, second=0, microsecond=0)
            if end > event.start():
                return end - event.start()
        except (ValueError, TypeError):
            pass
    return timedelta(minutes=DEFAULT_DURATION_MINUTES)


def _description(event: Event) -> str:
    parts = [event.description] if event.description else []
    parts.append(f"نوع: {event.kind}")
    if event.location:
        parts.append(f"مکان: {event.location}")
    if event.url:
        parts.append(event.url)
    return "\n".join(parts)


def vevent(event: Event, *, alarms: tuple[int, ...] = DEFAULT_ALARMS,
           stamp: datetime | None = None) -> list[str]:
    """The lines of one VEVENT, unfolded.

    `DTSTAMP` defaults to the event's own start, not to "now". A stamp taken from
    the wall clock makes the generated file differ on every run, which turns
    `sacebot check` into a check that always fails — and a check that always fails
    is a check nobody reads.
    """
    start = event.start()
    if event.all_day:
        # A deadline is a day, not a meeting: a DATE value renders as an all-day
        # entry in every client, where a timestamp would book a 90-minute slot at
        # midnight that nobody arranged.
        day = start.date()
        bounds = [
            f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
            f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}",
        ]
    else:
        bounds = [
            f"DTSTART:{_utc_stamp(start)}",
            f"DTEND:{_utc_stamp(start + event_duration(event))}",
        ]
    lines = [
        "BEGIN:VEVENT",
        f"UID:{_uid(event)}",
        f"DTSTAMP:{_utc_stamp(stamp or start)}",
        *bounds,
        f"SUMMARY:{escape_text(event.title)}",
        f"CATEGORIES:{escape_text(event.kind)}",
        f"DESCRIPTION:{escape_text(_description(event))}",
    ]
    if event.location:
        lines.append(f"LOCATION:{escape_text(event.location)}")
    if event.url:
        lines.append(f"URL:{event.url}")
    lines.append("TRANSP:OPAQUE")
    for lead in alarms:
        lines.extend([
            "BEGIN:VALARM",
            f"TRIGGER:-PT{int(lead)}M",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{escape_text(event.title)}",
            "END:VALARM",
        ])
    lines.append("END:VEVENT")
    return lines


def build_calendar(events: list[Event], *, now: datetime | None = None,
                   alarms: tuple[int, ...] = DEFAULT_ALARMS) -> str:
    """Render a complete VCALENDAR (sorted by start). Deterministic by default."""
    stamp = now
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_text(CAL_NAME)}",
        "X-WR-TIMEZONE:Asia/Tehran",
        "X-PUBLISHED-TTL:PT6H",
    ]
    for event in sorted(events, key=lambda e: e.start()):
        lines.extend(vevent(event, alarms=alarms, stamp=stamp))
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold_line(line) for line in lines) + "\r\n"
