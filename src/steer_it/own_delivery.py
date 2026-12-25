import contextlib
import fcntl
import os
import re
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from types import ModuleType

from steer_it import cells, claude, codex, consent, copilot, dialog, engine, kept_tabs, opening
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
MENU = re.compile(r"\b(?:enter|return) (?:to )?(?:select|confirm|submit|continue)\b")
SPINNER = tuple(chr(code) for code in range(0x2801, 0x2900))
RULE = re.compile(r"─{10,}")
NAMED_RULE = re.compile(r"─+ (.{1,200}) ─+")
LIKE_A_NAME = re.compile(r"──+ .+ ─")
FOLDED = re.compile(r"\[Pastedtext#[0-9]+(?:\+[0-9]+lines)?\]|\[Paste#[0-9]+-[0-9]+lines\]")
WORDS = re.compile(r"[A-Za-z0-9]+(?: [A-Za-z0-9]+)*")
COMMANDS = "!/#&@$"
LONGEST_FOOTER = 8
SHORTEST_PART = 40
SHORTEST_MARK = 3
MOST_WORDS = 12
WITHIN = 3.0
LOOK_EVERY = 0.05
SAME_READS = 4
ROWS_ABOVE = 6
LOCK = "typing"
BLIND = "STEER-IT cannot see if a dialog opens"
FAILURES = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)


class Refused(Exception):
    pass


class Moved(Refused):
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
    asked: str | None
    view: str | None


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
    name: str


def find(to: str, session: str | None = None, last: str = "") -> Target | None:
    try:
        hosting = engine.TmuxEngine(engine.folder())
        tabs = hosting.tabs() if hosting.socket.exists() else None
        if tabs is None:
            return None
        windows = [window for window in tabs if not window.ended]
    except FAILURES:
        raise Refused(f"STEER-IT could not read the list of its tabs, so it does not know if one shows {to or 'this session'}") from None
    live, codex_read = _live(last)
    placed = {found: _window(found, windows) for found in live}
    if session:
        meant = [found for found in live if found.id == session]
        silent = []
    else:
        started = copilot.started() if any(found.tool == "copilot" for found in live) else {}
        meant = [found for found in live if _has_name(found, placed[found], started, to)]
        seen = {window.handle for window in placed.values() if window}
        silent = [window for window in windows if window.handle not in seen and _codex_started_as(window, to)]
    shown = {window.handle: window for window in [*(placed[found] for found in meant), *silent] if window}
    if not shown:
        _not_in_another_view(hosting, windows, [found for found in meant if found.attach_id], to)
        return None
    count = len(shown) + sum(placed[found] is None for found in meant)
    if count != 1:
        raise Refused(f"{count} running sessions have the name {to}; STEER-IT delivers only to one")
    window = next(iter(shown.values()))
    inside = [found for found in live if placed[found] == window]
    if len(inside) > 1:
        raise Refused(f"{len(inside)} sessions run in the tab of {to or 'this session'}; STEER-IT delivers only to one")
    if not inside:
        return Target(hosting, window, "codex", "", Group.IDLE if codex_read and not _holds_a_thread(window) else Group.UNKNOWN, str(hosting.folder / LOCK), session, None)
    one = inside[0]
    view = None if opening._runs_in(one, window) else one.name
    if view == "":
        raise Refused(f"the session of {to or 'this tab'} has no name, and its tab shows only the name of a session; STEER-IT cannot tell which one it shows")
    if view is not None and (same := sum(found.tool == one.tool and found.name == view for found in live)) != 1:
        raise Refused(f"{same} running sessions have the name {view}, and their tab shows only the name; STEER-IT delivers only to one")
    return Target(hosting, window, one.tool, one.id, one.group, str(hosting.folder / LOCK), session, view)


def _not_in_another_view(hosting: engine.Engine, windows: list[engine.Window], sessions: list[Session], to: str) -> None:
    for window in windows if sessions else []:
        if not window.pane_pid or not kept_tabs._attached(window.pane_pid):
            continue
        try:
            box = read_box("claude", hosting.screen(window.handle).lines)
        except FAILURES:
            box = None
        if box is None:
            raise Refused(f'STEER-IT cannot read which session the tab "{window.name}" shows now; it may be {to or "this session"}')
        if any(session.name == box.name for session in sessions):
            raise Refused(f'the tab "{window.name}" was opened for another session and shows {box.name or "a session without a name"} now; STEER-IT cannot prove which session that is')


