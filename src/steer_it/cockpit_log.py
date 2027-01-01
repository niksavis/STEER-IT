import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path

from steer_it import cockpit_turn, seen
from steer_it.session import state_folder

FILE = "actions.jsonl"
LARGEST = 1_000_000
LAST = 20
ACTIONS = ("choose", "open", "send", "close")
PERSON, LEAD, AGENT = "A person", "Orchestrator", "An agent"
LONGEST_NAME = 40
LONGEST_REASON = 300
TAIL = 16_384
AT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def keep(about: dict) -> None:
    line = (json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **about}) + "\n").encode("ascii")
    place = state_folder() / FILE
    place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = os.open(place, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        found = os.fstat(handle)
        if not stat.S_ISREG(found.st_mode) or found.st_uid != os.getuid():
            raise PermissionError("the log of the actions must be a file of this user")
        os.fchmod(handle, 0o600)
        size = found.st_size
        if size and os.pread(handle, 1, size - 1) != b"\n":
            line = b"\n" + line
        if size + len(line) > LARGEST:
            _shorten(place, handle, size, line)
        elif os.write(handle, line) != len(line):
            os.ftruncate(handle, size)
            raise OSError("the log of the actions is not whole")
    finally:
        os.close(handle)


def _shorten(place: Path, handle: int, size: int, line: bytes) -> None:
    kept = os.pread(handle, LARGEST // 2, max(size - LARGEST // 2, 0))
    part, name = tempfile.mkstemp(dir=place.parent, prefix=".actions-", suffix=".part")
    try:
        with os.fdopen(part, "wb") as file:
            file.write(kept.partition(b"\n")[2] + line)
        os.replace(name, place)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def last() -> list[dict]:
    try:
        with open(state_folder() / FILE, "rb", opener=lambda place, flags: os.open(place, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as file:
            size = file.seek(0, os.SEEK_END)
            file.seek(max(size - TAIL, 0))
            lines = file.read(TAIL).splitlines()
    except OSError:
        return []
    return [found for line in lines if (found := _known(line))][-LAST:]


def stamp() -> tuple[int, int] | None:
    try:
        found = (state_folder() / FILE).lstat()
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size


def _known(line: bytes) -> dict | None:
    try:
        found = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(found, dict) or not AT.fullmatch(str(found.get("at"))):
        return None
    if (action := found.get("action")) not in (*ACTIONS, *cockpit_turn.ACTIONS):
        return None
    base = {"at": found["at"], "action": found["action"], **({"who": found["who"]} if found.get("who") in (PERSON, LEAD, AGENT) else {})}
    if action in cockpit_turn.ACTIONS:
        return {**base, "value": found["value"]} if found.get("value") in cockpit_turn.VALUES[action] else None
    if isinstance(name := found.get("name"), str):
        why = seen.clean(found["reason"], LONGEST_REASON) if action == "close" and isinstance(found.get("reason"), str) else ""
        return {**base, "name": seen.clean(name, LONGEST_NAME), **({"reason": why} if why else {})}
    if found.get("tool") in ("codex", "copilot") and type(found.get("number")) is int:
        return {**base, "tool": found["tool"], "number": found["number"]}
    return base if found["action"] in ("open", "close") else None
