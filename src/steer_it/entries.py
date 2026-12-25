import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import shlex
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from steer_it import beside, seat
from steer_it.session import SourceError, checked_name, private, state_folder

BOOT = Path("/proc/sys/kernel/random/boot_id")
CLOSED, STARTS, RUNS, ENDED = "closed", "starts", "runs", "ended, not opened again"
PROCESS = {"pid": int, "began": int, "boot": str}
GIVEN = ("tool", "role", "parent", "conversation", "folder", "start", "tab")
TEXTS = ("role", "parent", "conversation", "key")
LEADS = ("orchestrator", "overseer")


class Ticket(NamedTuple):
    name: str
    number: int
    key: str


def add(name: str, *, tool: str, folder: str, **given: object) -> Ticket:
    with _lock():
        old = read(name) or {}
        if old.get("open"):
            raise SourceError(_busy(old) or f"the name {name} belongs to a session that ended and was not opened again. Choose another name")
        values = {**dict.fromkeys(GIVEN), **given, "tool": tool, "folder": folder}
        _one_lead(name, values["role"])
        return _begin({**old, **values, "name": name, "number": old.get("number", 0) + 1})


def again(name: str, **changes: object) -> Ticket:
    with _lock():
        old = read(name)
        if old is None or not old["open"]:
            raise SourceError(f"STEER-IT keeps no open session with the name {name}")
        if why := _busy(old):
            raise SourceError(why)
        _one_lead(name, changes.get("role", old["role"]))
        return _begin({**old, **changes, "number": old["number"] + 1})


def enter(name: str, number: int, key: str) -> dict:
    with _lock():
        entry = read(name)
        if entry is None or not entry["open"] or entry["number"] != number or entry["process"] or not hmac.compare_digest(entry.get("key") or "", _mark(key)):
            raise SourceError(f"nothing starts here, because no start of {name} waits for this process")
        own = process(os.getpid())
        if own is None:
            raise SourceError(f"nothing starts here, because STEER-IT cannot read the start time of this process, so it could not tell later whether {name} runs")
        entry |= {"process": own, "starter": None, "key": None}
        _write(entry)
        return entry


def give_up(ticket: Ticket) -> None:
    with _lock():
        entry = read(ticket.name)
        if entry and entry["number"] == ticket.number and not entry["process"]:
            _write(entry | {"starter": None, "key": None})


def close(name: str, number: int) -> None:
    with _lock():
        entry = read(name)
        if entry is None or entry["number"] != number:
            raise SourceError(f"the session {name} changed in the meantime")
        if why := _busy(entry):
            raise SourceError(why)
        _write(entry | {"open": False, "process": None, "starter": None, "key": None})


def state(entry: dict) -> str:
    if not entry["open"]:
        return CLOSED
    if entry["process"]:
        return RUNS if lives(entry["process"]) else ENDED
    return STARTS if entry.get("starter") and lives(entry["starter"]) else ENDED


def process(pid: int) -> dict | None:
    began = seat.started(pid)
    try:
        return None if began is None else {"pid": pid, "began": began, "boot": BOOT.read_text(encoding="utf-8").strip()}
    except OSError as error:
        raise SourceError(f"STEER-IT cannot tell this start of the computer from an earlier one: {error.strerror}") from None


def lives(kept: dict) -> bool:
    return process(kept["pid"]) == {name: kept[name] for name in PROCESS}


def read(name: str) -> dict | None:
    target = place(name)
    try:
        entry = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if not target.is_symlink():
            return None
        entry = None
    except (OSError, ValueError, RecursionError):
        entry = None
    if not isinstance(entry, dict) or entry.get("name") != name or not _whole(entry):
        raise _damaged(target)
    return entry


def every() -> tuple[list[dict], list[SourceError]]:
    found, wrong = [], []
    for file in sorted(folder().glob("*.json")):
        try:
            if entry := read(file.stem):
                found.append(entry)
        except SourceError:
            wrong.append(_damaged(file))
    return found, wrong


