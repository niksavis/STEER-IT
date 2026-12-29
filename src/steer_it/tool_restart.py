import contextlib
import os
import shlex
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from steer_it import caller, copilot, engine, half_way, host_tab, kept_tabs, move, processes, restart, seat, seen, terminal, wall
from steer_it.session import SourceError, process_folder, state_folder

FOLDER = "tool-restarts"
TOOLS = {"copilot": "Copilot"}
FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)
ENDS_WITHIN = 5.0
SEEN_WITHIN = 20.0
LOOKS_EACH = 0.1
NAME_LIMIT = 60
WORDS = "STEER-IT restarts {name}. This tab opens it again in a moment. When it does not, run in another tab: {command}"
ONLY_A_PERSON = "Only a person in a terminal can restart a Copilot or Codex session, because STEER-IT cannot see unsent text there. The person runs: {command}"
OPTIONS = "--hard and --autocompact are for Claude Code. Run it without them: {command}"
NOTHING = "Nothing changed."
NOT_RUNNING = "{name} does not run. Open it with: {attach}"
SEVERAL = "{name} did not restart: {count} programs have its conversation open. Close all but one. " + NOTHING
NO_TAB = "{name} did not restart: it does not run in a tab of STEER-IT, so STEER-IT cannot open it again in its place. End it there yourself, then run in that terminal: {attach}. " + NOTHING
BY_HAND = "{name} did not restart: it was started by hand in a terminal tab. End it there yourself, then run in that tab: {attach}. " + NOTHING
OTHERS = "{name} did not restart: more than one conversation is open in its tab. Close the other one first. " + NOTHING
ITSELF = "{name} did not restart: this command runs in its tab. Run it in another terminal. " + NOTHING
NO_FOLDER = "{name} did not restart: STEER-IT cannot read its folder, or the folder is gone. " + NOTHING
NOT_LINKED = "{name} did not restart: {reason}. " + NOTHING
CHANGED = "{name} did not restart: it changed after the question. " + NOTHING + " Run the command again."
NOW = "Another steer restart works on {name} now."
SILENT = "The tabs of STEER-IT did not answer: {error}. Look at the tab of {name}, then run again: {command}"
STILL_RUNS = "STEER-IT opened nothing, because this did not end or cannot be read: {programs}. The conversation of {name} is saved. When it ended, run again: {command}"
TAB_CLOSED = "The tab of {name} closed, so STEER-IT did not open it again. The conversation is saved. Run again: {command}"
NO_ENGINE = "A restart of {name} stopped half way, and STEER-IT is not open. The conversation is saved. Open it with: {attach}"
OTHER_TAB = "A restart of {name} stopped half way, and a tab for it is open. Look at that tab first: it can wait there with a question. When it does not, close it and run again: {command}"
NOT_SEEN = "STEER-IT opened {name} again in its tab and does not see it run after {seconds} seconds. Look at its tab: it can wait there with a question."
RUNS_AGAIN = "{name} runs again in a tab of STEER-IT with the same conversation and without full access."
ASKS = "Restart {name}? {tool} ends, and the same conversation opens again in the same tab, without full access."
NOT_VISIBLE = "STEER-IT cannot see if a step runs or if unsent text stands in the input line. Look at the tab first: both get lost."
ENDS_TOO = "These programs of the session end too: {programs}."
LEFT_THE_TAB = "A program that left the tab earlier is not in this list and can go on."


@dataclass(frozen=True)
class Found:
    name: str
    tool: str
    id: str
    pid: int
    pane: str
    window: engine.Handle
    first: int
    title: str
    key: str
    folder: str
    programs: tuple[tuple[int, int, str], ...]
    below: tuple[tuple[int, int, str], ...]

    def same(self, other: "Found") -> bool:
        return (self.id, self.pid, self.pane, self.first, self.key, self.folder) == (other.id, other.pid, other.pane, other.first, other.key, other.folder) and {*self.below} >= {*other.below}


def of(name: str, tool: str = "claude", autocompact: str | None = None, hard: bool = False) -> int:
    return run(name, tool, autocompact, hard) if tool in TOOLS else restart.run(name, autocompact, hard)


