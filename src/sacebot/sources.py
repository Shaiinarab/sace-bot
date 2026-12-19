"""Read the two public documents the bot depends on, without inventing facts.

`sace-hub/manifest.json` says what the portal contains. `sace-calendar/calendar.json`
says what is planned and, more importantly, what is *not* allowed to be planned
(the blackout window). Until now the bot only wrote *towards* those repos
(`sync.py` projects `config/events.json` into the calendar's `schedule` block);
nothing read them back, so `/programs` had no source and a broken calendar would
have surfaced first in a chat.

Design rules, in order of importance:

1. **Fetching never decides policy.** Everything here is read-only. No function
   returns a value that lets the caller publish a date.
2. **A cached copy is better than a failed command.** A TTL cache on disk means a
   flaky network degrades to slightly stale data, not to an exception in a chat.
3. **`file://` is a first-class scheme.** Tests and CI point at a local checkout,
   so the parser and the consistency checks are exercised without network access —
   the same reason the repository keeps its validators offline.
4. **Standard library only.** The bot ships to a Mint box and a Termux phone; a
   new dependency has to earn its place, and `urllib` covers this.

The consistency checks below are the part worth keeping: they compare the hub's
declared file count against its own list, and the calendar's Jalali dates against
a real conversion — not against a string pattern that cannot tell 1405-09-31 from
1405-09-30.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

from .clock import jalali_to_gregorian

DEFAULT_HUB_URL = "https://raw.githubusercontent.com/Shaiinarab/sace-hub/main/manifest.json"
DEFAULT_CALENDAR_URL = "https://raw.githubusercontent.com/Shaiinarab/sace-calendar/main/calendar.json"

USER_AGENT = "sace-bot/0.1 (+https://github.com/Shaiinarab/sace-bot)"
HTTP_TIMEOUT = 10


class SourceError(RuntimeError):
    """A source could not be read. The message is safe to show in a chat."""


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def _cache_path(cache_dir: Path | None, url: str) -> Path | None:
    if cache_dir is None:
        return None
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return cache_dir / f"{digest}.json"


def _parse(text: str, url: str) -> dict[str, Any]:
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SourceError(f"{url}: پاسخ JSON معتبر نیست ({exc.msg})") from exc
    if not isinstance(document, dict):
        raise SourceError(f"{url}: انتظار یک شیء JSON بود، نه {type(document).__name__}")
    return document


def _read_local(path: Path, url: str) -> dict[str, Any]:
    try:
        return _parse(path.read_text(encoding="utf-8"), url)
    except OSError as exc:
        raise SourceError(f"{url}: فایل خوانده نشد ({exc.strerror or exc})") from exc


def _fetch_http(url: str, timeout: int) -> dict[str, Any]:
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        raise SourceError(f"{url}: پاسخ HTTP {exc.code}") from exc
    except URLError as exc:
        raise SourceError(f"{url}: دسترسی به شبکه ممکن نشد ({exc.reason})") from exc
    except (TimeoutError, OSError) as exc:
        raise SourceError(f"{url}: خواندن پاسخ ناموفق بود ({exc})") from exc
    return _parse(body, url)


def read_source(
    url: str,
    *,
    ttl_seconds: int = 900,
    cache_dir: Path | None = None,
    timeout: int = HTTP_TIMEOUT,
    offline: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return the parsed JSON at `url`.

    `http(s)://` is cached on disk for `ttl_seconds`; `file://` and bare paths are
    read directly (no cache — a local checkout is already the fast path, and
    caching it would hide an edit made seconds ago).
    """
    if not url:
        raise SourceError("نشانی منبع تنظیم نشده است")

    parsed = urlparse(url)
    scheme = parsed.scheme.lower()

    if scheme in ("", "file"):
        raw = unquote(parsed.path) if scheme == "file" else url
        return _read_local(Path(raw).expanduser(), url)

    if scheme not in ("http", "https"):
        raise SourceError(f"{url}: طرح پشتیبانی‌نشده {scheme}")

    cache = _cache_path(cache_dir, url)
    moment = now or datetime.now(timezone.utc)

    if cache is not None and cache.exists():
        age = moment.timestamp() - cache.stat().st_mtime
        if age <= ttl_seconds:
            try:
                return _parse(cache.read_text(encoding="utf-8"), str(cache))
            except (OSError, SourceError):
                # A corrupt cache must not become a permanent outage: fall through
                # to the network and overwrite it.
                pass

    if offline:
        raise SourceError(f"{url}: حالت آفلاین و نسخهٔ ذخیره‌شدهٔ تازه‌ای وجود ندارد")

    document = _fetch_http(url, timeout)

    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(".tmp")
            tmp.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, cache)
        except OSError:
            # Caching is an optimisation; failing to write it must not fail the read.
            pass
    return document