def sound_for(role: object) -> None:
    if role in LEADS and (wrong := every()[1]):
        raise wrong[0]


def set_aside(name: str) -> Path:
    with _lock():
        file = next((each for each in folder().glob("*.json") if each.stem == name), None)
        if file is None:
            raise SourceError(f"the list of STEER-IT has no file with the name {name}, so nothing changed")
        with contextlib.suppress(SourceError):
            if read(name):
                raise ValueError(f"STEER-IT can read its entry of the session {name}, so the file stays where it is")
        kept = folder().parent / "set-aside"
        kept.mkdir(mode=0o700, exist_ok=True)
        target = kept / f"{name}.{time.time_ns()}.json"
        os.rename(file, target)
        flush(kept)
        flush(folder())
        return target


def folder() -> Path:
    return state_folder() / "network" / "sessions"


def used_by(pid: int) -> bool:
    try:
        theirs = dict(os.fsdecode(line).partition("=")[::2] for line in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"))
    except OSError:
        return False
    places = [each.get("XDG_STATE_HOME") or os.path.join(home, ".local", "state") if (home := each.get("HOME")) else "" for each in (theirs, os.environ)]
    same_version = theirs.get(beside.VARIABLE, "") == os.environ.get(beside.VARIABLE, "")
    return same_version and all(map(os.path.isabs, places)) and os.path.realpath(places[0]) == os.path.realpath(places[1])


def place(name: str) -> Path:
    if not name or name.startswith(".") or "/" in name:
        raise SourceError("this name cannot be the name of a session")
    return folder() / f"{checked_name(name)}.json"


def _busy(entry: dict) -> str:
    now = state(entry)
    return {RUNS: f"{entry['name']} runs already", STARTS: f"another start of {entry['name']} is under way"}.get(now, "")


def _one_lead(name: str, role: object) -> None:
    if role not in LEADS:
        return
    sound_for(role)
    found, _ = every()
    if other := next((entry["name"] for entry in found if entry["open"] and entry["role"] == role and entry["name"] != name), None):
        raise SourceError(f"{other} holds the role {role} already. Open it again or go on with it: steer restart {other}")


def _damaged(file: Path) -> SourceError:
    return SourceError(f"STEER-IT cannot read its entry of the session {file.stem}, so it treats the session as running and starts nothing. Look at the file: {file}. This moves it aside and keeps it: steer set-aside {shlex.quote(file.stem)}")


def _begin(entry: dict) -> Ticket:
    key = secrets.token_hex(16)
    _write(entry | {"open": True, "process": None, "starter": process(os.getpid()), "key": _mark(key)})
    return Ticket(entry["name"], entry["number"], key)


def _mark(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _whole(entry: dict) -> bool:
    return (
        type(entry.get("number")) is int
        and entry["number"] > 0
        and type(entry.get("open")) is bool
        and "process" in entry
        and all(entry.get(name) is None or _is_process(entry[name]) for name in ("process", "starter"))
        and all(isinstance(entry.get(name), str) for name in ("tool", "folder"))
        and all(entry.get(name) is None or isinstance(entry[name], str) for name in TEXTS)
        and (entry.get("key") or "").isascii()
    )


def _is_process(kept: object) -> bool:
    return isinstance(kept, dict) and all(type(kept.get(name)) is kind for name, kind in PROCESS.items())


@contextlib.contextmanager
def _lock() -> Iterator[None]:
    folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(folder().parent / "lock", "a", opener=private) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def flush(folder: Path) -> None:
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _write(entry: dict) -> None:
    target = place(entry["name"])
    if not _whole(entry):
        raise SourceError(f"STEER-IT cannot keep the session {entry['name']}: a value has the wrong form")
    handle, part = tempfile.mkstemp(dir=target.parent, prefix=".", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(entry, file, sort_keys=True)
            file.flush()
            os.fsync(file.fileno())
        os.replace(part, target)
        flush(target.parent)
    finally:
        Path(part).unlink(missing_ok=True)
