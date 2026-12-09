"""Per-student subscriptions.

The announce channel is a megaphone: everyone gets everything or nothing. Students
drop out of that arrangement quickly. A subscription is the difference between
"the association posts things" and "I get the two workshops I actually signed up
for".

Storage is one JSON file, written through the same atomic locked helper the
reminder dedupe uses, so two pollers cannot clobber each other.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .state import update_json

WILDCARD = "*"
MAX_TRACKS = 20


@dataclass
class Subscriber:
    adapter: str
    chat_id: str
    tracks: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    name: str = ""
    joined: str = ""

    @property
    def key(self) -> str:
        return f"{self.adapter}:{self.chat_id}"

    def wants(self, topic: str, event_id: str = "") -> bool:
        """True when this subscriber asked for the given topic or event."""
        if WILDCARD in self.tracks:
            return True
        if event_id and event_id in self.events:
            return True
        return topic in self.tracks


def _parse(raw: object) -> Subscriber | None:
    if not isinstance(raw, dict):
        return None
    adapter = str(raw.get("adapter") or "").strip()
    chat_id = str(raw.get("chat_id") or "").strip()
    if not adapter or not chat_id:
        return None
    tracks = raw.get("tracks")
    events = raw.get("events")
    return Subscriber(
        adapter=adapter,
        chat_id=chat_id,
        tracks=[str(t) for t in tracks] if isinstance(tracks, list) else [],
        events=[str(e) for e in events] if isinstance(events, list) else [],
        name=str(raw.get("name") or ""),
        joined=str(raw.get("joined") or ""),
    )


class Subscriptions:
    """The whole subscriber list, kept in one file.

    Reads go through the in-memory copy; every mutation rewrites the file under a
    lock so a concurrent `once` run and a live poller agree on the result.
    """

    def __init__(self, path: Path):
        self.path = path
        self._items: dict[str, Subscriber] = {}
        self.reload()

    def reload(self) -> None:
        from .state import load_json
        raw = load_json(self.path, {"subscribers": {}})
        records = raw.get("subscribers", {}) if isinstance(raw, dict) else {}
        if isinstance(records, dict):
            pairs = records.values()
        elif isinstance(records, list):
            pairs = records
        else:
            pairs = []
        self._items = {}
        for record in pairs:
            sub = _parse(record)
            if sub:
                self._items[sub.key] = sub

    def _persist(self) -> None:
        payload = {"subscribers": {k: _as_dict(v) for k, v in self._items.items()}}

        def mutate(_current):
            return payload

        update_json(self.path, {"subscribers": {}}, mutate)

    def all(self) -> list[Subscriber]:
        return list(self._items.values())

    def get(self, adapter: str, chat_id: str) -> Subscriber | None:
        return self._items.get(f"{adapter}:{chat_id}")

    def count(self) -> int:
        return len(self._items)

    def topics(self) -> dict[str, int]:
        """Topic -> subscriber count. The wildcard is reported separately."""
        counts: dict[str, int] = {}
        for sub in self._items.values():
            for topic in sub.tracks:
                counts[topic] = counts.get(topic, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))

    def _upsert(self, adapter: str, chat_id: str) -> Subscriber:
        key = f"{adapter}:{chat_id}"
        sub = self._items.get(key)
        if sub is None:
            sub = Subscriber(adapter=adapter, chat_id=str(chat_id),
                             joined=datetime.now().isoformat(timespec="seconds"))
            self._items[key] = sub
        return sub

    def subscribe(self, adapter: str, chat_id: str, topic: str,
                  *, name: str = "") -> Subscriber:
        sub = self._upsert(adapter, chat_id)
        if name and not sub.name:
            sub.name = name
        topic = topic.strip()
        if topic and topic not in sub.tracks and len(sub.tracks) < MAX_TRACKS:
            sub.tracks.append(topic)
        self._persist()
        return sub

    def subscribe_event(self, adapter: str, chat_id: str, event_id: str) -> Subscriber:
        sub = self._upsert(adapter, chat_id)
        event_id = event_id.strip()
        if event_id and event_id not in sub.events:
            sub.events.append(event_id)
        self._persist()
        return sub

    def unsubscribe(self, adapter: str, chat_id: str, topic: str) -> Subscriber | None:
        sub = self._items.get(f"{adapter}:{chat_id}")
        if sub is None:
            return None
        if topic in sub.tracks:
            sub.tracks.remove(topic)
        elif topic in sub.events:
            sub.events.remove(topic)
        self._persist()
        return sub

    def remove(self, adapter: str, chat_id: str) -> bool:
        existed = self._items.pop(f"{adapter}:{chat_id}", None) is not None
        if existed:
            self._persist()
        return existed

    def recipients(self, topic: str, event_id: str = "") -> list[Subscriber]:
        return [s for s in self._items.values() if s.wants(topic, event_id)]


def _as_dict(sub: Subscriber) -> dict:
    return {
        "adapter": sub.adapter,
        "chat_id": sub.chat_id,
        "tracks": sub.tracks,
        "events": sub.events,
        "name": sub.name,
        "joined": sub.joined,
    }
