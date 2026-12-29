import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import shlex
import stat
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from steer_it import beside, boxes, seat
from steer_it.session import SourceError, checked_name, private, state_folder

BOOT = Path("/proc/sys/kernel/random/boot_id")
CLOSED, STARTS = "closed", "starts"
RUNS, ENDED, UNKNOWN = seat.RUNS, "ended, not opened again", seat.UNKNOWN
PROCESS = {"pid": int, "began": int, "boot": str}
GIVEN = ("tool", "role", "parent", "conversation", "folder", "start", "tab")
TEXTS = ("role", "parent", "conversation", "key", "line")
FIELDS = {"name", "number", "open", "process", "starter", "key", *GIVEN}
LARGEST = 1_000_000


class Ticket(NamedTuple):
    name: str
    number: int
    key: str


def add(name: str, *, tool: str, folder: str, instead: str | None = None, **given: object) -> Ticket:
    with _lock():
        old = read(name) or {}
        if why := old and busy(old):
            raise SourceError(why)
        if old.get("open"):
            raise SourceError(f"the name {name} belongs to a session that ended and was not opened again. Choose another name")
        values = {**dict.fromkeys(GIVEN), **given, "tool": tool, "folder": folder}
        if not _goes_on(old, values, instead):
            boxes.refusal(name)
        line = line_of(old) if _same(old, values, instead) else secrets.token_hex(8)
        return _begin({**old, **values, "name": name, "number": old.get("number", 0) + 1, "line": line})


def line_of(entry: dict) -> str:
    return entry.get("line") or str(entry["number"])


def _same(old: dict, new: dict, instead: str | None) -> bool:
    return bool(old.get("conversation")) and old["conversation"] in (new["conversation"], instead) and old["tool"] == new["tool"]


def _goes_on(old: dict, new: dict, instead: str | None) -> bool:
    return _same(old, new, instead) and (not isinstance(old["start"], dict) or old["start"] == new["start"])


def again(name: str, **changes: object) -> Ticket:
    with _lock():
        old = read(name)
        if old is None or not old["open"]:
            raise SourceError(f"STEER-IT keeps no open session with the name {name}")
        if why := busy(old):
            raise SourceError(why)
        return _begin({**old, **changes, "number": old["number"] + 1, "line": line_of(old)})


def enter(name: str, number: int, key: str, pid: int | None = None) -> dict:
    with _lock():
        entry = read(name)
        if entry is None or not entry["open"] or entry["number"] != number or entry["process"] or not hmac.compare_digest(entry.get("key") or "", _mark(key)):
            raise SourceError(f"nothing starts here, because no start of {name} waits for this process")
        own = process(pid or os.getpid())
        if own is None:
            raise SourceError(f"nothing starts here, because STEER-IT cannot read the start time of this process, so it could not tell later whether {name} runs")
        if other := next((each["name"] for each in every()[0] if is_of(each, own)), None):
            raise SourceError(f"nothing starts here, because this process belongs to the session {other} already")
        entry |= {"process": own, "starter": None, "key": None}
        _write(entry)
        return entry


def give_up(ticket: Ticket) -> None:
    with _lock():
        entry = read(ticket.name)
        if entry and entry["number"] == ticket.number and not entry["process"]:
            _write(entry | {"starter": None, "key": None})


def put_back(ticket: Ticket, old: dict) -> None:
    with _lock():
        entry = read(ticket.name)
        if entry and entry["number"] == ticket.number and not entry["process"]:
            _write(old | {"number": ticket.number, "line": line_of(old), "starter": None, "key": None})


def saw(ticket: Ticket) -> None:
    with _lock():
        entry = read(ticket.name)
        if entry and entry["number"] == ticket.number and entry["process"]:
            _write(entry | {"unseen": False})


def talks(before: dict, conversation: str) -> None:
    with _lock():
        entry = read(before["name"])
        if entry and entry["number"] == before["number"] and entry["process"] == before["process"]:
            _write(entry | {"conversation": conversation})


