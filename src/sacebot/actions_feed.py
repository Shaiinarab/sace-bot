"""Read GitHub Actions data directly — no local events file.

Until now the bot's only truth was ``config/events.json`` on disk, so a
scheduled CI run could only announce what somebody remembered to commit. This
module gives the bot a second, live source: the GitHub Actions REST API.

Two ways to read from Actions, both stdlib-only (the bot must run in Termux
and on GitHub-hosted runners with nothing installed):

1. **Feed written through Actions** — a workflow in *any* SACE repo can
   ``repository_dispatch`` (or ``workflow_dispatch``) this repo with
   ``event_type="sace-event"`` and a ``client_payload`` shaped like an event.
   The ``actions-feed`` workflow turns that into ``state/actions_feed.json``
   (committed back as a bot commit), and the bot reads the file. No token
   plumbing beyond the existing ``GITHUB_TOKEN``.
2. **Live API read** — ``fetch_runs()`` / ``fetch_workflows()`` query
   ``https://api.github.com/repos/<repo>/actions/runs`` with the same
   ``GITHUB_TOKEN`` the runner already hands to every job. This is what
   ``sacebot actions`` and the ``/status`` bot command use, so an admin can ask
   "did tonight's digest actually run?" from chat instead of opening the web.

Everything here is fail-quiet and read-only: errors are logged, never raised
into the dispatcher, and nothing is ever written back to GitHub.
"""
from __future__ import annotations

import json
import logging
import os
import statistics
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .clock import TEHRAN, format_jalali

log = logging.getLogger(__name__)

API_BASE = "https://api.github.com"
DEFAULT_REPO = "Shaiinarab/sace-bot"
DEFAULT_WORKFLOW = "notify.yml"
FEED_FILENAME = "actions_feed.json"


def github_token() -> str:
    """The Actions-provided token. Empty outside Actions (local Termux)."""
    return os.environ.get("GITHUB_TOKEN", "").strip()


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------
# REST responses, normalised into small dataclasses
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class WorkflowRun:
    id: int
    workflow: str
    name: str
    status: str  # queued | in_progress | completed | waiting | requested | pending
    conclusion: str  # success | failure | cancelled | skipped | "" while running
    event: str  # push | schedule | workflow_dispatch | …
    branch: str
    sha: str
    html_url: str
    created_at: datetime | None
    updated_at: datetime | None

    @property
    def ok(self) -> bool:
        return self.conclusion == "success"

    @property
    def failed(self) -> bool:
        return self.conclusion in {"failure", "timed_out", "startup_failure"}

    def duration_seconds(self) -> float | None:
        if self.created_at and self.updated_at:
            return max(0.0, (self.updated_at - self.created_at).total_seconds())
        return None


