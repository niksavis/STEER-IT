import contextlib
import fcntl
import math
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from steer_it import entries, pace, seen
from steer_it.session import SourceError, private

FILE = "room.json"
HOURS, MESSAGES = (8, 4, 12), (200, 100, 400)
MOST_HOURS, MOST_MESSAGES = 24, 400
RESTS_FROM = 98.0
HOUR = 3600


@dataclass(frozen=True)
class Room:
    holder: str
    number: int
    conversation: str
    given: float
    until: float
    most: int
    used: int = 0

    def ended(self, now: float) -> bool:
        return self.used >= self.most or not self.given <= now < self.until

    def left(self, now: float, percent: float | None) -> int:
        return 0 if self.ended(now) or rests(percent) else self.most - self.used


def place() -> Path:
    return entries.folder().parent / FILE


def read() -> Room | None:
    found = seen.read(place())
    try:
        room = Room(**found)
        whole = all(type(each) is int for each in (room.number, room.most, room.used)) and all(isinstance(each, str) for each in (room.holder, room.conversation))
        times = all(type(each) in (int, float) and math.isfinite(each) for each in (room.given, room.until))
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


def give(name: str, hours: int, messages: int) -> Room:
    if not 0 < hours <= MOST_HOURS or not 0 < messages <= MOST_MESSAGES:
        raise SourceError(f"a room lasts 1 to {MOST_HOURS} hours and holds 1 to {MOST_MESSAGES} messages")
    entry = entries.read(name)
    if entry is None or not entry["open"] or not entry["process"]:
        raise SourceError(f"{name} is not in the list of sessions of STEER-IT, so it has no box and can hold no room")
    now = time.time()
    room = Room(name, entry["number"], entry["conversation"] or "", now, now + hours * HOUR, messages)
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


def _is_held(room: Room) -> bool:
    entry = entries.read(room.holder)
    return entry is not None and entry["open"] and (entry["number"] == room.number or (bool(room.conversation) and entry["conversation"] == room.conversation))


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
