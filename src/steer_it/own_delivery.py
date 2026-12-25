import contextlib
import fcntl
import os
import re
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass

from steer_it import claude, codex, copilot, dialog, engine, opening
from steer_it.session import Group, Kind, Session, SourceError
from steer_it.tab_screen import INVERSE

MARKS = {"claude": "❯", "copilot": "❯", "codex": "›"}
NAMES = {"claude": "Claude Code", "copilot": "Copilot", "codex": "Codex"}
MARKERS = (
    "esc to cancel",
    "enter to confirm",
    "enter to select",
    "enter to submit",
    "do you want to",
    "would you like to",
    "[y/n]",
    "allow command?",
    "action required",
    "folder access",
    "trust",
    "requests your input",
)
WORKS = ("esc to interrupt", "ctrl+c interrupt")
SPINNER = tuple(chr(code) for code in range(0x2801, 0x2900))
RULE = re.compile(r"─{10,}")
NAMED_RULE = re.compile(r"─+ .{1,200} ─+")
CODES = re.compile(r"\x1b\[([0-9;:]*)m")
FOLDED = re.compile(r"\[Pastedtext#[0-9]+(?:\+[0-9]+lines)?\]|\[Paste#[0-9]+-[0-9]+lines\]")
WORDS = re.compile(r"[A-Za-z0-9]+(?: [A-Za-z0-9]+)*")
COMMANDS = "!/#&@$"
LONGEST_FOOTER = 8
SHORTEST_PART = 40
SHORTEST_MARK = 3
WITHIN = 3.0
LOOK_EVERY = 0.05
SAME_READS = 4
LOCK = "typing"
FAILURES = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)


class Refused(Exception):
    pass


class Unclear(Exception):
    pass


@dataclass(frozen=True)
class Target:
    hosting: engine.Engine
    window: engine.Window
    tool: str
    session: str
    group: Group
    lock: str


@dataclass(frozen=True)
class Cell:
    letter: str
    dim: bool
    inverse: bool


@dataclass(frozen=True)
class Box:
    text: str
    empty: bool
    footer: list[str]
    top: int
    bottom: int


def find(to: str, session: str | None = None) -> Target | None:
    try:
        hosting = engine.TmuxEngine(engine.folder())
        if not hosting.socket.exists():
            return None
        windows = [window for window in hosting.windows() if not window.ended]
    except FAILURES:
        return None
    live = _live()
    placed = {found: _window(found, windows) for found in live}
    if session:
        meant = [found for found in live if found.id == session]
        silent = []
    else:
        meant = [found for found in live if to in (found.name, found.id) or _called(placed[found], found.tool, to)]
        seen = {window.handle for window in placed.values() if window}
        silent = [window for window in windows if window.handle not in seen and any(_called(window, tool, to) for tool in MARKS)]
    shown = {window.handle: window for window in [*(placed[found] for found in meant), *silent] if window}
    if not shown:
        return None
    count = len(shown) + sum(placed[found] is None for found in meant)
    if count != 1:
        raise Refused(f"{count} running sessions have the name {to}; STEER-IT delivers only to one")
    window = next(iter(shown.values()))
    inside = [found for found in live if placed[found] == window]
    tool = inside[0].tool if inside else opening._tool_in(window)
    return Target(hosting, window, tool, meant[0].id if len(meant) == 1 else "", _state(inside), str(hosting.folder / LOCK))


def deliver(target: Target, to: str, text: str) -> str:
    wanted = _typed(text)
    if not wanted.strip():
        raise Refused("the text is empty")
    first = wanted.lstrip()[0]
    if first in COMMANDS:
        raise Refused(f"the text starts with {first}, and {NAMES[target.tool]} would read it as a command; start it with a word")
    with _alone(target):
        try:
            _paste(target, to, wanted)
        except FAILURES:
            raise _unclear(to, "the paste gave no clear result, and STEER-IT pressed no Enter") from None
        _press(target, to, wanted)
        _see_it_go(target, to)
    return target.window.handle


