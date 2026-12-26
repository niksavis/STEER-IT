import contextlib
import itertools
import re
import shlex
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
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
BEHIND = "it does not run in front in its tab of STEER-IT, so STEER-IT cannot read its input line. Bring it back in that tab, for example with fg, and send or clear its text. Then run the command again"
INSIDE = "it runs in a terminal of another program in its tab of STEER-IT, for example in vim or below script, so STEER-IT cannot tell whose input line the tab shows. Send or clear its text, end it there with /exit, and open its conversation again in the shell of the tab. Then run the command again"
UNCLEAR = 'the tab "{title}" of STEER-IT runs claude {view} and can show it, and STEER-IT finds no input line there. Answer the question that is open in that tab or leave that view, then run the command again'
NAMED = '. The tab is "{title}" and runs claude {view}'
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
    session: int = 0
    stays: bool = False
    unclear: str = ""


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
        unclear = [replace(_kept(pane, words), unclear=can[0][1]) for pane, framed, words in views if framed is None and (can := [each for each in words if _can_show(each, name)])]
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
    return holds(tab)


def holds(tab: Tab) -> str:
    if why := _hidden(tab):
        return why
    if not tab.unclear and not tab.stays:
        return HOLDS
    title = "?"
    with contextlib.suppress(*FAILED):
        title = next((seen.clean(window.name, NAME_LIMIT) for window in own_engine().windows() if window.handle == tab.window), title)
    return UNCLEAR.format(title=title, view=tab.unclear) if tab.unclear else HOLDS + NAMED.format(title=title, view="agents")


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


def can_open(words: list[str], session_id: str, name: str, listed: Callable[[], list[dict]], stopped: bool = False) -> bool:
    of_claude = _of_claude(words)
    word = next((each.casefold() for each in of_claude[2:] if not each.startswith("-")), "") if of_claude[1:2] == ["attach"] else ""
    if not word or not (session_id.startswith(word) or word in name.casefold()):
        return False
    if word == name.casefold():
        return True
    others = [(str(entry.get("name") or "").casefold(), str(entry.get("sessionId") or "")) for entry in listed() if entry.get("sessionId") != session_id]
    if any(word == other for other, _ in others):
        return False
    return stopped or not any(word in other or known.startswith(word) for other, known in others)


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
        return Tab(pane.id, pane.window, pane.pid, False, in_shell=True, session=pid)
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
    return not _hidden(tab) and delivery._empty(delivery._box(text), name, not tab.session)


def _hidden(tab: Tab) -> str:
    if not tab.session:
        return ""
    known = processes.every()
    session, first = known.get(tab.session), known.get(tab.pid or 0)
    if session and first and session.terminal != first.terminal:
        return INSIDE
    return "" if session and first and session.group == session.front else BEHIND


def shows(pid: int | None, session_id: str) -> bool:
    return attaches(_words(pid), session_id)


def _words(pid: int | None) -> list[str]:
    try:
        return (processes.PROCESSES / str(pid) / "cmdline").read_bytes().decode("utf-8", "replace").rstrip("\0").split("\0")
    except OSError:
        return []
