import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from steer_it import facts, resolver, seen, state, tracker
from steer_it.session import SourceError, state_folder

FOLDER = "goals"
CONFIRM = "steer goal confirm"
LARGEST = 16_384
WAITS, REFUSED = "waits", "refused"
TEXTS = ("root", "day", "repo", "goal", "proof", "digest", "asked_by", "at", "state")
AGENTS = (*tracker.AGENTS, *(name for name, _, _ in state.OWN))


@dataclass(frozen=True)
class Request:
    place: Path
    found: dict

    def __getattr__(self, name: str) -> str:
        return self.found[name]

    @property
    def replace(self) -> bool:
        return self.found["replace"]


def in_agent() -> bool:
    return any(os.environ.get(name) for name in AGENTS)


def terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def ask(question: str) -> str:
    try:
        return input(question).strip().casefold()
    except EOFError:
        return ""


def keep(given: dict, stamp: str) -> None:
    tool, store, session = next(((tool, store, os.environ[name]) for name, tool, store in state.OWN if os.environ.get(name)), ("claude", "", ""))
    place = state_folder() / store / FOLDER / f"{given['digest']}.json"
    if (held := _request(place)) and held.state == REFUSED:
        raise SourceError("the owner refused this goal; no goal was written. Ask for another goal")
    seen._replace(place, {**given, "v": seen.FORMAT, "asked_by": f"{tool} session {seen.clean(session, 8) or 'unknown'}", "at": stamp, "state": WAITS})


def waiting(root: Path, day: str) -> list[Request]:
    return [one for one in _all() if one.root == str(root) and one.day == day and one.state == WAITS]


def refuse(request: Request) -> None:
    seen._replace(request.place, {**request.found, "state": REFUSED})


def drop(request: Request) -> None:
    request.place.unlink(missing_ok=True)


def tidy(day: str) -> None:
    for request in _all():
        if request.day < day:
            drop(request)


def lines(day: str) -> list[str]:
    if facts._codex_or_copilot():
        return []
    try:
        found = waiting(resolver.workspace(Path.cwd()), day)
    except (SourceError, OSError):
        return []
    return [f"{'1 goal waits' if len(found) == 1 else f'{len(found)} goals wait'} for you: {CONFIRM}"] if found else []


def _all() -> Iterator[Request]:
    for store in state.STORES:
        folder = state_folder() / store / FOLDER
        if folder.is_symlink():
            continue
        for place in sorted(folder.glob("*.json")):
            if found := _request(place):
                yield found


def _request(place: Path) -> Request | None:
    try:
        if place.is_symlink() or not place.is_file() or place.stat().st_size > LARGEST:
            return None
    except OSError:
        return None
    found = seen.read(place)
    whole = all(isinstance(found.get(name), str) for name in TEXTS) and isinstance(found.get("replace"), bool)
    return Request(place, found) if whole and place.stem == found["digest"] else None
