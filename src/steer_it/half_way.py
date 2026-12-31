import contextlib
import os
import shlex
import time
from dataclasses import dataclass
from pathlib import Path

from steer_it import claude, herdr, seat, seen, turn_end
from steer_it.session import Group, Session, SourceError, state_folder

FOLDER = seat.RESTARTS
AGAIN = "steer restart "
TAB_FIRST = "look at its tab first, it can wait there with a question; then "
NAME_LIMIT = 60
LIVES_ON = 60
SINGLE = ("", "orchestrator", "worker")


@dataclass(frozen=True)
class Background:
    attach_id: str
    opens_in: str
    pid: int
    began: str
    beside: tuple[str, ...]
    role: str
    given: float | None
    below: tuple[tuple[int, int, str], ...]


def note(session_id: str, name: str, folder: str, process: list[object]) -> dict:
    return {"v": seen.FORMAT, "id": session_id, "name": name, "place": folder, "at": time.time(), "process": process, "by": by_this_one()}


def by_this_one() -> list[int | None]:
    return [os.getpid(), seat.started(os.getpid())]


def notes() -> list[tuple[Path, dict]]:
    return [(place, held) for place in sorted((state_folder() / FOLDER).glob("*.json")) if isinstance((held := seen.read(place)).get("id"), str) and held["id"]]


def background(held: dict) -> Background | None:
    kept, process, given = held.get("background"), held.get("process"), held.get("given")
    if not isinstance(kept, dict) or not isinstance(process, list) or len(process) != 2 or not isinstance(given, int | float | None):
        return None
    attach_id, opens_in, below, beside, role, (pid, began) = kept.get("id"), kept.get("opens_in"), kept.get("below"), kept.get("beside"), kept.get("role"), process
    if not all(isinstance(each, str) and each for each in (attach_id, opens_in, began, held.get("place"))) or type(pid) is not int or not began.isdecimal():
        return None
    if role not in SINGLE or not isinstance(beside, list) or not all(isinstance(each, str) for each in beside) or not isinstance(below, list) or not all(isinstance(each, list) and [type(part) for part in each] == [int, int, str] for each in below):
        return None
    return Background(attach_id, opens_in, pid, began, tuple(beside), role, given, tuple((number, start, program) for number, start, program in below))


def waiting(sessions: list[Session], only_reads: bool = False) -> list[Session]:
    listed = {session.id: session.pid for session in sessions if session.tool == "claude" and session.pid}
    found = []
    for place, held in notes():
        if _still_restarts(held):
            continue
        pid = listed.get(held["id"]) or saved_pid(held["id"])
        began = seat.started(pid) if pid else None
        if (began is not None and held.get("process") != [pid, str(began)]) or worked_after(held):
            if not only_reads:
                with contextlib.suppress(OSError):
                    place.unlink(missing_ok=True)
        elif began is None:
            found.append(_entry(held))
    return found


def forget(session_id: str) -> None:
    for place, held in notes():
        if held["id"] == session_id and not _still_restarts(held):
            with contextlib.suppress(OSError):
                place.unlink(missing_ok=True)


def saved_pid(session_id: str) -> int | None:
    saved = claude.running(session_id) or {}
    pid = saved.get("pid")
    return pid if isinstance(pid, int) and str(saved.get("procStart")) == str(seat.started(pid)) else None


def worked_after(held: dict) -> bool:
    at = held.get("at")
    return isinstance(at, int | float) and turn_end.read("claude", held["id"]).get("at", 0) > at + LIVES_ON


def waits_for(attach_id: str) -> str:
    for _, held in notes():
        pid = saved_pid(held["id"]) if held["id"].startswith(attach_id) else None
        began = seat.started(pid) if pid else None
        if held["id"].startswith(attach_id) and background(held) and not worked_after(held) and (began is None or held.get("process") == [pid, str(began)]):
            return str(held.get("name") or held["id"])
    return ""


def is_entry(session: Session) -> bool:
    return session.group is Group.WAITING and session.resume_with.startswith(AGAIN)


def with_waiting(sessions: list[Session], only_reads: bool = False) -> list[Session]:
    found = waiting(sessions, only_reads)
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
    return isinstance(by, list) and len(by) == 2 and isinstance(by[0], int) and seat.runs(*by) != seat.ENDED


def _entry(held: dict) -> Session:
    name, place, at = str(held.get("name") or held["id"]), str(held.get("place") or "?"), held.get("at")
    command = f"{AGAIN}{shlex.quote(name)}"
    first = TAB_FIRST if held.get("tab") else ""
    then = "opens it again" if background(held) else "shows how to go on"
    text = f"{first}{command} in a terminal {then}: a restart stopped half way, and the conversation is saved"
    return Session(Group.WAITING, "claude", name, Path(place).name, text, at if isinstance(at, int | float) else None, id=str(held["id"]), place=place, resume_with=command)
