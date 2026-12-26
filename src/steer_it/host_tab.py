import contextlib
import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from steer_it import delivery, engine, processes, seen
from steer_it.session import SourceError

LOCKED_FOR = 10
SETTLES = 0.3
SHOWN_WITHIN = 5.0
LOOKS_EACH = 0.1
STAYS = 600
NAME_LIMIT = 60
FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)
NOTICE = ("sh", "-c", f"trap '' INT QUIT TSTP; stty -echo 2>/dev/null; printf '%s\\n' \"$1\"; exec sleep {STAYS}", "sh")
WORDS = "STEER-IT restarts {name}. This tab shows it again in a moment. When it does not, run in another tab: steer restart {command}"
HOLDS = "its input line in its tab of STEER-IT holds text, or STEER-IT cannot read that line. Send or clear the text and close an open question, then run the command again"
CLOSED = "its tab closed"
SILENT = "the engine of STEER-IT did not answer"
NOT_SEEN = "STEER-IT does not see it there"
RUNS_A_SCRIPT = re.compile(r"node|bun|deno|python[\d.]*")


@dataclass(frozen=True)
class Tab:
    pane: str
    window: engine.Handle
    pid: int | None
    waits: bool
    in_shell: bool = False


@dataclass(frozen=True)
class Screen:
    text: str | None
    empty: bool
    calm: bool


def of(session_id: str, attach_id: str) -> Tab | None:
    try:
        hosting = _hosting()
        if not hosting.socket.exists() or not hosting.running():
            return None
        known = processes.every()
        panes = [tab for pane in hosting.panes() if (tab := _tab(pane, session_id, attach_id, known))]
    except FAILED as error:
        raise SourceError(f"STEER-IT cannot see if a tab of STEER-IT shows it ({error})") from None
    if len(panes) > 1:
        raise SourceError(f"{len(panes)} tabs of STEER-IT show it. Close all but one of them")
    return panes[0] if panes else None


def read(tab: Tab, name: str) -> Screen:
    if tab.waits:
        return Screen(None, True, False)
    try:
        text = _hosting().screen(tab.pane)
    except FAILED:
        return Screen(None, False, False)
    plain = delivery.COLOR.sub("", text)
    try:
        delivery._no_marker(name, plain)
    except delivery.Refused:
        return Screen(plain, _empty(text, name), False)
    return Screen(plain, _empty(text, name), True)


def quiet(tab: Tab, name: str) -> str:
    if tab.waits:
        return ""
    hosting = _hosting()
    with contextlib.suppress(*FAILED):
        hosting.lock(tab.pane, LOCKED_FOR)
        if _empty(hosting.screen(tab.pane), name):
            time.sleep(SETTLES)
            if _empty(hosting.screen(tab.pane), name):
                return ""
    unlock(tab)
    return HOLDS


def hold(tab: Tab, name: str, attach_id: str) -> str:
    shown = seen.clean(name, NAME_LIMIT)
    try:
        _hosting().hold(tab.pane, tab.window, attach_id, f"claude:{attach_id}", [*NOTICE, WORDS.format(name=shown, command=shlex.quote(shown))])
    except FAILED:
        unlock(tab)
        return SILENT
    return ""


def show(tab: Tab, session_id: str, held: str, attach_id: str, folder: str) -> str:
    hosting = _hosting()
    try:
        if not hosting.give_back(tab.pane, held, ["claude", "attach", attach_id], Path(folder)):
            return CLOSED
        until = time.monotonic() + SHOWN_WITHIN
        while time.monotonic() < until:
            if any(pane.id == tab.pane and _shows(pane.pid, session_id) for pane in hosting.panes()):
                return ""
            time.sleep(LOOKS_EACH)
    except FAILED:
        return SILENT
    return NOT_SEEN


def attaches(words: list[str], session_id: str) -> bool:
    before = words[:-3]
    runs_it = not before or (RUNS_A_SCRIPT.fullmatch(Path(before[0]).name) and all(word.startswith("-") for word in before[1:]))
    return bool(runs_it) and delivery._attaches(words[-3:], session_id)


def unlock(tab: Tab) -> None:
    with contextlib.suppress(*FAILED):
        _hosting().unlock(tab.pane)


def _hosting() -> engine.TmuxEngine:
    return engine.TmuxEngine(engine.folder())


def _tab(pane: engine.Pane, session_id: str, attach_id: str, known: dict[int, processes.Process]) -> Tab | None:
    if pane.mark == attach_id or _shows(pane.pid, session_id):
        return Tab(pane.id, pane.window, pane.pid, pane.mark == attach_id)
    if pane.pid and any(_shows(each.pid, session_id) for each in processes.tree(pane.pid, known)[1:]):
        return Tab(pane.id, pane.window, pane.pid, False, in_shell=True)
    return None


def _empty(text: str, name: str) -> bool:
    return delivery._empty(delivery._box(text), name, True)


def _shows(pid: int | None, session_id: str) -> bool:
    try:
        words = (processes.PROCESSES / str(pid) / "cmdline").read_bytes().decode("utf-8", "replace").rstrip("\0").split("\0")
    except OSError:
        return False
    return attaches(words, session_id)
