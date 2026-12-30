import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from steer_it import seen
from steer_it.masking import masked, masked_lines
from steer_it.report import RECORD
from steer_it.session import SourceError, state_folder

FOLDER, OLD, ABOUT, LOCK = "asks", "old", "box.json", "lock"
TASKS, READ, GIVEN = "tasks", "read", "given"
PARTS = {TASKS: True, READ: True, GIVEN: False}
DO, ANSWER, DECIDE = "do", "answer", "decide"
NO_SESSION = "none"
KEY = re.compile(r"(?:claude|codex|copilot)-[A-Za-z0-9_-]{1,64}")
FILE = re.compile(r"([1-9][0-9]{0,5})\.json")
HASH = re.compile(r"\b(?:[0-9a-f]{40}|[0-9a-f]{64})\b")
LARGEST = 32_768
MOST_OPEN, MOST_FILES, MOST_COMMANDS = 50, 500, 8
LONGEST, LONGEST_OPTION, LONGEST_COMMAND = 200, 120, 400
OPTIONS = range(2, 5)
KEPT_FOR = timedelta(days=30)
SAID, WITHDRAWN, REPLACED, CLOSED = "said", "withdrawn", "replaced", "closed"
FULL = f"{MOST_OPEN} tasks of this session wait for the person already. Close those that are no longer needed: steer ask --list, then steer ask --close NUMBER --note TEXT"
SAFE = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


@dataclass(frozen=True)
class Task:
    kind: str
    text: str
    why: str = ""
    commands: tuple[str, ...] = ()
    options: tuple[str, ...] = ()
    recommended: int | None = None
    record: str = ""
    opened_at: str = ""
    kept: str = ""
    closed: tuple[tuple[str, str], ...] = ()
    key: str = NO_SESSION
    number: int = 0

    @property
    def digest(self) -> str:
        shown = [self.kind, self.text, self.why, self.commands, self.options, self.recommended, self.record, self.opened_at, self.kept]
        return hashlib.sha256(json.dumps(shown).encode()).hexdigest()[:32]

    @property
    def how(self) -> str:
        return dict(self.closed).get("how", "")

    @property
    def asks(self) -> bool:
        return self.kind != DO

    def at(self) -> float | None:
        moment = _moment(self.opened_at)
        return moment.timestamp() if moment else None

    def age(self, now: datetime) -> timedelta:
        moment = _moment(self.opened_at)
        return now - moment if moment else timedelta()


def root() -> Path:
    return state_folder() / FOLDER


def key(tool: str, conversation: str) -> str:
    made = f"{tool}-{conversation}"
    if not KEY.fullmatch(made):
        raise SourceError("the id of this session is not one that STEER-IT can keep tasks for")
    return made


def keys() -> list[str]:
    try:
        return sorted(each.name for each in os.scandir(root()) if (each.name == NO_SESSION or KEY.fullmatch(each.name)) and each.is_dir(follow_symlinks=False))
    except OSError:
        return []


def make(name: str) -> Path:
    place = root() / name
    for part in PARTS:
        seen._private(place / part)
    return place


def begin(tool: str, conversation: str = "") -> Path:
    with _locked():
        _remove_empty()
        name = (conversation and (key(tool, conversation) if tool != "codex" else _known(conversation))) or key(tool, conversation if tool != "codex" else secrets.token_hex(16))
        before = about(name).get("conversations")
        place = make(name)
        held = [conversation] if conversation else []
        write(place / ABOUT, {"pid": os.getpid(), "pid_start": seen.started(os.getpid()), "conversations": list(dict.fromkeys([*(before if isinstance(before, list) else []), *held]))})
    return place


def about(name: str) -> dict:
    return _json(root() / name / ABOUT)


def conversations(name: str) -> list[str]:
    tool, _, conversation = name.partition("-")
    if tool != "codex":
        return [conversation] if conversation else []
    held = about(name).get("conversations")
    return [each for each in held if isinstance(each, str)] if isinstance(held, list) else []


def holds(name: str, thread: str) -> None:
    if thread in conversations(name):
        return
    with _locked():
        if saved := about(name):
            write(root() / name / ABOUT, {**saved, "conversations": [*conversations(name), thread]})


def running() -> dict[int, str]:
    found = {}
    for name in keys():
        if name.startswith("codex-") and seen.live(saved := about(name)):
            found[saved["pid"]] = name
    return found