def hosts(session: str) -> bool:
    try:
        return find("", session) is not None
    except Refused:
        return False


def read_box(tool: str, lines: list[str]) -> Box | None:
    rows = _cells(lines)
    plain = _plain(rows)
    rules = [index for index, line in enumerate(plain) if RULE.fullmatch(line)]
    if not rules:
        return None
    last = rules[-1]
    top = next((index for index in range(last - 1, -1, -1) if RULE.fullmatch(plain[index]) or NAMED_RULE.fullmatch(plain[index])), None)
    if top is None or last - top < 2 or not plain[top + 1].startswith(MARKS[tool]):
        return None
    cells = [cell for row in [rows[top + 1][1:], *rows[top + 2 : last]] for cell in row if not cell.letter.isspace()]
    return Box("".join(cell.letter for cell in cells), _only_a_hint(cells), [line for line in plain[last + 1 :] if line], top + 1, last)


def _only_a_hint(cells: list[Cell]) -> bool:
    bright = [cell for cell in cells if not cell.dim]
    return not bright or (len(bright) == 1 and bright[0].inverse and cells[0] is bright[0] and len(cells) > 1)


def _plain(rows: list[list[Cell]]) -> list[str]:
    return ["".join(cell.letter for cell in row).rstrip() for row in rows]


def _cells(lines: list[str]) -> list[list[Cell]]:
    dim = inverse = False
    rows = []
    for line in lines:
        row: list[Cell] = []
        for index, part in enumerate(CODES.split(line)):
            if index % 2:
                dim, inverse = _style(part, dim, inverse)
            else:
                row.extend(Cell(letter, dim, inverse) for letter in part if letter.isprintable())
        rows.append(row)
    return rows


def _style(codes: str, dim: bool, inverse: bool) -> tuple[bool, bool]:
    values = iter(codes.split(";"))
    for value in values:
        if value in ("38", "48", "58"):
            for _ in range(3 if next(values, "") == "2" else 1):
                next(values, "")
        elif value in ("", "0"):
            dim = inverse = False
        elif value in ("2", "22"):
            dim = value == "2"
        elif value in (INVERSE, "27"):
            inverse = value == INVERSE
    return dim, inverse


def _live() -> list[Session]:
    live = []
    try:
        live += claude.read()
    except claude.NotInstalled:
        pass
    except (SourceError, OSError, ValueError):
        raise Refused("STEER-IT could not read the running Claude sessions") from None
    for read in (codex.read, copilot.read):
        with contextlib.suppress(SourceError, OSError, ValueError):
            live += read()
    return [session for session in live if session.id and session.group is not Group.STOPPED and session.kind is not Kind.STARTED]


def _window(session: Session, windows: list[engine.Window]) -> engine.Window | None:
    key = opening._key(session)
    running = next((window for window in windows if opening._runs_in(session, window)), None)
    return running or next((window for window in windows if window.key == key), None)


def _called(window: engine.Window | None, tool: str, to: str) -> bool:
    if window is None:
        return False
    return window.key == opening.started_key(tool, to) if window.key else tool == "codex" and window.name == to


def _state(sessions: list[Session]) -> Group:
    groups = {session.group for session in sessions if (session.tool, session.group) != ("copilot", Group.UNKNOWN)}
    return next((group for group in groups if group is not Group.IDLE), Group.IDLE)


def _typed(text: str) -> str:
    return "".join(letter for letter in text.replace("\r\n", "\n").replace("\r", "\n") if letter.isprintable() or letter in "\n\t")


def _paste(target: Target, to: str, wanted: str) -> None:
    for _ in range(SAME_READS):
        try:
            screen, box = _check(target, to)
        except FAILURES:
            raise Refused(f"STEER-IT could not read the tab of {to}") from None
        if target.hosting.paste(target.window.handle, wanted, screen, _marks(screen, box)):
            return
    raise Refused(f"the tab of {to} changes all the time; send it again when it is quiet")


