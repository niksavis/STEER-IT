import contextlib
import fcntl
import hashlib
import json
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

from steer_it.session import state_folder, visible
from steer_it.transcript import Answer

FILE, LOCK, FORMAT = "settled-questions.json", "settled-questions.lock", 1
MOST, LARGEST = 400, 200_000

type Saved = dict[str, dict[str, float]]
type Part = tuple[Answer, float | None]


class _Kept:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.stamp: tuple[str, int, int, int] | None = None
        self.saved: Saved = {"marks": {}, "until": {}}

    def read(self) -> Saved:
        place = state_folder() / FILE
        with self.lock:
            try:
                found = place.stat()
            except OSError:
                self.stamp, self.saved = None, {"marks": {}, "until": {}}
                return self.saved
            stamp = (str(place), found.st_ino, found.st_mtime_ns, found.st_size)
            if stamp != self.stamp:
                self.stamp, self.saved = stamp, _read(place)
            return self.saved


KEPT = _Kept()


def has(tool: str, identity: str, at: float | None, line: str) -> bool:
    saved = KEPT.read()
    until = saved["until"].get(_mark(tool, identity))
    return _mark(tool, identity, line if at is None else at) in saved["marks"] or (until is not None and at is not None and at <= until)


def left(tool: str, identity: str, parts: Sequence[Part]) -> list[Part]:
    return [(answer, at) for answer, at in parts if not has(tool, identity, at, visible(answer.line).strip())]


def taken_away(tool: str, identity: str, at: float | None, line: str) -> bool:
    return _mark(tool, identity, line if at is None else at) in KEPT.read()["marks"]


def settle(tool: str, identity: str, at: float | None, line: str) -> bool:
    return bool(identity) and _change("marks", _mark(tool, identity, line if at is None else at))


def back(tool: str, identity: str, at: float | None, line: str) -> bool:
    return _change("marks", _mark(tool, identity, line if at is None else at), stays=False)


def withdraw(tool: str, identity: str) -> bool:
    return bool(identity) and _change("until", _mark(tool, identity))


def _mark(*parts: str | float) -> str:
    return hashlib.sha256(json.dumps(parts).encode("ascii")).hexdigest()


def _change(part: str, mark: str, stays: bool = True) -> bool:
    try:
        with _locked():
            saved = _read(state_folder() / FILE)
            saved[part].pop(mark, None)
            if stays:
                saved[part][mark] = time.time()
            _write({name: dict(_newest(kept)) for name, kept in saved.items()})
    except OSError:
        return False
    return True


def _newest(kept: dict[str, float]) -> list[tuple[str, float]]:
    by_age: Callable[[tuple[str, float]], float] = lambda one: one[1]
    return sorted(kept.items(), key=by_age)[-MOST:]


def _read(place: Path) -> Saved:
    try:
        with place.open(encoding="utf-8") as file:
            found = json.loads(file.read(LARGEST))
        if found["format"] != FORMAT:
            raise ValueError
        return {part: {str(mark): float(at) for mark, at in found[part].items()} for part in ("marks", "until")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {"marks": {}, "until": {}}


def _write(saved: Saved) -> None:
    place = state_folder() / FILE
    handle, part = tempfile.mkstemp(dir=place.parent, prefix=".settled-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(json.dumps({"format": FORMAT, **saved}))
        os.replace(part, place)
    finally:
        Path(part).unlink(missing_ok=True)


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    state_folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = os.open(state_folder() / LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        os.close(handle)
