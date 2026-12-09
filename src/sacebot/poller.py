"""Long-polling runtime for Mint / Termux / a simple cloud VM."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from .config import Settings
from .dispatcher import Dispatcher
from .messaging.base import Adapter
from .messaging.http import ApiError
from .state import load_json, save_json

log = logging.getLogger(__name__)


def poll_once(adapters: list[Adapter], dispatcher: Dispatcher, settings: Settings,
              offsets: dict[str, int]) -> None:
    for adapter in adapters:
        if not adapter.supports_updates:
            continue
        try:
            updates = adapter.get_updates(offsets.get(adapter.name), settings.poll_timeout)
        except ApiError as exc:
            log.error("%s getUpdates failed: %s", adapter.name, exc)
            continue
        except Exception as exc:  # noqa: BLE001 - keep the loop alive
            log.error("%s getUpdates crashed: %s", adapter.name, type(exc).__name__)
            continue
        for incoming in updates:
            if incoming.update_id is not None:
                offsets[adapter.name] = max(offsets.get(adapter.name, 0), incoming.update_id + 1)
            try:
                dispatcher.handle(incoming)
            except Exception as exc:  # noqa: BLE001 - one bad update must not stop the bot
                log.exception("%s handler failed: %s", adapter.name, type(exc).__name__)


def run_forever(adapters: list[Adapter], dispatcher: Dispatcher, settings: Settings,
                *, stop: threading.Event | None = None) -> None:
    offsets_path = settings.state_dir / "offsets.json"
    raw = load_json(offsets_path, {})
    offsets = {str(k): int(v) for k, v in raw.items() if str(k).isdigit()} if isinstance(raw, dict) else {}
    stop = stop or threading.Event()
    log.info("polling started (adapters: %s)", ", ".join(a.name for a in adapters))
    try:
        while not stop.is_set():
            poll_once(adapters, dispatcher, settings, offsets)
            try:
                dispatcher.run_reminders()
            except Exception as exc:  # noqa: BLE001
                log.error("reminder tick failed: %s", type(exc).__name__)
            save_json(Path(offsets_path), offsets)
            stop.wait(1)
    finally:
        for adapter in adapters:
            adapter.close()
        log.info("polling stopped")