def run(name: str, tool: str, autocompact: str | None = None, hard: bool = False) -> int:
    try:
        who = caller.find()
        if not who.person or sys.stdin is None or not sys.stdin.isatty():
            raise SourceError(ONLY_A_PERSON.format(command=command(name, tool)))
        if autocompact or hard:
            raise SourceError(OPTIONS.format(command=command(name, tool)))
        print(_restart(name, tool))
    except (SourceError, OSError, ValueError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def command(name: str, tool: str) -> str:
    return f"steer restart {shlex.quote(name)} --tool {tool}"


def _attach(name: str, tool: str) -> str:
    return f"steer attach {shlex.quote(name)} --tool {tool}"


def _restart(name: str, tool: str) -> str:
    if left := _left_open(name, tool):
        return _go_on(name, *left)
    found = _find(name, tool)
    print("\n".join(_says(found)))
    if move._answer("Restart it? [y] yes  [n] no  ") not in ("y", "yes"):
        return NOTHING
    return _in_its_tab(name, found)


def _in_its_tab(name: str, found: Found) -> str:
    tool, hosting = found.tool, host_tab.own_engine()
    with _told(name, tool), hosting.turn():
        now = _find(name, tool)
        if not found.same(now):
            raise SourceError(CHANGED.format(name=_shown(name)))
        place, note = _place(now.tool, now.id), _note(now)
        seen._replace(place, note)
        hosting.hold(now.pane, now.window, now.id, now.key, [*host_tab.NOTICE, WORDS.format(name=_shown(name), command=command(name, tool))])
        _wait_for_the_end(name, note)
        if not hosting.give_back(now.pane, now.id, _argv(note), Path(now.folder)):
            raise SourceError(TAB_CLOSED.format(name=_shown(name), command=command(name, tool)))
        place.unlink(missing_ok=True)
    return _seen_again(name, note)


def _find(name: str, tool: str) -> Found:
    words = {"name": _shown(name), "attach": _attach(name, tool)}
    talk = copilot._one(name).name
    holders = _holders(tool, talk)
    if not holders:
        raise SourceError(NOT_RUNNING.format(**words))
    if len(holders) > 1:
        raise SourceError(SEVERAL.format(count=len(holders), **words))
    [pid] = holders
    hosting = host_tab.own_engine()
    with _told(name, tool):
        if not hosting.socket.exists() or not hosting.running():
            raise SourceError(NO_TAB.format(**words))
        known, windows = processes.every(), hosting.windows()
        panes = [pane for pane in hosting.panes() if pane.pid and pid in {each.pid for each in processes.tree(pane.pid, known)}]
    if len(panes) != 1:
        raise SourceError(NO_TAB.format(**words))
    [pane] = panes
    window = next((each for each in windows if each.handle == pane.window and each.pane_pid == pane.pid), None)
    if window is None or not window.key:
        raise SourceError(NO_TAB.format(**words))
    if terminal.has(window.key):
        raise SourceError(BY_HAND.format(**words))
    inside = _of_the_tab(pane.pid, known)
    if os.getpid() in {each.pid for each in inside}:
        raise SourceError(ITSELF.format(**words))
    if {(kind, one) for kind, held in kept_tabs._held().items() for one, holder in held if holder in {each.pid for each in inside}} != {(tool, talk)}:
        raise SourceError(OTHERS.format(**words))
    folder = process_folder(pid)
    if not folder or not Path(folder).is_dir():
        raise SourceError(NO_FOLDER.format(**words))
    try:
        wall.refuse_linked_start(Path(folder))
    except SourceError as error:
        raise SourceError(NOT_LINKED.format(reason=str(error).rstrip("."), **words)) from None
    below = processes.tree(pid, known)[1:]
    return Found(name, tool, talk, pid, pane.id, pane.window, pane.pid, window.name, window.key, folder, _programs(inside), _programs(below))


def _of_the_tab(first: int, known: dict[int, processes.Process]) -> list[processes.Process]:
    inside = {each.pid: each for each in processes.tree(first, known)}
    if own := known[first].terminal if first in known else 0:
        inside |= {each.pid: each for each in known.values() if each.terminal == own}
    return [each for each in inside.values() if each.state not in processes.GONE]


def _programs(found: list[processes.Process]) -> tuple[tuple[int, int, str], ...]:
    return tuple(sorted((each.pid, each.began, each.name) for each in found))


def _holders(tool: str, talk: str) -> list[int]:
    return sorted({pid for one, pid in kept_tabs._held().get(tool, []) if one == talk})


def _says(found: Found) -> Iterator[str]:
    yield ASKS.format(name=_shown(found.name), tool=TOOLS[found.tool])
    yield NOT_VISIBLE
    if found.below:
        yield ENDS_TOO.format(programs=_named(found.below))
    yield LEFT_THE_TAB


def _named(programs: tuple[tuple[int, int, str], ...] | list[list]) -> str:
    return ", ".join(f"{_shown(str(name))} (process {pid})" for pid, _, name in programs)


def _shown(name: str) -> str:
    return seen.clean(name, NAME_LIMIT)


def _place(tool: str, talk: str) -> Path:
    return state_folder() / FOLDER / seen.path("", tool, talk).name


def _note(found: Found) -> dict:
    return {
        "v": seen.FORMAT, "id": found.id, "tool": found.tool, "name": found.name, "title": found.title, "key": found.key, "place": found.folder,
        "at": time.time(), "boot": kept_tabs._boot(), "programs": [list(each) for each in found.programs], "by": half_way.by_this_one(),
    }


def _sound(note: dict) -> bool:
    words, programs = [note.get(each) for each in ("id", "tool", "name", "title", "key", "place", "boot")], note.get("programs")
    return (
        all(isinstance(each, str) and each for each in words) and kept_tabs.ID.fullmatch(note["id"]) is not None and engine.KEY.fullmatch(note["key"]) is not None
        and isinstance(programs, list) and all(isinstance(each, list) and [type(part) for part in each] == [int, int, str] for each in programs)
    )


def _left_open(name: str, tool: str) -> tuple[Path, dict] | None:
    notes = [(place, note) for place in sorted((state_folder() / FOLDER).glob("*.json")) if _sound(note := seen.read(place)) and note["tool"] == tool and name in (note["name"], note["id"])]
    left = []
    for place, note in notes:
        if half_way._still_restarts(note):
            raise SourceError(NOW.format(name=_shown(name)))
        if _holders(tool, note["id"]) and not _still_there(note):
            place.unlink(missing_ok=True)
        elif not _holders(tool, note["id"]):
            left.append((place, note))
    return max(left, key=lambda one: one[1].get("at") or 0) if left else None


def _still_there(note: dict) -> list[list]:
    if note["boot"] != kept_tabs._boot():
        return []
    return [each for each in note["programs"] if seat.runs(each[0], each[1]) != seat.ENDED]


def _wait_for_the_end(name: str, note: dict) -> None:
    until = time.monotonic() + ENDS_WITHIN
    while left := _still_there(note) or [[pid, 0, note["tool"]] for pid in _holders(note["tool"], note["id"])]:
        if time.monotonic() > until:
            raise SourceError(STILL_RUNS.format(programs=_named(left), name=_shown(name), command=command(name, note["tool"])))
        time.sleep(LOOKS_EACH)


def _go_on(name: str, place: Path, note: dict) -> str:
    tool, folder = note["tool"], Path(note["place"])
    words = {"name": _shown(name), "attach": _attach(note["id"], tool), "command": command(name, tool)}
    if not folder.is_dir():
        raise SourceError(NO_FOLDER.format(**words))
    hosting = host_tab.own_engine()
    with _told(name, tool):
        if not hosting.socket.exists() or not hosting.running():
            raise SourceError(NO_ENGINE.format(**words))
        with hosting.turn():
            _wait_for_the_end(name, note)
            pane = next((each.id for each in hosting.panes() if each.mark == note["id"]), "")
            if not pane or not hosting.give_back(pane, note["id"], _argv(note), folder):
                if any(window.key == note["key"] and not window.ended for window in hosting.windows()):
                    raise SourceError(OTHER_TAB.format(**words))
                hosting.open(note["title"], _argv(note), {}, note["key"], folder)
            place.unlink(missing_ok=True)
    return _seen_again(name, note)


def _argv(note: dict) -> list[str]:
    return [*kept_tabs._told_by("attach"), note["id"], "--tool", note["tool"]]


def _seen_again(name: str, note: dict) -> str:
    until = time.monotonic() + SEEN_WITHIN
    while time.monotonic() < until:
        if _holders(note["tool"], note["id"]):
            return RUNS_AGAIN.format(name=_shown(name))
        time.sleep(LOOKS_EACH)
    raise SourceError(NOT_SEEN.format(name=_shown(name), seconds=int(SEEN_WITHIN)))


@contextlib.contextmanager
def _told(name: str, tool: str) -> Iterator[None]:
    try:
        yield
    except FAILED as error:
        words = f"tmux gave no answer in {engine.WAIT} seconds" if isinstance(error, subprocess.TimeoutExpired) else str(error).rstrip(".")
        raise SourceError(SILENT.format(error=words, name=_shown(name), command=command(name, tool))) from None
