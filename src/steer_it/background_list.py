import contextlib
import os
import sys

from steer_it import entries, role_holder, seen
from steer_it.session import SourceError

KIND = {"background": True}


def is_kind(entry: dict | None) -> bool:
    return entry is not None and entry["start"] == KIND


def begin(name: str, session: str) -> None:
    try:
        end(name)
        ticket = entries.add(name, tool="claude", folder=os.getcwd(), start=KIND, conversation=session)
        try:
            _enter(ticket, _process(session))
        except (SourceError, OSError):
            entries.give_up(ticket)
            entries.close(name, ticket.number)
            raise
    except (SourceError, OSError) as error:
        print(f"steer: {seen.clean(name, 64)} runs, but it takes no messages of other sessions: {error}", file=sys.stderr, flush=True)


def end(name: str) -> None:
    with contextlib.suppress(SourceError, OSError):
        entry = entries.read(name)
        if is_kind(entry) and entries.state(entry) == entries.ENDED:
            entries.close(name, entry["number"])


def goes_on(name: str, session: str) -> str:
    try:
        entry = entries.read(name)
        if is_kind(entry) and entry["open"] and entry["conversation"] == session:
            _enter(entries.again(name), _process(session))
    except (SourceError, OSError) as error:
        return f"It takes no messages of other sessions until your next prompt: {error}."
    return ""


def at_event(event: dict) -> None:
    session = event.get("session_id")
    if event.get("hook_event_name") not in role_holder.EVENTS or not isinstance(session, str):
        return
    listed = [entry for entry in entries.every()[0] if entry["open"] and is_kind(entry)]
    found = seen.vendor_process(os.getppid()) if listed else None
    if found is None or found[2] != "claude":
        return
    own = entries.process(found[0])
    if own is None or own["began"] != found[1]:
        return
    here = next((entry for entry in listed if entries.is_of(entry, own)), None)
    back = next((entry for entry in listed if entry["conversation"] == session and entries.state(entry) == entries.ENDED), None)
    if here and here["conversation"] != session and role_holder._lists(session, own["pid"]):
        entries.talks(here, session)
    elif back and not here and role_holder._lists(session, own["pid"]):
        _enter(entries.again(back["name"]), own["pid"])


def _enter(ticket: entries.Ticket, pid: int) -> None:
    entries.enter(*ticket, pid=pid)
    entries.saw(ticket)


def _process(session: str) -> int:
    if pid := role_holder._process_of(session):
        return pid
    raise SourceError("Claude Code does not show its process")
