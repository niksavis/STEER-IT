import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256

LONG = re.compile(r"[0-9a-f]{8}")
SHORT = re.compile(r"[0-9a-f]{4}")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z", re.ASCII)
DAY = re.compile(r"\d{4}-\d\d-\d\d", re.ASCII)
AHEAD = timedelta(days=1)
TEXT = ("kind", "source", "text", "date", "review")
MARKS = ("removed", "review")
TEXT_FIELDS = {"id", "at", *TEXT}
MARK_FIELDS = {"id", "at", "erase", *MARKS}
MOST_TEXTS = 2000
MOST_LINES = 4000
OLD = "the shared repository holds {count} of this computer, or a change to them, that the files here do not hold. This happens when an older copy of the files was put back, when the home folder was copied to another computer, or when a file is gone"
UNREAD = "STEER-IT cannot read {count} of this computer in the shared repository, so it cannot tell whether the files here are older"


class Fields(dict):
    twice = False


@dataclass(frozen=True)
class Event:
    identity: str
    at: str
    fields: dict
    exact: bool
    line: int


def stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def after(at: str) -> str:
    return stamp(datetime.fromisoformat(at) + timedelta(microseconds=1))


def events(lines: Iterable[str], check: Callable[[dict], bool] | None = None) -> list[Event]:
    latest = stamp(datetime.now(UTC) + AHEAD)
    names, newest, found = {}, {}, []
    for number, line in enumerate(lines):
        if (fields := _fields(line)) is None:
            continue
        identity, at, is_text = fields["id"], fields.get("at"), "text" in fields
        timed = _is_time(at) and at <= latest
        exact = not fields.twice and (timed or "at" not in fields) and _exact(fields)
        if check is not None and not (exact and timed and LONG.fullmatch(identity) and (not is_text or check(fields))):
            continue
        if SHORT.fullmatch(identity):
            if is_text:
                names[identity] = identity + sha256(str(fields["text"]).encode("utf-8", "replace")).hexdigest()[:4]
            identity = names.get(identity, "")
        if not LONG.fullmatch(identity) or not (timed or is_text or identity in newest):
            continue
        if not timed:
            at = _first(fields.get("date"), number, latest) if is_text else after(newest[identity])
        newest[identity] = max(at, newest.get(identity, ""))
        found.append(Event(identity, at, fields, exact, number))
    return found


def join(own: Iterable[Event], others: Iterable[Iterable[Event]] = ()) -> dict[str, dict]:
    own = list(own)
    known: dict[str, dict] = {}
    marks = []
    for number, held in enumerate([own, *others]):
        texts = {}
        for event in held:
            if "text" in event.fields:
                texts[event.identity] = max(texts.get(event.identity, event), event, key=lambda each: (each.at, each.line))
            marks.append((event.at, json.dumps(event.fields, sort_keys=True), event))
        for identity, event in texts.items():
            known.setdefault(identity, {name: event.fields[name] for name in TEXT if name in event.fields} | {"at": event.at, "other": bool(number)})
    for at, _, event in sorted(marks, key=lambda each: each[:2]):
        note = known.setdefault(event.identity, {"at": at, "other": True})
        note["newest"] = at
        if isinstance(event.fields.get("removed"), bool):
            note |= {"removed": event.fields["removed"], "erase": event.fields["removed"] and event.fields.get("erase") is True}
        if "review" in event.fields:
            note["review"] = event.fields["review"]
    return dict(sorted(known.items(), key=lambda each: (each[1]["at"], each[0])))


def missing(there: str, own: list[Event], kind: str) -> str:
    lines = [line for line in there.splitlines() if line.strip()]
    found = events(lines, check=lambda fields: True)
    if unread := len(lines) - len(found):
        return UNREAD.format(count=f"{unread} {'line' if unread == 1 else 'lines'}")
    held = {(event.identity, event.at) for event in own}
    names = {identity for identity, _ in held}
    erased = {event.identity: event.at for event in own if event.fields.get("erase")}
    lost = {event.identity for event in found if (event.identity not in names if "text" in event.fields else (event.identity, event.at) not in held and event.at > erased.get(event.identity, ""))}
    return OLD.format(count=f"{len(lost)} {kind if len(lost) == 1 else f'{kind}s'}") if lost else ""


def outgoing(own: Iterable[Event], known: dict[str, dict], may_go: Callable[[dict], bool]) -> tuple[list[str], int]:
    texts, marks, stay = {}, {}, set()
    for event in sorted(own, key=lambda each: (each.at, each.line)):
        if "text" in event.fields:
            texts[event.identity] = event
        elif event.exact:
            marks |= {(event.identity, name): event for name in MARKS if name in event.fields}
    for identity, event in list(texts.items()):
        if known[identity].get("removed"):
            del texts[identity]
        elif not may_go(event.fields):
            stay.add(identity)
            del texts[identity]
    chosen = sorted(texts.values(), key=lambda each: each.at)[-MOST_TEXTS:]
    kept = sorted({id(event): event for event in marks.values()}.values(), key=lambda each: each.at)
    return [line(event) for event in [*chosen, *kept[len(chosen) - MOST_LINES :]]], len(stay)


def line(event: Event) -> str:
    fields = event.fields
    names = TEXT if "text" in fields else (*MARKS, "erase")
    return json.dumps({"id": event.identity, "at": event.at, **{name: fields[name] for name in names if name in fields}})


def _fields(text: str) -> Fields | None:
    try:
        fields = json.loads(text, object_pairs_hook=_pairs)
    except (ValueError, RecursionError):
        return None
    return fields if isinstance(fields, Fields) and isinstance(fields.get("id"), str) else None


def _pairs(pairs: list[tuple[str, object]]) -> Fields:
    fields = Fields(pairs)
    fields.twice = len(fields) != len(pairs)
    return fields


def _exact(fields: dict) -> bool:
    if "text" in fields:
        return fields.keys() <= TEXT_FIELDS and ("review" not in fields or _is_day(fields["review"]))
    return (
        fields.keys() <= MARK_FIELDS
        and isinstance(fields.get("removed", False), bool)
        and ("erase" not in fields or fields["erase"] is True and fields.get("removed") is True)
        and ("review" not in fields or _is_day(fields["review"]))
        and any(name in fields for name in MARKS)
    )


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
