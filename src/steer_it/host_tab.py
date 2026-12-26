import contextlib
import itertools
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
FRAME = re.compile(r"─+(?: (?P<name>.+) ─+)?")


@dataclass(frozen=True)
class Tab:
    pane: str
    window: engine.Handle
    pid: int | None
    waits: bool
    in_shell: bool = False
    runs_there: bool = False
    stays: bool = False


@dataclass(frozen=True)
class Screen:
    text: str | None
    empty: bool
    calm: bool


def of(session_id: str, attach_id: str, name: str, pid: int = 0) -> Tab | None:
    try:
        hosting = own_engine()
        if not hosting.socket.exists() or not hosting.running():
            return None
        known = processes.every()
        if not attach_id:
            return _only([tab for pane in hosting.panes() if (tab := _around(pane, pid, known))])
        rest, panes = [], []
        for pane in hosting.panes():
            tab = _tab(pane, session_id, attach_id, known)
            (panes if tab else rest).append(tab or pane)
        views = [(pane, _framed(hosting.screen(pane.id)), views) for pane in rest if (views := _views(pane, known))]
        panes += [_kept(pane, words) for pane, framed, words in views if framed == name]
        unclear = [_kept(pane, words) for pane, framed, words in views if framed is None and any(_can_show(each, name) for each in words)]
    except FAILED as error:
        raise SourceError(f"STEER-IT cannot see if a tab of STEER-IT shows it ({error})") from None
    return _only(panes) or next(iter(unclear), None)


def _only(panes: list[Tab]) -> Tab | None:
    if len(panes) > 1:
        raise SourceError(f"{len(panes)} tabs of STEER-IT show it. Close all but one of them")
    return next(iter(panes), None)


def read(tab: Tab, name: str) -> Screen:
    if tab.waits:
        return Screen(None, True, False)
    try:
        text = own_engine().screen(tab.pane)
    except FAILED:
        return Screen(None, False, False)
    plain = delivery.COLOR.sub("", text)
    try:
        delivery._no_marker(name, plain)
    except delivery.Refused:
        return Screen(plain, _empty(text, tab, name), False)
    return Screen(plain, _empty(text, tab, name), True)


def quiet(tab: Tab, name: str) -> str:
    if tab.waits:
        return ""
    hosting = own_engine()
    with contextlib.suppress(*FAILED):
        hosting.lock(tab.pane, LOCKED_FOR)
        if _empty(hosting.screen(tab.pane), tab, name):
            time.sleep(SETTLES)
            if _empty(hosting.screen(tab.pane), tab, name):
                return ""
    unlock(tab)
    return HOLDS


def hold(tab: Tab, name: str, attach_id: str) -> str:
    shown = seen.clean(name, NAME_LIMIT)
    try:
        own_engine().hold(tab.pane, tab.window, attach_id, f"claude:{attach_id}", [*NOTICE, WORDS.format(name=shown, command=shlex.quote(shown))])
    except FAILED:
        unlock(tab)
        return SILENT
    return ""


def show(tab: Tab, session_id: str, held: str, attach_id: str, folder: str) -> str:
    hosting = own_engine()
    try:
        if not hosting.give_back(tab.pane, held, ["claude", "attach", attach_id], Path(folder)):
            return CLOSED
        until = time.monotonic() + SHOWN_WITHIN
        while time.monotonic() < until:
            if any(pane.id == tab.pane and shows(pane.pid, session_id) for pane in hosting.panes()):
                return ""
            time.sleep(LOOKS_EACH)
    except FAILED:
        return SILENT
    return NOT_SEEN


def attaches(words: list[str], session_id: str) -> bool:
    return delivery._attaches(_of_claude(words), session_id)


def unlock(tab: Tab) -> None:
    with contextlib.suppress(*FAILED):
        own_engine().unlock(tab.pane)


def own_engine() -> engine.TmuxEngine:
    return engine.TmuxEngine(engine.folder())


def _tab(pane: engine.Pane, session_id: str, attach_id: str, known: dict[int, processes.Process]) -> Tab | None:
    if pane.mark == attach_id or shows(pane.pid, session_id):
        return Tab(pane.id, pane.window, pane.pid, pane.mark == attach_id)
    if pane.pid and any(shows(each.pid, session_id) for each in processes.tree(pane.pid, known)[1:]):
        return Tab(pane.id, pane.window, pane.pid, False, in_shell=True)
    return None


def _around(pane: engine.Pane, pid: int, known: dict[int, processes.Process]) -> Tab | None:
    if pane.pid and pid in {each.pid for each in processes.tree(pane.pid, known)}:
        return Tab(pane.id, pane.window, pane.pid, False, in_shell=True, runs_there=True)
    return None


def _kept(pane: engine.Pane, views: list[list[str]]) -> Tab:
    return Tab(pane.id, pane.window, pane.pid, False, in_shell=True, stays=any(words[1:2] != ["attach"] for words in views))


def _views(pane: engine.Pane, known: dict[int, processes.Process]) -> list[list[str]]:
    found = [_of_claude(_words(each.pid)) for each in processes.tree(pane.pid, known)] if pane.pid else []
    return [words for words in found if words and "--json" not in words]


def _can_show(words: list[str], name: str) -> bool:
    return words[1:2] == ["agents"] or (words[1:2] == ["attach"] and any(word.casefold() in name.casefold() for word in words[2:3]))


def _framed(text: str) -> str | None:
    plain = [delivery.COLOR.sub("", line).rstrip() for line in delivery._box(text)]
    frames = [found["name"] or "" for line, below in itertools.pairwise(plain[:-1]) if below.startswith("❯") and (found := FRAME.fullmatch(line))]
    return frames[-1] if frames else None


def _of_claude(words: list[str]) -> list[str]:
    at = next((at for at, word in enumerate(words[1:], 1) if not word.startswith("-")), 0) if words and RUNS_A_SCRIPT.fullmatch(Path(words[0]).name) else 0
    return words[at:] if words and Path(words[at]).name == "claude" else []


def _empty(text: str, tab: Tab, name: str) -> bool:
    return delivery._empty(delivery._box(text), name, not tab.runs_there)


def shows(pid: int | None, session_id: str) -> bool:
    return attaches(_words(pid), session_id)


def _words(pid: int | None) -> list[str]:
    try:
        return (processes.PROCESSES / str(pid) / "cmdline").read_bytes().decode("utf-8", "replace").rstrip("\0").split("\0")
    except OSError:
        return []
