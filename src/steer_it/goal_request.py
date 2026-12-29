import contextlib
import json
import os
import re
import secrets
import stat
import sys
import termios
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from steer_it import facts, resolver, seen, state, tracker
from steer_it.session import SourceError, state_folder

FOLDER = "goals"
CONFIRM = "steer goal confirm"
LARGEST = 16_384
WAITS, REFUSED = "waits", "refused"
OF_THE_OWNER = ""
TEXTS = ("root", "day", "repo", "goal", "proof", "digest", "session", "at", "state")
AGENTS = (*tracker.AGENTS, *(name for name, _, _ in state.OWN))
DIGEST = re.compile(r"[0-9a-f]{64}")
INSIDE = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class Request:
    store: str
    found: dict

    def __getattr__(self, name: str) -> str:
        return self.found[name]

    @property
    def replace(self) -> bool:
        return self.found["replace"]

    @property
    def asked_by(self) -> str:
        return f"{state.STORES[self.store]} session {seen.clean(self.found['session'], 8) or 'unknown'}"


def in_agent() -> bool:
    return any(os.environ.get(name) for name in AGENTS)


def asker() -> tuple[str, str]:
    return next(((store, os.environ[name]) for name, _, store in state.OWN if os.environ.get(name)), (OF_THE_OWNER, ""))


def terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def ask(question: str) -> str:
    sys.stdout.flush()
    termios.tcflush(sys.stdin, termios.TCIFLUSH)
    try:
        return input(question).strip().casefold()
    except EOFError:
        return ""


def keep(given: dict, stamp: str) -> None:
    store, session = asker()
    held = next((one for one in _of(store) if one.digest == given["digest"]), None)
    if held and held.state == REFUSED and held.root == given["root"]:
        raise SourceError("the owner refused this goal; no goal was written. Ask for another goal")
    _write(store, {**given, "v": seen.FORMAT, "session": session, "at": stamp, "state": WAITS})


def waiting(root: Path, day: str) -> list[Request]:
    found = [one for one in _all() if one.root == str(root) and one.day == day]
    refused = {one.digest for one in found if one.store == OF_THE_OWNER and one.state == REFUSED}
    return [one for one in found if one.state == WAITS and one.digest not in refused]


def refuse(request: Request) -> None:
    for store in dict.fromkeys((OF_THE_OWNER, request.store)):
        _write(store, {**request.found, "state": REFUSED})


def drop(request: Request) -> None:
    with _folder(request.store) as folder, contextlib.suppress(FileNotFoundError):
        os.unlink(f"{request.digest}.json", dir_fd=folder)


def settle(root: Path, day: str, repo: str) -> None:
    for request in waiting(root, day):
        if request.repo == repo:
            drop(request)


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


def _all() -> list[Request]:
    return [request for store in state.STORES for request in _of(store)]


def _of(store: str) -> list[Request]:
    try:
        with _folder(store) as folder:
            return [found for name in sorted(os.listdir(folder)) if (found := _request(store, folder, name))]
    except OSError:
        return []


@contextlib.contextmanager
def _folder(store: str, make: bool = False, last: str = FOLDER) -> Iterator[int]:
    base = state_folder()
    if make:
        base.parent.mkdir(parents=True, exist_ok=True)
        base.mkdir(mode=0o700, exist_ok=True)
    held = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in (*Path(store).parts, last):
            if make:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, 0o700, dir_fd=held)
            below = os.open(part, INSIDE, dir_fd=held)
            os.close(held)
            held = below
        yield held
    finally:
        os.close(held)


def _write(store: str, record: dict, last: str = FOLDER) -> None:
    with _folder(store, make=True, last=last) as folder:
        part = f".{secrets.token_hex(16)}.part"
        handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=folder)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(record, file, sort_keys=True)
                file.flush()
                os.fsync(file.fileno())
            os.replace(part, f"{record['digest']}.json", src_dir_fd=folder, dst_dir_fd=folder)
            os.fsync(folder)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(part, dir_fd=folder)
            raise


def _request(store: str, folder: int, name: str) -> Request | None:
    digest = name.removesuffix(".json")
    if not name.endswith(".json") or not DIGEST.fullmatch(digest):
        return None
    try:
        found = json.loads(_bytes(folder, name))
    except (OSError, ValueError, RecursionError):
        return None
    whole = isinstance(found, dict) and all(isinstance(found.get(text), str) for text in TEXTS) and isinstance(found.get("replace"), bool)
    return Request(store, found) if whole and found["digest"] == digest else None


def _bytes(folder: int, name: str) -> bytes:
    handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
    try:
        held = os.fstat(handle)
        if not stat.S_ISREG(held.st_mode) or held.st_size > LARGEST:
            raise OSError("no request")
        return os.read(handle, LARGEST)
    finally:
        os.close(handle)
