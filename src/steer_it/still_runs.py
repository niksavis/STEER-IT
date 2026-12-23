import contextlib
import shlex
from collections.abc import Callable, Iterator
from pathlib import Path

from steer_it import claude, half_way, lifecycle, move, seen
from steer_it.session import SourceError

BOOKED = "claude-"
OVER = "stopped"
NAME_MAX = 40


class Unsure(SourceError):
    pass


@contextlib.contextmanager
def by_conversation() -> Iterator[Callable[[dict], dict | None]]:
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
            return _runs(record, known)

        yield now


def check_stopped(record: dict, conversation: str) -> None:
    if _folder(record) is None:
        return
    entries = _entries()
    if record.get("conversation") != conversation and not any(entry.get("sessionId") == conversation and _is_it(entry, record) for entry in entries):
        raise SourceError("the record is of another conversation with this name")
    if runs := _runs(record, [entry for entry in entries if entry.get("sessionId") != conversation]):
        raise SourceError(f"the conversation of the record runs in process {runs['pid']}")


def _known(held: contextlib.ExitStack) -> list[dict] | SourceError:
    try:
        held.enter_context(move._one_move())
        return _entries()
    except (SourceError, OSError) as error:
        return SourceError(f"STEER-IT cannot see if the session runs, so it ended nothing: {error}")


def _entries() -> list[dict]:
    listed = claude._entries(move.QUICK_SECONDS, every=True)
    return [*({"sessionId": note["id"], "name": note.get("name"), "cwd": note.get("place"), "half": True} for _, note in half_way.notes()), *listed]


def _runs(record: dict, entries: list[dict]) -> dict | None:
    folder = _folder(record)
    on = [entry for entry in entries if entry.get("pid") or entry.get("half") or (folder and entry.get("state") != OVER)]
    mine = sorted((entry for entry in on if _is_it(entry, record)), key=lambda entry: (not entry.get("pid"), entry.get("sessionId") != record.get("conversation")))
    if mine and str(mine[0].get("pid")).isdigit():
        return {"pid": int(mine[0]["pid"]), "conversation": str(mine[0].get("sessionId") or "")}
    if stays := mine or [entry for entry in on if folder and _is_in(entry, folder)]:
        raise Unsure(_why(stays[0], folder))
    return None


def _is_it(entry: dict, record: dict) -> bool:
    if record.get("conversation") and entry.get("sessionId") == record["conversation"]:
        return True
    places = _places(record)
    return entry.get("name") == record["session"].removeprefix(BOOKED) and (not places or any(_is_in(entry, place) for place in places))


def _is_in(entry: dict, place: Path) -> bool:
    return Path(str(entry.get("cwd") or "/")).resolve().is_relative_to(place.resolve())


def _places(record: dict) -> list[Path]:
    return [Path(effect["target"]) for effect in record["effects"] if effect["kind"] == "worktree" and not effect["undone"]]


def _folder(record: dict) -> Path | None:
    return next((place for place in _places(record) if place.is_dir()), None)


def _why(entry: dict, folder: Path | None) -> str:
    name = seen.clean(str(entry.get("name") or "a session without a name"), NAME_MAX)
    if entry.get("half"):
        return f"a restart of {name} goes on or stopped half way, so its worktree and the runs in it stay. See it: steer restart {shlex.quote(str(entry['name']))}."
    if entry.get("pid"):
        said = f"{name} (process {entry['pid']}) works in its worktree, so the worktree and the runs in it stay."
    else:
        said = f"{name} has no process now, but it can go on, so its worktree and the runs in it stay. Go on with it: claude attach {shlex.quote(str(entry.get('id') or entry.get('sessionId')))}."
    return f"{said} {lifecycle.by_hand(folder)}" if folder else said
