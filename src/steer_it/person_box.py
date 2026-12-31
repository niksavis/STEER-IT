import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from steer_it import seen
from steer_it.masking import NAMES, masked, masked_lines
from steer_it.report import RECORD
from steer_it.session import SourceError, state_folder

FOLDER, OLD, ABOUT, LOCK = "asks", "old", "box.json", "lock"
TASKS, READ, GIVEN = "tasks", "read", "given"
PARTS = {TASKS: True, READ: True, GIVEN: False}
DO, ANSWER, DECIDE = "do", "answer", "decide"
NO_SESSION, CLAUDE = "none", "claude"
KEY = re.compile(r"(?:claude|codex|copilot)-[A-Za-z0-9_-]{1,64}")
FILE = re.compile(r"([1-9][0-9]{0,5})\.json")
KEPT = re.compile(r"([1-9][0-9]{0,5})(?:-[0-9a-f]{32})?\.json")
BEFORE = ".before"
HASH = re.compile(r"(?<![\w-])(?:[0-9a-f]{40}|[0-9a-f]{64})(?![\w-])")
SPOKEN = re.compile(rf"(?i)(?:{NAMES})(?=[\w-]*\s+[^\s:=])")
WALLED = ("codex-", "copilot-")
BUSY = "the session that asked uses its tasks at this moment. Try again"
LARGEST = 32_768
MOST_OPEN, MOST_FILES, MOST_COMMANDS, MOST_LATER = 50, 500, 8, 200
LONGEST, LONGEST_COMMAND = 200, 400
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
    again: int = 0
    key: str = NO_SESSION
    number: int = 0
    answered: bool = False

    @property
    def digest(self) -> str:
        shown = [self.kind, self.text, self.why, self.commands, self.options, self.recommended, self.record, self.opened_at, self.kept, self.again]
        return hashlib.sha256(json.dumps(shown).encode()).hexdigest()[:32]

    @property
    def file(self) -> str:
        return f"{self.number}-{self.digest}.json"

    @property
    def is_open(self) -> bool:
        return not self.closed and not self.answered

    @property
    def how(self) -> str:
        return dict(self.closed).get("how", "")

    @property
    def asks(self) -> bool:
        return self.kind != DO

    def at(self) -> float | None:
        moment = moment_of(self.opened_at)
        return moment.timestamp() if moment else None

    def age(self, now: datetime) -> timedelta:
        moment = moment_of(self.opened_at)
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


def of(tool: str, conversation: str) -> str:
    if tool == "codex":
        return _owned(conversation)
    name = key(tool, conversation)
    if tool != CLAUDE or name in (boxes := keys()):
        return name
    return next((each for each in boxes if conversation in _later(each)), name)


def begin(tool: str, conversation: str = "") -> Path:
    with locked():
        _remove_empty()
        name = of(tool, conversation)
        taken = tool == "codex" and bool(name) and seen.live(about(name))
        if not name or taken:
            name = key(tool, secrets.token_hex(16))
        held = dict.fromkeys([*(conversations(name) if tool == "codex" else []), *([conversation] if conversation else [])])
        _renew(name)
        place = make(name)
        write(place / ABOUT, {"pid": os.getpid(), "pid_start": seen.started(os.getpid()), "owner": "" if taken else conversation, "conversations": list(held)})
    return place


def about(name: str) -> dict:
    return read(root() / name / ABOUT)


def process_of(name: str) -> tuple[object, object]:
    saved = about(name)
    return saved.get("pid"), saved.get("pid_start")


def belongs(name: str, process: tuple[int, int] | None) -> None:
    pid, began = process or (None, None)
    write(root() / name / ABOUT, {"pid": pid, "pid_start": began, "conversations": _later(name)})


def goes_on(name: str, conversation: str) -> None:
    write(root() / name / ABOUT, {**about(name), "conversations": [conversation, *_later(name)][:MOST_LATER]})


def conversations(name: str) -> list[str]:
    tool, _, conversation = name.partition("-")
    if tool == "codex":
        return _held(name)
    return [*_later(name), conversation] if conversation else []


def _later(name: str) -> list[str]:
    return _held(name) if name.startswith(f"{CLAUDE}-") else []


def _held(name: str) -> list[str]:
    held = about(name).get("conversations")
    return [each for each in held if isinstance(each, str)] if isinstance(held, list) else []


def holds(name: str, threads: list[str]) -> None:
    if set(threads) <= set(conversations(name)):
        return
    with locked():
        if saved := about(name):
            before = conversations(name)
            first = not before and len(threads) == 1 and not _owned(threads[0])
            write(root() / name / ABOUT, {**saved, "owner": threads[0] if first else saved.get("owner", ""), "conversations": list(dict.fromkeys([*before, *threads]))})


def running() -> dict[int, str]:
    found = {}
    for name in keys():
        if name.startswith("codex-") and seen.live(saved := about(name)):
            found[saved["pid"]] = name
    return found