def read_text(
    url: str,
    *,
    ttl_seconds: int = 900,
    cache_dir: Path | None = None,
    timeout: int = HTTP_TIMEOUT,
    offline: bool = False,
    now: datetime | None = None,
) -> str:
    """Return the raw text at `url` — the same fetch rules as `read_source`.

    Exists because not every shared document is JSON: the calendar feed the other
    services consume is iCalendar (RFC 5545), and forcing it through `_parse`
    would have produced a SourceError for a perfectly good response. Caching and
    `file://` handling are shared with `read_source` on purpose, so offline mode
    and CI behave identically for both formats.
    """
    if not url:
        raise SourceError("نشانی منبع تنظیم نشده است")

    parsed = urlparse(url)
    scheme = parsed.scheme.lower()

    if scheme in ("", "file"):
        raw = unquote(parsed.path) if scheme == "file" else url
        path = Path(raw).expanduser()
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            raise SourceError(f"{url}: فایل خوانده نشد ({exc.strerror or exc})") from exc

    if scheme not in ("http", "https"):
        raise SourceError(f"{url}: طرح پشتیبانی‌نشده {scheme}")

    cache = None
    if cache_dir is not None:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        cache = cache_dir / f"{digest}.txt"

    moment = now or datetime.now(timezone.utc)
    if cache is not None and cache.exists():
        age = moment.timestamp() - cache.stat().st_mtime
        if age <= ttl_seconds:
            try:
                return cache.read_text(encoding="utf-8")
            except OSError:
                pass

    if offline:
        raise SourceError(f"{url}: حالت آفلاین و نسخهٔ ذخیره‌شدهٔ تازه‌ای وجود ندارد")

    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/calendar"})
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        raise SourceError(f"{url}: پاسخ HTTP {exc.code}") from exc
    except URLError as exc:
        raise SourceError(f"{url}: دسترسی به شبکه ممکن نشد ({exc.reason})") from exc
    except (TimeoutError, OSError) as exc:
        raise SourceError(f"{url}: خواندن پاسخ ناموفق بود ({exc})") from exc

    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(".tmp")
            tmp.write_text(body, encoding="utf-8")
            os.replace(tmp, cache)
        except OSError:
            pass
    return body


def base_url(source_url: str) -> str:
    """The site root a document was served from, for building page links."""
    parsed = urlparse(source_url)
    if parsed.scheme in ("http", "https"):
        path = parsed.path.rsplit("/", 1)[0]
        return f"{parsed.scheme}://{parsed.netloc}{path}".rstrip("/")
    return ""


# ---------------------------------------------------------------------------
# Hub: learning paths
# ---------------------------------------------------------------------------

def _slug_label(slug: str) -> str:
    """Last-resort title when a path document cannot be read. No title map lives here."""
    return " ".join(part.capitalize() for part in slug.split("-") if part)


def heading_title(markdown: str) -> str:
    """First Markdown H1 of a document, or '' when there is none."""
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip().rstrip("#").strip()
    return ""


