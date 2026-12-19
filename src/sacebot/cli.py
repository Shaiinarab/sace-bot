"""Command line entrypoint: poll | once | webhook | doctor | send | setwebhook | export-web | actions."""
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
from pathlib import Path

from . import __version__
from .actions_feed import (DEFAULT_REPO, DEFAULT_WORKFLOW, feed_path,
                           fetch_repo_runs, fetch_runs, fetch_workflows,
                           format_status, load_feed)
from .clock import fa_number, format_clock, format_jalali
from .config import ROOT, Settings
from .dispatcher import Dispatcher
from .events import format_digest, format_event, load_events, upcoming
from .messaging import build_adapters
from .poller import run_forever
from .webhook import run_server

log = logging.getLogger("sacebot")


def context(settings: Settings) -> tuple[list, list, Dispatcher]:
    adapters = build_adapters(settings)
    events = load_events(settings.events_path)
    return adapters, events, Dispatcher(adapters, events, settings)


def _ics_events(settings: Settings, events: list):
    """Events for the published .ics: local records plus the shared programme feed.

    `export-ics` has always done this. `sync` used to render calendar.ics from
    local events only, so running it silently deleted every shared milestone
    from the published feed. Both paths now use the same merge, and a missing
    feed is an error — never publish a calendar that quietly lost events.
    """
    if not settings.sace_api_url:
        return events, ""
    from .api import FeedError, merge_shared, shared_events
    from .sources import SourceError

    try:
        shared = shared_events(
            settings.sace_api_url,
            cache_dir=settings.sources_cache_dir,
            ttl_seconds=settings.sources_ttl_seconds,
            offline=settings.sources_offline,
        )
    except (SourceError, FeedError) as exc:
        raise RuntimeError(str(exc)) from exc
    result = merge_shared(events, shared)
    return result.merged, result.summary_fa()


def _with_shared_ics(bridges: list, merged: list) -> list:
    """Point only the .ics bridge at the merged events; other bridges stay local."""
    for bridge in bridges:
        if bridge.name.endswith("calendar.ics"):
            bridge.render = lambda existing, _events, merged=merged, render=bridge.render: render(existing, merged)
    return bridges


def cmd_poll(args, settings: Settings) -> int:
    adapters, events, dispatcher = context(settings)
    if not adapters:
        print("هیچ adapters فعالی وجود ندارد. .env را بررسی کنید.", file=sys.stderr)
        return 2
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    run_forever(adapters, dispatcher, settings, stop=stop)
    return 0


def cmd_once(args, settings: Settings) -> int:
    adapters, events, dispatcher = context(settings)
    digest = format_digest(upcoming(events, days=settings.digest_days), days=settings.digest_days)
    sent = dispatcher.broadcast(digest)
    reminders = dispatcher.run_reminders()
    print(f"digest sent to {sent} channel(s); {reminders} reminder(s) fired")
    return 0


def cmd_send(args, settings: Settings) -> int:
    _adapters, _events, dispatcher = context(settings)
    sent = dispatcher.broadcast(args.text)
    print(f"sent to {sent} channel(s)")
    return 0


def cmd_webhook(args, settings: Settings) -> int:
    if not settings.webhook_secret:
        print("WEBHOOK_SECRET must be set — refusing to start an open webhook.", file=sys.stderr)
        return 2
    _adapters, _events, dispatcher = context(settings)
    run_server(settings, dispatcher, host=args.host, port=args.port)
    return 0


