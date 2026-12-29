import hashlib
import json
import re
import secrets
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from steer_it import goal, register
from steer_it.session import SourceError

TITLE, LABEL = "Goals of this workspace", "steer-goals"
STARTS, CHANGES, REACHES, STOPS = "start", "change", "reached", "stop"
RUNNING, REACHED, STOPPED = "running", "reached", "stopped"
STATES = {STARTS: RUNNING, CHANGES: RUNNING, REACHES: REACHED, STOPS: STOPPED}
NEEDS_A_REASON = (CHANGES, REACHES, STOPS)
MARK = "[goal-event "
HEAD = re.compile(r"\[goal-event 1 (start|change|reached|stop) ([0-9a-f]{12})\]")
EVENT_ID, DIGEST = re.compile(r"[0-9a-f]{32}"), re.compile(r"[0-9a-f]{64}")
RECORD = re.compile(register.RECORD_ID.pattern)
LINES = ("parent", "project", "title", "text", "next", "since", "reason", "by", "proposed_by", "previous", "id")
LISTS = ("records", "settles")
LONGEST = {"title": 60, "text": 2000, "next": 300, "reason": 300, "proposed_by": 100}
MOST_RECORDS = 20
SHOWN = {"title": "Title", "text": "Goal", "next": "Next milestone", "records": "Named tasks", "since": "Runs since"}


