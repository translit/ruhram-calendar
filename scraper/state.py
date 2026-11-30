"""Merge freshly parsed events into the persistent state."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .parse import Event

PARIS = ZoneInfo("Europe/Paris")

CONTENT_KEYS = ("start", "end", "title", "description", "location")
MIN_PREV_FUTURE = 4      # only apply the drop check when the last run had at least this many
MAX_DROP_RATIO = 0.5     # fail when future events fall below this share of the last run


class SafeguardError(Exception):
    pass


@dataclass
class MergeResult:
    state: dict
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    kept_past: list[str] = field(default_factory=list)


def load(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "events": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def dump(state: dict) -> str:
    return json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def to_records(events: list[Event], uid_domain: str) -> dict[str, dict]:
    records: dict[str, dict] = {}
    for ev in events:
        uid = f"{ev.uid_stem}@{uid_domain}"
        n = 2
        while uid in records:  # two different services at the same minute
            uid = f"{ev.uid_stem}-{n}@{uid_domain}"
            n += 1
        records[uid] = {
            "uid": uid,
            "start": ev.start.isoformat(timespec="minutes"),
            "end": ev.end.isoformat(timespec="minutes"),
            "title": ev.title,
            "description": ev.description(),
        }
        if ev.location:
            records[uid]["location"] = ev.location
    return records


def merge(state: dict, parsed: dict[str, dict], now: datetime, force: bool = False) -> MergeResult:
    """`now` must be timezone-aware; event starts are Europe/Paris wall time."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now_iso = now.astimezone(PARIS).replace(tzinfo=None).isoformat(timespec="minutes")
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    old: dict[str, dict] = state.get("events", {})

    prev_future = sum(1 for e in old.values() if e["start"] > now_iso)
    new_future = sum(1 for e in parsed.values() if e["start"] > now_iso)
    if not force and prev_future >= MIN_PREV_FUTURE and new_future < prev_future * MAX_DROP_RATIO:
        raise SafeguardError(
            f"future events dropped from {prev_future} to {new_future} "
            f"(below {int(MAX_DROP_RATIO * 100)}%); not publishing. "
            "Run the workflow manually with force=true if the change is real."
        )

    result = MergeResult(state={"version": 1, "events": {}})
    out = result.state["events"]
    for uid, rec in parsed.items():
        prev = old.get(uid)
        if prev is None:
            out[uid] = {**rec, "first_seen": stamp, "last_modified": stamp, "sequence": 0}
            result.added.append(uid)
        elif any(prev.get(k) != rec.get(k) for k in CONTENT_KEYS):
            out[uid] = {k: v for k, v in prev.items() if k not in CONTENT_KEYS}
            out[uid].update(rec, last_modified=stamp, sequence=prev["sequence"] + 1)
            result.updated.append(uid)
        else:
            out[uid] = prev
    for uid, prev in old.items():
        if uid in parsed:
            continue
        if prev["start"] > now_iso:
            result.removed.append(uid)  # vanished future event = cancelled
        else:
            out[uid] = prev
            result.kept_past.append(uid)
    return result
