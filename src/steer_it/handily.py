import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from steer_it import person_box, seen
from steer_it.person_box import ANSWER, DECIDE, DO, OPTIONS, Task

MARK = "handily"
FORM = {"format": "handily.board", "v": 1, "writer": "handily-board"}
FILE = re.compile(r"([A-Za-z0-9_-]{1,64})\.json")
MOST_FILES, LARGEST, MOST_TASKS = 200, 65_536, 50
LOOK_EVERY = 5.0
LIVE_FOR, KEPT_FOR = 180, 7 * 24 * 60 * 60
UNREADABLE = "not readable"
TOO_LARGE = "over 64 KiB"
TOO_MANY = f"only the newest {MOST_FILES} are read"


@dataclass(frozen=True)
class Board:
    session: str
    name: str = ""
    at: float = 0.0
    is_over: bool = False
    tasks: tuple[Task, ...] = ()
    refused: str = ""

    @property
    def key(self) -> str:
        return f"{MARK}-{self.session}"

    @property
    def called(self) -> str:
        return self.name if time.time() - self.at <= LIVE_FOR else f"{self.name} (closed)"


class Boards:
    def __init__(self) -> None:
        self.shown: dict[str, Board] = {}
        self.refused: dict[str, int] = {}
        self._files: dict[str, tuple[tuple[int, int], Board]] = {}
        self._looked: float | None = None

    def look(self) -> bool:
        now = time.monotonic()
        if self._looked is not None and now - self._looked < LOOK_EVERY:
            return False
        self._looked = now
        before = self.shown, self.refused
        newest, beyond = _newest(folder(), time.time() - KEPT_FOR)
        self._files = {name: self._board(name, mark) for name, mark in newest}
        boards = [board for _, board in self._files.values()]
        self.shown = {board.key: board for board in boards if board.tasks and not board.is_over and board.at > time.time() - KEPT_FOR}
        self.refused = dict(sorted(Counter(board.refused for board in boards if board.refused).items()))
        if beyond:
            self.refused[TOO_MANY] = beyond
        return (self.shown, self.refused) != before

    @property
    def tasks(self) -> list[Task]:
        return [task for board in self.shown.values() for task in board.tasks]

    @property
    def told(self) -> list[str]:
        return [f"{MARK}: {count} {'file' if count == 1 else 'files'} not read ({why})" for why, count in self.refused.items()]

    def _board(self, name: str, mark: tuple[int, int]) -> tuple[tuple[int, int], Board]:
        known, before = self._files.get(name, ((0, 0), None))
        if before and known == mark:
            return known, before
        found = _read(folder() / name, mark[1])
        if found.refused == UNREADABLE:
            return (0, 0), before if before and known != (0, 0) else found
        return mark, found


def folder() -> Path:
    own = os.environ.get("HANDILY_BOARDS_DIR", "")
    state = os.environ.get("XDG_STATE_HOME", "")
    return Path(own) if own.startswith("/") else (Path(state) if state.startswith("/") else Path.home() / ".local" / "state") / MARK / "boards"


def is_from(task: Task) -> bool:
    return task.key.startswith(f"{MARK}-")


def _newest(place: Path, since: float) -> tuple[list[tuple[str, tuple[int, int]]], int]:
    found = []
    try:
        with os.scandir(place) as entries:
            for each in entries:
                if FILE.fullmatch(each.name):
                    try:
                        held = each.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if held.st_mtime > since:
                        found.append((each.name, (held.st_mtime_ns, held.st_size)))
    except OSError:
        return [], 0
    found.sort(key=lambda one: (-one[1][0], one[0]))
    return found[:MOST_FILES], max(len(found) - MOST_FILES, 0)


def _read(place: Path, size: int) -> Board:
    session = place.stem
    if size > LARGEST:
        return Board(session, refused=TOO_LARGE)
    try:
        found = json.loads(person_box._bytes(place, LARGEST))
    except (OSError, ValueError, RecursionError):
        return Board(session, refused=UNREADABLE)
    if not isinstance(found, dict):
        return Board(session, refused=UNREADABLE)
    for field, wanted in FORM.items():
        if type(found.get(field)) is not type(wanted) or found[field] != wanted:
            return Board(session, refused=f"another {'version' if field == 'v' else field}")
    at, listed, name = _seconds(found.get("updated_at")), found.get("for_person"), found.get("name")
    if found.get("session") != session or at is None or not isinstance(listed, list) or not isinstance(name, str):
        return Board(session, refused=UNREADABLE)
    tasks = {task.number: task for one in listed[:MOST_TASKS] if (task := _task(f"{MARK}-{session}", one))}
    return Board(session, person_box.safe(name), at, found.get("ended_at") is not None, tuple(tasks.values()))


def _task(key: str, one: object) -> Task | None:
    if not isinstance(one, dict) or one.get("kind") not in (DO, ANSWER, DECIDE) or not isinstance(one.get("title"), str):
        return None
    kind, number, title, asked = one["kind"], one.get("id"), person_box.safe(one["title"]), _seconds(one.get("asked_at"))
    if type(number) is not int or not 0 < number < 1_000_000 or not title:
        return None
    listed, good = one.get("options"), one.get("recommended")
    options = tuple(person_box.safe(each) for each in listed if isinstance(each, str)) if kind == DECIDE and isinstance(listed, list) else ()
    options = options if len(options) in OPTIONS and all(options) else ()
    return Task(
        kind,
        title,
        options=options,
        recommended=good if type(good) is int and 1 <= good <= len(options) else None,
        opened_at=datetime.fromtimestamp(asked, UTC).isoformat(timespec="seconds") if asked is not None else "",
        key=key,
        number=number,
    )


def _seconds(value: object) -> float | None:
    return value / 1000 if type(value) in (int, float) and 0 < value < 4e12 else None