def deliver(target: Target, to: str, text: str) -> str:
    wanted = _typed(text)
    if not wanted.strip():
        raise Refused("the text is empty")
    first = wanted.lstrip()[0]
    if first in COMMANDS:
        raise Refused(f"the text starts with {first}, and {NAMES[target.tool]} would read it as a command; start it with a word")
    with _alone(target):
        try:
            target = _paste(target, to, wanted)
        except FAILURES:
            raise _unclear(target, to, "the paste gave no clear result, and STEER-IT pressed no Enter") from None
        _see_it_go(_press(target, to, wanted), to)
    return target.window.handle


def _proven(target: Target, to: str) -> Target:
    shown = _open_box(target, to, target.hosting.screen(target.window.handle))
    now = _same(target, to)
    if now.group is Group.WAITING:
        raise Refused(f"{to} waits for the person; STEER-IT delivers only to an idle session")
    return now if now.view is not None else replace(now, view=shown.name)


def _same(target: Target, to: str) -> Target:
    now = find(to, target.asked, target.tool)
    if now is None or (now.window.handle, now.window.pane_pid, now.tool) != (target.window.handle, target.window.pane_pid, target.tool) or target.session not in ("", now.session):
        raise Moved(f"another session runs in the tab of {to} now, or the tab is gone")
    return now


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
    typed = [cell for row in [rows[top + 1][1:], *rows[top + 2 : last]] for cell in row if not cell.letter.isspace()]
    return Box("".join(cell.letter for cell in typed), _only_a_hint(typed), [line for line in plain[last + 1 :] if line], top + 1, last, named[1] if (named := NAMED_RULE.fullmatch(plain[top])) else "")


def _only_a_hint(typed: list[Cell]) -> bool:
    bright = [cell for cell in typed if not cell.dim]
    return not bright or (len(bright) == 1 and bright[0].inverse and typed[0] is bright[0] and len(typed) > 1)


def _plain(rows: list[list[Cell]]) -> list[str]:
    return ["".join(cell.letter for cell in row).rstrip() for row in rows]


def _cells(lines: list[str]) -> list[list[Cell]]:
    dim = inverse = False
    rows = []
    for line in lines:
        row: list[Cell] = []
        for style, letter in cells.PIECE.findall(line):
            if style:
                dim, inverse = _style(style[2:-1], dim, inverse)
            elif letter.isprintable() and letter:
                row.append(Cell(letter, dim, inverse))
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


def _live(last: str) -> tuple[list[Session], bool]:
    read = {tool: _claude() if tool == "claude" else _codex_or_copilot(codex if tool == "codex" else copilot) for tool in sorted(NAMES, key=lambda name: name == last)}
    live = [session for sessions in read.values() for session in sessions or []]
    return [session for session in live if session.id and session.group is not Group.STOPPED and session.kind is not Kind.STARTED], read["codex"] is not None


def _claude() -> list[Session]:
    try:
        return claude.read_running()
    except claude.NotInstalled:
        return []
    except (SourceError, OSError, ValueError):
        raise Refused("STEER-IT could not read the running Claude sessions") from None


def _codex_or_copilot(tool: ModuleType) -> list[Session] | None:
    try:
        return tool.without_herdr()
    except (SourceError, OSError, ValueError):
        return None


def _window(session: Session, windows: list[engine.Window]) -> engine.Window | None:
    running = next((window for window in windows if opening._runs_in(session, window)), None)
    if running or session.tool != "claude" or not session.attach_id:
        return running
    return next((window for window in windows if window.pane_pid and kept_tabs._attached(window.pane_pid) == session.attach_id), None)


def _has_name(session: Session, window: engine.Window | None, started: dict[str, str], to: str) -> bool:
    if session.tool == "copilot":
        return to in copilot._names(session, started)
    return to in (session.name, session.id) or (session.tool == "codex" and window is not None and _codex_started_as(window, to))


def _codex_started_as(window: engine.Window, to: str) -> bool:
    named = window.key == opening.started_key("codex", to) if window.key else window.name == to
    return named and codex.runs_alone(window.pane_pid)


