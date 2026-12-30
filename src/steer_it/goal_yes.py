import contextlib
import fcntl
import functools
import importlib.util
import json
import os
import re
import secrets
import stat
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from steer_it import bundle, goal, goal_request, goal_set, goals
from steer_it.session import SourceError, ledger_write, state_folder

FOLDER, LOCK, FORMAT = "goal-yes", "lock", 1
LARGEST, LIMIT = 1_048_576, 4096
MARKERS = tuple(dict.fromkeys((*goal_request.AGENTS, "BR_AGENT_NAME", "AI_AGENT")))
NAME = re.compile(r"[0-9a-f]{32}\.json")
PART = re.compile(r"\.[0-9a-f]{32}\.json\.part")
LEFT_OVER = 60
STANDING = "[standing goals of the workspace] STEER-IT keeps each goal and each change here. This task stays."
NOT_YET = "it is stored at the next look"
IN_THE_STORE = "it is in the task store by now, so it cannot be discarded"
NOT_KNOWN = "the task store cannot be read now, and it can hold this change already. Try again when it can be read"
ALTERED = "the task store holds it with other words, because it hides paths and secrets. Start it again without them"

type Open = Callable[[Path], "Store"]


class Store(goal.Ledger):
    def create(self) -> str:
        ledger_write(self.root)
        made = bundle.answer(self.root, "create", "--title", goals.TITLE, "--status", "deferred", "--field", f'labels=["{goals.LABEL}"]', "--field", "issue_type=task")
        return str(made.get("record"))


@dataclass(frozen=True)
class Kept:
    name: str
    at: str
    events: tuple[goals.Event, ...]
    why: str = ""

    def shown(self) -> tuple[goals.Event, ...]:
        return tuple(replace(event, at=self.at, waits=self.why or NOT_YET) for event in self.events)


def in_agent() -> bool:
    return any(os.environ.get(name) for name in MARKERS)


@functools.cache
def _masking() -> Callable[[str], str]:
    path = bundle.part("tracker") / "redact.py"
    spec = importlib.util.spec_from_file_location("steer_it_redact", path)
    if not path.is_file() or spec is None or spec.loader is None:
        raise SourceError("this copy of STEER-IT cannot check how the task store keeps a text. Install STEER-IT again")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.text


def fits(events: Sequence[goals.Event], scan: goal.Scan) -> None:
    for event in events:
        goals.checked(event)
        texts = {name: getattr(event, name) for name in goals.LONGEST}
        if long := next((name for name, text in texts.items() if name != "text" and "\n" in text), None):
            raise SourceError(f"the goal {event.title!r}: write {long} in one line")
        if not all(goal_set._shows(line) for text in texts.values() for line in text.split("\n")):
            raise SourceError(f"the goal {event.title!r} holds characters that a terminal does not show. Write it again without them")
        said = goals.note(event)
        goal._scan("\n".join(texts.values()), scan)
        if any(_masking()(text) != text for text in (said, *texts.values())):
            raise SourceError(f"the goal {event.title!r} holds a path of this computer or a secret, and the task store hides it. Write it in other words")
        if (size := len(said.encode("utf-8"))) > LIMIT:
            raise SourceError(f"the goal {event.title!r} is {size - LIMIT} bytes too long for the task store. Make its text shorter")