def _known(thread: str) -> str:
    boxes = [name for name in keys() if name.startswith("codex-")]
    proven = [name for name in boxes if thread in conversations(name)]
    if proven:
        return max(proven, key=lambda name: _changed(root() / name / TASKS))
    named = [name for name in boxes if not conversations(name) and not seen.live(about(name)) and any(_json(place).get("thread") == thread for place in _files(name))]
    return named[0] if len(named) == 1 else ""


def _remove_empty() -> None:
    for name in keys():
        place = root() / name
        if (saved := about(name)) and not seen.live(saved) and not any(_files(name)):
            with contextlib.suppress(OSError):
                (place / READ / LOCK).unlink(missing_ok=True)
                for part in PARTS:
                    for each in (place / part).iterdir():
                        each.rmdir()
                for part in PARTS:
                    (place / part).rmdir()
                (place / ABOUT).unlink()
                place.rmdir()


def tasks(name: str) -> list[Task]:
    found = (_task(name, place) for place in _files(name))
    kept = [task for task in found if task]
    waiting = [task for task in kept if not task.closed]
    beyond = {task.number for task in waiting[MOST_OPEN:]}
    return [task for task in kept if task.number not in beyond]


def every() -> list[Task]:
    return [task for name in keys() for task in tasks(name)]


def add(name: str, task: Task, **claim: str) -> Task:
    if not (root() / name / TASKS).is_dir():
        make(name)
    before = tasks(name)
    _has_room(before)
    _forget(name, before)
    folder = root() / name / TASKS
    number = 1 + max((int(found[0]) for part in PARTS for each in _names(root() / name / part) if (found := re.match(r"[1-9][0-9]{0,5}(?=[.-])", each))), default=0)
    while True:
        made = replace(task, key=name, number=number)
        if write(folder / f"{number}.json", {**_raw(made), **claim}, once=True):
            return made
        number += 1


def keep(task: Task, note: str) -> Task:
    if task.closed:
        _has_room(tasks(task.key))
    return change(task, kept=note, closed=())


def _has_room(before: list[Task]) -> None:
    if sum(not one.closed for one in before) >= MOST_OPEN:
        raise SourceError(FULL)


def change(task: Task, **values: object) -> Task:
    changed = replace(task, **values)
    place = root() / task.key / TASKS / f"{task.number}.json"
    write(place, {**{name: value for name, value in _json(place).items() if name == "thread"}, **_raw(changed)})
    return changed


def close(task: Task, how: str, **more: str) -> Task:
    return change(task, closed=tuple({"how": how, "at": stamp_now(), **more}.items()))


def stamp() -> tuple[tuple[str, int], ...]:
    places = [root(), *(root() / name / part for name in keys() for part in (".", *PARTS))]
    return tuple((str(place), _changed(place)) for place in places)


def stamp_now() -> str:
    return seen.now().isoformat(timespec="seconds")


def line(name: str, text: str, longest: int = LONGEST) -> str:
    flat = seen.clean(text, longest + 1)
    if len(flat) > longest:
        raise SourceError(f"{name} needs at most {longest} characters")
    return safe(flat, longest)


def safe(text: str, longest: int = LONGEST) -> str:
    return masked_lines(seen.clean(text, len(text)))[:longest]


def command(text: str) -> str:
    if not is_command(text):
        raise SourceError(f"--command needs one line of at most {LONGEST_COMMAND} characters without control characters")
    plain = HASH.sub("x", text)
    if masked(plain) != plain:
        raise SourceError("--command holds a text that looks like a secret. Name a variable or a file in its place")
    return text.strip()


def is_command(text: object) -> bool:
    return isinstance(text, str) and bool(text.strip()) and len(text) <= LONGEST_COMMAND and not any(unicodedata.category(char).startswith("C") for char in text)


def move_old() -> None:
    if not any(each.endswith(".json") for each in _names(root())):
        return
    with _locked():
        for each in _names(root()):
            if each.endswith(".json"):
                _move(root() / each)


