"""Configuration loaded from environment / .env. No secrets ever live in code."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _as_bool(value: str, default: bool = False) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"} if value else default


def _as_int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_ints(value: str) -> frozenset[int]:
    out = set()
    for part in value.replace(",", " ").split():
        try:
            out.add(int(part))
        except ValueError:
            continue
    return frozenset(out)


def _path(value: str, default: str) -> Path:
    p = Path(value or default).expanduser()
    return p if p.is_absolute() else ROOT / p


@dataclass(frozen=True)
class Settings:
    bale_token: str = ""
    telegram_token: str = ""
    eitaa_token: str = ""
    eitaa_chat_id: str = ""

    adapters: tuple[str, ...] = ("bale",)
    events_path: Path = field(default_factory=lambda: ROOT / "config" / "events.json")
    state_dir: Path = field(default_factory=lambda: ROOT / "state")

    announce_chat_id: str = ""
    web_app_url: str = ""
    webhook_base_url: str = ""
    webhook_secret: str = ""
    # Where the .ics feed is publicly reachable. Falls back to
    # f"{webhook_base_url}/calendar.ics" in the dispatcher when blank.
    calendar_ics_url: str = ""
    # Bearer token for /admin. Empty means the panel is closed (503), not open.
    admin_panel_token: str = ""

    admin_ids: frozenset[int] = frozenset()
    digest_days: int = 7

    # --- sources the bot reads (as opposed to writes) -----------------------
    # Defaults point at the published GitHub Pages documents so a stock install
    # works; both accept file:// paths so CI and tests stay offline.
    hub_source_url: str = "https://raw.githubusercontent.com/Shaiinarab/sace-hub/main/manifest.json"
    # Read the manifest from raw main (Pages 404s), but hand students rendered
    # Pages roadmap links, not raw markdown URLs.
    hub_pages_url: str = "https://shaiinarab.github.io/sace-hub/"
    calendar_source_url: str = "https://raw.githubusercontent.com/Shaiinarab/sace-calendar/main/calendar.json"
    # The shared programme feed served by sace-api (iCalendar). Empty means the
    # feature is off, so a stock install keeps behaving exactly as it did.
    sace_api_url: str = ""
    sources_cache_dir: Path = field(default_factory=lambda: ROOT / "state" / "sources")
    sources_ttl_seconds: int = 900
    sources_offline: bool = False
    reminder_minutes: tuple[int, ...] = (1440, 60)
    reminder_window_minutes: int = 10
    poll_timeout: int = 10
    dry_run: bool = False

    @classmethod
    def load(cls, env_file: str | Path | None = None) -> "Settings":
        file_values = _read_env_file(Path(env_file) if env_file else ROOT / ".env")

        def get(key: str, default: str = "") -> str:
            return os.environ.get(key, file_values.get(key, default))

        adapter_names = tuple(
            a.strip().lower()
            for a in get("ADAPTERS", "bale").split(",")
            if a.strip()
        )
        reminders = tuple(
            _as_int(p, 0)
            for p in get("REMINDER_MINUTES", "1440,60").replace(";", ",").split(",")
            if _as_int(p, 0) > 0
        )
        return cls(
            bale_token=get("BALE_TOKEN"),
            # TELEGRAM_BOT_TOKEN is what most hosts and CI systems actually export;
            # reading only TELEGRAM_TOKEN made a configured bot look unconfigured.
            telegram_token=get("TELEGRAM_TOKEN") or get("TELEGRAM_BOT_TOKEN"),
            eitaa_token=get("EITAA_TOKEN"),
            eitaa_chat_id=get("EITAA_CHAT_ID"),
            adapters=adapter_names or ("bale",),
            events_path=_path(get("EVENTS_PATH"), "config/events.json"),
            state_dir=_path(get("STATE_DIR"), "state"),
            announce_chat_id=get("ANNOUNCE_CHAT_ID").strip(),
            web_app_url=get("WEB_APP_URL").strip(),
            webhook_base_url=get("WEBHOOK_BASE_URL").strip().rstrip("/"),
            webhook_secret=get("WEBHOOK_SECRET"),
            calendar_ics_url=get("CALENDAR_ICS_URL").strip(),
            admin_panel_token=get("ADMIN_PANEL_TOKEN").strip(),
            admin_ids=_as_ints(get("ADMIN_IDS")),
            digest_days=_as_int(get("DIGEST_DAYS"), 7),
            hub_source_url=get("HUB_SOURCE_URL").strip()
            or "https://raw.githubusercontent.com/Shaiinarab/sace-hub/main/manifest.json",
            hub_pages_url=get("HUB_PAGES_URL").strip()
            or "https://shaiinarab.github.io/sace-hub/",
            calendar_source_url=get("CALENDAR_SOURCE_URL").strip()
            or "https://raw.githubusercontent.com/Shaiinarab/sace-calendar/main/calendar.json",
            sace_api_url=get("SACE_API_URL").strip(),
            sources_cache_dir=_path(get("SOURCES_CACHE_DIR"), "state/sources"),
            sources_ttl_seconds=_as_int(get("SOURCES_TTL_SECONDS"), 900),
            sources_offline=_as_bool(get("SOURCES_OFFLINE")),
            reminder_minutes=reminders or (1440, 60),
            reminder_window_minutes=_as_int(get("REMINDER_WINDOW_MINUTES"), 10),
            poll_timeout=_as_int(get("POLL_TIMEOUT"), 10),
            dry_run=_as_bool(get("DRY_RUN")),
        )

    def missing_credentials(self) -> list[str]:
        """Tokens required by the enabled adapters but not configured."""
        required = {
            "bale": ("BALE_TOKEN", self.bale_token),
            "telegram": ("TELEGRAM_TOKEN (or TELEGRAM_BOT_TOKEN)", self.telegram_token),
            "eitaa": ("EITAA_TOKEN", self.eitaa_token),
        }
        missing: list[str] = []
        for name in self.adapters:
            entry = required.get(name)
            if entry and not entry[1]:
                missing.append(entry[0])
        return missing
