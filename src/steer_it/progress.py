import re
import time
from collections import Counter
from collections.abc import Collection, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from steer_it import bundle, goal, needs
from steer_it.needs import visible
from steer_it.session import SourceError

RECORD = re.compile(r"\b[a-z][a-z0-9_]*-[a-z0-9]+(?:\.[a-z0-9]+)*")
NAMED = re.compile(r"(?<![\w.-])[a-z][a-z0-9_]*(?:-[a-z0-9_]+)+(?:\.\d+)*(?![\w-])")
PARENT = "parent-child"
COMPLETED = ("completed", "", None)
KEPT = 86400
NONE_FREE = "the goal has no free record"


@dataclass(frozen=True)
class Finished:
    at: float
    session: str
    title: str
    project: str
    record: str


@dataclass(frozen=True)
class Count:
    closed: int = 0
    total: int = 0
    missing: tuple[str, ...] = ()
    is_read: bool = True


@dataclass(frozen=True)
class Tasks:
    children: dict[str, set[str]] = field(default_factory=dict)
    states: dict[str, bool | None] = field(default_factory=dict)
    is_whole: bool = True
    titles: dict[str, str] = field(default_factory=dict)

    def covered(self, named: Iterable[str]) -> set[str]:
        return set(named) | _below(self.children, set(named))

    def count(self, named: Iterable[str]) -> Count:
        wanted = dict.fromkeys(named)
        missing = tuple(record for record in wanted if record not in self.states)
        counted: set[str] = set()
        for record in wanted:
            counted |= _below(self.children, {record}) - {record} or {record}
        states = [state for record in counted if (state := self.states.get(record)) is not None]
        return Count(sum(states), len(states), missing, self.is_whole or not missing)


@dataclass(frozen=True)
class Progress:
    done: dict[str, tuple[int, int]] = field(default_factory=dict)
    finished: list[Finished] = field(default_factory=list)
    following: dict[str, str] = field(default_factory=dict)
    is_read: bool = False
    failed: tuple[str, ...] = ()
    tasks: Tasks = field(default_factory=Tasks)

    def empty(self, words: str) -> str:
        return "not read yet" if not self.is_read else f"not read: {visible(', '.join(self.failed))}" if self.failed else words

    def of(self, names: Iterable[str]) -> list[Finished]:
        known = {name for name in names if name}
        return [one for one in self.finished if one.session in known]

    def since(self, start: float) -> Counter[str]:
        return Counter(one.project for one in self.finished if one.at >= start)


def midnight(now: float) -> float:
    return time.mktime((*time.localtime(now)[:3], 0, 0, 0, 0, 0, -1))


