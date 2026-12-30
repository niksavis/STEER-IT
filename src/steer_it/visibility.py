import contextlib
import json
import os
import re
import stat
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path

SEEN = "steer-it-visibility.json"
TOLD = "steer-it-told"
FRESH = 10 * 60
UNCLEAR_FOR = 24 * 60 * 60
SECONDS = 3
LONGEST = 1000
MOMENTS = ("asked", "public", "unclear")
PLAIN = re.compile(r"[!-~]{1,300}")
SECRET = re.compile(r"(?<=//)[^/]*@|[?#].*")
PUBLIC = (
    "STEER-IT sends no tasks to {address} now: everyone can read this repository without a login. What was sent before cannot be taken back. "
    "New tasks and comments wait on this computer. The one way on: its owner makes the repository private on its web page. "
    "STEER-IT then goes on by itself: it tests the repository again with a later write, at most every 10 minutes, and sends what waits."
)
UNSURE = (
    "STEER-IT could not test for 24 hours whether everyone can read {address}, and it still sends your tasks there. "
    "Look at the web page of the repository and make sure that it is private."
)


class PublicError(ValueError):
    pass


def send(folder: Path, address: str, ask: Callable[[], bool | None], now: float, push: Callable[[], None]) -> None:
    seen, answer = _read(folder / SEEN), None
    fresh = 0 <= now - seen["asked"] < FRESH
    if not fresh:
        answer = ask()
        seen = _read(folder / SEEN)
        if answer is not None:
            seen = {"asked": now, "public": (seen["public"] or now) if answer else 0, "unclear": 0}
        if answer is not None or seen["public"]:
            _save(folder, address, {**seen, "asked": now})
    if seen["public"]:
        raise PublicError(PUBLIC.format(address=_shown(address)))
    push()
    if not fresh and answer is None and not (seen := _read(folder / SEEN))["public"]:
        _save(folder, address, {**seen, "asked": now, "unclear": seen["unclear"] or now})


def lines(vaults: Path) -> list[str]:
    return [text for _, _, text in _open(vaults)]


class News:
    def __init__(self) -> None:
        self.checked_at: float | None = None
        self.told: set[tuple[Path, str]] = set()

    def take(self, vaults: Path, every: float) -> str:
        if self.checked_at is not None and time.monotonic() - self.checked_at < every:
            return ""
        self.checked_at = time.monotonic()
        for folder, mark, text in _open(vaults):
            if (folder, mark) in self.told or _text(folder / TOLD) == mark:
                continue
            self.told.add((folder, mark))
            _write(folder / TOLD, mark)
            return text
        return ""


def _open(vaults: Path) -> Iterator[tuple[Path, str, str]]:
    for place in sorted(vaults.glob(f"*/{SEEN}")):
        seen = _read(place)
        if seen["public"]:
            yield place.parent, f"public {seen['public']}", PUBLIC.format(address=seen["address"])
        elif seen["unclear"] and seen["asked"] - seen["unclear"] >= UNCLEAR_FOR:
            yield place.parent, f"unclear {seen['unclear']}", UNSURE.format(address=seen["address"])


def _shown(address: str) -> str:
    return SECRET.sub("", address) if PLAIN.fullmatch(address) else "the repository of your tasks"


def _text(place: Path) -> str:
    try:
        handle = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(handle, encoding="utf-8") as file:
            return file.read(LONGEST) if stat.S_ISREG(os.fstat(handle).st_mode) else ""
    except (OSError, UnicodeError):
        return ""


def _read(place: Path) -> dict:
    try:
        held = json.loads(_text(place))
        return {"address": _shown(str(held["address"])), **{name: float(held[name]) for name in MOMENTS}}
    except (ValueError, KeyError, TypeError, OverflowError):
        return {"address": "", **dict.fromkeys(MOMENTS, 0.0)}


def _save(folder: Path, address: str, seen: dict) -> None:
    _write(folder / SEEN, json.dumps({**seen, "address": _shown(address)}))


def _write(place: Path, text: str) -> None:
    with contextlib.suppress(OSError):
        handle, name = tempfile.mkstemp(dir=place.parent, prefix=".steer-it-", suffix=".part")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(text)
            os.replace(name, place)
        finally:
            Path(name).unlink(missing_ok=True)
