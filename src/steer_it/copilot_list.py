import os
import sys
from collections.abc import Callable

from steer_it import background_list, boxes, copilot, entries, seen
from steer_it.session import SourceError, checked_name

TOOL = "copilot"


def begin(name: str, conversation: str) -> tuple[str, int] | None:
    try:
        checked_name(name)
    except SourceError as error:
        _without(name, error)
        return None
    close_ended()
    return _enter(name, conversation, _never_began(name))


def again(name: str) -> Callable[[str], tuple[str, int] | None]:
    def opens(conversation: str) -> tuple[str, int] | None:
        known = copilot.first_name(conversation) or name
        try:
            close_ended()
            known = next((entry["name"] for entry in _listed() if entry["conversation"] == conversation), known)
            return _enter(known, conversation)
        except SourceError as error:
            _without(known, error)
            return None

    return opens


def check(name: str) -> None:
    try:
        checked_name(name)
    except SourceError:
        return
    close_ended()
    entry = entries.read(name)
    if entry and (why := entries.busy(entry)):
        raise SourceError(why)


def close_ended() -> None:
    ended = [entry for entry in _listed() if entries.state(entry) == entries.ENDED]
    running = copilot.processes() if ended else {}
    for entry in ended:
        if entry["conversation"] not in running:
            try:
                entries.close(entry["name"], entry["number"])
            except SourceError as error:
                print(f"steer: {entry['name']} stays on the list of sessions: {error}", file=sys.stderr)


def _listed() -> list[dict]:
    return [entry for entry in entries.every()[0] if entry["tool"] == TOOL]


def _never_began(name: str) -> str | None:
    entry = entries.read(name)
    if entry and entry["tool"] == TOOL and entry["conversation"] and entry["start"] == _here() and not copilot.known(entry["conversation"]) and boxes.unused(name):
        return entry["conversation"]
    return None


def _enter(name: str, conversation: str, instead: str | None = None) -> tuple[str, int]:
    background_list.end(name)
    entry = entries.enter(*entries.add(name, tool=TOOL, folder=os.getcwd(), instead=instead, start=_here(), conversation=conversation))
    return entry["name"], entry["number"]


def _here() -> dict[str, str]:
    return {"home": copilot.home()}


def _without(name: str, error: SourceError) -> None:
    print(f"steer: {seen.clean(name, 64)} has no box: {error}", file=sys.stderr, flush=True)
