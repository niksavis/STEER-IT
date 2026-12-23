import contextlib
import shlex
from collections.abc import Callable, Iterator
from pathlib import Path

from steer_it import claude, half_way, move
from steer_it.session import SourceError

BOOKED = "claude-"
OVER = "stopped"


class Unsure(SourceError):
    pass


@contextlib.contextmanager
def by_conversation(but: str = "") -> Iterator[Callable[[dict], dict | None]]:
    with contextlib.ExitStack() as held:
        known: list[dict] | SourceError | None = None

        def now(record: dict) -> dict | None:
            nonlocal known
            if not record["session"].startswith(BOOKED):
                return None
            if known is None:
                known = _known(held)
            if isinstance(known, SourceError):
                raise known
            found = [entry for entry in known if entry.get("sessionId") != (but or None) and _is_it(entry, record) and (entry.get("pid") or entry.get("half") or _has_folder(record))]
            found.sort(key=lambda entry: (not entry.get("pid"), entry.get("sessionId") != record.get("conversation")))
            return _runs(found[0], record) if found else None

        yield now


def check_stopped(record: dict, conversation: str) -> None:
    if record.get("conversation") == conversation:
        return
    if not any(entry.get("sessionId") == conversation and _is_it(entry, record) for entry in claude._entries(move.QUICK_SECONDS, every=True)):
        raise SourceError("the record is of another conversation with this name")
    with by_conversation(but=conversation) as now:
        if runs := now(record):
            raise SourceError(f"the conversation of the record runs in process {runs['pid']}")


def _known(held: contextlib.ExitStack) -> list[dict] | SourceError:
    try:
        held.enter_context(move._one_move())
        listed = [entry for entry in claude._entries(move.QUICK_SECONDS, every=True) if entry.get("pid") or entry.get("state") != OVER]
    except (SourceError, OSError) as error:
        return SourceError(f"STEER-IT cannot see if the session runs, so it ended nothing: {error}")
    return [*({"sessionId": note["id"], "name": note.get("name"), "cwd": note.get("place"), "half": True} for _, note in half_way.notes()), *listed]


def _is_it(entry: dict, record: dict) -> bool:
    if record.get("conversation") and entry.get("sessionId") == record["conversation"]:
        return True
    places = _places(record)
    inside = not places or any(Path(str(entry.get("cwd") or "/")).resolve().is_relative_to(place.resolve()) for place in places)
    return inside and entry.get("name") == record["session"].removeprefix(BOOKED)


def _places(record: dict) -> list[Path]:
    return [Path(effect["target"]) for effect in record["effects"] if effect["kind"] == "worktree" and not effect["undone"]]


def _has_folder(record: dict) -> bool:
    return any(place.is_dir() for place in _places(record))


def _runs(entry: dict, record: dict) -> dict:
    if str(entry.get("pid")).isdigit():
        return {"pid": int(entry["pid"]), "conversation": str(entry.get("sessionId") or "")}
    if entry.get("half"):
        raise Unsure(f"a restart of it goes on or stopped half way, so STEER-IT ended nothing. See it: steer restart {shlex.quote(str(entry['name']))}")
    known = shlex.quote(str(entry.get("id") or entry.get("sessionId")))
    name = shlex.quote(record["session"].removeprefix(BOOKED))
    raise Unsure(f"it has no process now, but it can go on, so STEER-IT ended nothing. Go on with it: claude attach {known}. To end it with its worktree, open it like this first and then run: steer stop {name}")