def not_this_one(ticket: Ticket, wrong: dict) -> None:
    with _lock():
        entry = read(ticket.name)
        if entry and entry["number"] == ticket.number and entry["process"] == wrong:
            _write(entry | {"process": None, "starter": None, "key": None})


def close(name: str, number: int, free: bool = False) -> boxes.Freed | None:
    with _lock():
        entry = read(name)
        if entry is None or entry["number"] != number:
            raise SourceError(f"the session {name} changed in the meantime")
        if why := busy(entry):
            raise SourceError(why)
        freed = boxes.free(name) if free else None
        _write(entry | {"open": False, "starter": None, "key": None})
        boxes.closed(name)
        return freed


def mend() -> None:
    if all(boxes.fits(entry["name"], entry["open"]) for entry in every()[0]):
        return
    with contextlib.suppress(SourceError), _lock():
        for entry in every()[0]:
            (boxes.ready if entry["open"] else boxes.closed)(entry["name"])


def state(entry: dict) -> str:
    if not entry["open"]:
        return CLOSED
    if entry["process"]:
        return now(entry["process"])
    starter = now(entry["starter"]) if entry.get("starter") else ENDED
    return STARTS if starter == RUNS else starter


def is_of(entry: dict, asked: dict) -> bool:
    return bool(entry["process"]) and all(entry["process"][field] == asked[field] for field in PROCESS)


def process(pid: int) -> dict | None:
    began = seat.started(pid)
    if began is None:
        return None
    if not (here := _boot()):
        raise SourceError(f"STEER-IT cannot tell this start of the computer from an earlier one. Look at the file: {BOOT}")
    return {"pid": pid, "began": began, "boot": here}


def now(kept: dict) -> str:
    if not (here := _boot()):
        return UNKNOWN
    if here != kept["boot"]:
        return ENDED
    return {seat.RUNS: RUNS, seat.ENDED: ENDED}.get(seat.runs(kept["pid"], kept["began"]), UNKNOWN)


def _boot() -> str:
    try:
        return BOOT.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def read(name: str) -> dict | None:
    return _kept(place(name))


def every() -> tuple[list[dict], list[SourceError]]:
    found, wrong = [], []
    try:
        names = os.listdir(folder())
    except OSError as error:
        return [], [] if isinstance(error, FileNotFoundError) and _nothing_at(folder()) else [_no_list(error)]
    for name in sorted(names):
        try:
            if name.endswith(".json") and (entry := _kept(folder() / name)):
                found.append(entry)
        except SourceError as error:
            wrong.append(error)
    return found, wrong


def set_aside(name: str) -> Path:
    with _lock():
        file = next((each for each in folder().glob("*.json") if each.stem == name), None)
        if file is None:
            raise SourceError(f"the list of STEER-IT has no file with the name {name}, so nothing changed")
        with contextlib.suppress(SourceError):
            if read(name):
                raise ValueError(f"STEER-IT can read its entry of the session {name}, so the file stays where it is")
        if boxes.in_use(name):
            boxes.free(name)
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


def _kept(file: Path) -> dict | None:
    try:
        seal, _, text = _content(file).partition(b"\n")
        entry = json.loads(text) if hmac.compare_digest(seal, _seal(text)) else None
        if isinstance(entry, dict) and _whole(entry) and entry["name"] == file.stem and _packed(entry):
            return entry
    except FileNotFoundError:
        if _nothing_at(file):
            return None
    except (OSError, ValueError, RecursionError):
        pass
    raise _damaged(file)