def _owned(thread: str) -> str:
    return next((name for name in keys() if thread and name.startswith("codex-") and about(name).get("owner") == thread), "")


def _renew(name: str) -> None:
    for part, is_open in PARTS.items():
        here, before = root() / name / part, root() / name / f"{part}{BEFORE}"
        if not os.path.lexists(before):
            if not os.path.lexists(here):
                continue
            os.rename(here, before)
        os.chmod(before, 0o700)
        seen._private(here)
        every, copied = _numbered(before, KEPT), 0
        for each in every[-MOST_FILES if is_open else 0:]:
            try:
                raw = _bytes(before / each)
            except OSError:
                continue
            _put_down(here / each, raw)
            copied += 1
        flush(here)
        _drop(before, all_copied=copied == len(every))


def _drop(folder: Path, all_copied: bool) -> None:
    for each in _names(folder) if all_copied else ():
        with contextlib.suppress(OSError):
            (folder / each).unlink()
    try:
        folder.rmdir()
    except OSError:
        seen._private(root() / OLD)
        os.rename(folder, root() / OLD / f"{folder.parent.name}.{folder.name}.{secrets.token_hex(8)}")


def _remove_empty() -> None:
    for name in keys():
        place = root() / name
        if not (saved := about(name)) or seen.live(saved):
            continue
        if not _files(name) and not any(each.endswith(BEFORE) for each in _names(place)):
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
    given = set(_names(root() / name / GIVEN))
    kept = [replace(task, answered=task.file in given) for place in _files(name) if (task := _task(name, place))]
    waiting = [task for task in kept if task.is_open] if name.startswith(WALLED) else []
    beyond = {task.number for task in waiting[MOST_OPEN:]}
    return [task for task in kept if task.number not in beyond]


def every() -> list[Task]:
    return [task for name in keys() for task in tasks(name)]


def add(name: str, task: Task) -> Task:
    before = tasks(name)
    _has_room(before)
    made = _put(name, task)
    _forget(name, before)
    return made


def _put(name: str, task: Task) -> Task:
    if not (root() / name / TASKS).is_dir():
        make(name)
    folder = root() / name / TASKS
    number = 1 + max((int(found[0]) for part in PARTS for each in _names(root() / name / part) if (found := re.match(r"[1-9][0-9]{0,5}(?=[.-])", each))), default=0)
    while True:
        made = replace(task, key=name, number=number)
        if write(folder / f"{number}.json", _raw(made), once=True):
            return made
        number += 1


def keep(task: Task, note: str) -> Task:
    if task.closed:
        _has_room(tasks(task.key))
    return change(task, kept=note, closed=(), again=task.again + 1)


def _has_room(before: list[Task]) -> None:
    if sum(one.is_open for one in before) >= MOST_OPEN:
        raise SourceError(FULL)


def change(task: Task, waits: bool = True, **values: object) -> Task:
    from steer_it import person_answer

    with hold(task.key, waits) as is_held:
        if not is_held:
            raise SourceError(BUSY)
        if os.path.lexists(root() / task.key / GIVEN / task.file) and not os.path.lexists(root() / task.key / READ / task.file) and (answer := person_answer.of(task)):
            raise SourceError(person_answer.COMES.format(number=task.number) if answer.own else f"the person answered task {task.number} already. Read the answer first: steer ask --wait")
        return save(replace(task, **values))


def save(task: Task) -> Task:
    write(root() / task.key / TASKS / f"{task.number}.json", _raw(task))
    return task


def close(task: Task, how: str, waits: bool = True, **more: str) -> Task:
    return change(task, waits, closed=tuple({"how": how, "at": stamp_now(), **more}.items()))


def stamp() -> tuple[tuple[str, int], ...]:
    places = [root(), *(root() / name / part for name in keys() for part in (".", *PARTS))]
    return tuple((str(place), _changed(place)) for place in places)


def stamp_now() -> str:
    return seen.now().isoformat(timespec="seconds")


def line(name: str, text: str) -> str:
    return safe(_flat(name, text))


def option(text: str) -> str:
    flat = _flat("--options: each option", text)
    if not is_plain(flat):
        raise SourceError("--options holds a text that looks like a secret. Write the option in other words")
    return flat


def _flat(name: str, text: str) -> str:
    flat = seen.clean(text, LONGEST + 1)
    if len(flat) > LONGEST:
        raise SourceError(f"{name} needs at most {LONGEST} characters")
    return flat


def is_plain(text: str) -> bool:
    spoken = SPOKEN.sub("x", text)
    return masked(spoken) == spoken


def safe(text: str) -> str:
    return masked_lines(seen.clean(text, len(text)))[:LONGEST]


def command(text: str) -> str:
    if not is_command(text):
        raise SourceError(f"--command needs one line of at most {LONGEST_COMMAND} characters without control characters or characters that do not show")
    plain = HASH.sub("x", text)
    if masked(plain) != plain:
        raise SourceError("--command holds a text that looks like a secret. Name a variable or a file in its place")
    return text.strip()