def _holds_a_thread(window: engine.Window) -> bool:
    try:
        return any(opening._runs_in(Session(Group.UNKNOWN, "codex", thread, "", "", None, pid=process), window) for thread, process in codex.writers().items())
    except SourceError:
        return True


def _typed(text: str) -> str:
    return "".join(letter for letter in text.replace("\r\n", "\n").replace("\r", "\n") if letter.isprintable() or letter in "\n\t")


def _paste(target: Target, to: str, wanted: str) -> Target:
    for _ in range(SAME_READS):
        try:
            target = _proven(target, to)
            screen, box = _check(target, to)
        except FAILURES:
            raise Refused(f"STEER-IT could not read the tab of {to}") from None
        if not (marks := _marks(screen, box)):
            raise Refused(f"{BLIND} in the tab of {to}")
        if target.hosting.paste(wanted, screen, marks):
            return target
    raise Refused(f"the tab of {to} changes all the time; send it again when it is quiet")


def _marks(screen: engine.Screen, box: Box) -> list[engine.Mark]:
    plain = _plain(_cells(screen.lines))
    below, inside = range(len(plain) - 1, box.bottom, -1), range(box.bottom - 1, box.top - 1, -1)
    in_footer, in_box = _mark(plain, below), _mark(plain, inside)
    needed = in_footer if any(map(_words, (plain[row] for row in below))) else in_box
    name = _name_mark(plain, box)
    return [name, *(mark for mark in (in_footer, in_box) if mark)] if needed and name else []


def _name_mark(plain: list[str], box: Box) -> engine.Mark | None:
    if not box.name:
        return None if any(LIKE_A_NAME.fullmatch(line) for line in plain) else engine.Mark((), 0, "")
    names = ((row, NAMED_RULE.fullmatch(line)) for row, line in enumerate(plain, 1))
    row = next((row for row, found in names if found and found[1] == box.name), 0)
    return engine.Mark((), row, box.name) if row == box.top else None


def _mark(plain: list[str], rows: range) -> engine.Mark | None:
    for row in rows:
        words = _words(plain[row])
        if words and next(place for place, line in enumerate(plain) if _holds(line, words)) == row:
            return engine.Mark(words, row + 1)
    return None


def _holds(line: str, words: tuple[str, ...]) -> bool:
    after = 0
    for number, word in enumerate(words):
        found = line.find(word, after + (number > 0))
        if found < 0:
            return False
        after = found + len(word)
    return True


def _words(line: str) -> tuple[str, ...]:
    words = tuple(WORDS.findall(line)[:MOST_WORDS])
    return words if len("".join(words)) >= SHORTEST_MARK else ()


def _check(target: Target, to: str) -> tuple[engine.Screen, Box]:
    screen = target.hosting.screen(target.window.handle)
    if screen.scrolled:
        raise Refused(f"the person scrolls in the tab of {to}; deliver it when the tab is back at its end")
    box = _open_box(target, to, screen)
    if target.group is Group.UNKNOWN:
        unread = "" if target.tool == "claude" or consent.read_sessions() else ", and STEER-IT may not read them: a person can allow it with steer activity on"
        raise Refused(f"STEER-IT does not know if {to} is free: the files of {NAMES[target.tool]} do not say that it is idle{unread}")
    if target.group is not Group.IDLE or _shows_work(target.tool, screen, box):
        raise Refused(f"{to} works; STEER-IT delivers only to an idle session")
    if not box.empty:
        raise Refused(f"the input of {to} holds text; deliver it after the person sends or clears it")
    return screen, box


def _above(screen: engine.Screen, box: Box) -> str:
    return " ".join([line for line in _plain(_cells(screen.lines))[: box.top - 1] if line][-ROWS_ABOVE:]).lower()


def _shows_work(tool: str, screen: engine.Screen, box: Box) -> bool:
    rows = " ".join(box.footer if tool == "claude" else [_above(screen, box), *box.footer]).lower()
    return any(each in rows for each in WORKS) or (tool == "codex" and screen.title.startswith(SPINNER))


