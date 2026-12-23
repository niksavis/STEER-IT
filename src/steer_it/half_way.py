import contextlib
import os
import shlex
import time
from pathlib import Path

from steer_it import claude, herdr, seat, seen
from steer_it.session import Group, Session, SourceError, state_folder

FOLDER = seat.RESTARTS
TAB_FIRST = "look at its tab first, it can wait there with a question; then "
NAME_LIMIT = 60


def note(session_id: str, name: str, folder: str, process: list[object]) -> dict:
    return {"v": seen.FORMAT, "id": session_id, "name": name, "place": folder, "at": time.time(), "process": process, "by": [os.getpid(), seat.started(os.getpid())]}


def notes() -> list[tuple[Path, dict]]:
    return [(place, held) for place in sorted((state_folder() / FOLDER).glob("*.json")) if (held := seen.read(place)).get("id")]


def waiting(sessions: list[Session]) -> list[Session]:
    listed = {session.id: session.pid for session in sessions if session.tool == "claude" and session.pid}
    found = []
    for place, held in notes():
        if _still_restarts(held):
            continue
        pid = listed.get(held["id"]) or (claude.running(held["id"]) or {}).get("pid")
        began = seat.started(pid) if pid else None
        if began is None:
            found.append(_entry(held))
        elif held.get("process") != [pid, str(began)]:
            with contextlib.suppress(OSError):
                place.unlink(missing_ok=True)
    return found


def with_waiting(sessions: list[Session]) -> list[Session]:
    found = waiting(sessions)
    ids = {session.id for session in found}
    return [session for session in sessions if session.tool != "claude" or session.id not in ids] + found


def tell(held: dict) -> None:
    if not herdr.inside():
        return
    entry = _entry(held)
    with contextlib.suppress(SourceError, OSError):
        herdr.notify(f"Session {seen.clean(entry.name, NAME_LIMIT)} needs you", seen.clean(entry.text, 400))


def _still_restarts(held: dict) -> bool:
    by = held.get("by")
    return isinstance(by, list) and len(by) == 2 and isinstance(by[0], int) and by[1] is not None and seat.started(by[0]) == by[1]


def _entry(held: dict) -> Session:
    name, place, at = str(held.get("name") or held["id"]), str(held.get("place") or "?"), held.get("at")
    command = f"steer restart {shlex.quote(name)}"
    first = TAB_FIRST if held.get("tab") else ""
    text = f"{first}{command} in a terminal shows how to go on: a restart stopped half way, and the conversation is saved"
    return Session(Group.WAITING, "claude", name, Path(place).name, text, at if isinstance(at, int | float) else None, id=str(held["id"]), place=place, resume_with=command)