def _path_entries(manifest: dict[str, Any]) -> list[str]:
    files = manifest.get("files") or []
    return [
        entry for entry in files
        if isinstance(entry, str)
        and entry.startswith("02-workshops/path-") and entry.endswith(".md")
    ]


def _manifest_titles(manifest: dict[str, Any]) -> dict[str, str]:
    """Titles the manifest itself carries, when it carries any."""
    titles: dict[str, str] = {}
    for key in ("programs", "learning_paths"):
        entries = manifest.get(key)
        if not isinstance(entries, list):
            continue
        for item in entries:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or item.get("file") or "").strip()
            title = str(item.get("title") or item.get("name") or "").strip()
            if path and title:
                titles[path] = title
    mapping = manifest.get("program_titles")
    if isinstance(mapping, dict):
        for path, title in mapping.items():
            if path and title:
                titles[str(path)] = str(title)
    return titles


def _doc_url(entry: str, source_url: str) -> str | None:
    """URL/path of a path document relative to the manifest source."""
    parsed = urlparse(source_url)
    if parsed.scheme in ("http", "https"):
        return f"{base_url(source_url)}/{entry}"
    if parsed.scheme == "file":
        return str(Path(unquote(parsed.path)).parent / entry)
    if not parsed.scheme:
        return str(Path(source_url).parent / entry)
    return None


def read_doc_titles(
    manifest: dict[str, Any],
    source_url: str,
    *,
    ttl_seconds: int = 900,
    cache_dir: Path | None = None,
    timeout: int = HTTP_TIMEOUT,
    offline: bool = False,
    now: datetime | None = None,
) -> dict[str, str]:
    """Read each path document from GitHub (or a local checkout) and take its H1.

    The title is content, not a slug convention: no special-case map is kept in
    code. A document that cannot be read is simply absent so the caller falls
    back to the slug label.
    """
    titles: dict[str, str] = {}
    for entry in _path_entries(manifest):
        target = _doc_url(entry, source_url)
        if not target:
            continue
        try:
            markdown = read_text(
                target,
                ttl_seconds=ttl_seconds,
                cache_dir=cache_dir,
                timeout=timeout,
                offline=offline,
                now=now,
            )
        except SourceError:
            continue
        title = heading_title(markdown)
        if title:
            titles[entry] = title
    return titles


@dataclass(frozen=True)
class Program:
    id: str
    title: str
    path: str
    url: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "title": self.title, "path": self.path, "url": self.url}


def programs(manifest: dict[str, Any], hub_base: str = "",
             titles: dict[str, str] | None = None) -> list[Program]:
    """Learning paths, derived from the manifest's own file list.

    The display title comes from `titles` (the path document's H1, read from
    GitHub), then from the manifest itself, then from the slug. Deriving from
    `files` rather than a hand-kept list means a path document that exists but
    was never registered is *visible* (it appears here and the count check below
    flags the manifest) instead of silently missing from the bot.
    """
    supplied = titles or {}
    declared = _manifest_titles(manifest)
    found: list[Program] = []
    for entry in _path_entries(manifest):
        slug = entry[len("02-workshops/path-"):-len(".md")]
        title = supplied.get(entry) or declared.get(entry) or _slug_label(slug)
        found.append(Program(
            id=slug,
            title=title,
            path=entry,
            url=f"{hub_base}/docs/02-workshops/path-{slug}/" if hub_base else "",
        ))
    return sorted(found, key=lambda p: p.title)


# ---------------------------------------------------------------------------
# Calendar: proposals, schedule, blackout
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Proposal:
    event_id: str
    title: str
    jalali: str
    gregorian: str
    start_local: str
    weekday_fa: str = ""
    status: str = "proposed-unconfirmed"