@dataclass(frozen=True)
class Event:
    action: str
    goal: str
    title: str
    text: str
    since: str
    id: str
    parent: str = ""
    project: str = ""
    next: str = ""
    records: tuple[str, ...] = ()
    reason: str = ""
    by: str = ""
    proposed_by: str = ""
    previous: str = ""
    settles: tuple[str, ...] = ()
    at: str = ""
    writer: str = ""
    waits: str = ""

    @property
    def counts(self) -> bool:
        return not self.writer.startswith(goal.AGENT)

    @property
    def said(self) -> dict[str, object]:
        return {name: getattr(self, name) for name in LINES} | {name: list(getattr(self, name)) for name in LISTS}

    @property
    def digest(self) -> str:
        whole = json.dumps([self.action, self.goal, self.said], sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(whole.encode("utf-8")).hexdigest()

    @property
    def key(self) -> tuple[str, str]:
        return self.id, self.digest


@dataclass(frozen=True)
class Goal:
    id: str
    versions: tuple[Event, ...]
    events: tuple[Event, ...]

    @property
    def now(self) -> Event:
        return self.versions[0]

    @property
    def state(self) -> str:
        return STATES[self.now.action]

    @property
    def is_split(self) -> bool:
        return len(self.versions) > 1

    @property
    def changed(self) -> str:
        return next((event.at for event in self.events if event.action == CHANGES), "")

    def before(self, event: Event) -> Event | None:
        return next((one for one in self.events if one.id == event.previous), None)


@dataclass(frozen=True)
class History:
    goals: tuple[Goal, ...] = ()
    ignored: tuple[Event, ...] = ()
    unreadable: int = 0
    keys: frozenset[tuple[str, str]] = frozenset()

    @property
    def workspace(self) -> tuple[Goal, ...]:
        return tuple(one for one in self.goals if not one.now.parent and not one.now.project)

    def of(self, project: str) -> tuple[Goal, ...]:
        return tuple(one for one in self.goals if one.now.project == project)

    def below(self, name: str) -> tuple[Goal, ...]:
        return tuple(one for one in self.goals if one.now.parent == name)

    def find(self, name: str) -> Goal | None:
        return next((one for one in self.goals if one.id == name), None)


def new_goal() -> str:
    return secrets.token_hex(6)


def new_yes() -> str:
    return secrets.token_hex(16)


def note(event: Event) -> str:
    body = json.dumps(event.said | {"digest": event.digest}, sort_keys=True, ensure_ascii=False)
    return f"{MARK}1 {event.action} {event.goal}]\n{body}"


def is_event(text: object) -> bool:
    return isinstance(text, str) and text.startswith(MARK)


def parse(entry: dict) -> Event | None:
    head, _, body = str(entry.get("text")).partition("\n")
    if not (found := HEAD.fullmatch(head)):
        return None
    try:
        said = json.loads(body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(said, dict) or not all(isinstance(said.get(name), str) for name in LINES):
        return None
    if not all(isinstance(said.get(name), list) and all(isinstance(one, str) for one in said[name]) for name in LISTS):
        return None
    lines, lists = {name: said[name] for name in LINES}, {name: tuple(said[name]) for name in LISTS}
    event = Event(action=found[1], goal=found[2], at=str(entry.get("at") or ""), writer=str(entry.get("writer") or ""), **lines, **lists)
    try:
        return event if said.get("digest") == event.digest and not _wrong(event) else None
    except UnicodeEncodeError:
        return None


def joined(notes: Iterable[dict], kept: Iterable[Event] = ()) -> History:
    marked = [entry for entry in notes if is_event(entry.get("text"))]
    read = [parse(entry) for entry in marked]
    events = [event for event in read if event is not None]
    counted: dict[tuple[str, str], Event] = {}
    for event in sorted((one for one in events if one.counts), key=lambda one: one.at):
        counted.setdefault(event.key, event)
    stored = frozenset(counted)
    for event in kept:
        counted.setdefault(event.key, event)
    by_goal: dict[str, list[Event]] = {}
    for event in counted.values():
        by_goal.setdefault(event.goal, []).append(event)
    goals = tuple(_goal(name, found) for name, found in by_goal.items())
    ignored = tuple(event for event in events if not event.counts)
    return History(tuple(sorted(goals, key=lambda one: one.events[-1].at)), ignored, read.count(None), stored)


def _goal(name: str, found: list[Event]) -> Goal:
    events = sorted(found, key=lambda one: one.at, reverse=True)
    named = {other for event in events for other in (event.previous, *event.settles) if other != event.id}
    versions = [event for event in events if event.id not in named]
    return Goal(name, tuple(versions or events), tuple(events))


def differences(before: Event, after: Event) -> list[tuple[str, str, str]]:
    return [(told, _plain(getattr(before, name)), _plain(getattr(after, name))) for name, told in SHOWN.items() if getattr(before, name) != getattr(after, name)]


def _plain(value: str | tuple[str, ...]) -> str:
    return value if isinstance(value, str) else ", ".join(value)


def starts(history: History, event: Event) -> None:
    same = (one for one in history.goals if one.id != event.goal and one.state == RUNNING)
    if any((one.now.project, one.now.parent, one.now.title) == (event.project, event.parent, event.title) for one in same):
        raise SourceError(f"a goal with the title {event.title!r} runs here already. Give this one another title")
    if event.parent and history.find(event.parent) is None:
        raise SourceError("the goal that gets this part is gone. Choose another one")


def changed(current: Goal, action: str, reason: str, by: str, **fields: object) -> Event:
    if current.is_split:
        raise SourceError(f"{current.now.title} has two versions. Choose one of them first")
    return _next(current.now, action, reason, by, (), fields)


def settled(current: Goal, chosen: Event, reason: str, by: str) -> Event:
    others = tuple(event.id for event in current.versions if event.key != chosen.key)
    if not others or chosen not in current.versions:
        raise SourceError(f"{current.now.title} has no two versions to choose from")
    return _next(chosen, chosen.action, reason, by, others, {})


def _next(before: Event, action: str, reason: str, by: str, settles: tuple[str, ...], fields: dict[str, object]) -> Event:
    given = {"action": action, "reason": reason, "by": by, "previous": before.id, "settles": settles, "proposed_by": "", "id": new_yes(), "at": "", "writer": "", "waits": "", **fields}
    return checked(replace(before, **given))


def checked(event: Event) -> Event:
    if why := _wrong(event):
        raise SourceError(why)
    return event


def _wrong(event: Event) -> str:
    called = f"the goal {event.title[:LONGEST['title']]!r}"
    if not event.title.strip() or not event.text.strip():
        return "a goal needs a title and a text"
    for name, most in LONGEST.items():
        if len(getattr(event, name)) > most:
            return f"{called}: {name} has {len(getattr(event, name))} characters, and at most {most} fit"
    if event.action not in STATES or not EVENT_ID.fullmatch(event.id):
        return f"{called}: this change cannot be read"
    if (event.action in NEEDS_A_REASON or event.settles) and not event.reason.strip():
        return f"{called}: say why"
    if len(event.records) > MOST_RECORDS:
        return f"{called} names {len(event.records)} tasks, and at most {MOST_RECORDS} fit"
    if wrong := next((record for record in event.records if not RECORD.fullmatch(record)), None):
        return f"{called}: {wrong!r} is no task id"
    if event.project and not goal.NAME.fullmatch(event.project):
        return f"{called}: {event.project!r} is no project name"
    try:
        date.fromisoformat(event.since)
    except ValueError:
        return f"{called}: since needs a day, such as 2026-01-31"
    return ""


def records_of(entries: Iterable[dict]) -> list[str]:
    return sorted(str(entry.get("record")) for entry in entries if _is_marked(entry))


def _is_marked(entry: dict) -> bool:
    fields = entry.get("fields")
    labels = fields.get("labels") if isinstance(fields, dict) else None
    return isinstance(labels, list) and LABEL in labels


def notes(tracker: goal.Ledger, entries: Sequence[dict] | None = None) -> list[dict]:
    found = records_of(tracker.every() if entries is None else entries)
    return [entry for name in found for entry in goal.notes_of(tracker.show(name))]


def read(root: Path, kept: Iterable[Event] = (), entries: Sequence[dict] | None = None, ledger: Callable[[Path], goal.Ledger] = goal.Ledger) -> History:
    return joined(notes(ledger(root), entries), kept)