def is_command(text: object) -> bool:
    return isinstance(text, str) and bool(text.strip()) and len(text) <= LONGEST_COMMAND and seen.shows(text)


def move_old() -> None:
    if not any(each.endswith(".json") for each in _names(root())):
        return
    with locked():
        for each in _names(root()):
            if each.endswith(".json"):
                _move(root() / each)


def _move(place: Path) -> None:
    found = read(place)
    session, options = found.get("session"), found.get("choices")
    texts = tuple(text if is_plain(text := seen.clean(one["text"], LONGEST)) else safe(text) for one in options if isinstance(one, dict) and isinstance(one.get("text"), str)) if isinstance(options, list) else ()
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
            _put(name, task)
    seen._private(root() / OLD)
    os.replace(place, root() / OLD / place.name)


def _forget(name: str, before: list[Task]) -> None:
    for task in before:
        closed = moment_of(dict(task.closed).get("at", ""))
        if closed and seen.now() - closed > KEPT_FOR:
            (root() / name / TASKS / f"{task.number}.json").unlink(missing_ok=True)


def _raw(task: Task) -> dict:
    return {
        "v": seen.FORMAT, "kind": task.kind, "text": task.text, "why": task.why, "commands": list(task.commands), "options": list(task.options),
        "recommended": task.recommended, "record": task.record, "opened_at": task.opened_at, "kept": task.kept, "again": task.again, "closed": dict(task.closed),
    }


def _task(name: str, place: Path) -> Task | None:
    found = read(place)
    texts = {field: seen.clean(value, LONGEST) if isinstance(value := found.get(field), str) else "" for field in ("text", "why", "record", "opened_at", "kept")}
    commands, options, good, closed = found.get("commands"), found.get("options"), found.get("recommended"), found.get("closed")
    kind, again = found.get("kind"), found.get("again", 0)
    if kind not in (DO, ANSWER, DECIDE) or not texts["text"] or texts["record"] and not RECORD.fullmatch(texts["record"]):
        return None
    if not isinstance(commands, list) or len(commands) > MOST_COMMANDS or not all(map(is_command, commands)) or commands and kind == ANSWER:
        return None
    if not isinstance(options, list) or not all(isinstance(one, str) and seen.clean(one, LONGEST) for one in options) or (len(options) in OPTIONS) != (kind == DECIDE) or options and kind != DECIDE:
        return None
    if type(again) is not int:
        return None
    if good is not None and (type(good) is not int or not 1 <= good <= len(options)):
        return None
    ended = tuple((str(field), seen.clean(value, LONGEST)) for field, value in closed.items() if isinstance(value, str)) if isinstance(closed, dict) else ()
    return Task(kind, commands=tuple(commands), options=tuple(seen.clean(one, LONGEST) for one in options), recommended=good, closed=ended, again=again, key=name, number=int(place.stem), **texts)


def _files(name: str) -> list[Path]:
    folder = root() / name / TASKS
    return [folder / each for each in _numbered(folder, FILE)[-MOST_FILES if name.startswith(WALLED) else 0:]]


def _numbered(folder: Path, form: re.Pattern[str]) -> list[str]:
    return sorted((each for each in _names(folder) if form.fullmatch(each)), key=lambda each: int(re.split("[.-]", each)[0]))


def _names(folder: Path) -> list[str]:
    try:
        return os.listdir(folder)
    except OSError:
        return []


def read(place: Path) -> dict:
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
    is_new = _put_down(place, json.dumps(record, sort_keys=True).encode(), once)
    flush(place.parent)
    return is_new


def _put_down(place: Path, raw: bytes, once: bool = False) -> bool:
    part = place.parent / f".{secrets.token_hex(16)}.part"
    handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | SAFE, 0o600)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        if once:
            try:
                os.link(part, place)
            except FileExistsError:
                return False
        else:
            os.replace(part, place)
        return True
    finally:
        part.unlink(missing_ok=True)


def flush(folder: Path) -> None:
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


def moment_of(text: str) -> datetime | None:
    try:
        found = datetime.fromisoformat(text)
        return found if found.tzinfo and found.astimezone(UTC) and found.astimezone() else None
    except (ValueError, OverflowError):
        return None


@contextlib.contextmanager
def hold(name: str, waits: bool = True) -> Iterator[bool]:
    handle = os.open(root() / name / READ / LOCK, os.O_RDWR | os.O_CREAT | SAFE, 0o600)
    try:
        yield _takes(handle, waits)
    finally:
        os.close(handle)


def _takes(handle: int, waits: bool) -> bool:
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if waits else fcntl.LOCK_NB))
    except BlockingIOError:
        return False
    return True


@contextlib.contextmanager
def locked() -> Iterator[None]:
    seen._private(root())
    handle = os.open(root() / LOCK, os.O_RDWR | os.O_CREAT | SAFE, 0o600)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        os.close(handle)