def read(root: Path, records: list[dict], words: dict[str, str], goals: dict[str, str], unread: Collection[str] | None = ()) -> Progress:
    places = {folder.name: folder for folder in (root, *(root / path for path in needs.projects_of(root)))}
    folders = {name: folder for name, folder in places.items() if (folder / needs.VAULT).is_file()}
    if not folders:
        return Progress(is_read=True)
    with ThreadPoolExecutor(max_workers=len(folders)) as pool:
        every = dict(zip(folders, pool.map(_entries, folders.values()), strict=True))
        apart = {name: _entries(folder) for name, folder in places.items() if name not in folders and (folder / bundle.LEDGER).is_dir()}
    ledgers = {name: entries for name, entries in every.items() if entries is not None}
    holders = {str(entry.get("id")): needs.held_by(entry) for entry in records}
    known = {str(entry.get("record")): entry for entries in ledgers.values() for entry in entries}
    created = {record: _moment(entry, "created") or 0.0 for record, entry in known.items()}
    beyond = [entry for entries in apart.values() for entry in entries or ()]
    both = [*known.values(), *beyond]
    children = _children(both)
    tasks = Tasks(children, {str(entry.get("record")): None if _is_dropped(entry) else entry.get("status") == "closed" for entry in both}, None not in (*every.values(), *apart.values()), {str(entry.get("record")): _title(entry) for entry in both})
    unsure = tuple({str(entry.get("record")).rpartition("-")[0] + "-" for entry in beyond})
    is_whole = unread is not None and not unread and None not in (*every.values(), *apart.values())
    done, finished, following, start = {}, [], {}, midnight(time.time())
    for name, entries in ledgers.items():
        prefix = needs.prefix_of(folders[name])
        titles = {str(entry.get("record")): _title(entry) for entry in entries}
        under = _under(entries, {found for found in RECORD.findall(words.get(name, "")) if found.startswith(f"{prefix}-") and found in titles})
        counted = [entry for entry in entries if (entry.get("record") in under or _is_done(entry) and (_moment(entry, "closed") or 0) >= start) and not _is_dropped(entry)]
        if under and counted:
            done[name] = (sum(entry.get("status") == "closed" for entry in counted), len(counted))
        for entry in entries:
            if _is_done(entry) and (at := _moment(entry, "closed")) is not None:
                if at < time.time() - KEPT:
                    continue
                record = str(entry.get("record"))
                finished.append(Finished(at, holders.get(record, ""), titles[record], name, record))
    for name in places:
        if not (aim := goals.get(name)) and name not in ledgers:
            continue
        said, home = set(NAMED.findall(aim or "")), name if name in folders else root.name
        wanted = said | _below(children, said) if aim else None
        if first := _first([entry for entry in records if entry.get("id") in known and (entry.get("project") == needs.prefix_of(places[name]) if wanted is None else entry.get("id") in wanted)], created):
            following[name] = _title(known[first])
        elif aim and is_whole and home in ledgers and name not in apart and not any(record.startswith(unsure) for record in wanted):
            following[name] = NONE_FREE
    return Progress(done, sorted(finished, key=lambda one: -one.at), following, True, tuple(name for name in every if name not in ledgers), tasks)


def _entries(folder: Path) -> list[dict] | None:
    try:
        return goal.Ledger(folder).every()
    except (SourceError, OSError, ValueError):
        return None


def _title(entry: dict) -> str:
    return visible(goal.title_of(entry))


def _is_done(entry: dict) -> bool:
    return entry.get("status") == "closed" and not _is_dropped(entry)


def _is_dropped(entry: dict) -> bool:
    fields = entry.get("fields")
    return entry.get("status") == "closed" and isinstance(fields, dict) and fields.get("close_resolution") not in COMPLETED


def _moment(entry: dict, name: str) -> float | None:
    dates = entry.get("dates")
    text = dates.get(name) if isinstance(dates, dict) else None
    try:
        return datetime.fromisoformat(text).timestamp() if isinstance(text, str) else None
    except (ValueError, OverflowError, OSError):
        return None


def _under(entries: list[dict], anchors: set[str]) -> set[str]:
    return _below(_children(entries), anchors)


def _children(entries: list[dict]) -> dict[str, set[str]]:
    children: dict[str, set[str]] = {}
    for entry in entries:
        record = str(entry.get("record"))
        found = entry.get("dependencies")
        parents = {str(one.get("id")) for one in found if isinstance(one, dict) and one.get("dependency_type") == PARENT} if isinstance(found, list) else set()
        for parent in parents | ({record.rpartition(".")[0]} if "." in record else set()):
            children.setdefault(parent, set()).add(record)
    return children


def _below(children: dict[str, set[str]], anchors: set[str]) -> set[str]:
    under: set[str] = set()
    left = list(anchors)
    while left:
        for child in children.get(left.pop(), set()) - under:
            under.add(child)
            left.append(child)
    return under - anchors


def _first(records: list[dict], created: dict[str, float]) -> str:
    ready = [entry for entry in records if entry.get("ready") is True and entry.get("status") == "open" and needs.held_by(entry) == "-"]

    def rank(entry: dict) -> tuple[int, float]:
        priority = entry.get("priority")
        return priority if isinstance(priority, int) else 9, created.get(str(entry.get("id")), 0.0)

    return str(min(ready, key=rank).get("id")) if ready else ""
