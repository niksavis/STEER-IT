import os
import sys
from collections.abc import Iterable
from pathlib import Path

from steer_it import claude, seat, seen
from steer_it.session import SourceError, state_folder

FILE = "orchestrator.json"
EVENTS = ("SessionStart", "UserPromptSubmit")


def holds(own: str, entries: Iterable[dict]) -> bool:
    running = {str(entry["sessionId"]) for entry in entries if entry.get("sessionId") and entry.get("pid")}
    if own not in running:
        return False
    held = seat.read()
    if held.get("session") == own:
        return held.get("host") == seat.here() and seat.live(held, seat._now())
    return {held.get("parent_session"), known()} & running == {own}


def known() -> object:
    return seen.read(_place()).get("id")


def begins(kind: str | None, session: str = "", pid: int | None = None) -> None:
    if (kind or "").casefold() != seen.ORCHESTRATOR.casefold():
        return
    pid = pid or _process_of(session)
    try:
        seen._replace(_place(), {"id": session, "process": [pid, seat.started(pid)] if pid else []})
    except OSError as error:
        print(f"steer: STEER-IT did not keep which session is the Orchestrator, so it cannot restart or stop a session: {error}", file=sys.stderr)


def at_event(event: dict) -> None:
    held, session = seen.read(_place()), event.get("session_id")
    if not held or event.get("hook_event_name") not in EVENTS or not isinstance(session, str):
        return
    process = seen.vendor_process(os.getppid())
    if process is None or process[2] != "claude":
        return
    now = {"id": session, "process": [*process[:2]]}
    if held != now and (held.get("id") == session or held.get("process") == now["process"]):
        seen._replace(_place(), now)


def _process_of(session: str) -> int | None:
    try:
        return next((int(entry["pid"]) for entry in claude._entries() if entry.get("sessionId") == session and entry.get("pid")), None)
    except SourceError:
        return None


def _place() -> Path:
    return state_folder() / FILE