def cmd_doctor(args, settings: Settings) -> int:
    enabled = ", ".join(settings.adapters) or "-"
    missing = settings.missing_credentials()
    print(f"sace-bot {__version__}")
    print(f"  adapters configured : {enabled}")
    print(f"  missing credentials : {', '.join(missing) if missing else 'none'}")
    print(f"  events file         : {settings.events_path} "
          f"({'ok' if settings.events_path.exists() else 'MISSING'})")
    events = load_events(settings.events_path)
    print(f"  events loaded       : {len(events)}")
    feed = load_feed(feed_path(settings.state_dir))
    print(f"  actions-feed proposed: {len(feed)} (unconfirmed, not announced)")
    for proposed in feed[:3]:
        print(f"    - {proposed.date} {proposed.title}")
    for event in upcoming(events, days=60, limit=3):
        start = event.start()
        print(f"    - {format_jalali(start)} {format_clock(start)} — {event.title}")
    print(f"  admin ids           : {fa_number(len(settings.admin_ids))}")
    print(f"  web app url         : {settings.web_app_url or '(not set)'}")
    print(f"  webhook secret      : {'set' if settings.webhook_secret else 'not set'}")
    print(f"  state dir writable  : {'yes' if os.access(settings.state_dir.parent, os.W_OK) else 'no'}")
    if args.network:
        adapters, _, _ = context(settings)
        for adapter in adapters:
            if hasattr(adapter, "get_me"):
                try:
                    me = adapter.get_me()
                    print(f"  {adapter.name} getMe   : @{me.get('username', '?')}")
                except Exception as exc:  # noqa: BLE001
                    print(f"  {adapter.name} getMe   : FAILED ({type(exc).__name__})")
    return 0 if events else 1


def cmd_actions(args, settings: Settings) -> int:
    """Read GitHub Actions status straight from the API (GITHUB_TOKEN if set).

    This is the admin's "did tonight's digest actually run?" answer, from the
    Actions API itself rather than anything committed to this repo.
    """
    repo = getattr(args, "repo", "") or DEFAULT_REPO
    if getattr(args, "all", False):
        status = fetch_repo_runs(repo)
    else:
        status = fetch_runs(repo, getattr(args, "workflow", "") or DEFAULT_WORKFLOW)
    print(format_status(status))
    if not getattr(args, "all", False):
        names = [str(w.get("name") or "") for w in fetch_workflows(repo)]
        if names:
            print(f"workflows in repo: {', '.join(n for n in names if n)}")
    return 0 if not status.error else 1


def cmd_setup_bot(args, settings: Settings) -> int:
    """One-shot bot setup: command menu (+ Telegram Mini App menu button).

    These are bot settings, not messages, so they are registered explicitly
    rather than on every update. Nothing here needs a chat id.
    """
    adapters, _, _ = context(settings)
    telegram = [a for a in adapters if a.name == "telegram"
                and hasattr(a, "set_my_commands")]
    bale = [a for a in adapters if a.name == "bale"
            and hasattr(a, "set_my_commands")]
    if not telegram and not bale:
        print("no Telegram/Bale adapter configured — set ADAPTERS and a bot token",
              file=sys.stderr)
        return 2
    menu_url = getattr(args, "menu_url", "") or settings.web_app_url
    ok = True
    for adapter in telegram:
        try:
            adapter.set_my_commands()
            adapter.set_my_commands("fa")
            adapter.set_chat_menu_button(menu_url)
            if hasattr(adapter, "set_my_settings"):
                adapter.set_my_settings({"supports_inline_queries": True, "can_join_groups": True})
            print(f"{adapter.name}: command menu registered (default + fa)")
            print(f"{adapter.name}: menu button "
                  f"{'set to Mini App' if menu_url else 'reset to commands'}")
        except Exception as exc:  # noqa: BLE001
            print(f"{adapter.name}: failed ({type(exc).__name__})", file=sys.stderr)
            ok = False
    for adapter in bale:
        try:
            adapter.set_my_commands()
            if hasattr(adapter, "set_my_settings"):
                adapter.set_my_settings({
                    "can_join_groups": True,
                    "has_topics_enabled": False,
                    "allows_users_to_create_topics": False,
                })
            print("bale: command menu registered")
        except Exception as exc:  # noqa: BLE001
            print(f"{adapter.name}: failed ({type(exc).__name__})", file=sys.stderr)
            ok = False
    return 0 if ok else 1


def cmd_setwebhook(args, settings: Settings) -> int:
    adapters, _, _ = context(settings)
    if not adapters:
        print("no adapters configured", file=sys.stderr)
        return 2
    ok = True
    for adapter in adapters:
        url = args.url or f"{settings.webhook_base_url}/webhook/{adapter.name}"
        if not url or not url.startswith("https://"):
            print(f"{adapter.name}: need an HTTPS URL (--url or WEBHOOK_BASE_URL)", file=sys.stderr)
            ok = False
            continue
        if adapter.name == "bale" and settings.webhook_secret:
            url = f"{url}?secret={settings.webhook_secret}"
        try:
            adapter.set_webhook(url, settings.webhook_secret)
            print(f"{adapter.name}: webhook registered")
        except Exception as exc:  # noqa: BLE001
            print(f"{adapter.name}: failed ({type(exc).__name__})", file=sys.stderr)
            ok = False
    return 0 if ok else 1