def keep(root: Path, events: Sequence[goals.Event]) -> Kept:
    if in_agent():
        raise SourceError("only a person says yes to a goal, so this does not run inside a coding agent")
    kept = Kept(f"{secrets.token_hex(16)}.json", datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z"), tuple(events))
    said = {"v": FORMAT, "root": str(root.resolve()), "at": kept.at, "notes": [goals.note(event) for event in events]}
    place = _place(make=True)
    part = place / f".{kept.name}.part"
    handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(said, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(part, place / kept.name)
        _settle_folder(place)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return kept


def waiting(root: Path) -> list[Kept]:
    place, mine = _place(), str(root.resolve())
    try:
        names = sorted(name for name in os.listdir(place) if NAME.fullmatch(name))
    except FileNotFoundError:
        return []
    found = [_read(place, name, mine) for name in names]
    return sorted((kept for kept in found if kept is not None), key=lambda one: (one.at, one.name))


def discard(root: Path, kept: Kept, store: Open = Store) -> None:
    place = _place()
    with _alone(place) as held:
        if not held:
            raise SourceError("another STEER-IT stores this change now. Look again in a moment")
        try:
            held_there = goals.joined(goals.notes(store(root))).keys
        except (SourceError, OSError, ValueError):
            raise SourceError(NOT_KNOWN) from None
        if kept.events and all(event.key in held_there for event in kept.events):
            raise SourceError(IN_THE_STORE)
        try:
            (place / kept.name).unlink()
        except FileNotFoundError:
            raise SourceError(IN_THE_STORE) from None
        _settle_folder(place)


def finish(root: Path, store: Open = Store) -> list[Kept]:
    if not in_agent():
        _sweep()
    if not waiting(root) or in_agent():
        return waiting(root)
    with _alone(_place()) as held:
        return [left for kept in waiting(root) if (left := _finished(root, kept, store))] if held else waiting(root)


def _sweep() -> None:
    with contextlib.suppress(OSError):
        for part in _place().glob(".*.json.part"):
            with contextlib.suppress(FileNotFoundError):
                if PART.fullmatch(part.name) and time.time() - part.lstat().st_mtime > LEFT_OVER:
                    part.unlink()


def _finished(root: Path, kept: Kept, store: Open) -> Kept | None:
    if not kept.events:
        return kept
    try:
        why = _stored(store(root), kept.events)
    except (SourceError, OSError, ValueError) as error:
        why = str(error) or type(error).__name__
    if why:
        return replace(kept, why=why)
    place = _place()
    (place / kept.name).unlink(missing_ok=True)
    _settle_folder(place)
    return None


def _stored(tracker: "Store", events: Sequence[goals.Event]) -> str:
    names = goals.records_of(tracker.every())
    target = names[0] if names else tracker.create()
    notes = [entry for name in names or [target] for entry in goal.notes_of(tracker.show(name))]
    if not any(str(entry.get("text")).startswith("[standing") for entry in notes):
        tracker.comment(target, STANDING)
    held = goals.joined(notes).keys
    missing = [event for event in events if event.key not in held]
    fresh = [event for event in missing if not _was_written(event, notes)]
    for event in fresh:
        tracker.comment(target, goals.note(event))
    if not missing:
        return ""
    held = goals.joined(goals.notes(tracker)).keys
    return "" if all(event.key in held for event in events) else ALTERED


def _was_written(event: goals.Event, notes: Sequence[dict]) -> bool:
    texts = (str(entry.get("text")) for entry in notes if goals.is_event(entry.get("text")) and not str(entry.get("writer")).startswith(goal.AGENT) and goals.parse(entry) is None)
    return any(event.id in text for text in texts)


def _place(make: bool = False) -> Path:
    place = state_folder() / FOLDER
    if make:
        place.mkdir(mode=0o700, parents=True, exist_ok=True)
    if place.is_symlink():
        raise SourceError(f"the folder {FOLDER} of STEER-IT is a link, so no goal is kept there")
    return place


def _settle_folder(place: Path) -> None:
    handle = os.open(place, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


@contextlib.contextmanager
def _alone(place: Path) -> Iterator[bool]:
    handle = os.open(place / LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(handle)


def _read(place: Path, name: str, mine: str) -> Kept | None:
    try:
        said = json.loads(_bytes(place / name))
        if not isinstance(said, dict) or said.get("root") != mine:
            return None
        events = tuple(goals.parse({"text": text}) for text in said["notes"])
        if said.get("v") != FORMAT or not events or None in events:
            raise ValueError
        return Kept(name, str(said["at"]), tuple(event for event in events if event is not None))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return Kept(name, "", (), "a kept change of a goal cannot be read")


def _bytes(path: Path) -> bytes:
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(handle, "rb") as file:
        held = os.fstat(file.fileno())
        if not stat.S_ISREG(held.st_mode) or held.st_size > LARGEST:
            raise OSError("no kept change")
        return file.read(LARGEST)
