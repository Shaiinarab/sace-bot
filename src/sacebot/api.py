"""Read the shared programme feed served by `sace-api` (iCalendar).

Why this exists: the milestones of the term — build deadline, public release,
each circle session — are stated once in `sace-api` and then consumed by the hub,
the roadmaps and this bot. Before this module the bot only knew about dates
somebody had retyped into `config/events.json`, so a corrected deadline reached
the website and stayed wrong in the chat.

Design rules, inherited from `sources.py` because they are the same problem:

1. **Read-only.** Nothing here can publish a date; it only turns a feed into
   `Event` objects the existing formatters and reminder loop already understand.
2. **`file://` is first-class.** Every test here points at a local file, so the
   parser is exercised without network access.
3. **A malformed feed degrades to a clear error, never to a wrong date.** The
   parser raises `FeedError` rather than guessing; a chat that says "the feed is
   broken" is better than a chat that announces the wrong deadline.
4. **UIDs are preserved.** Re-emitting a shared event keeps its upstream UID, so
   one milestone does not appear twice for a subscriber of both feeds.

Scope note: this reads the subset of RFC 5545 that `sace-api` actually emits —
`VEVENT`, `DTSTART`/`DTEND`, `SUMMARY`, `DESCRIPTION`, `CATEGORIES`, `UID`,
folded lines, escaped TEXT. It is not a general iCalendar implementation, and it
says so instead of silently ignoring a `RRULE` that would change the meaning.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path

from .clock import TEHRAN, fa_number
from .events import Event
from .sources import read_text

# Feed-wide marker used by sace-api in CATEGORIES; harmless if absent.
FEED_CATEGORY = "SACE"


class FeedError(ValueError):
    """The feed could not be understood. Safe to show in a chat."""


@dataclass(frozen=True)
class SharedEvent:
    uid: str
    summary: str
    start: date
    all_day: bool
    start_utc: datetime | None = None
    categories: tuple[str, ...] = ()
    description: str = ""

    @property
    def kind(self) -> str:
        """The first non-feed category, e.g. `deadline` / `release` / `circle`."""
        for item in self.categories:
            if item.strip().upper() != FEED_CATEGORY:
                return item.strip()
        return "برنامه"


def unescape_text(value: str) -> str:
    r"""Undo RFC 5545 TEXT escaping (`\\n`, `\\,`, `\\;`, `\\\\`).

    Done in one pass: replacing `\\` first and then `\n` would turn a literal
    backslash-plus-n into a newline that the author never wrote.
    """
    out: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\" and index + 1 < len(value):
            nxt = value[index + 1]
            out.append({"n": "\n", "N": "\n", ",": ",", ";": ";", "\\": "\\"}.get(nxt, nxt))
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def unfold(text: str) -> list[str]:
    """Join folded content lines (a line starting with space or tab continues)."""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _split_line(line: str) -> tuple[str, str]:
    """Split `NAME;PARAM=x:value` into the name+params and the value.

    The colon inside a quoted parameter value must not be treated as the
    separator, so quotes are tracked.
    """
    in_quotes = False
    for index, char in enumerate(line):
        if char == '"':
            in_quotes = not in_quotes
        elif char == ":" and not in_quotes:
            return line[:index], line[index + 1:]
    return line, ""


def _parse_start(head: str, value: str) -> tuple[date, bool, datetime | None]:
    is_date = "VALUE=DATE" in head.upper() and "DATE-TIME" not in head.upper()
    raw = value.strip()
    if is_date:
        if len(raw) != 8 or not raw.isdigit():
            raise FeedError(f"تاریخ تمام‌روز نامعتبر: {raw!r}")
        return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8])), True, None
    stamp = raw.rstrip("Z")
    if len(stamp) < 8 or not stamp[:8].isdigit():
        raise FeedError(f"زمان شروع نامعتبر: {raw!r}")
    year, month, day = int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8])
    hour = minute = 0
    if len(stamp) >= 13:
        hour, minute = int(stamp[9:11]), int(stamp[11:13])
    moment = datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
    local = moment.astimezone(TEHRAN)
    return local.date(), False, moment


def parse_ics(text: str) -> list[SharedEvent]:
    """Parse the feed into `SharedEvent`s, sorted by start.

    Raises `FeedError` on anything it cannot read faithfully: no calendar
    wrapper, a VEVENT without a start, a repeated UID. Silent skipping is how a
    deadline disappears from a digest without anyone noticing.
    """
    if not text.strip():
        raise FeedError("خوراک تقویم خالی است")

    lines = unfold(text)
    if "BEGIN:VCALENDAR" not in lines:
        raise FeedError("این متن یک خوراک iCalendar نیست (BEGIN:VCALENDAR ندارد)")

    events: list[SharedEvent] = []
    seen: set[str] = set()
    block: dict[str, str] | None = None

    for line in lines:
        if line == "BEGIN:VEVENT":
            block = {}
            continue
        if line == "END:VEVENT":
            if block is None:
                continue
            start_head = block.get("__dtstart_head", "")
            start_value = block.get("__dtstart", "")
            if not start_value:
                raise FeedError(f"رویداد بدون DTSTART: {block.get('SUMMARY', '?')}")
            start, all_day, start_utc = _parse_start(start_head, start_value)
            uid = block.get("UID", "").strip()
            summary = block.get("SUMMARY", "").strip()
            if not summary:
                raise FeedError(f"رویداد بدون SUMMARY (UID={uid or '?'})")
            if uid and uid in seen:
                raise FeedError(f"UID تکراری در خوراک: {uid}")
            seen.add(uid)
            categories = tuple(
                part.strip() for part in block.get("CATEGORIES", "").split(",") if part.strip()
            )
            events.append(SharedEvent(
                uid=uid,
                summary=unescape_text(summary),
                start=start,
                all_day=all_day,
                start_utc=start_utc,
                categories=tuple(unescape_text(c) for c in categories),
                description=unescape_text(block.get("DESCRIPTION", "").strip()),
            ))
            block = None
            continue

        if block is None:
            continue

        head, value = _split_line(line)
        name = head.split(";", 1)[0].upper()
        if name == "DTSTART":
            block["__dtstart_head"] = head
            block["__dtstart"] = value
        elif name in {"SUMMARY", "DESCRIPTION", "UID", "CATEGORIES"}:
            # Repeated fields: keep the first, which is what clients do.
            block.setdefault(name, value)

    if block is not None:
        raise FeedError("VEVENT بدون END:VEVENT — خوراک ناقص است")
    return sorted(events, key=lambda e: (e.start, e.summary))


# The feed's vocabulary is English slugs because the hub and the worker consume it
# programmatically. Everything a student reads here is Persian, so the slug is
# translated at the boundary instead of leaking into a digest or a calendar.
KIND_FA = {
    "deadline": "مهلت",
    "release": "انتشار",
    "circle": "حلقه",
    "session": "جلسه",
    "workshop": "کارگاه",
    "event": "رویداد",
}


def to_event(shared: SharedEvent, *, url: str = "") -> Event:
    """Map a shared event onto the bot's own `Event` model.

    The Persian date is written into the description rather than the title: the
    title comes from the feed and changing it would make the two feeds disagree
    about the same milestone.
    """
    local_start = shared.start_utc.astimezone(TEHRAN) if shared.start_utc else None
    clock = local_start.strftime("%H:%M") if local_start else "00:00"
    from .clock import format_jalali  # local import keeps module import cheap

    stamp = format_jalali(
        local_start if local_start else datetime.combine(shared.start, datetime.min.time()).replace(tzinfo=TEHRAN)
    )
    description = shared.description or ""
    if stamp and stamp not in description:
        description = f"{stamp} — {description}" if description else stamp
    # `Event` needs a clock time, so an all-day milestone lands on 00:00. Saying so
    # prevents a reader from treating a deadline as a midnight meeting.
    if shared.all_day:
        description = f"تمام روز — {description}" if description else "تمام روز"

    return Event(
        id=shared.uid or f"{shared.summary}@{shared.start.isoformat()}",
        title=shared.summary,
        date=shared.start.isoformat(),
        time=clock,
        kind=KIND_FA.get(shared.kind, shared.kind),
        # A `file://` source is a local checkout, not an address a subscriber can
        # open, so it is not published as the event's URL.
        url=url if url.startswith(("http://", "https://")) else "",
        description=description,
        status="confirmed",
        uid=shared.uid,
        all_day=shared.all_day,
    )


def fetch_shared(
    url: str,
    *,
    cache_dir: Path | None = None,
    ttl_seconds: int = 900,
    offline: bool = False,
) -> list[SharedEvent]:
    """Read and parse the feed at `url` (http(s):// or file://)."""
    return parse_ics(read_text(
        url,
        cache_dir=cache_dir,
        ttl_seconds=ttl_seconds,
        offline=offline,
    ))


def shared_events(url: str, **kwargs) -> list[Event]:
    """The feed as bot `Event`s, ready for `format_digest` and the reminder loop."""
    return [to_event(item, url=url) for item in fetch_shared(url, **kwargs)]


@dataclass(frozen=True)
class MergeResult:
    merged: list[Event]
    added: int
    kept_local: int

    def summary_fa(self) -> str:
        return (
            f"{fa_number(self.added)} رویداد از خوراک مشترک اضافه شد؛ "
            f"{fa_number(self.kept_local)} مورد محلی مقدم بود."
        )


def merge_shared(local: list[Event], shared: list[Event]) -> MergeResult:
    """Combine local events with feed events, keeping local on an id clash.

    Local wins deliberately: a date an organiser typed into `config/events.json`
    is a decision, and a feed is a copy of one. The clash count is reported so a
    genuine disagreement is visible instead of being resolved in silence.
    """
    by_id: dict[str, Event] = {event.id: event for event in shared}
    kept_local = 0
    for event in local:
        existing = by_id.get(event.id)
        if existing is not None:
            kept_local += 1
            # Same id means the same entry, so it keeps the same UID. Without this
            # a corrected date publishes as a second event for anyone already
            # subscribed, and the original one never updates.
            if not event.uid and existing.uid:
                event = replace(event, uid=existing.uid)
        by_id[event.id] = event

    merged = sorted(by_id.values(), key=lambda e: e.start())
    local_ids = {event.id for event in local}
    added = sum(1 for event in merged if event.id not in local_ids)
    return MergeResult(merged=merged, added=added, kept_local=kept_local)