def _content(file: Path) -> bytes:
    handle = os.open(file, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise ValueError
        with open(handle, "rb", closefd=False) as kept:
            content = kept.read(LARGEST + 1)
    finally:
        os.close(handle)
    if len(content) > LARGEST:
        raise ValueError
    return content


def _packed(entry: dict) -> bytes:
    text = json.dumps(entry, sort_keys=True).encode()
    return _seal(text) + b"\n" + text


def _seal(text: bytes) -> bytes:
    return hashlib.sha256(text).hexdigest().encode()


def _nothing_at(path: Path) -> bool:
    return next(each.is_dir() for each in path.parents if os.path.lexists(each)) and not path.is_symlink()


def _no_list(error: OSError) -> SourceError:
    return SourceError(f"STEER-IT cannot read its list of sessions ({error.strerror}), so it proves no role and starts nothing. Look at the folder: {folder()}")


def busy(entry: dict) -> str:
    name, found = entry["name"], now(entry["process"]) if entry["process"] else state(entry)
    return {
        RUNS: f"{name} runs already",
        STARTS: f"another start of {name} is under way",
        UNKNOWN: f"STEER-IT cannot tell if {name} still runs, so it starts and closes nothing",
    }.get(found, "")


def _damaged(file: Path) -> SourceError:
    return SourceError(f"STEER-IT cannot read its entry of the session {file.stem}, so it treats the session as running and starts nothing. Look at the file: {file}. A person moves it aside in a terminal, and it is kept: steer set-aside {shlex.quote(file.stem)}")


def _begin(entry: dict) -> Ticket:
    key, starter = secrets.token_hex(16), process(os.getpid())
    if starter is None:
        raise SourceError(f"nothing starts here, because STEER-IT cannot read the start time of this process, so it could not tell later whether the start of {entry['name']} goes on")
    _write(entry | {"open": True, "process": None, "starter": starter, "key": _mark(key), "unseen": bool(entry["conversation"])})
    boxes.ready(entry["name"])
    return Ticket(entry["name"], entry["number"], key)


def _mark(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()


def _whole(entry: dict) -> bool:
    return (
        entry.keys() >= FIELDS
        and type(entry["number"]) is int
        and entry["number"] > 0
        and type(entry["open"]) is type(entry.get("unseen", False)) is bool
        and all(entry.get(name) is None or _is_process(entry[name]) for name in ("process", "starter"))
        and all(isinstance(entry.get(name), str) for name in ("tool", "folder"))
        and all(entry.get(name) is None or isinstance(entry[name], str) for name in TEXTS)
        and (entry.get("key") or "").isascii()
    )


def _is_process(kept: object) -> bool:
    return isinstance(kept, dict) and all(type(kept.get(name)) is kind for name, kind in PROCESS.items())


@contextlib.contextmanager
def _lock() -> Iterator[None]:
    try:
        for each in (*reversed(folder().parents), folder()):
            if not each.is_dir():
                each.mkdir(mode=0o700, exist_ok=True)
        lock = open(folder().parent / "lock", "a", opener=private)
    except OSError as error:
        raise _no_list(error) from None
    with lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def _opened(folder: Path) -> Iterator[int]:
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield handle
    finally:
        os.close(handle)


def flush(folder: Path) -> None:
    with _opened(folder) as handle:
        os.fsync(handle)


def _write(entry: dict) -> None:
    target = place(entry["name"])
    try:
        content = _packed(entry) if _whole(entry) else b""
    except (TypeError, ValueError, RecursionError):
        content = b""
    if not 0 < len(content) <= LARGEST:
        raise SourceError(f"STEER-IT cannot keep the session {entry['name']}: a value has the wrong form or is too long. The file stays as it was: {target}")
    try:
        _replace(target, content)
    except OSError as error:
        raise SourceError(f"STEER-IT cannot save its entry of the session {entry['name']}: {error.strerror}. The file: {target}") from None


def _replace(target: Path, content: bytes) -> None:
    with _opened(target.parent) as folder:
        handle, part = tempfile.mkstemp(dir=target.parent, prefix=".", suffix=".part")
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            os.replace(part, target)
            os.fsync(folder)
        finally:
            Path(part).unlink(missing_ok=True)