def _open_box(target: Target, to: str, screen: engine.Screen) -> Box:
    box = read_box(target.tool, screen.lines)
    _no_dialog(to, screen, box)
    if box is None or len(box.footer) > LONGEST_FOOTER:
        raise Refused(f"the input of {to} is not on screen")
    if MENU.search(_above(screen, box)):
        raise Refused(f"the tab of {to} shows a menu above its input that only the person answers")
    if screen.pid != target.window.pane_pid:
        raise Moved(f"another program runs in the tab of {to} now")
    if target.view is not None and box.name != target.view:
        raise Moved(f"the tab {f'does not show the name {target.view} above its input' if target.view else 'shows another name above its input now'}; it may show another session")
    return box


def _no_dialog(to: str, screen: engine.Screen, box: Box | None) -> None:
    plain = _plain(_cells(screen.lines))
    below = "\n".join(box.footer if box else plain).lower()
    marker = next((each for each in MARKERS if each in below), None)
    if marker or dialog.waits(screen.title, plain):
        raise Refused(f"the tab of {to} may show a dialog{f' (\"{marker}\")' if marker else ''} that only the person answers")


def _press(target: Target, to: str, wanted: str) -> Target:
    whole = "".join(wanted.split())
    last, same = "", 0
    for screen in _screens(target):
        try:
            box = _open_box(target, to, screen)
            same = same + 1 if box.text == last else 1
            last = box.text
            if not _stands(box, whole) and not (same >= SAME_READS and len(last) >= SHORTEST_PART and last in whole):
                continue
            target = _proven(target, to)
            screen = target.hosting.screen(target.window.handle)
            again = _open_box(target, to, screen)
            if not (marks := _marks(screen, again)):
                raise Refused(f"{BLIND} in the tab of {to}")
        except Refused as refusal:
            raise _unsent(target, to, whole, str(refusal)) from None
        except FAILURES:
            continue
        try:
            if again.text == box.text and target.hosting.enter(screen, marks):
                return target
        except FAILURES:
            raise _unclear(target, to, "the Enter key gave no clear result") from None
    raise _unclear(target, to, "its input does not show the text as STEER-IT typed it, and STEER-IT pressed no Enter")


def _stands(box: Box | None, whole: str) -> bool:
    return box is not None and (box.text == whole or bool(FOLDED.fullmatch(box.text)))


def _unsent(target: Target, to: str, whole: str, why: str) -> Unclear:
    try:
        stands = _stands(read_box(target.tool, target.hosting.screen(target.window.handle).lines), whole)
    except FAILURES:
        stands = False
    return Unclear(f"the text to {to} {'stands' if stands else 'may stand'} unsent in {_place(target)}: {why}. STEER-IT pressed no Enter. Look at that tab before you send it again.")


def _place(target: Target) -> str:
    try:
        tabs = target.hosting.windows()
    except FAILURES:
        tabs = []
    found = next(((number, tab.name) for number, tab in enumerate(tabs, 1) if tab.handle == target.window.handle), None)
    return f'tab {found[0]} of the cockpit, "{found[1]}"' if found else f'the tab "{target.window.name}", which is gone'


def _see_it_go(target: Target, to: str) -> None:
    why = "its input still holds text after Enter"
    for screen in _screens(target):
        box = read_box(target.tool, screen.lines)
        if screen.pid != target.window.pane_pid or (box is not None and box.name != target.view):
            raise _unclear(target, to, "the tab may show another session after Enter")
        try:
            _no_dialog(to, screen, box)
        except Refused:
            raise _unclear(target, to, "a dialog opened when STEER-IT pressed Enter") from None
        if box is None or not box.empty:
            continue
        try:
            _same(target, to)
            return
        except (Refused, *FAILURES):
            why = f"STEER-IT could not prove after Enter that the tab still shows {to}"
    raise _unclear(target, to, why)


def _screens(target: Target) -> Iterator[engine.Screen]:
    until = time.monotonic() + WITHIN
    while time.monotonic() < until:
        with contextlib.suppress(*FAILURES):
            yield target.hosting.screen(target.window.handle)
        time.sleep(LOOK_EVERY)


def _unclear(target: Target, to: str, why: str) -> Unclear:
    return Unclear(f"the text to {to} may be typed in {_place(target)}: {why}. Look at that tab before you send it again.")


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