def _marks(screen: engine.Screen, box: Box) -> list[engine.Mark]:
    plain = _plain(_cells(screen.lines))
    found = []
    for rows in (range(box.bottom - 1, box.top - 1, -1), range(len(plain) - 1, box.bottom, -1)):
        for row in rows:
            words = max(WORDS.findall(plain[row]), key=len, default="")
            if len(words) >= SHORTEST_MARK:
                found.append(engine.Mark(words, next(place for place, line in enumerate(plain, 1) if words in line)))
                break
    return found


def _check(target: Target, to: str) -> tuple[engine.Screen, Box]:
    if target.group is not Group.IDLE:
        raise Refused(f"{to} {'waits for the person' if target.group is Group.WAITING else 'works'}; STEER-IT delivers only to an idle session")
    screen = target.hosting.screen(target.window.handle)
    if screen.scrolled:
        raise Refused(f"the person scrolls in the tab of {to}; deliver it when the tab is back at its end")
    box = _open_box(target, to, screen)
    if not box.empty:
        raise Refused(f"the input of {to} holds text; deliver it after the person sends or clears it")
    return screen, box


def _open_box(target: Target, to: str, screen: engine.Screen) -> Box:
    box = read_box(target.tool, screen.lines)
    _no_dialog(to, screen, box)
    if box is None or len(box.footer) > LONGEST_FOOTER:
        raise Refused(f"the input of {to} is not on screen")
    below = " ".join(box.footer).lower()
    if any(each in below for each in WORKS) or (target.tool == "codex" and screen.title.startswith(SPINNER)):
        raise Refused(f"{to} works; STEER-IT delivers only to an idle session")
    return box


def _no_dialog(to: str, screen: engine.Screen, box: Box | None) -> None:
    plain = _plain(_cells(screen.lines))
    below = "\n".join(box.footer if box else plain).lower()
    marker = next((each for each in MARKERS if each in below), None)
    if marker or dialog.waits(screen.title, plain):
        raise Refused(f"the tab of {to} may show a dialog{f' (\"{marker}\")' if marker else ''} that only the person answers")


def _press(target: Target, to: str, wanted: str) -> None:
    whole = "".join(wanted.split())
    last, same = "", 0
    for screen in _screens(target):
        try:
            box = _open_box(target, to, screen)
        except Refused as refusal:
            raise _unclear(to, f"{refusal}, and STEER-IT pressed no Enter") from None
        same = same + 1 if box.text == last else 1
        last = box.text
        if box.text == whole or FOLDED.fullmatch(box.text) or (same >= SAME_READS and len(last) >= SHORTEST_PART and last in whole):
            try:
                if target.hosting.enter(target.window.handle, screen, _marks(screen, box)):
                    return
            except FAILURES:
                raise _unclear(to, "the Enter key gave no clear result") from None
    raise _unclear(to, "its input does not show the text as STEER-IT typed it, and STEER-IT pressed no Enter")


def _see_it_go(target: Target, to: str) -> None:
    for screen in _screens(target):
        box = read_box(target.tool, screen.lines)
        try:
            _no_dialog(to, screen, box)
        except Refused:
            raise _unclear(to, "a dialog opened when STEER-IT pressed Enter") from None
        if box is not None and box.empty:
            return
    raise _unclear(to, "its input still holds text after Enter")


def _screens(target: Target) -> Iterator[engine.Screen]:
    until = time.monotonic() + WITHIN
    while time.monotonic() < until:
        with contextlib.suppress(*FAILURES):
            yield target.hosting.screen(target.window.handle)
        time.sleep(LOOK_EVERY)


def _unclear(to: str, why: str) -> Unclear:
    return Unclear(f"the text to {to} may be typed: {why}. Look at its tab before you send it again.")


@contextlib.contextmanager
def _alone(target: Target) -> Iterator[None]:
    handle = os.open(target.lock, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("another STEER-IT types into a tab at this moment; send it again") from None
        yield
    finally:
        os.close(handle)
