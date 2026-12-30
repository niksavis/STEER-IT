import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256

LONG = re.compile(r"[0-9a-f]{8}")
SHORT = re.compile(r"[0-9a-f]{4}")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z", re.ASCII)
DAY = re.compile(r"\d{4}-\d\d-\d\d", re.ASCII)
AHEAD = timedelta(days=1)
TEXT = ("kind", "source", "text", "date", "review", "by")
MOST_TEXTS = 2000


@dataclass(frozen=True)
class Event:
    identity: str
    at: str
    fields: dict
    line: int


def stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def after(at: str) -> str:
    return stamp(datetime.fromisoformat(at) + timedelta(microseconds=1))


def events(lines: Iterable[str]) -> list[Event]:
    latest = stamp(datetime.now(UTC) + AHEAD)
    names, newest, found = {}, {}, []
    for number, line in enumerate(lines):
        if (fields := _fields(line)) is None:
            continue
        identity, at, is_text = fields["id"], fields.get("at"), "text" in fields
        timed = _is_time(at) and at <= latest
        if SHORT.fullmatch(identity):
            if is_text:
                names[identity] = identity + sha256(str(fields["text"]).encode("utf-8", "replace")).hexdigest()[:4]
            identity = names.get(identity, "")
        if not LONG.fullmatch(identity) or not (timed or is_text or identity in newest):
            continue
        if not timed:
            at = _first(fields.get("date"), number, latest) if is_text else after(newest[identity])
        newest[identity] = max(at, newest.get(identity, ""))
        found.append(Event(identity, at, fields, number))
    return found


def join(held: Iterable[Event]) -> dict[str, dict]:
    known: dict[str, dict] = {}
    ordered = sorted(held, key=lambda event: (event.at, event.line))
    for event in ordered:
        if "text" in event.fields:
            known[event.identity] = {name: event.fields[name] for name in TEXT if name in event.fields} | {"at": event.at}
    for event in ordered:
        if (note := known.get(event.identity)) is None:
            continue
        note["newest"] = event.at
        if isinstance(event.fields.get("removed"), bool):
            note["removed"], note["removed_by"], note["together"] = event.fields["removed"], event.fields.get("by"), event.fields.get("together")
        if "review" in event.fields:
            note["review"] = event.fields["review"]
    return dict(sorted(known.items(), key=lambda each: (each[1]["at"], each[0])))


def _fields(text: str) -> dict | None:
    try:
        fields = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return fields if isinstance(fields, dict) and isinstance(fields.get("id"), str) else None


def _is_time(value: object) -> bool:
    if not isinstance(value, str) or not TIME.fullmatch(value):
        return False
    try:
        return bool(datetime.fromisoformat(value))
    except ValueError:
        return False


def _is_day(value: object) -> bool:
    if not isinstance(value, str) or not DAY.fullmatch(value):
        return False
    try:
        return bool(date.fromisoformat(value))
    except ValueError:
        return False


def _first(day: object, number: int, latest: str) -> str:
    place = f"T00:00:00.{min(number, 999_999):06d}Z"
    return day + place if _is_day(day) and day + place <= latest else "1970-01-01" + place
