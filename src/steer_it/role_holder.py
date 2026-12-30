import json
import os
import shlex
import sys
from collections.abc import Iterable
from pathlib import Path

from steer_it import claude, entries, seat, seen
from steer_it.session import NAME, SourceError, state_folder

FILE = "orchestrator.json"
OVERSEERS = "overseers.json"
EVENTS = ("SessionStart", "UserPromptSubmit")
QUICK_SECONDS = 2


def who(process: tuple[int, int]) -> dict | None:
    now = entries.process(process[0])
    if now is None or now["began"] != process[1] or not entries.used_by(process[0]):
        return None
    found = [entry for entry in entries.every()[0] if entry["open"] and entries.is_of(entry, now)]
    return found[0] if len(found) == 1 and (found[0].get("unseen", True) is False or _lists(found[0]["conversation"], process[0])) else None


def not_proven(session: str, pid: int) -> str:
    open_ones = [entry for entry in entries.every()[0] if session and entry["conversation"] == session and entry["role"] and entries.state(entry) == entries.ENDED]
    if not open_ones or seat.started(pid) is None:
        return ""
    name, role = open_ones[0]["name"], open_ones[0]["role"]
    known = shlex.quote(name)
    first = f"To repair it, give it the name {name} again with /rename {known} in its tab, then run in another terminal" if claude.saved(pid, session).get("name", name) != name else "A person repairs it in a terminal"
    return f"its role {role} is not proven, because STEER-IT did not open this process. {first}: steer move {known} --role {role}"


def known_roles(session: str, process: tuple[int, int]) -> dict[str, str]:
    now = entries.process(process[0])
    found = {entry["role"]: "the list of STEER-IT" for entry in entries.every()[0] if entry["open"] and entry["role"] and (entry["conversation"] == session or (now is not None and entries.is_of(entry, now)))}
    lead, overseers = _older(_place()), _older(_overseers())
    held = [(seen.ORCHESTRATOR, _place(), lead.get("id"), lead.get("process"))] if lead else []
    held += [(seen.OVERSEER, _overseers(), each, kept) for each, kept in overseers.items()]
    for role, place, each, kept in held:
        if not isinstance(each, str) or not _is_process(kept):
            raise _unread(place)
        if each == session or (kept and kept[0] == process[0] and kept[1] in (process[1], None)):
            found.setdefault(role.casefold(), f"the file {place}")
    return found


def _older(place: Path) -> dict:
    try:
        found = json.loads(place.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if os.path.lexists(place):
            raise _unread(place) from None
        return {}
    except (OSError, ValueError, RecursionError):
        raise _unread(place) from None
    if not isinstance(found, dict):
        raise _unread(place)
    return found


def _is_process(kept: object) -> bool:
    return kept in (None, []) or (isinstance(kept, list) and len(kept) == 2 and type(kept[0]) is int and (kept[1] is None or type(kept[1]) is int))


def _unread(place: Path) -> SourceError:
    return SourceError(f"STEER-IT cannot read {place}, so it does not know who has which role, and the command does nothing. Look at the file, and move it away when it is damaged")


def holds(process: tuple[int, int], listed: Iterable[dict]) -> bool:
    if not (own := _own(process, listed)):
        return False
    if _leads(own, process):
        return True
    held = seat.read()
    in_seat = held.get("session") == own and held.get("host") == seat.here() and seat.holder(held, seat._now()) == seat.RUNS
    return in_seat and any(_is(session, kept, own, process) for session, kept in seen.read(_overseers()).items())


def leads(process: tuple[int, int], listed: Iterable[dict]) -> bool:
    own = _own(process, listed)
    return bool(own) and _leads(own, process)


def lead(process: tuple[int, int], listed: Iterable[dict]) -> str:
    kept = _older(_place())
    if not kept:
        return ""
    session, held = kept.get("id"), kept.get("process")
    if not isinstance(session, str) or not _is_process(held):
        raise _unread(_place())
    own = _own(process, listed)
    if own and _is(session, held, own, process):
        return own
    if held and seat.runs(*held) == seat.UNKNOWN:
        raise SourceError(f"STEER-IT cannot tell if the Orchestrator {session[:8] or 'without an id'} still runs in process {held[0]}, so it proves no session as Orchestrator. Look at the sessions first: steer needs")
    return ""


def held_by_another(process: tuple[int, int]) -> bool:
    kept = _older(_place())
    if kept and not _is_process(kept.get("process")):
        raise _unread(_place())
    return bool(kept) and kept.get("process") != [*process] and not _ended(kept.get("process"))


def named(process: tuple[int, int] | None, listed: Iterable[dict]) -> tuple[str, str]:
    found = [entry for entry in listed if process and entry.get("pid") == process[0]]
    return (str(found[0].get("name") or ""), str(found[0].get("sessionId") or "")) if len(found) == 1 else ("", "")


def step(name: str) -> str:
    return f"steer move {shlex.quote(seen.clean(name, 64)) if name else 'NAME'} --role {seen.ORCHESTRATOR.casefold()}"


def way(process: tuple[int, int] | None, listed: Iterable[dict]) -> str:
    if process is None:
        return ""
    own = named(process, listed)[0]
    first = "" if not own or NAME.fullmatch(own) else f", after a new name for it with /rename in its window, because no command of STEER-IT takes the name {seen.clean(own, 64)}"
    return f". A person makes this session the Orchestrator once, in a terminal{first}, and it goes on: {step('' if first else own)}"


def _own(process: tuple[int, int], listed: Iterable[dict]) -> str:
    found = {str(entry["sessionId"]) for entry in listed if entry.get("sessionId") and entry.get("pid") == process[0]}
    return found.pop() if len(found) == 1 else ""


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
            others = {each: kept for each, kept in seen.read(_overseers()).items() if not kept or not _ended(kept) or each == in_seat}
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


def leaves(process: tuple[int, int], session: str) -> None:
    if seen.read(_place()).get("process") == [*process]:
        seen._replace(_place(), {"id": session, "process": []})


def _is(session: object, kept: object, own: str, process: tuple[int, int]) -> bool:
    return kept == [*process] or (session == own and _ended(kept))


def shows(session: str, pid: int, opened: bool = False) -> bool:
    return bool(session) and any(entry.get("sessionId") == session and entry.get("pid") == pid and (not opened or claude.opened(entry, session)) for entry in claude._entries(QUICK_SECONDS))


def _lists(session: str, pid: int) -> bool:
    try:
        return shows(session, pid)
    except (SourceError, OSError):
        return False


def _ended(kept: object) -> bool:
    return not kept or (isinstance(kept, list) and len(kept) == 2 and type(kept[0]) is type(kept[1]) is int and seat.runs(*kept) == seat.ENDED)


def _process_of(session: str) -> int | None:
    try:
        return next((int(entry["pid"]) for entry in claude._entries() if entry.get("sessionId") == session and entry.get("pid")), None)
    except SourceError:
        return None


def _place() -> Path:
    return state_folder() / FILE


def _overseers() -> Path:
    return state_folder() / OVERSEERS
