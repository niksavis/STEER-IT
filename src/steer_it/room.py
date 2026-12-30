import contextlib
import fcntl
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import NamedTuple

from steer_it import entries, pace, seen
from steer_it.session import SourceError, private

FILE = "room.json"
HOURS, MESSAGES = (8, 4, 12), (200, 100, 400)
MOST_HOURS, MOST_MESSAGES = 24, 400
RESTS_FROM = 98.0
HOUR = 3600
LATEST = 100_000_000_000
ENDS_WITHIN = 1.0
TIME, MESSAGES_USED, CLOSED = "its time is over", "its number is reached", "its session ended"


@dataclass(frozen=True)
class Room:
    holder: str
    line: str
    given: float
    until: float
    most: int
    used: int = 0

    def ended(self, now: float) -> bool:
        return self.used >= self.most or not self.given <= now < self.until

    def left(self, now: float, percent: float | None) -> int:
        return 0 if self.ended(now) or rests(percent) else self.most - self.used


class Holder(NamedTuple):
    entry: dict
    ran: bool


def place() -> Path:
    return entries.folder().parent / FILE


def read() -> Room | None:
    found = seen.read(place())
    try:
        room = Room(**found)
        whole = all(type(each) is int for each in (room.most, room.used)) and all(isinstance(each, str) for each in (room.holder, room.line))
        times = all(type(each) in (int, float) and 0 <= each < LATEST for each in (room.given, room.until))
    except TypeError:
        return None
    sound = whole and times and room.holder and 0 <= room.used and 0 < room.most <= MOST_MESSAGES and room.until - room.given <= MOST_HOURS * HOUR
    return room if sound else None


def rests(percent: float | None) -> bool:
    return percent is not None and percent >= RESTS_FROM


def left(receiver: str, sender: str) -> int:
    try:
        room, now = read(), time.time()
        if room is None or room.holder not in (receiver, sender) or not _is_held(room):
            return 0
        return room.left(now, pace.five_hour(now)[0])
    except (SourceError, OSError, ValueError):
        return 0


def senders(receiver: str, writers: Iterable[str]) -> dict[str, int]:
    return {sender: count for sender in writers if (count := left(receiver, sender))}


def take(receiver: str, sender: str, count: int) -> bool:
    taken = False

    def takes(room: Room | None) -> Room | None:
        nonlocal taken
        taken = room is not None and left(receiver, sender) >= count
        return replace(room, used=room.used + count) if room and taken else room

    try:
        _change(takes)
    except (SourceError, OSError, ValueError):
        return False
    return taken


def put_back(count: int) -> None:
    with contextlib.suppress(OSError):
        _change(lambda room: replace(room, used=max(0, room.used - count)) if room else None)


def why_over(room: Room, now: float) -> str:
    if room.used >= room.most:
        return MESSAGES_USED
    if room.ended(now):
        return TIME
    try:
        return "" if _is_held(room) else CLOSED
    except (SourceError, OSError, ValueError):
        return CLOSED


def entry_of(name: str) -> dict:
    entry = entries.read(name) if name else None
    if entry is None or not entry["open"] or not entry["process"]:
        raise SourceError(f"{name or 'this session'} is not in the list of sessions of STEER-IT, so it has no box and can hold no room")
    return entry


def checked(name: str, hours: int, messages: int) -> dict:
    if not 0 < hours <= MOST_HOURS or not 0 < messages <= MOST_MESSAGES:
        raise SourceError(f"a room lasts 1 to {MOST_HOURS} hours and holds 1 to {MOST_MESSAGES} messages")
    return entry_of(name)


def give(name: str, hours: int, messages: int) -> Room:
    entry, now = checked(name, hours, messages), time.time()
    room = Room(name, entries.line_of(entry), now, now + hours * HOUR, messages)
    _change(lambda _: room)
    return room


def end(name: str) -> bool:
    ended = False

    def ends(room: Room | None) -> Room | None:
        nonlocal ended
        ended = room is not None and room.holder == name
        return None if ended else room

    _change(ends)
    return ended


def before_a_stop() -> Holder | None:
    with contextlib.suppress(SourceError, OSError, ValueError):
        room = read()
        entry = entries.read(room.holder) if room and _is_held(room) else None
        return Holder(entry, entries.state(entry) == entries.RUNS) if entry else None
    return None


def stopped(holder: Holder | None, name: str, conversation: str, tool: str) -> None:
    if holder is None or holder.entry["tool"] != tool:
        return
    entry = holder.entry
    if name == entry["name"] or conversation == entry["conversation"] or (holder.ran and _ends(entry["process"])):
        with contextlib.suppress(SourceError, OSError, ValueError):
            _change(lambda room: replace(room, line="") if room and (room.holder, room.line) == (entry["name"], entries.line_of(entry)) else room)


def _ends(process: dict) -> bool:
    until = time.monotonic() + ENDS_WITHIN
    while (found := entries.now(process)) == entries.RUNS and time.monotonic() < until:
        time.sleep(0.05)
    return found == entries.ENDED


def put_away(over: Room) -> None:
    _change(lambda room: None if room and room.given == over.given and why_over(room, time.time()) else room)


def _is_held(room: Room) -> bool:
    entry = entries.read(room.holder)
    return entry is not None and entry["open"] and entries.line_of(entry) == room.line


def _change(work: Callable[[Room | None], Room | None]) -> None:
    with _lock():
        before = read()
        after = work(before)
        if after is None and before is not None:
            place().unlink(missing_ok=True)
        elif after is not None and after != before:
            seen._replace(place(), asdict(after))


@contextlib.contextmanager
def _lock() -> Iterator[None]:
    seen._private(place().parent)
    with open(place().with_suffix(".lock"), "w", encoding="utf-8", opener=private) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