def _parse_ts(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_run(payload: dict) -> WorkflowRun | None:
    """One item of ``GET /repos/{owner}/{repo}/actions/runs``."""
    if not isinstance(payload, dict) or "id" not in payload:
        return None
    path = str(payload.get("path") or "")
    return WorkflowRun(
        id=int(payload["id"]),
        workflow=path.rsplit("/", 1)[-1] if path else str(payload.get("name") or ""),
        name=str(payload.get("name") or ""),
        status=str(payload.get("status") or ""),
        conclusion=str(payload.get("conclusion") or ""),
        event=str(payload.get("event") or ""),
        branch=str(payload.get("head_branch") or ""),
        sha=str(payload.get("head_sha") or "")[:7],
        html_url=str(payload.get("html_url") or ""),
        created_at=_parse_ts(payload.get("created_at")),
        updated_at=_parse_ts(payload.get("updated_at")),
    )


def parse_runs(payload: dict) -> list[WorkflowRun]:
    runs = [parse_run(item) for item in payload.get("workflow_runs", [])]
    return [run for run in runs if run is not None]


def _conclusion_label(run: WorkflowRun) -> str:
    if run.status == "completed":
        return {"success": "موفق ✅", "failure": "ناموفق ❌",
                "cancelled": "لغوشده", "timed_out": "تمام‌شدن زمان ❌",
                "startup_failure": "خطای شروع ❌",
                "skipped": "ردشده"}.get(run.conclusion, run.conclusion or "—")
    return f"در حال اجرا ({run.status})"


def _ago(value: datetime | None, *, now: datetime) -> str:
    if value is None:
        return "—"
    seconds = (now - value).total_seconds()
    if seconds < 60:
        return "همین الان"
    if seconds < 3600:
        return f"{int(seconds // 60)} دقیقه پیش"
    if seconds < 86400:
        return f"{int(seconds // 3600)} ساعت پیش"
    return f"{int(seconds // 86400)} روز پیش"


# --------------------------------------------------------------------------
# Live API reads (read-only; GITHUB_TOKEN or unauthenticated for public repos)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ActionsStatus:
    repo: str
    workflow: str
    runs: tuple[WorkflowRun, ...] = ()
    total_count: int = 0
    fetched_at: datetime = field(default_factory=_now_utc)
    source: str = "github-actions-api"
    error: str = ""

    @property
    def latest(self) -> WorkflowRun | None:
        return self.runs[0] if self.runs else None

    @property
    def healthy(self) -> bool:
        return bool(self.latest and self.latest.ok)

    def success_rate(self) -> float | None:
        finished = [r for r in self.runs if r.status == "completed"]
        if not finished:
            return None
        return sum(1 for r in finished if r.ok) / len(finished)

    def median_duration_seconds(self) -> float | None:
        durations = [d for r in self.runs if (d := r.duration_seconds()) is not None]
        return statistics.median(durations) if durations else None


# A transport is (method, url, headers, timeout) -> parsed JSON dict. Tests
# inject a fake so this module never touches the network in the test suite.
Transport = Callable[[str, str, dict[str, str], float], dict[str, Any]]


def _urllib_transport(method: str, url: str, headers: dict[str, str],
                      timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_runs(
    repo: str = DEFAULT_REPO,
    workflow: str = DEFAULT_WORKFLOW,
    *,
    per_page: int = 10,
    token: str | None = None,
    transport: Transport | None = None,
) -> ActionsStatus:
    """Latest runs of one workflow, straight from the Actions REST API.

    Never raises: on any failure the status carries ``error`` and an empty run
    list, so callers (CLI, ``/status``) degrade to an honest message instead of
    a traceback. ``404`` is reported as an error too, not a silent empty list.
    """
    url = f"{API_BASE}/repos/{repo}/actions/workflows/{workflow}/runs?per_page={per_page}"
    return _fetch(
        url, repo=repo, workflow=workflow,
        token=github_token() if token is None else token, transport=transport,
    )


def fetch_repo_runs(
    repo: str = DEFAULT_REPO,
    *,
    per_page: int = 10,
    token: str | None = None,
    transport: Transport | None = None,
) -> ActionsStatus:
    """Latest runs across every workflow in a repo."""
    url = f"{API_BASE}/repos/{repo}/actions/runs?per_page={per_page}"
    return _fetch(
        url, repo=repo, workflow="",
        token=github_token() if token is None else token, transport=transport,
    )


def _fetch(url: str, *, repo: str, workflow: str, token: str,
           transport: Transport | None) -> ActionsStatus:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "sace-bot-actions-feed",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        payload = (transport or _urllib_transport)("GET", url, headers, 15.0)
    except urllib.error.HTTPError as exc:
        detail = f"HTTP {exc.code}"
        if exc.code == 404:
            detail = "HTTP 404 (مخزن یا ورک‌فلو یافت نشد)"
        log.warning("github actions fetch failed for %s: %s", repo, detail)
        return ActionsStatus(repo=repo, workflow=workflow, error=detail)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        log.warning("github actions fetch failed for %s: %s", repo, type(exc).__name__)
        return ActionsStatus(repo=repo, workflow=workflow,
                             error=f"اتصال برقرار نشد ({type(exc).__name__})")
    return ActionsStatus(
        repo=repo,
        workflow=workflow,
        runs=tuple(parse_runs(payload)),
        total_count=int(payload.get("total_count") or 0),
    )


def fetch_workflows(
    repo: str = DEFAULT_REPO,
    *,
    token: str | None = None,
    transport: Transport | None = None,
) -> list[dict[str, Any]]:
    """Workflow definitions (id/name/path/state) — for ``/status`` listings."""
    url = f"{API_BASE}/repos/{repo}/actions/workflows"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "sace-bot-actions-feed",
    }
    effective = github_token() if token is None else token
    if effective:
        headers["Authorization"] = f"Bearer {effective}"
    try:
        payload = (transport or _urllib_transport)("GET", url, headers, 15.0)
    except Exception:  # noqa: BLE001 — listing is best-effort context, never fatal
        return []
    return [w for w in payload.get("workflows", []) if isinstance(w, dict)]


# --------------------------------------------------------------------------
# Human-readable summaries (Persian-first, like the rest of the bot)
# --------------------------------------------------------------------------

def format_status(status: ActionsStatus, *, now: datetime | None = None) -> str:
    """``/status`` reply: is the scheduled digest actually running?"""
    now = now or _now_utc()
    lines = [f"🤖 وضعیت GitHub Actions — {status.repo}"]
    if status.workflow:
        lines.append(f"ورک‌فلو: {status.workflow}")
    if status.error:
        lines.append(f"⚠️ خواندن از Actions ناموفق بود: {status.error}")
        lines.append("ممکن است مخزن خصوصی باشد و GITHUB_TOKEN در دسترس نباشد.")
        return "\n".join(lines)
    if not status.runs:
        lines.append("هنوز اجرایی ثبت نشده است.")
        return "\n".join(lines)

    latest = status.latest
    assert latest is not None
    lines.append(f"آخرین اجرا: {_conclusion_label(latest)}")
    if latest.created_at:
        local = latest.created_at.astimezone(TEHRAN)
        lines.append(
            f"🗓 {format_jalali(local, with_weekday=True)} — {_ago(latest.created_at, now=now)}")
    if latest.event:
        lines.append(f"محرک: {latest.event}")
    rate, median = status.success_rate(), status.median_duration_seconds()
    if rate is not None:
        lines.append(f"نرخ موفقیت ({len([r for r in status.runs if r.status == 'completed'])} "
                     f"اجرای اخیر): {int(round(rate * 100))}٪")
    if median is not None:
        lines.append(f"میانهٔ زمان اجرا: {int(round(median))} ثانیه")
    lines.append("")
    lines.append("اجراهای اخیر:")
    for run in status.runs[:5]:
        lines.append(f"• {_conclusion_label(run)} — {_ago(run.created_at, now=now)}"
                     f"{' · ' + run.workflow if run.workflow else ''}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Feed file: what the actions-feed workflow commits back into this repo
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FeedEvent:
    """One event that arrived *through* GitHub Actions, not from disk edits."""

    id: str
    title: str
    date: str
    time: str = "00:00"
    kind: str = "رویداد"
    location: str = ""
    url: str = ""
    description: str = ""
    source_run_id: int | None = None
    received_at: str = ""

    def as_event_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "title": self.title, "date": self.date, "time": self.time,
            "kind": self.kind, "location": self.location, "url": self.url,
            "description": self.description,
        }


def parse_feed_event(payload: dict) -> FeedEvent | None:
    """Validate one ``repository_dispatch`` client_payload.

    Untrusted input: a dispatch can be fired by anyone with workflow rights, so
    anything missing a title/date (or with a malformed date) is dropped here,
    and the caller still stores it as ``status="proposed"`` — never announced
    as fact until a human confirms it in ``config/events.json``.
    """
    if not isinstance(payload, dict):
        return None
    title = str(payload.get("title") or "").strip()
    date = str(payload.get("date") or "").strip()
    if not title or not date:
        return None
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        return None
    run_id = payload.get("run_id")
    return FeedEvent(
        id=str(payload.get("id") or f"actions-{date}-{title[:24]}").strip()[:80],
        title=title[:200],
        date=date,
        time=str(payload.get("time") or "00:00")[:5],
        kind=str(payload.get("kind") or "رویداد")[:60],
        location=str(payload.get("location") or "")[:200],
        url=str(payload.get("url") or "")[:500],
        description=str(payload.get("description") or "")[:1000],
        source_run_id=int(run_id) if isinstance(run_id, int) else None,
        received_at=str(payload.get("received_at") or ""),
    )


def ingest_payload(payload: dict, feed_path: Path) -> FeedEvent | None:
    """Merge one dispatch payload into the feed file. Returns what was stored.

    De-duplicates by event id (a re-fired dispatch is a no-op), keeps the file
    sorted by date, and caps it so a misfiring workflow cannot grow it forever.
    """
    event = parse_feed_event(payload)
    if event is None:
        log.warning("dropping malformed actions-feed payload: %s",
                    sorted(str(k) for k in payload)[:8] if isinstance(payload, dict) else type(payload).__name__)
        return None
    existing = load_feed(feed_path)
    if any(item.id == event.id for item in existing):
        return event
    existing.append(event)
    existing.sort(key=lambda e: (e.date, e.time, e.id))
    write_feed(existing[-200:], feed_path)
    return event


def load_feed(path: Path) -> list[FeedEvent]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    records = payload.get("events", []) if isinstance(payload, dict) else payload
    if not isinstance(records, list):
        return []
    out = [ev for ev in (parse_feed_event(r) if isinstance(r, dict) else None
                         for r in records) if ev is not None]
    return sorted(out, key=lambda e: (e.date, e.time, e.id))


def write_feed(events: list[FeedEvent], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": _now_utc().isoformat(),
        "events": [e.as_event_dict() | {
            "source_run_id": e.source_run_id, "received_at": e.received_at,
        } for e in events],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def feed_events_as_events(feed: list[FeedEvent]):
    """Feed entries as ``events.Event`` with status="proposed".

    Proposed events surface in ``sacebot doctor`` output labelled as
    proposals; they are never in the canonical store and never auto-published
    to the calendar/wiki bridges. Confirm one by copying it into
    ``config/events.json`` with ``status="confirmed"``.
    """
    from .events import Event

    return [
        Event(
            id=e.id, title=e.title, date=e.date, time=e.time, kind=e.kind,
            location=e.location, url=e.url, description=e.description,
            status="proposed",
        )
        for e in feed
    ]


def feed_path(state_dir: Path) -> Path:
    return state_dir / FEED_FILENAME