def proposals(calendar: dict[str, Any]) -> list[Proposal]:
    """Every `proposed_slots` entry, flattened. These are NOT scheduled events."""
    out: list[Proposal] = []
    for event in calendar.get("events") or []:
        if not isinstance(event, dict) or event.get("status") == "cancelled":
            continue
        for slot in event.get("proposed_slots") or []:
            if not isinstance(slot, dict):
                continue
            out.append(Proposal(
                event_id=str(event.get("id") or ""),
                title=str(event.get("title") or ""),
                jalali=str(slot.get("jalali") or ""),
                gregorian=str(slot.get("gregorian") or ""),
                start_local=str(slot.get("start_local") or ""),
                weekday_fa=str(slot.get("weekday_fa") or ""),
                status=str(event.get("status") or ""),
            ))
    return sorted(out, key=lambda p: (p.jalali, p.start_local))


def schedule_rows(calendar: dict[str, Any]) -> list[dict[str, Any]]:
    rows = calendar.get("schedule") or []
    return [r for r in rows if isinstance(r, dict)]


def is_blackout(calendar: dict[str, Any], jalali_day: str) -> str:
    """Return the blackout id a Jalali day falls in, or '' when it is free."""
    for period in (calendar.get("policy") or {}).get("blackout_periods") or []:
        if not isinstance(period, dict):
            continue
        start, end = str(period.get("start") or ""), str(period.get("end") or "")
        if start and end and start <= jalali_day <= end:
            return str(period.get("id") or "blackout")
    return ""


def upcoming(calendar: dict[str, Any], days: int = 7,
             today: date | None = None) -> list[Proposal]:
    """Proposals inside the next `days` days, compared in Gregorian.

    Comparing in Gregorian matters: month lengths differ between the two
    calendars, so a Jalali day arithmetic (`day + 7`) is wrong in most months.
    """
    start = today or date.today()
    end = start + timedelta(days=days)
    picked: list[Proposal] = []
    for proposal in proposals(calendar):
        try:
            year, month, day = (int(part) for part in proposal.gregorian.split("-"))
            when = date(year, month, day)
        except ValueError:
            continue
        if start <= when <= end:
            picked.append(proposal)
    return picked


# ---------------------------------------------------------------------------
# Consistency
# ---------------------------------------------------------------------------

def verify_manifest(manifest: dict[str, Any]) -> list[str]:
    """Problems that mean the hub manifest disagrees with itself."""
    problems: list[str] = []
    files = manifest.get("files")
    if not isinstance(files, list):
        return ["manifest.files is missing or not a list"]

    declared = manifest.get("file_count_excluding_manifest")
    if isinstance(declared, int) and declared != len(files):
        problems.append(
            f"manifest declares {declared} files but lists {len(files)}")

    duplicates = {name for name in files if files.count(name) > 1} if len(files) < 500 else set()
    for name in sorted(duplicates):
        problems.append(f"duplicate manifest entry: {name}")

    paths = [f for f in files if isinstance(f, str) and f.startswith("02-workshops/path-")]
    if not paths:
        problems.append("no 02-workshops/path-*.md entries in the manifest")
    return problems


