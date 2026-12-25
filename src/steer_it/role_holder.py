import os
import shlex
import sys
from collections.abc import Iterable
from pathlib import Path

from steer_it import claude, entries, seat, seen
from steer_it.session import SourceError, state_folder

FILE = "orchestrator.json"
OVERSEERS = "overseers.json"
EVENTS = ("SessionStart", "UserPromptSubmit")
QUICK_SECONDS = 2


def who(process: tuple[int, int]) -> dict | None:
    now = entries.process(process[0])
    if now is None or now["began"] != process[1] or not entries.used_by(process[0]):
        return None
    found = [entry for entry in entries.every()[0] if entries.state(entry) == entries.RUNS and entry["process"]["pid"] == process[0]]
    return found[0] if len(found) == 1 else None


def not_proven(session: str, pid: int) -> str:
    open_ones = [entry for entry in entries.every()[0] if session and entry["conversation"] == session and entry["role"] and entries.state(entry) == entries.ENDED]
    if not open_ones or entries.process(pid) is None:
        return ""
    name, role = open_ones[0]["name"], open_ones[0]["role"]
    return f"its role {role} is not proven, because STEER-IT did not open this process. A person repairs it in a terminal: steer move {shlex.quote(name)} --role {role}"


def holds(process: tuple[int, int], entries: Iterable[dict]) -> bool:
    listed = {str(entry["sessionId"]) for entry in entries if entry.get("sessionId") and entry.get("pid") == process[0]}
    if len(listed) != 1:
        return False
    (own,) = listed
    if _leads(own, process):
        return True
    held = seat.read()
    in_seat = held.get("session") == own and held.get("host") == seat.here() and seat.live(held, seat._now())
    return in_seat and any(_is(session, kept, own, process) for session, kept in seen.read(_overseers()).items())


def leads(process: tuple[int, int], entries: Iterable[dict]) -> bool:
    listed = {str(entry["sessionId"]) for entry in entries if entry.get("sessionId") and entry.get("pid") == process[0]}
    return len(listed) == 1 and _leads(*listed, process)


def _leads(own: str, process: tuple[int, int]) -> bool:
    orchestrator = seen.read(_place())
    return bool(orchestrator) and _is(orchestrator.get("id"), orchestrator.get("process"), own, process)


def known() -> object:
    return seen.read(_place()).get("id")


def begins(kind: str | None, session: str = "", pid: int | None = None) -> None:
    role = (kind or "").casefold()
    if role not in (seen.ORCHESTRATOR.casefold(), seen.OVERSEER.casefold()):
        return
    pid = pid or _process_of(session)
    process = [pid, seat.started(pid)] if pid else []
    try:
        if role == seen.ORCHESTRATOR.casefold():
            seen._replace(_place(), {"id": session, "process": process})
        else:
            in_seat = seat.read().get("session")
            others = {each: kept for each, kept in seen.read(_overseers()).items() if not kept or _runs(kept) or each == in_seat}
            seen._replace(_overseers(), {**others, session or f"process {pid}": process})
    except OSError as error:
        print(f"steer: STEER-IT did not keep which session is the {role.capitalize()}, so it cannot restart or stop a session: {error}", file=sys.stderr)


def at_event(event: dict) -> None:
    held, overseers, session = seen.read(_place()), seen.read(_overseers()), event.get("session_id")
    if not (held or overseers) or event.get("hook_event_name") not in EVENTS or not isinstance(session, str):
        return
    found = seen.vendor_process(os.getppid())
    if found is None or found[2] != "claude":
        return
    process = found[:2]
    now = [*process]
    matches = [kept for each, kept in [(held.get("id"), held.get("process")), *overseers.items()] if _is(each, kept, session, process)]
    if not matches:
        return
    listed = any(kept != now for kept in matches) and _lists(session, process[0])
    held, overseers = seen.read(_place()), seen.read(_overseers())

    def goes_on(each: object, kept: object) -> bool:
        return kept == now or (listed and _is(each, kept, session, process))

    if held and held != {"id": session, "process": now} and goes_on(held.get("id"), held.get("process")):
        seen._replace(_place(), {"id": session, "process": now})
    before = [each for each, kept in overseers.items() if goes_on(each, kept)]
    if before and (changed := {**{each: kept for each, kept in overseers.items() if each not in before}, session: now}) != overseers:
        seen._replace(_overseers(), changed)


def _is(session: object, kept: object, own: str, process: tuple[int, int]) -> bool:
    return kept == [*process] or (session == own and not _runs(kept))


def _lists(session: str, pid: int) -> bool:
    try:
        return any(entry.get("sessionId") == session and entry.get("pid") == pid for entry in claude._entries(QUICK_SECONDS))
    except SourceError:
        return False


def _runs(kept: object) -> bool:
    return isinstance(kept, list) and len(kept) == 2 and isinstance(kept[0], int) and seat.started(kept[0]) == kept[1]


def _process_of(session: str) -> int | None:
    try:
        return next((int(entry["pid"]) for entry in claude._entries() if entry.get("sessionId") == session and entry.get("pid")), None)
    except SourceError:
        return None


def _place() -> Path:
    return state_folder() / FILE


def _overseers() -> Path:
    return state_folder() / OVERSEERS
