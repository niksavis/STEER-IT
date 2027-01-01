import os
import re
import shlex
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from steer_it import codex, copilot, engine, person_box, processes, tab_question
from steer_it.cells import PIECE
from steer_it.session import Group, Session, process_folder

READERS = {"codex": codex.read, "copilot": copilot.read}
SIGNS = {"codex": "›", "copilot": "❯"}
RULE = re.compile(r"─{20,}")
STYLE = re.compile(r"\x1b\[([0-9;]*)m")
START = 2
ENDS_WITHIN = 10.0
LOOK_EVERY = 0.1
FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)
SEES_NO_TURN = "STEER-IT cannot see if a turn runs in it. A person allows that with: steer activity on"


class Stays(Exception):
    def __init__(self, why: str, by: str = "") -> None:
        super().__init__(why)
        self.by = by


@dataclass(frozen=True)
class Resting:
    session: Session
    window: engine.Window
    pid: int
    began: int

    @property
    def folder(self) -> Path:
        return Path(process_folder(self.pid) or self.session.place or self.session.folder)


def tabs() -> engine.TmuxEngine:
    try:
        hosting = engine.TmuxEngine(engine.folder())
        if hosting.socket.exists() and hosting.running():
            return hosting
    except FAILED as error:
        raise Stays(f"the tabs of STEER-IT did not answer: {error}") from None
    raise Stays("STEER-IT is not open, so it cannot read the input line of this session")


def find(hosting: engine.TmuxEngine, name: str, tool: str, tab: int | None = None) -> Resting:
    live = [session for session in READERS[tool]() if session.group is not Group.STOPPED and name in (session.name, session.id)]
    known = processes.every()
    try:
        windows = hosting.windows()
    except FAILED as error:
        raise Stays(f"the tabs of STEER-IT did not answer: {error}") from None
    placed = [(session, pid, window) for session in live for pid, window in [_place(session, windows, known)]]
    if tab is not None:
        placed = [each for each in placed if each[2] is not None and each[2].handle == f"@{tab}"]
        if not placed:
            raise Stays(f"no open {tool} session with this name runs in tab {tab} of STEER-IT")
    if not placed:
        raise Stays(f"no open {tool} session has this name")
    if len(placed) > 1:
        tabs = [str(window.handle).removeprefix("@") for _, _, window in placed if window is not None]
        ways = " or ".join(f"--tab {each}" for each in dict.fromkeys(tabs)) if len(set(tabs)) == len(placed) else "its id in place of the name"
        openers = {window.by if window else "" for _, _, window in placed}
        raise Stays(f"{len(placed)} open {tool} sessions have this name. Name the one that you mean with {ways}", openers.pop() if len(openers) == 1 else "")
    session, pid, window = placed[0]
    if window is None or pid is None:
        raise Stays("it runs in no tab of STEER-IT, so STEER-IT cannot read its input line")
    return Resting(session, window, pid, known[pid].began)


def _place(session: Session, windows: list[engine.Window], known: dict[int, processes.Process]) -> tuple[int | None, engine.Window | None]:
    pid = session.pid or (copilot.processes().get(session.id) if session.tool == "copilot" else None)
    if pid is None or pid not in known:
        return None, None
    try:
        group = os.getsid(pid)
    except OSError:
        return None, None
    return pid, next((window for window in windows if window.pane_pid == group and not window.ended), None)


def prove(hosting: engine.TmuxEngine, one: Resting, pane: str) -> None:
    again = find(hosting, one.session.id, one.session.tool)
    if (again.pid, again.began, again.window.handle) != (one.pid, one.began, one.window.handle):
        raise Stays("another session runs in its tab now")
    if again.session.group is Group.UNKNOWN:
        raise Stays(SEES_NO_TURN)
    drawing = hosting.drawing(pane)
    plain = [_plain(line) for line in drawing.lines]
    if tab_question.read(drawing.title, plain, one.session.tool) is not None or again.session.group is Group.WAITING:
        raise Stays("a question of the tool is open in its tab")
    if again.session.group is not Group.IDLE:
        raise Stays("it works on a turn now")
    if work := _work(one.pid):
        raise Stays(f"{work} still runs in it")
    if not is_empty(one.session.tool, drawing):
        raise Stays("its input line holds text that is not sent, or STEER-IT cannot read that line")


