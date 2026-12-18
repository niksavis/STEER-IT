import fcntl
import json
import math
import os
import stat
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from steerly import asked

LINES_AT_MOST = 2000
BYTES_AT_MOST = 8 << 20
COMMAND_AT_MOST = 16384
LOCK_WAIT = 2.0
FIELDS = ("id", "session", "tool", "command", "asked_at", "shown_at", "closed_at")


def folder() -> Path:
    place = asked.folder() / "prompts"
    place.mkdir(mode=0o700, exist_ok=True)
    about = place.lstat()
    if not stat.S_ISDIR(about.st_mode) or about.st_uid != os.getuid() or about.st_mode & 0o077:
        raise PermissionError
    return place


def _history() -> Path:
    return folder() / "history.jsonl"


def _private_file(handle: int) -> bool:
    about = os.fstat(handle)
    return stat.S_ISREG(about.st_mode) and about.st_uid == os.getuid() and not about.st_mode & 0o077


def _locked(lock: int) -> None:
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.02)


def note(event: dict) -> None:
    line = (json.dumps(event, ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")
    place = folder()
    lock = os.open(place / "history.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not _private_file(lock):
            raise PermissionError
        _locked(lock)
        path = place / "history.jsonl"
        handle = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(handle, "r+b") as history:
            if not _private_file(history.fileno()):
                raise PermissionError
            lines = history.read().splitlines(keepends=True)
        lines = [kept if kept.endswith(b"\n") else kept + b"\n" for kept in lines] + [line]
        while len(lines) > LINES_AT_MOST or (len(lines) > 1 and sum(map(len, lines)) > BYTES_AT_MOST):
            lines.pop(0)
        fresh, name = tempfile.mkstemp(dir=place, prefix=".history-")
        try:
            with os.fdopen(fresh, "wb") as written:
                written.write(b"".join(lines))
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)
    finally:
        os.close(lock)


def asked_now(prompt_id: str, session: str, tool: str, command: str, at: float | None = None) -> None:
    note({"id": prompt_id, "event": "asked", "session": session, "tool": tool, "command": command[:COMMAND_AT_MOST], "at": time.time() if at is None else at})


def closed_now(prompt_id: str) -> None:
    note({"id": prompt_id, "event": "closed", "at": time.time()})


def shown_now(prompt_ids: list[str], marked: set[str]) -> None:
    for prompt_id in prompt_ids:
        if prompt_id in marked:
            continue
        try:
            note({"id": prompt_id, "event": "shown", "at": time.time()})
        except (OSError, KeyError, ValueError):
            return
        marked.add(prompt_id)


def read() -> list[dict]:
    try:
        handle = os.open(_history(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except (OSError, KeyError, ValueError):
        return []
    with os.fdopen(handle, "rb") as history:
        if not _private_file(history.fileno()):
            return []
        lines = history.read(BYTES_AT_MOST + 1).splitlines()
    events = [event for event in map(_event, lines) if event is not None]
    prompts: dict[str, dict] = {}
    for prompt_id, kind, at, event in events:
        if kind == "asked":
            prompts[prompt_id] = {
                "id": prompt_id,
                "session": _text(event.get("session")),
                "tool": _text(event.get("tool")),
                "command": _text(event.get("command")),
                "asked_at": at,
                "shown_at": None,
                "closed_at": None,
            }
    for prompt_id, kind, at, _ in events:
        if prompt_id in prompts and kind in ("shown", "closed") and prompts[prompt_id][f"{kind}_at"] is None:
            prompts[prompt_id][f"{kind}_at"] = at
    return sorted(prompts.values(), key=lambda prompt: prompt["asked_at"])


def _event(line: bytes) -> tuple[str, str, float, dict] | None:
    try:
        event = json.loads(line)
        prompt_id, kind, at = event["id"], event["event"], float(event["at"])
    except Exception:
        return None
    if not isinstance(prompt_id, str) or not isinstance(kind, str) or not math.isfinite(at):
        return None
    return prompt_id, kind, at, event


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _dumps(listed: list[dict]) -> str:
    return json.dumps(listed, ensure_ascii=True, allow_nan=False)


def _since(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return datetime.fromisoformat(text).timestamp()


def run_json(json: bool = True, since: str | None = None) -> int:
    try:
        start = _since(since) if since else None
    except (ValueError, OverflowError, OSError):
        print(f"steer-it prompts: --since takes seconds since 1970 or an ISO 8601 time, not {since!r}", file=sys.stderr)
        return 2
    listed = [prompt for prompt in read() if start is None or prompt["asked_at"] >= start]
    print(_dumps(listed))
    return 0
