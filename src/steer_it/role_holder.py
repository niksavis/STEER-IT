import json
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
    found = [entry for entry in entries.every()[0] if entry["open"] and entries.is_of(entry, now)]
    return found[0] if len(found) == 1 and (found[0].get("unseen", True) is False or _lists(found[0]["conversation"], process[0])) else None


def not_proven(session: str, pid: int) -> str:
    open_ones = [entry for entry in entries.every()[0] if session and entry["conversation"] == session and entry["role"] and entries.state(entry) == entries.ENDED]
    if not open_ones or seat.started(pid) is None:
        return ""
    name, role = open_ones[0]["name"], open_ones[0]["role"]
    return f"its role {role} is not proven, because STEER-IT did not open this process. A person repairs it in a terminal: steer move {shlex.quote(name)} --role {role}"


def known_roles(session: str, process: tuple[int, int]) -> dict[str, str]:
    now, (listed, wrong) = entries.process(process[0]), entries.every()
    if wrong:
        raise wrong[0]
    found = {entry["role"]: "the list of STEER-IT" for entry in listed if entry["open"] and entry["role"] and (entry["conversation"] == session or (now is not None and entries.is_of(entry, now)))}
    lead, overseers = _older(_place()), _older(_overseers())
    held = [(seen.ORCHESTRATOR, _place(), lead.get("id"), lead.get("process"))] if lead else []
    held += [(seen.OVERSEER, _overseers(), each, kept) for each, kept in overseers.items()]
    for role, place, each, kept in held:
        if not isinstance(each, str) or not _is_process(kept):
            raise _unread(place)
        if each == session or (kept and kept[0] == process[0] and kept[1] in (process[1], None)):
            found.setdefault(role.casefold(), f"the file {place}")
    return found


def older_lead(role: str, listed: Iterable[dict], own: tuple[str, tuple[int, int]] | None = None) -> str:
    place = _place() if role == seen.ORCHESTRATOR.casefold() else _overseers()
    kept = _older(place)
    if role == seen.OVERSEER.casefold():
        _older(state_folder() / seat.FILE)
        return _in_seat(listed, own) if own else ""
    each, process = kept.get("id"), kept.get("process")
    if not kept:
        return ""
    if not isinstance(each, str) or not _is_process(process):
        raise _unread(place)
    if own and (each == own[0] or (process and process[0] == own[1][0] and process[1] in (own[1][1], None))):
        return ""
    names = {str(entry.get("sessionId")): str(entry.get("name") or "") for entry in listed if entry.get("pid")}
    found = seat.runs(*process) if process else seat.ENDED
    if each in names or found == seat.RUNS:
        return _still_holds(names.get(each) or f"the session {each[:8]}" if each else f"process {process[0]}", role, place)
    if found == seat.UNKNOWN:
        raise SourceError(f"STEER-IT cannot tell if the {role} in {place} still runs (process {process[0]}), so it ends and opens nothing. End that process. When it is another program, move the file away")
    return ""


def _in_seat(listed: Iterable[dict], own: tuple[str, tuple[int, int]]) -> str:
    place = state_folder() / seat.FILE
    held = _older(place)
    session = str(held.get("session") or "")
    if not session or session == own[0] or held.get("pid") == own[1][0]:
        return ""
    found = seat.holder(held, seat._now())
    if found == seat.UNKNOWN:
        raise SourceError(f"STEER-IT cannot tell if the session {session[:8]} still holds the seat of the Overseer, so it ends and opens nothing. End that session, or wait until its time in the seat ends: {held.get('lease_until')}. Look at the file: {place}")
    name = next((str(entry.get("name") or "") for entry in listed if entry.get("sessionId") == session), "")
    return _still_holds(name or f"the session {session[:8]}", seen.OVERSEER.casefold(), place) if found == seat.RUNS else ""


def _still_holds(name: str, role: str, place: Path) -> str:
    return f"{name} holds the role {role} already and still runs, says the file {place}. End that session first"


def not_counted(session: str, process: tuple[int, int]) -> str:
    older = [(seen.ORCHESTRATOR, (kept := seen.read(_place())).get("id"), kept.get("process"))] + [(seen.OVERSEER, *held) for held in seen.read(_overseers()).items()]
    roles = [role.casefold() for role, each, kept in older if kept is not None and _is(each, kept, session, process)]
    wrong = entries.every()[1]
    if roles and wrong:
        return str(wrong[0])
    return next((f"{held['name']} holds the role {role} in the list of STEER-IT, so an older file gives this session no right" for role in roles if (held := entries.lead(role))), "")


def _older_counts(role: str) -> bool:
    return not entries.every()[1] and entries.lead(role.casefold()) is None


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
    return SourceError(f"STEER-IT cannot read {place}, so it does not know who has which role, and it ends and opens nothing. Look at the file, and move it away when it is damaged")


def holds(process: tuple[int, int], listed: Iterable[dict]) -> bool:
    if not (own := _own(process, listed)):
        return False
    known = _known(process)
    if _leads(own, process, known):
        return True
    held = seat.read()
    in_seat = held.get("session") == own and held.get("host") == seat.here() and seat.holder(held, seat._now()) == seat.RUNS
    return in_seat and (known == seen.OVERSEER.casefold() if known else _older_counts(seen.OVERSEER) and any(_is(session, kept, own, process) for session, kept in seen.read(_overseers()).items()))


def leads(process: tuple[int, int], listed: Iterable[dict]) -> bool:
    own = _own(process, listed)
    return bool(own) and _leads(own, process, _known(process))


def _own(process: tuple[int, int], listed: Iterable[dict]) -> str:
    found = {str(entry["sessionId"]) for entry in listed if entry.get("sessionId") and entry.get("pid") == process[0]}
    return found.pop() if len(found) == 1 else ""


def _known(process: tuple[int, int]) -> str:
    return str((who(process) or {}).get("role") or "")


def _leads(own: str, process: tuple[int, int], known: str) -> bool:
    if known:
        return known == seen.ORCHESTRATOR.casefold()
    orchestrator = seen.read(_place())
    return bool(orchestrator) and _older_counts(seen.ORCHESTRATOR) and _is(orchestrator.get("id"), orchestrator.get("process"), own, process)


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


def _is(session: object, kept: object, own: str, process: tuple[int, int]) -> bool:
    return kept == [*process] or (session == own and _ended(kept))


def shows(session: str, pid: int) -> bool:
    return bool(session) and any(entry.get("sessionId") == session and entry.get("pid") == pid for entry in claude._entries(QUICK_SECONDS))


def _lists(session: str, pid: int) -> bool:
    try:
        return shows(session, pid)
    except (SourceError, OSError):
        return False


def _ended(kept: object) -> bool:
    return not kept or (isinstance(kept, list) and len(kept) == 2 and type(kept[0]) is int and seat.runs(*kept) == seat.ENDED)


def _process_of(session: str) -> int | None:
    try:
        return next((int(entry["pid"]) for entry in claude._entries() if entry.get("sessionId") == session and entry.get("pid")), None)
    except SourceError:
        return None


def _place() -> Path:
    return state_folder() / FILE


def _overseers() -> Path:
    return state_folder() / OVERSEERS