def _move(place: Path) -> None:
    found = _json(place)
    session, options = found.get("session"), found.get("choices")
    texts = tuple(safe(one["text"], LONGEST_OPTION) for one in options if isinstance(one, dict) and isinstance(one.get("text"), str)) if isinstance(options, list) else ()
    good = found.get("recommended")
    name = f"claude-{session}" if session else NO_SESSION
    if "closed_at" not in found and "resolved" not in found and isinstance(text := found.get("question"), str) and (name == NO_SESSION or KEY.fullmatch(name)):
        fits = len(texts) in OPTIONS
        task = Task(
            DECIDE if fits else ANSWER,
            safe(text),
            why="" if fits or not texts else safe(f"Options: {', '.join(texts)}"),
            options=texts if fits else (),
            recommended=int(good) if fits and isinstance(good, str) and good in map(str, range(1, len(texts) + 1)) else None,
            record=str(found.get("record")),
            opened_at=str(found.get("opened_at")),
        )
        if task.text and RECORD.fullmatch(task.record) and not any((one.record, one.opened_at, one.text) == (task.record, task.opened_at, task.text) for one in tasks(name)):
            add(name, task)
    seen._private(root() / OLD)
    os.replace(place, root() / OLD / place.name)


def _forget(name: str, before: list[Task]) -> None:
    for task in before:
        closed = _moment(dict(task.closed).get("at", ""))
        if closed and seen.now() - closed > KEPT_FOR:
            (root() / name / TASKS / f"{task.number}.json").unlink(missing_ok=True)


def _raw(task: Task) -> dict:
    return {
        "v": seen.FORMAT, "kind": task.kind, "text": task.text, "why": task.why, "commands": list(task.commands), "options": list(task.options),
        "recommended": task.recommended, "record": task.record, "opened_at": task.opened_at, "kept": task.kept, "closed": dict(task.closed),
    }


def _task(name: str, place: Path) -> Task | None:
    found = _json(place)
    texts = {field: seen.clean(value, LONGEST) if isinstance(value := found.get(field), str) else "" for field in ("text", "why", "record", "opened_at", "kept")}
    commands, options, good, closed = found.get("commands"), found.get("options"), found.get("recommended"), found.get("closed")
    kind = found.get("kind")
    if kind not in (DO, ANSWER, DECIDE) or not texts["text"] or texts["record"] and not RECORD.fullmatch(texts["record"]):
        return None
    if not isinstance(commands, list) or len(commands) > MOST_COMMANDS or not all(map(is_command, commands)) or commands and kind != DO:
        return None
    if not isinstance(options, list) or not all(isinstance(one, str) and seen.clean(one, LONGEST_OPTION) for one in options) or (len(options) in OPTIONS) != (kind == DECIDE) or options and kind != DECIDE:
        return None
    if good is not None and (type(good) is not int or not 1 <= good <= len(options)):
        return None
    ended = tuple((str(field), seen.clean(value, LONGEST)) for field, value in closed.items() if isinstance(value, str)) if isinstance(closed, dict) else ()
    return Task(kind, commands=tuple(commands), options=tuple(seen.clean(one, LONGEST_OPTION) for one in options), recommended=good, closed=ended, key=name, number=int(place.stem), **texts)


def _files(name: str) -> list[Path]:
    folder = root() / name / TASKS
    numbers = sorted(int(found[1]) for each in _names(folder) if (found := FILE.fullmatch(each)))
    return [folder / f"{number}.json" for number in numbers[-MOST_FILES:]]


def _names(folder: Path) -> list[str]:
    try:
        return os.listdir(folder)
    except OSError:
        return []


def _json(place: Path) -> dict:
    try:
        found = json.loads(_bytes(place))
    except (OSError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def _bytes(place: Path) -> bytes:
    handle = os.open(place, os.O_RDONLY | SAFE)
    try:
        held = os.fstat(handle)
        if not stat.S_ISREG(held.st_mode) or held.st_size > LARGEST:
            raise OSError("no plain small file")
        return os.read(handle, LARGEST)
    finally:
        os.close(handle)


def write(place: Path, record: dict, once: bool = False) -> bool:
    part = place.parent / f".{secrets.token_hex(16)}.part"
    handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | SAFE, 0o600)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(record, file, sort_keys=True)
            file.flush()
            os.fsync(file.fileno())
        if once:
            try:
                os.link(part, place)
            except FileExistsError:
                return False
        else:
            os.replace(part, place)
        _flush(place.parent)
        return True
    finally:
        part.unlink(missing_ok=True)


def _flush(folder: Path) -> None:
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _changed(place: Path) -> int:
    try:
        return place.stat().st_mtime_ns
    except OSError:
        return 0


def _moment(text: str) -> datetime | None:
    try:
        found = datetime.fromisoformat(text)
        return found if found.tzinfo and found.astimezone(UTC) else None
    except (ValueError, OverflowError):
        return None


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    seen._private(root())
    handle = os.open(root() / LOCK, os.O_RDWR | os.O_CREAT | SAFE, 0o600)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        os.close(handle)
