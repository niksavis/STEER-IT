import contextlib
import os
import re
import shlex
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from steer_it import codex, consent, copilot, engine, person_box, processes, readers, tab_question
from steer_it.cells import PIECE
from steer_it.session import Group, Kind, Session, SourceError, process_folder

READERS = {"codex": codex.read, "copilot": copilot.read}
HELD = {"codex": lambda: list(codex.writers().items()), "copilot": copilot.held}
SIGNS = {"codex": "›", "copilot": "❯"}
RULE = re.compile(r"─{20,}")
STYLE = re.compile(r"\x1b\[([0-9;]*)m")
START = 2
ENDS_WITHIN = 10.0
LOOK_EVERY = 0.1
FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)
ASKS = "a question of the tool is open in its tab"
WORKS_OR_WAITS = "it works on a turn now, or it waits for a person: the tool does not say which"
SEES_NO_TURN = "STEER-IT cannot see if a turn runs in it. A person allows that with: steer activity on"

SEVERAL = "its tab holds {count} conversations, and the close would end each of them"
HELPER = "a helper that it started still works, or STEER-IT cannot prove that it ended"


class Stays(Exception):
    def __init__(self, why: str, *by: str) -> None:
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
    live = [session for session in READERS[tool]() if session.group is not Group.STOPPED]
    known = processes.every()
    try:
        windows = hosting.windows()
    except FAILED as error:
        raise Stays(f"the tabs of STEER-IT did not answer: {error}") from None
    placed = [(session, pid, window) for session in live for pid, window in [_place(session, windows, known)] if name in (session.name, session.id) or (window is not None and name == window.name)]
    with_a_session = {window.handle for _, _, window in placed if window is not None}
    silent = [window for window in windows if not window.ended and window.name == name and (window.key.partition(":")[0] or "codex") == tool and window.handle not in with_a_session]
    if tab is not None:
        silent = [window for window in silent if window.handle == f"@{tab}"]
        placed = [each for each in placed if each[2] is not None and each[2].handle == f"@{tab}"]
        if not placed and not silent:
            raise Stays(f"no open {tool} session with this name runs in tab {tab} of STEER-IT")
    if not placed and not silent:
        raise Stays(f"no open {tool} session has this name")
    if (count := len(placed) + len(silent)) > 1:
        tabs = [str(window.handle).removeprefix("@") for window in (*(window for _, _, window in placed), *silent) if window is not None]
        ways = " or ".join(f"--tab {each}" for each in sorted(set(tabs), key=int)) if len(set(tabs)) == count else "its id in place of the name"
        if not silent and len(set(tabs)) == 1 and len(tabs) == count:
            raise Stays(SEVERAL.format(count=count), placed[0][2].by)
        openers = [window.by for window in (*(window for _, _, window in placed), *silent) if window is not None]
        raise Stays(f"{count} open {tool} sessions have this name. Name the one that you mean with {ways}", *openers)
    if not placed:
        raise Stays(_silent(hosting, silent[0], tool), silent[0].by)
    session, pid, window = placed[0]
    if window is None or pid is None:
        raise Stays("it runs in no tab of STEER-IT, so STEER-IT cannot read its input line")
    return Resting(session, window, pid, known[pid].began)


def _silent(hosting: engine.TmuxEngine, window: engine.Window, tool: str) -> str:
    with contextlib.suppress(*FAILED):
        for pane in hosting.panes():
            if pane.window == window.handle:
                drawing = hosting.drawing(pane.id)
                if tab_question.read(drawing.title, [_plain(line) for line in drawing.lines], tool) is not None:
                    return ASKS
    return "STEER-IT sees no session in its tab, so it cannot prove that it rests"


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
    drawing = hosting.drawing(pane)
    plain = [_plain(line) for line in drawing.lines]
    if tab_question.read(drawing.title, plain, one.session.tool) is not None or again.session.group is Group.WAITING:
        raise Stays(ASKS)
    if again.session.group is Group.UNKNOWN:
        raise Stays(WORKS_OR_WAITS if consent.read_sessions() else SEES_NO_TURN)
    if again.session.group is not Group.IDLE:
        raise Stays("it works on a turn now")
    _alone(one)
    if work := _work(one.pid):
        raise Stays(f"{work} still runs in it")
    if not is_empty(one.session.tool, drawing):
        raise Stays("its input line holds text that is not sent, or STEER-IT cannot read that line")


def _alone(one: Resting) -> None:
    tool = one.session.tool
    try:
        held, listed = HELD[tool](), READERS[tool]()
    except SourceError as error:
        raise Stays(f"STEER-IT cannot see which conversations run in its tab: {error}") from None
    there = {talk for talk, pid in held if pid == one.pid} | {session.id for session in listed if session.pid == one.pid}
    known = {session.id: session for session in listed}
    others = [known.get(talk) for talk in there - {one.session.id}]
    if several := sum(other is None or other.kind is not Kind.STARTED for other in others):
        raise Stays(SEVERAL.format(count=several + 1))
    if any(other is not None and other.group is not Group.IDLE for other in others) or (tool == "copilot" and copilot.helper_runs(one.session.id)):
        raise Stays(HELPER)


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


def main_folder(place: Path) -> Path:
    common = readers.git(place, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common.strip()).parent if common and common.strip() else place


def take_back(tool: str, conversation: str, why: str) -> tuple[int, int]:
    taken = stay = 0
    note = person_box.line("--reason", f"the session was closed: {why}"[: person_box.LONGEST])
    for task in person_box.tasks(person_box.of(tool, conversation)):
        if task.is_open and not task.answered:
            try:
                person_box.close(task, person_box.CLOSED, note=note)
                taken += 1
            except (SourceError, OSError):
                stay += 1
    return taken, stay