def cmd_export_web(args, settings: Settings) -> int:
    from .webhook import _web_event
    events = load_events(settings.events_path)
    out = getattr(args, "out", None) or (ROOT / "web" / "events.json")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"events": [_web_event(e) for e in events]},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"wrote {len(events)} events to {out}")
    return 0


def cmd_export_ics(args, settings: Settings) -> int:
    """Write the subscribable calendar, folding in the shared programme feed.

    `config/events.json` is where an organiser types a date; `sace-api` is where the
    same milestones are enforced for the hub and the roadmaps. The published .ics
    carries both and local records win an id clash, so a subscriber never gets a
    feed that contradicts the website.

    The feed is read *before* anything is written on purpose. If it cannot be read
    the command fails and the previous file stays published: a calendar a few hours
    stale beats one that is silently missing its deadlines.
    """
    from .ical import build_calendar

    events = load_events(settings.events_path)
    url = getattr(args, "url", "") or settings.sace_api_url
    if url:
        from .api import FeedError, merge_shared, shared_events
        from .sources import SourceError

        try:
            shared = shared_events(
                url,
                cache_dir=settings.sources_cache_dir,
                ttl_seconds=settings.sources_ttl_seconds,
                offline=settings.sources_offline,
            )
        except (SourceError, FeedError) as exc:
            print(
                "cannot read the shared feed; leaving the previous calendar alone: "
                f"{exc}",
                file=sys.stderr,
            )
            return 1
        result = merge_shared(events, shared)
        events = result.merged
        print(result.summary_fa())

    out = Path(getattr(args, "out", None) or (ROOT / "web" / "calendar.ics"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(build_calendar(events).encode("utf-8"))
    print(f"wrote {len(events)} events to {out}")
    return 0


def _bridges(settings: Settings, calendar: str = ""):
    from . import sync
    events = load_events(settings.events_path)
    return sync, events, sync.build_bridges(ROOT, events, Path(calendar) if calendar else None)


def _offenders(sync, events, bridges) -> list[tuple]:
    """Events that violate the association's own blackout policy."""
    for bridge in bridges:
        if bridge.name.endswith("calendar.json") and bridge.path.exists():
            windows = sync.blackout_windows(bridge.path.read_text(encoding="utf-8"))
            if windows:
                return sync.events_in_blackout(events, windows)
    return []


def cmd_sync(args, settings: Settings) -> int:
    """Regenerate every derived artifact from config/events.json."""
    sync, events, bridges = _bridges(settings, getattr(args, "calendar", ""))
    try:
        merged, summary = _ics_events(settings, events)
    except RuntimeError as exc:
        print(f"cannot read the shared feed; refusing to publish a calendar without it: {exc}",
              file=sys.stderr)
        return 1
    _with_shared_ics(bridges, merged)
    if summary:
        print(summary)
    offenders = _offenders(sync, events, bridges)
    if offenders and not getattr(args, "force", False):
        print("refusing to publish events inside a blackout window:", file=sys.stderr)
        for event, window in offenders:
            print(f"  {event.date} {event.id} is inside {window}", file=sys.stderr)
        print("  (--force overrides; the policy lives in SACE-calendar/calendar.json)",
              file=sys.stderr)
        return 1

    for name, status in sync.sync(bridges, events):
        print(f"  {status:8} {name}")
    print(f"synced {len(events)} event(s)")
    return 0


def cmd_check(args, settings: Settings) -> int:
    """Fail when a published artifact has drifted from the canonical file."""
    sync, events, bridges = _bridges(settings, getattr(args, "calendar", ""))
    try:
        merged, _summary = _ics_events(settings, events)
    except RuntimeError as exc:
        print(f"cannot read the shared feed; cannot verify calendar.ics: {exc}",
              file=sys.stderr)
        return 1
    _with_shared_ics(bridges, merged)
    results = sync.check(bridges, events)
    offenders = _offenders(sync, events, bridges)

    bad = 0
    for name, status, detail in results:
        print(f"  {status:8} {name} {detail}")
        if status in ("drift", "missing"):
            bad += 1
    for event, window in offenders:
        print(f"  {'blackout':8} {event.id} ({event.date}) falls inside {window}")
        bad += 1

    if bad:
        print(f"\n{bad} problem(s). Run `sacebot sync` to regenerate, then commit.")
        return 1
    print("\nall artifacts in sync; no event inside a blackout window")
    return 0


def cmd_sources(args, settings: Settings) -> int:
    """Read the hub manifest and the calendar; report problems, publish nothing.

    Deliberately read-only. `sync` writes towards those repos and refuses to ship
    an event inside a blackout window; `sources` is the opposite direction — it is
    how the bot learns what the portal and the calendar currently say, and it must
    never be able to change them.
    """
    from .sources import (SourceError, proposals, read_doc_titles, read_source,
                          schedule_rows, summary, upcoming, verify_calendar,
                          verify_cross, verify_manifest)

    hub_url = getattr(args, "hub", "") or settings.hub_source_url
    calendar_url = getattr(args, "calendar", "") or settings.calendar_source_url
    offline = getattr(args, "offline", False) or settings.sources_offline

    def read(url: str) -> dict:
        return read_source(
            url,
            ttl_seconds=settings.sources_ttl_seconds,
            cache_dir=settings.sources_cache_dir,
            offline=offline,
        )

    try:
        hub = read(hub_url)
        calendar = read(calendar_url)
    except SourceError as exc:
        print(f"source error: {exc}", file=sys.stderr)
        return 2

    problems = (verify_manifest(hub) + verify_calendar(calendar)
                + verify_cross(hub, calendar))
    titles = read_doc_titles(
        hub, hub_url,
        ttl_seconds=settings.sources_ttl_seconds,
        cache_dir=settings.sources_cache_dir,
        offline=offline,
    )
    report = summary(hub, calendar, titles)
    week = getattr(args, "days", 7)
    upcoming_slots = upcoming(calendar, days=week)

    if getattr(args, "json", False):
        payload = dict(report)
        payload["problems"] = problems
        payload["upcoming"] = [p.__dict__ for p in upcoming_slots]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if problems else 0

    print(f"hub      {hub_url}")
    print(f"  files      {report['hub']['files']} (declared {report['hub']['declared_files']})")
    print(f"  programs   {len(report['hub']['programs'])}")
    for program in report["hub"]["programs"]:
        print(f"    - {program['title']:<24} {program['path']}")

    print(f"calendar {calendar_url}")
    print(f"  events           {report['calendar']['events']}")
    print(f"  proposed slots   {report['calendar']['proposed_slots']} (none are scheduled dates)")
    print(f"  schedule rows    {report['calendar']['schedule_rows']}")
    print(f"  updated_at       {report['calendar']['updated_at']}")

    if upcoming_slots:
        print(f"\nپیشنهادهای {week} روز آینده ({len(upcoming_slots)}):")
        for slot in upcoming_slots:
            print(f"  {slot.gregorian} {slot.start_local}  {slot.title}  [{slot.status}]")

    if problems:
        print(f"\n{len(problems)} problem(s):")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("\nsources consistent: manifest self-consistent, every Jalali date matches its Gregorian, no slot inside the blackout")
    return 0


def cmd_programme(args, settings: Settings) -> int:
    """Merge the shared sace-api feed with local events.

    Read-only: it prints what the two sources agree and disagree about. Nothing
    is announced, because a command that both reads and broadcasts cannot be
    safely run to check a feed.
    """
    from .api import FeedError, merge_shared, shared_events
    from .sources import SourceError

    url = getattr(args, "url", "") or settings.sace_api_url
    if not url:
        print("SACE_API_URL تنظیم نشده است (یا --url بدهید).", file=sys.stderr)
        return 2

    offline = getattr(args, "offline", False) or settings.sources_offline
    try:
        shared = shared_events(
            url,
            cache_dir=settings.sources_cache_dir,
            ttl_seconds=settings.sources_ttl_seconds,
            offline=offline,
        )
    except (SourceError, FeedError) as exc:
        print(f"خواندن خوراک مشترک ناموفق بود: {exc}", file=sys.stderr)
        return 1

    result = merge_shared(load_events(settings.events_path), shared)
    print(result.summary_fa())
    for event in result.merged[: getattr(args, "limit", 10)]:
        print()
        print(format_event(event))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sacebot", description="SACE Telegram/Bale bot")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("poll", help="long polling (Mint / Termux)")
    sub.add_parser("once", help="send one digest + due reminders (cron / GitHub Actions)")

    webhook = sub.add_parser("webhook", help="webhook + Mini App HTTP server (cloud)")
    webhook.add_argument("--host", default="0.0.0.0")
    webhook.add_argument("--port", type=int, default=443)

    doctor = sub.add_parser("doctor", help="offline configuration check")
    doctor.add_argument("--network", action="store_true", help="also call getMe on live bots")

    send = sub.add_parser("send", help="broadcast a one-off message")
    send.add_argument("text")

    setwh = sub.add_parser("setwebhook", help="register webhook URLs")
    setwh.add_argument("--url", default="")

    setupbot = sub.add_parser(
        "setup-bot", help="register Telegram command menu + Mini App menu button")
    setupbot.add_argument("--menu-url", default="",
                          help="override WEB_APP_URL for the menu button")

    export = sub.add_parser("export-web", help="write web/events.json for static hosting")
    export.add_argument("--out", default="")

    export_ics = sub.add_parser(
        "export-ics", help="write web/calendar.ics (subscribe-once calendar feed)")
    export_ics.add_argument("--out", default="")
    export_ics.add_argument("--url", default="",
                            help="shared feed URL or file:// path (default: SACE_API_URL)")

    actions = sub.add_parser(
        "actions", help="read GitHub Actions status directly (no local file)")
    actions.add_argument("--repo", default=DEFAULT_REPO)
    actions.add_argument("--workflow", default=DEFAULT_WORKFLOW)
    actions.add_argument("--all", action="store_true",
                         help="latest runs across every workflow in the repo")

    sync_parser = sub.add_parser(
        "sync", help="regenerate every derived artifact from config/events.json")
    sync_parser.add_argument("--calendar", default="",
                             help="path to SACE-calendar/calendar.json")
    sync_parser.add_argument("--force", action="store_true",
                             help="publish even if an event lands in a blackout window")

    check_parser = sub.add_parser(
        "check", help="fail if a published artifact drifted from the canonical file")
    check_parser.add_argument("--calendar", default="",
                              help="path to SACE-calendar/calendar.json")

    sources_parser = sub.add_parser(
        "sources", help="read the hub manifest and the calendar (read-only)")
    sources_parser.add_argument("--hub", default="",
                                help="hub manifest URL or file:// path")
    sources_parser.add_argument("--calendar", default="",
                                help="calendar.json URL or file:// path")
    sources_parser.add_argument("--days", type=int, default=7,
                                help="upcoming window in days (default 7)")
    sources_parser.add_argument("--json", action="store_true",
                                help="machine-readable output")
    sources_parser.add_argument("--offline", action="store_true",
                                help="never touch the network; use the cache only")

    programme_parser = sub.add_parser(
        "programme", help="merge the shared sace-api calendar feed with local events")
    programme_parser.add_argument("--url", default="",
                                  help="feed URL or file:// path (default: SACE_API_URL)")
    programme_parser.add_argument("--limit", type=int, default=10,
                                  help="how many merged events to print (default 10)")
    programme_parser.add_argument("--offline", action="store_true",
                                  help="never touch the network; use the cache only")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = Settings.load()
    return {
        "poll": cmd_poll,
        "once": cmd_once,
        "send": cmd_send,
        "webhook": cmd_webhook,
        "doctor": cmd_doctor,
        "setup-bot": cmd_setup_bot,
        "setwebhook": cmd_setwebhook,
        "export-web": cmd_export_web,
        "export-ics": cmd_export_ics,
        "sync": cmd_sync,
        "check": cmd_check,
        "sources": cmd_sources,
        "programme": cmd_programme,
        "actions": cmd_actions,
    }[args.command](args, settings)
