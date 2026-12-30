import contextlib
import os
from collections.abc import Iterable

from steer_it import claude, person_box, role_holder, seen

TOOL = "claude"
CLEARED = "clear"


def of(process: tuple[int, int] | None, session: str = "") -> str:
    entry = (role_holder.who(process) if process else None) or {}
    names = [person_box.of(TOOL, each) for each in (entry.get("conversation"), _now(process) or session) if each]
    here = person_box.keys()
    return next((name for name in names if name in here), names[-1] if names else "")


def link(process: tuple[int, int] | None, name: str) -> None:
    session = _now(process)
    if process and session and name == person_box.of(TOOL, session):
        with contextlib.suppress(OSError), person_box.locked():
            _is_now(process, name)


def at_event(event: dict) -> None:
    session = event.get("session_id")
    if event.get("hook_event_name") not in role_holder.EVENTS or not isinstance(session, str) or not person_box.keys():
        return
    found = seen.vendor_process(os.getppid())
    if found is None or found[2] != TOOL:
        return
    process = found[:2]
    with person_box.locked():
        name = person_box.of(TOOL, session)
        is_proven, before = _now(process) == session, _linked(process)
        if is_proven and event.get("source") == CLEARED and len(before) == 1 and name not in person_box.keys():
            person_box.goes_on(before[0], session)
        elif is_proven:
            _is_now(process, name)
        else:
            _let_go(each for each in before if each != name)


def _is_now(process: tuple[int, int], name: str) -> None:
    before = _linked(process)
    _let_go(each for each in before if each != name)
    if name not in before and name in person_box.keys() and not seen.live(person_box.about(name)):
        person_box.belongs(name, process)


def _let_go(names: Iterable[str]) -> None:
    for name in names:
        person_box.belongs(name, None)


def _linked(process: tuple[int, int]) -> list[str]:
    return [name for name in person_box.keys() if name.startswith(f"{TOOL}-") and person_box.process_of(name) == process]


def _now(process: tuple[int, int] | None) -> str:
    found = claude.of_process(*process).get("sessionId") if process else None
    return found if isinstance(found, str) else ""