def verify_calendar(calendar: dict[str, Any]) -> list[str]:
    """Problems that mean a date in the calendar is not the date it claims."""
    problems: list[str] = []
    events = calendar.get("events") or []
    ids = [e.get("id") for e in events if isinstance(e, dict)]
    if len(ids) != len(set(ids)):
        problems.append("duplicate event ids")

    periods = (calendar.get("policy") or {}).get("blackout_periods") or []
    if not periods:
        problems.append("policy.blackout_periods is empty — the blackout rule has no home")

    for event in events:
        if not isinstance(event, dict):
            continue
        event_id = str(event.get("id") or "?")
        if event.get("status") == "cancelled":
            # A cancelled event is inert: `proposals()` skips it, so stale slots
            # left behind by a cancellation are not a defect to report.
            continue
        slots = event.get("proposed_slots")
        if not slots:
            continue
        if event.get("date") or event.get("status") == "confirmed":
            problems.append(f"{event_id}: carries proposed slots but is already confirmed")
        if event.get("status") != "proposed-unconfirmed":
            problems.append(f"{event_id}: proposed slots outside proposed-unconfirmed status")
        for slot in slots:
            if not isinstance(slot, dict):
                problems.append(f"{event_id}: proposed slot is not an object")
                continue
            jalali = str(slot.get("jalali") or "")
            gregorian = str(slot.get("gregorian") or "")
            converted = _jalali_to_iso(jalali)
            if converted is None:
                problems.append(f"{event_id}: invalid Jalali slot {jalali!r}")
            elif converted != gregorian:
                problems.append(
                    f"{event_id}: {jalali} is {converted}, not {gregorian}")
            blackout = is_blackout(calendar, jalali)
            if blackout:
                problems.append(f"{event_id}: slot {jalali} falls inside {blackout}")

    for row in schedule_rows(calendar):
        jalali = str(row.get("date_jalali") or "")
        gregorian = str(row.get("date_gregorian") or "")
        if not jalali or not gregorian:
            continue
        converted = _jalali_to_iso(jalali)
        if converted is not None and converted != gregorian:
            problems.append(
                f"schedule {row.get('id')}: {jalali} is {converted}, not {gregorian}")
        blackout = is_blackout(calendar, jalali)
        if blackout:
            problems.append(f"schedule {row.get('id')}: {jalali} falls inside {blackout}")
    return problems


def verify_cross(hub: dict[str, Any], calendar: dict[str, Any]) -> list[str]:
    """Disagreements *between* the two documents, where each is fine alone.

    Scope note: the calendar's `schedule[].track` holds a Persian human label
    (e.g. "مهندسی نرم‌افزار"), not a slug. Comparing it to learning-path ids looked
    like a useful cross-check and produced two false positives on the real data —
    a label is not a key. The check below compares references that are actually
    machine-readable: every document the manifest names in a structured field
    must also appear in its own file list.
    """
    problems: list[str] = []
    files = {f for f in hub.get("files") or [] if isinstance(f, str)}

    refs: list[tuple[str, str]] = []
    for entry in hub.get("communities") or []:
        if isinstance(entry, dict) and entry.get("doc"):
            refs.append(("communities", str(entry["doc"])))
    roadmap = hub.get("four_year_roadmap")
    if isinstance(roadmap, dict):
        for key in ("doc", "sideways"):
            if roadmap.get(key):
                refs.append((f"four_year_roadmap.{key}", str(roadmap[key])))

    for label, doc in refs:
        if doc not in files:
            problems.append(f"{label}: {doc} is not listed in the manifest files")

    if refs and calendar.get("updated_at") is None:
        problems.append("calendar has no updated_at — cannot tell how old it is")
    return problems


def _jalali_to_iso(value: str) -> str | None:
    parts = value.split("-")
    if len(parts) != 3:
        return None
    try:
        jy, jm, jd = (int(p) for p in parts)
    except ValueError:
        return None
    if not (1 <= jm <= 12 and 1 <= jd <= 31):
        return None
    try:
        year, month, day = jalali_to_gregorian(jy, jm, jd)
    except (ValueError, IndexError):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def summary(manifest: dict[str, Any], calendar: dict[str, Any],
            titles: dict[str, str] | None = None) -> dict[str, Any]:
    """A small, JSON-safe report used by both the CLI and the HTTP route."""
    return {
        "hub": {
            "files": len(manifest.get("files") or []),
            "declared_files": manifest.get("file_count_excluding_manifest"),
            "programs": [p.as_dict() for p in programs(manifest, titles=titles)],
        },
        "calendar": {
            "events": len(calendar.get("events") or []),
            "proposed_slots": len(proposals(calendar)),
            "schedule_rows": len(schedule_rows(calendar)),
            "updated_at": calendar.get("updated_at"),
        },
    }