def _plain(line: str) -> str:
    return "".join(found[2] or "" for found in PIECE.finditer(line))


def _work(pid: int) -> str:
    known = processes.every()
    try:
        group = os.getsid(pid)
    except OSError:
        return "another program"
    for process in processes.tree(pid, known)[1:]:
        if process.state in processes.GONE:
            continue
        try:
            apart = os.getsid(process.pid) != group
        except ProcessLookupError:
            continue
        except OSError:
            apart = True
        if apart or process.name in processes.SHELLS:
            return f"a command ({engine.printable(process.name) or 'without a name'})"
    return ""


def is_empty(tool: str, drawing: engine.Drawing) -> bool:
    lines, at = drawing.lines, drawing.down
    if not drawing.types or drawing.across != START or not 0 < at < len(lines) - 1:
        return False
    if not all(RULE.fullmatch(_plain(lines[place]).strip()) for place in (at - 1, at + 1)):
        return False
    signs = [(letter, dim) for letter, dim in _letters(lines[at]) if not letter.isspace()]
    if not signs or signs[0][0] != SIGNS[tool] or _plain(lines[at])[:1] != SIGNS[tool]:
        return False
    after = signs[1:]
    return bool(after) and all(dim for _, dim in after) if tool == "codex" else not after


def _letters(line: str) -> Iterator[tuple[str, bool]]:
    dim, place = False, 0
    for found in STYLE.finditer(line):
        yield from ((letter, dim) for letter in line[place : found.start()])
        dim, place = _dims(found[1], dim), found.end()
    yield from ((letter, dim) for letter in line[place:])


def _dims(codes: str, dim: bool) -> bool:
    numbers = [int(each or 0) for each in codes.split(";")]
    while numbers:
        number = numbers.pop(0)
        if number in (38, 48):
            del numbers[: 2 if numbers[:1] == [5] else 4]
        elif number in (0, 22):
            dim = False
        elif number == 2:
            dim = True
    return dim


def close(hosting: engine.TmuxEngine, one: Resting, allowed: Callable[[], None]) -> str:
    try:
        pane = next((each.id for each in hosting.panes() if each.window == one.window.handle and each.pid == one.window.pane_pid), None)
        if pane is None:
            raise Stays("STEER-IT cannot find its tab")
        opened = hosting.opened(pane)
        prove(hosting, one, pane)
        allowed()
        prove(hosting, one, pane)
        if not hosting.close_unseen(one.window.handle, pane, opened):
            raise Stays("a person looks at its tab now, or opened it a moment ago")
    except FAILED as error:
        raise Stays(f"its tab did not answer: {error}") from None
    return _ends(one)


def _ends(one: Resting) -> str:
    until = time.monotonic() + ENDS_WITHIN
    while _runs(one) and time.monotonic() < until:
        time.sleep(LOOK_EVERY)
    if not _runs(one):
        return ""
    try:
        os.kill(one.pid, signal.SIGTERM)
    except ProcessLookupError:
        return ""
    return f"Its tab is closed, and its process {one.pid} got the signal to end, because it still ran"


def _runs(one: Resting) -> bool:
    now = processes.every().get(one.pid)
    return now is not None and now.began == one.began and now.state not in processes.GONE


def way_back(one: Resting, place: Path) -> str:
    tool, name = one.session.tool, one.session.id
    saved = {"codex": codex.saved, "copilot": copilot.saved}[tool](name)
    if not saved:
        return "It had no turn, so there is no conversation to open again"
    return f"Open the conversation again: cd {shlex.quote(str(place))} && steer attach {shlex.quote(name)} --tool {tool}"


def take_back(tool: str, conversation: str, why: str) -> int:
    count = 0
    for task in person_box.tasks(person_box.of(tool, conversation)):
        if task.is_open and not task.answered:
            person_box.close(task, person_box.CLOSED, note=person_box.line("--reason", f"the session was closed: {why}"))
            count += 1
    return count
