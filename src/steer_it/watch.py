import contextlib
import os
import re
import select
import shutil
import signal
import subprocess
import tempfile
import sys
import termios
import threading
import time
import tty
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Protocol

from steer_it import asked, cells, claude, cockpit, codex, consent, copilot, engine, held, herdr, lanes, live, mouse, needs, opening, passkey_notice, privacy, prompts, resolver, start_panel, tab_screen
from steer_it.needs import collect, cut, visible
from steer_it.session import NAME, Group, Session, installed_program
from steer_it.state import reported, stamps

CHECK_EVERY = 1
PREVIEW_EVERY = 0.25
DRAWS = 3
DOCK_REST = 0.3
SOON_RELEASED = 0.7
CLAUDE_AT_LEAST_EVERY = 30
CONTEXT_EVERY = 30
CLAIMS_EVERY = 60
WIDE = 60
NOTICE_LINES = 2
NOTICE_AT_LEAST = 8
START_TIMEOUT = 200
WORKER_PROMPT = (
    "Your first step: claim tracker record {record} for this session. If the claim succeeds, run: "
    "{program} state set --state working --item {record}. If the claim is refused, take no other record: run "
    "{program} state set --state needs-you --item {record} --waiting 'claim of {record} refused: REASON' "
    "with the refusal as REASON, and wait for an order."
)
OVERSEER_PROMPT = "Your first step: run steer-it state set --state working --item {record}."
SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
PART_OF_A_KEY = re.compile(rb"\x1b[\[O]?[0-9;?<]*\Z")
REST_OF_A_KEY = 0.05
REST_OF_A_CLICK = 1.0
BOARD_STEP = 3
DIGITS = set("0123456789")
TAB_FIRST = "press Tab first, then type into the session"
STOP_KEYS = ("x", cockpit.PRESSED["Del"])
STOP_KEY = ("Del", "stop")
STOP_QUESTION_FOR = 30.0
SEEN_FOR = 0.4
SWALLOW_FOR = 2.0
ASK = "? y/n"
AGAIN = "press y again to stop"
ANSWERS = ("y", "n")
JOBS = {"Overseer": "the session that guards the workers", "Orchestrator": "the session that directs the projects"}
PASTE_ON, PASTE_OFF = "\x1b[?2004h", "\x1b[?2004l"
PASTE_MOST = 65536
PASTE_START, PASTE_FINISH = b"\x1b[200~", b"\x1b[201~"
REST_OF_A_PASTE = 0.5
NOT_READ = "reading"
GOALS_NOT_READ = "reading the goals of today"
TOLD_FOR = 8.0
COMMON_KEYS = [("s", "start session"), ("b", "goals, tasks"), ("q", "quit")]
BOARD_KEYS = [("j", "next page"), ("k", "page before"), ("b", "back to the sessions"), ("s", "start session"), ("q", "quit")]
INPUT_MODES_OFF = "\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?2004l\x1b[<u"
ENTER = "\x1b[?1049h\x1b[?25l\x1b[?7l"
SYNC_ON = "\x1b[?2026h"
SYNC_OFF = "\x1b[?2026l"
DOCK_KEY = "\t"
CLOSE_KEYS = (DOCK_KEY, "\x1b[24~")
LEAVE = mouse.OFF + PASTE_OFF + "\x1b[?7h\x1b[?25h\x1b[?1049l"


def run(told: str = "", hosting: engine.Engine | None = None) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("steer: steer watch needs a terminal. Run: steer needs", file=sys.stderr)
        return 2
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit(0))
    signal.signal(signal.SIGTSTP, signal.SIG_IGN)
    before = termios.tcgetattr(sys.stdin)
    strips = lanes.history()
    feed = live.Feed(time.time())
    feed.lanes.restore(strips, time.time())
    try:
        tty.setcbreak(sys.stdin)
        sys.stdout.write(ENTER)
        _show_until_quit(before, feed, strips, told, hosting)
    except KeyboardInterrupt:
        pass
    finally:
        with contextlib.suppress(OSError, termios.error):
            sys.stdout.write(LEAVE)
            sys.stdout.flush()
            termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, before)
        feed.lanes.save(strips, time.time())
    return 0


def closes_panel(key: str, docking: bool) -> bool:
    return docking and key in CLOSE_KEYS


def _show_until_quit(before: list, feed: live.Feed, strips: Path, told: str = "", hosting: engine.Engine | None = None) -> None:
    opener = opening.Opener(hosting)
    starter = Starter(Path.cwd(), opener)
    try:
        _watch(before, told, opener, starter, feed, strips)
    finally:
        opener.undock()
        starter.forget()


def _watch(before: list, told: str, opener: opening.Opener, starter: Starter, feed: live.Feed, strips: Path) -> None:
    claude_sessions = ClaudeSessions()
    known = Known()
    starter.told = told
    view = cockpit.View()
    view.way_of = opener.way
    colour = cockpit.coloured()
    view.tabs = opener.hosting is not None
    view.tab_of = opener.tab_of
    view.outside = opener.outside
    asking = consent.Asking(sys.stdin.isatty() and sys.stdout.isatty())
    gate = held.Held()
    gate.start()
    notice = passkey_notice.Notice()
    mice = mouse.Mouse()
    pasting = Pasting()
    sys.stdout.write(mice.mode() + PASTE_ON)
    woken, waker = os.pipe()
    os.set_blocking(woken, False)
    os.set_blocking(waker, False)
    starter.wake = partial(_wake, waker)
    signal.signal(signal.SIGWINCH, lambda *_: _wake(waker))
    showing_board = False
    marked: set[str] = set()
    scroll = 0
    size = None
    named = ""
    asked_for = told_then = ""
    drawn: list[str] = []
    collected_at = None
    glimpse = opener.screen_of if opener.hosting is not None else None
    framed = False
    docking = opener.docked()
    rest = Rest()
    bottom: list[cockpit.Line] = []
    while True:
        if collected_at is None or time.monotonic() - collected_at >= CHECK_EVERY:
            sessions, problems = claude_sessions.read()
            others, other_problems = collect((codex, copilot))
            if view.tabs:
                opener.refresh()
                others = opener.link_codex(others)
            keys = cockpit.identities(sessions + others)
            listed, notes = privacy.hide(sessions + others)
            collected_at = time.monotonic()
        new_size = os.get_terminal_size()
        if new_size != size:
            size = new_size
            drawn = []
        columns, rows = size.columns or 80, size.lines or 24
        notice.refresh(CHECK_EVERY)
        noticed, confirmable = notice.shown(partial(_fits, columns)) if rows >= NOTICE_AT_LEAST else ("", [])
        if noticed and starter.told == passkey_notice.CONFIRMED:
            starter.told = ""
        confirms = [(passkey_notice.KEY, passkey_notice.LABEL)] if confirmable else []
        calls = gate.calls()
        if asked_for and told_then in (starter.told, starter.noted) and not any(call["id"] == asked_for for held_calls in calls.values() for call in held_calls):
            starter.told = starter.noted = asked_for = ""
            starter.popup = ()
        shown = held.joined(listed, calls)
        starter.tidy(shown)
        opener.know(shown)
        starter.poll()
        starter.fade(columns, time.monotonic())
        starter.take_acted()
        if (existing := starter.take_showing()) is not None:
            starter.take(_open(opener, existing, before, mice.mode()))
            size, drawn = None, []
            continue
        found = known.read(shown, showing_board)
        if view.tabs:
            opener.mark([one for one in shown if cockpit.waits(one, known.about(one, found))])
        everything = [*problems, *other_problems, *notes, *found.missed]
        if showing_board:
            bottom = _bottom(starter, confirms + BOARD_KEYS[:-1] + mice.bar() + BOARD_KEYS[-1:], columns, rows, noticed, question(asking, view.call(), starter))
            page = max(rows - len(bottom) - 2, 1)
            places = needs.blocks(starter.workspace, found.aims, known.claims.records or []) if starter.workspace else []
            names = {one.id: one.name for one in shown if one.id}
            lines, scroll = board(places, everything, time.time(), columns, rows - len(bottom), known.claims.records is None, starter.workspace is not None, names, scroll, known.goals_unread)
            lines += [cockpit.Line("")] * (rows - len(bottom) - len(lines)) + bottom
            seen, framed = [], False
        else:
            open_prompts = asked.open_ids() if any(one.asked for one in shown) else {}
            history = {prompt["id"]: prompt for prompt in prompts.read()} if open_prompts else {}
            opener.refresh()
            for one in opener.detached(shown, collected_at):
                if (one.name or one.id) not in starter.stopped:
                    starter.told = f"{visible(one.name or one.id or 'a session')} still runs in the background; x stops it"
            view.update(
                shown,
                keys + cockpit.identities(shown[len(listed) :]),
                lambda one: one.tab_name if view.tabs and one.tool == "codex" and engine.WINDOW_ID.fullmatch(one.tab) else needs.project_of(one, found),
                lambda one: known.about(one, found),
                lambda one: calls.get(one.id or "", []) + [history[prompt_id] for prompt_id in open_prompts.get(one.id or "", []) if prompt_id in history],
                found.aims,
                starter.workspace.name if starter.workspace else "",
            )
            _first_look(starter, opener, view.selected() if glimpse else None)
            if docking:
                chosen_row = view.selected()
                if rest.settled(chosen_row.session.id or chosen_row.session.tab or chosen_row.session.name if chosen_row else "", time.monotonic()):
                    opener.follow(chosen_row.session if chosen_row else None)
                    docking = opener.docked()
            feed.update(view.rows, time.time(), view.hidden)
            view.ended_lanes, feed.lanes.with_ended = feed.lanes.ended(time.time()), view.past
            feed.lanes.keep(strips, time.time())
            feed.refresh(time.time())
            after = _stop_key(view) + COMMON_KEYS[:-1] + [consent.key()] + mice.bar() + COMMON_KEYS[-1:]
            asks = question(asking, view.call(), starter)
            pictured = glimpse if starter.panel is None and not docking else None
            bottom, screen = _fitted(
                view,
                lambda bar: confirms + bar + after,
                lambda keys, tallest: _bottom(starter, keys, columns, rows, noticed, asks, tallest),
                lambda below: cockpit.draw(view, everything, time.time(), columns, rows, below, feed.lines, pictured),
                columns,
                rows,
            )
            lines, seen, named, framed = screen.lines, screen.shown, view.call(), screen.framed
        if starter.panel is not None:
            room = rows - len(_bottom(starter, [], columns, rows, noticed, question(asking, view.call(), starter)))
            lines = start_panel.over(lines, starter.box(columns, room), columns, room)
        lines, drawn = _show(starter, lines, columns, rows, colour, drawn)
        starter.seen()
        prompts.shown_now(seen, marked)
        while True:
            wait = max(collected_at + CHECK_EVERY - time.monotonic(), 0)
            ready = select.select([sys.stdin, woken], [], [], min(wait, PREVIEW_EVERY) if framed else min(wait, DOCK_REST) if docking and rest.moving and not showing_board else wait)[0]
            if ready or not framed or wait <= PREVIEW_EVERY:
                break
            screen = cockpit.draw(view, everything, time.time(), columns, rows, bottom, feed.lines, pictured)
            framed = screen.framed
            lines, drawn = _show(starter, screen.lines, columns, rows, colour, drawn)
        if woken in ready:
            with contextlib.suppress(BlockingIOError):
                os.read(woken, 1024)
        if sys.stdin in ready:
            pressed = _pressed(mice, pasting)
            if pressed is None:
                return
            for key in pressed:
                if key == cockpit.NEXT_WAIT:
                    in_tab, front = opener.in_front([row.session for row in view.rows])
                    if in_tab or not (starter.mode or starter.popup):
                        seen_now = next((row.key for row in view.rows if row.session is front), None) if in_tab else view.chosen
                        if waiting := view.wait_besides(seen_now):
                            view.choose(waiting.number)
                            starter.told, showing_board = opener.turn_to(waiting.session), False
                            docking = opener.docked()
                            size, collected_at = None, None
                            break
                        continue
                if starter.popup:
                    if (not mouse.is_event(key) or mice.act(key, lines, time.monotonic())) and _box_closed(starter, opener, key):
                        starter.told, collected_at = consent.off(), None
                        break
                    continue
                if mouse.is_event(key):
                    kind, value = mice.act(key, lines, time.monotonic()) or ("", "")
                    if not kind or starter.mode:
                        continue
                    if kind in ("row", "open"):
                        if not view.choose(int(value)):
                            continue
                        if kind == "row":
                            starter.press("", shown)
                            continue
                    elif kind == "wheel" and showing_board:
                        scroll += BOARD_STEP * int(value)
                        continue
                    key = mouse.arrow(int(value)) if kind == "wheel" else "\r" if kind == "open" else str(value)
                if starter.swallows(key):
                    continue
                if not starter.mode and not view.call() and (answered := asking.press(key)) is not None:
                    starter.told, collected_at = answered, None
                    break
                if starter.press(key, shown, _near(view)):
                    if (existing := starter.take_showing()) is not None:
                        starter.take(_open(opener, existing, before, mice.mode()))
                        _draw(drawn, [])
                        size, collected_at = None, None
                    if starter.take_acted():
                        break
                    continue
                if not showing_board and key in STOP_KEYS:
                    if chosen := view.selected():
                        starter.ask_stop(chosen.session)
                    continue
                if key == mouse.KEY:
                    starter.told = mice.switch()
                    sys.stdout.write(mice.mode())
                    continue
                if key == "q":
                    return
                if key == consent.KEY and not showing_board:
                    starter.told, collected_at = consent.toggle(), None
                    break
                if view.tabs and key in DIGITS:
                    starter.told = TAB_FIRST
                    break
                if key == passkey_notice.KEY and confirmable:
                    starter.told = notice.confirm(confirmable)
                    break
                if key == "b":
                    showing_board, scroll = not showing_board, 0
                elif not showing_board and _opens(key, view):
                    if chosen := view.selected():
                        starter.take(_open(opener, chosen.session, before, mice.mode()))
                        _draw(drawn, [])
                        size, collected_at = None, None
                        break
                elif closes_panel(key, docking):
                    opener.undock()
                    docking = False
                    starter.told = "closed the typing panel; Tab opens it again"
                    size, collected_at = None, None
                    break
                elif not showing_board and key == DOCK_KEY and view.tabs:
                    if chosen := view.selected():
                        starter.told = opener.dock(chosen.session)
                        _forget_keys()
                        docking = opener.docked()
                        size, collected_at = None, None
                        break
                elif not showing_board and key == "y":
                    if named and named == view.call():
                        starter.told = told_then = held.open_page(named)
                        asked_for = named
                        break
                elif not showing_board:
                    view.press(key, time.time())
                elif key in "jk":
                    scroll += page * (1 if key == "j" else -1)


class Rest:
    def __init__(self, after: float = DOCK_REST) -> None:
        self.after = after
        self.mark: str | None = None
        self.since = 0.0
        self.moving = False

    def settled(self, mark: str, now: float) -> bool:
        if mark != self.mark:
            self.mark, self.since = mark, now
        self.moving = now - self.since < self.after
        return not self.moving


def _open(opener: opening.Opener, session: Session, before: list, mode: str) -> str | opening.NoWay:
    if (way := opener.way(session)) and not way.hosted:
        _until_released(session.name, engine.RELEASED_AFTER if session.group in (Group.WAITING, Group.UNKNOWN) else SOON_RELEASED)
    said = opener.open(session, lambda command: _aside(command, before, mode))
    _forget_keys()
    return said


def _until_released(name: str, quiet: float) -> None:
    columns, rows = shutil.get_terminal_size()
    sys.stdout.write(f"\x1b[{rows};1H\x1b[2K" + cells.crop(f" opens {engine.printable(name) or 'the session'} when you release the key", columns - 1, False))
    sys.stdout.flush()
    while select.select([sys.stdin], [], [], quiet)[0]:
        if not os.read(sys.stdin.fileno(), 1024):
            return


def _forget_keys() -> None:
    with contextlib.suppress(termios.error):
        termios.tcflush(sys.stdin, termios.TCIFLUSH)


def _aside(command: tuple[str, ...], before: list, mode: str = "") -> int:
    sys.stdout.write(LEAVE)
    sys.stdout.write("steer: press Ctrl+Z to come back to the cockpit\r\n")
    sys.stdout.flush()
    termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, before)
    try:
        return opening.wait_for(command)
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, before)
        tty.setcbreak(sys.stdin)
        sys.stdout.write(INPUT_MODES_OFF + ENTER + mode + PASTE_ON)
        sys.stdout.flush()


def _wake(waker: int) -> None:
    with contextlib.suppress(OSError):
        os.write(waker, b"x")


def _pressed(mice: mouse.Mouse, pasting: Pasting) -> list[str] | None:
    read = os.read(sys.stdin.fileno(), 1024)
    if not read:
        return None
    while _unfinished(read) and select.select([sys.stdin], [], [], _rest(read))[0]:
        more = os.read(sys.stdin.fileno(), 1024)
        if not more:
            break
        read += more
    return pasting.grouped(cockpit.tokens(mice.clean(read, True).decode(errors="replace")))


def _unfinished(read: bytes) -> bool:
    return bool(PART_OF_A_KEY.search(read)) or (read.rfind(PASTE_START) > read.rfind(PASTE_FINISH) and len(read) < PASTE_MOST)


def _rest(read: bytes) -> float:
    if read.rfind(PASTE_START) > read.rfind(PASTE_FINISH):
        return REST_OF_A_PASTE
    return REST_OF_A_CLICK if mouse.WAIT.search(read) else REST_OF_A_KEY


class Pasting:
    def __init__(self) -> None:
        self.open = False

    def grouped(self, tokens: list[str]) -> list[str]:
        keys: list[str] = []
        text: list[str] = []
        ended = False
        for token in tokens:
            if token == start_panel.PASTED:
                self.open, text = True, []
            elif self.open and token == start_panel.PASTE_END:
                keys.append(start_panel.PASTED + start_panel.pasted_text("".join(text)))
                self.open, ended = False, True
            elif self.open:
                text.append(token)
            elif token != start_panel.PASTE_END and not ended:
                keys.append(token)
        if self.open:
            keys.append(start_panel.PASTED + start_panel.pasted_text("".join(text)))
        return keys


def _fits(columns: int, text: str) -> bool:
    return len(cockpit.told_lines(text, columns, NOTICE_LINES + 1)) <= NOTICE_LINES


class Question(Protocol):
    def open(self) -> bool: ...
    def line(self) -> str: ...
    def press(self, pressed: str) -> str | None: ...


def question(asking: Question, call: str, starter: Starter) -> str:
    return "" if call or starter.mode else asking.line()


def _first_look(starter: Starter, opener: opening.Opener, chosen: cockpit.Row | None) -> None:
    note = opener.tab_screen.note()
    if note and chosen and not starter.mode and not starter.popup and opener.outside(chosen.session):
        starter.popup = (tab_screen.TITLE, note, "")
    opener.tab_screen.paused = bool(note) or starter.popup[:1] == (tab_screen.TITLE,)


def _box_closed(starter: Starter, opener: opening.Opener, key: str) -> bool:
    first_look = starter.popup[0] == tab_screen.TITLE
    starter.popup, starter.noted = (), ""
    if first_look:
        opener.tab_screen.closed()
    return first_look and key == consent.KEY


def _fitted(
    view: cockpit.View,
    keys: Callable[[cockpit.Bar], cockpit.Bar],
    below: Callable[[cockpit.Bar, int], list[cockpit.Line]],
    paint: Callable[[list[cockpit.Line]], cockpit.Screen],
    columns: int,
    rows: int,
) -> tuple[list[cockpit.Line], cockpit.Screen]:
    for _ in range(DRAWS):
        bar = view.bar()
        tallest = max(len(cockpit.key_lines(keys(one), columns, cockpit.most_key_lines(rows))) for one in view.bars())
        bottom = below(keys(bar), tallest)
        screen = paint(bottom)
        if view.bar() == bar:
            break
    return bottom, screen


def _bottom(starter: Starter, keys: cockpit.Bar, columns: int, rows: int, notice: str = "", question: str = "", tallest: int = 0) -> list[cockpit.Line]:
    most = cockpit.most_key_lines(rows)
    warned = [replace(line, style=cockpit.NEEDS_YOU) for text in (notice, question) if text for line in cockpit.told_lines(text, columns, NOTICE_LINES)]
    if starter.panel is not None:
        return warned
    if starter.stopping is not None:
        asks = [replace(line, style=cockpit.NEEDS_YOU) for line in cockpit.told_lines(starter.asked(columns), columns, 1)]
        return warned + asks + [cockpit.Line("")] * (max(tallest, len(cockpit.key_lines(keys, columns, most))) if rows > 3 else 0)
    lines = cockpit.key_lines(keys, columns, most)
    lines = [cockpit.Line("")] * (tallest - len(lines)) + lines
    told = cockpit.told_lines(starter.told, columns, 1) if starter.told else [cockpit.Line("")]
    return warned + (told if rows > 3 else []) + lines


def _show(starter: Starter, lines: list[cockpit.Line], columns: int, rows: int, colour: bool, drawn: list[str]) -> tuple[list[cockpit.Line], list[str]]:
    lines = starter.popped(lines, columns, rows)
    return lines, _paint(lines, columns, rows, colour, drawn)


def _paint(lines: list[cockpit.Line], columns: int, rows: int, colour: bool, drawn: list[str]) -> list[str]:
    painted = [cockpit.painted(line, columns, colour) for line in lines[:rows]]
    painted += [cockpit.painted(cockpit.Line(""), columns, colour)] * (rows - len(painted))
    _draw(painted, drawn)
    return painted


def _stop_key(view: cockpit.View) -> cockpit.Bar:
    chosen = view.selected()
    return [STOP_KEY] if chosen and chosen.session.group is not Group.STOPPED else []


def _opens(key: str, view: cockpit.View) -> bool:
    if key != DOCK_KEY:
        return key in "\r\n"
    chosen = view.selected()
    way = view.way_of(chosen.session) if view.tabs and chosen else None
    return way is not None and bool(way.tab)


def _near(view: cockpit.View) -> str:
    chosen = view.selected()
    return chosen.project if chosen else ""


def _draw(lines: list[str], drawn: list[str]) -> None:
    changed = "".join(f"\x1b[{number + 1};1H{line}" for number, line in enumerate(lines) if drawn[number : number + 1] != [line])
    if changed:
        sys.stdout.write(SYNC_ON + changed + SYNC_OFF)
    sys.stdout.flush()


class ClaudeSessions:
    def __init__(self) -> None:
        self.state = None
        self.read_at = 0.0
        self.result: tuple[list[Session], list[str]] = ([], [])

    def read(self) -> tuple[list[Session], list[str]]:
        state = (claude.state(), consent.read_sessions())
        if state != self.state or time.monotonic() - self.read_at >= CLAUDE_AT_LEAST_EVERY:
            self.result = collect((claude,), every=True)
            self.state = state
            self.read_at = time.monotonic()
        return self.result


class Starter:
    def __init__(
        self,
        start: Path,
        opener: opening.Opener | None = None,
        which: Callable[[str], str | None] = shutil.which,
        rule: start_panel.Rule = start_panel.role_rule,
    ) -> None:
        self.workspace = needs.workspace_of(start)
        self.opener = opener
        self.which = which
        self.rule = rule
        self.showing: Session | None = None
        self.acted = False
        self.wake: Callable[[], None] = lambda: None
        self.stopping_tab: opening.CodexTab | None = None
        self.stopping_id = ""
        self.asked_at = 0.0
        self.seen_at: float | None = None
        self.again = False
        self.closed_at = float("-inf")
        self.closed_told = ""
        self.prompts: dict[tuple[str, str], tuple[str, float]] = {}
        self.panel: start_panel.Panel | None = None
        self.stopping: Session | None = None
        self.stopping_as = ""
        self.stopped: set[str] = set()
        self.sessions: list[Session] = []
        self.told_at: float | None = None
        self.told = ""
        self.popup: tuple[str, ...] = ()
        self.noted = ""
        self.program = ""
        self.running: threading.Thread | None = None

    @property
    def mode(self) -> str:
        return "panel" if self.panel is not None else "stop" if self.stopping is not None else ""

    def press(self, key: str, sessions: list[Session], near: str = "") -> bool:
        self.sessions = sessions
        if self.stopping is not None:
            if key == "y" and self._too_soon():
                self.again = True
                return True
            if key == "y":
                self._answer(self.stopping)
                self._close("")
            else:
                self._close("the stop question was cancelled; nothing changed")
            return True
        panel = self.panel
        if key.startswith(start_panel.PASTED):
            if panel is not None:
                panel.paste(key.removeprefix(start_panel.PASTED))
            return True
        if panel is None:
            if self.running is None or not self.running.is_alive():
                self.told = ""
            if key != "s":
                return False
            self._open(near)
            return True
        done = panel.press(key)
        if done == start_panel.CANCEL:
            self.panel = None
        elif done == start_panel.START:
            plan = panel.plan(self.taken())
            if plan.pending:
                panel.starting, self.acted = True, True
            else:
                self._decide(plan)
        return True

    @property
    def told(self) -> str:
        return self._told

    @told.setter
    def told(self, text: str) -> None:
        self._told, self.told_at = text, None

    def take(self, result: str | opening.NoWay) -> None:
        if isinstance(result, str):
            self.told = result
            return
        session = result.session
        missing = privacy.NOT_HERE if session.tool in privacy.CODEX_OR_COPILOT_TOOLS else "?"
        facts = (f"Session  {session.name or session.id or missing}", f"Tool     {session.tool}", f"Folder   {session.place or session.folder or missing}")
        self.told, self.popup = "", ("Cannot go there", *facts, "", result.why, "")

    def fade(self, columns: int, now: float) -> None:
        since = self.told_at
        if since is None:
            self.told_at = since = now
        if not self.told or self.mode or self.popup or (self.running is not None and self.running.is_alive()):
            return
        if len(self.told.splitlines()) > 1 or not cockpit.one_line(visible(self.told), columns):
            self.popup, self.noted, self.told = ("Note", *self.told.splitlines(), ""), self.told, ""
        elif now - since >= TOLD_FOR and self.told_at == since:
            self.told = ""

    def popped(self, lines: list[cockpit.Line], columns: int, rows: int) -> list[cockpit.Line]:
        if not self.popup:
            return lines
        return start_panel.over(lines, start_panel.message_box(self.popup[0], [visible(part) for part in self.popup[1:]], columns, rows), columns, rows)

    def poll(self) -> None:
        panel = self.panel
        if panel is not None and panel.starting and not (plan := panel.plan(self.taken())).pending:
            panel.starting = False
            self._decide(plan)
        if self.stopping is not None and time.monotonic() - self.asked_at >= STOP_QUESTION_FOR:
            self._close("the question expired; nothing changed")
            self.told = "the stop question expired; nothing was stopped"

    def _close(self, told: str) -> None:
        self.stopping = None
        self.stopping_tab = None
        self.again = False
        self.closed_at = time.monotonic()
        self.closed_told = told

    def swallows(self, key: str) -> bool:
        if self.stopping is not None or self.panel is not None or key not in ANSWERS or time.monotonic() - self.closed_at >= SWALLOW_FOR:
            return False
        if self.closed_told:
            self.told = self.closed_told
        return True

    def _too_soon(self) -> bool:
        if self.opener is not None and not self.opener.cockpit_shown():
            return False
        return self.seen_at is None or time.monotonic() - self.seen_at < SEEN_FOR

    def _decide(self, plan: start_panel.Plan) -> None:
        if plan.held:
            self.panel = None
            self.showing = self._listed(plan.held[0])
            self.acted = True
        elif not plan.error:
            self.panel = None
            self._launch(plan)
            self.acted = True

    def take_acted(self) -> bool:
        acted, self.acted = self.acted, False
        return acted

    def seen(self) -> None:
        if self.stopping is not None and self.seen_at is None:
            self.seen_at = time.monotonic()

    def _listed(self, held: Session) -> Session:
        return next((session for session in self.sessions if session.tool == held.tool and session.id and session.id == held.id), held)

    def take_showing(self) -> Session | None:
        showing, self.showing = self.showing, None
        return showing

    def ask_stop(self, session: Session) -> None:
        name = visible(session.name or session.id or "this session")
        if self.running is not None and self.running.is_alive():
            self.told = "a start or stop still runs; wait for its result"
        elif session.group is Group.STOPPED:
            self.told = f"{name} has ended already"
        elif session.tool == "codex" and self.opener is not None and self.opener.hosting is not None:
            tab = self.opener.codex_tabs.get(session.tab)
            if tab is None or session.name != tab.window.name:
                self.told = "cannot match this Codex session to one hosted tab. Exit Codex in its own window."
                return
            self.stopping_tab = tab
            self._ask(session, session.tab)
        elif not (program := installed_program()):
            self.told = "steer is not on PATH, so the cockpit cannot stop a session. Install steer-it."
        elif not (target := self._target(session)):
            self.told = self._unnamed(session, name)
        else:
            self.program = program
            self._ask(session, target)

    def _ask(self, session: Session, target: str) -> None:
        self.stopping = session
        self.stopping_as = target
        self.stopping_id = session.id
        self.asked_at = time.monotonic()
        self.seen_at = None
        self.again = False

    def _target(self, session: Session) -> str:
        if session.tool == "codex":
            return session.id if session.id and NAME.fullmatch(session.id) else ""
        twins = [one for one in self.sessions if one.tool == session.tool and one.name == session.name and one.group is not Group.STOPPED]
        if NAME.fullmatch(session.name) and len(twins) <= 1:
            return session.name
        return session.id if session.tool == "copilot" and session.id and NAME.fullmatch(session.id) else ""

    def _unnamed(self, session: Session, name: str) -> str:
        how = f"run: claude stop {session.attach_id}" if session.tool == "claude" and session.attach_id else "stop it in its window"
        if NAME.fullmatch(session.name):
            return f"two live sessions have the name {name}; {how}"
        return f"{name} cannot be stopped by name; {how}"

    def asked(self, columns: int = 0) -> str:
        session = self.stopping
        if session is None:
            return ""
        name = visible(session.name or session.id or "this session")
        lead = f"{AGAIN} the" if session.name in JOBS and self.again else "stop the" if session.name in JOBS else AGAIN if self.again else "stop"
        job = f", {JOBS[session.name]}" if session.name in JOBS and not self.again else ""
        if self.stopping_tab is not None:
            lead = "press y again to close Codex tab" if self.again else "close Codex tab"
            job = ""
        texts = [f"{lead} {name}{job}{ASK}", f"{lead} {name}{ASK}"]
        texts += [f"{lead} {cockpit.middle(name, room)}{ASK}" for room in range(cockpit.width_of(name) - 1, 0, -1)]
        return next((text for text in texts if not columns or cockpit.one_line(text, columns)), texts[-1])

    def _answer(self, session: Session) -> None:
        name = visible(session.name or session.id or "this session")
        now = next((one for one in self.sessions if self._same(session, one)), None)
        if self.seen_at is None or (self.opener is not None and not self.opener.cockpit_shown()):
            self.told = f"the stop question for {name} was not on screen yet; nothing was stopped"
        elif time.monotonic() - self.asked_at >= STOP_QUESTION_FOR:
            self.told = "the stop question expired; nothing was stopped"
        elif self.stopping_tab is not None:
            if now and self.opener and self.opener.close_codex(self.stopping_tab):
                self.stopped.add(session.name)
                self.told = f"closed Codex tab {name}"
                self.acted = True
            else:
                self.told = "could not verify or close the Codex tab. Check the session list."
        elif now is None or self._target(now) != self.stopping_as:
            self.told = f"{name} changed since the question; nothing was stopped"
        else:
            self._stop(now)
            self.acted = True

    def _same(self, asked: Session, one: Session) -> bool:
        if one.tool != asked.tool or one.group is Group.STOPPED:
            return False
        if self.stopping_tab is not None:
            return one.tab == asked.tab and one.name == asked.name
        return one.id == self.stopping_id if self.stopping_id else not one.id and one.name == asked.name

    def _stop(self, session: Session) -> None:
        target = self.stopping_as
        self.stopped.add(session.name or session.id or "")
        argv = [self.program, "stop", target, "--tool", session.tool]
        self.told = f"stopping {visible(target)}"
        self.running = threading.Thread(target=self._start, args=(argv, None, self.workspace or Path.cwd()), daemon=True)
        self.running.start()

    def box(self, columns: int, rows: int) -> list[cockpit.Line]:
        return self.panel.box(columns, rows, self.taken()) if self.panel is not None else []

    def taken(self) -> set[str]:
        live = {session.name for session in self.sessions if session.name and session.group is not Group.STOPPED}
        windows = self.opener.windows.values() if self.opener is not None and self.opener.hosting is not None else []
        codex_roles = {window.name for window in windows if not window.key and window.name in start_panel.FIXED_NAMES.values() and not window.ended}
        return live | codex_roles | {window.key.partition(":name:")[2] for window in windows if ":name:" in window.key and not window.ended}

    def _open(self, near: str) -> None:
        if self.running is not None and self.running.is_alive():
            self.told = "a start still runs; wait for its result"
        elif self.workspace is None:
            self.told = f"the cockpit starts sessions only in a workspace, a folder that holds {resolver.FILE}"
        elif not (program := installed_program()):
            self.told = "steer is not on PATH, so the cockpit cannot start a session. Install steer-it."
        else:
            self.program = program
            windowed = (self.opener is not None and self.opener.hosting is not None) or herdr.inside()
            self.panel = start_panel.Panel(self.workspace, needs.projects_of(self.workspace), near, self.which, windowed, self.rule)
            self.panel.checks.done = self.wake
            self.panel.plan(self.taken())

    def open_role(self, kind: str) -> None:
        self._open("")
        if self.panel is not None:
            self.panel.open_role(kind)
            self.panel.plan(self.taken())

    def _launch(self, plan: start_panel.Plan) -> None:
        prompt = self._prompt_file(plan)
        given = ["--prompt", prompt] if prompt else []
        named = [plan.name] if plan.name else []
        if plan.model:
            given.extend(["--model", plan.model])
        if plan.effort:
            given.extend(["--effort", plan.effort])
        if plan.autocompact:
            given.extend(["--autocompact", plan.autocompact])
        if plan.full:
            given.append("--full-access")
        if plan.role in start_panel.FIXED_NAMES:
            given.append("--save" if plan.saves else "--unsaved")
        argv = [self.program, "start", *named, "--tool", plan.tool, "--role", plan.role, *given]
        self._run(plan.tool, plan.name or plan.folder.name, argv, prompt, plan.folder, bool(plan.name) and plan.tool != start_panel.NAMES_ITSELF)

    def _prompt_file(self, plan: start_panel.Plan) -> str | None:
        claim = (WORKER_PROMPT if plan.role == start_panel.WORKER else OVERSEER_PROMPT).format(record=plan.record, program=self.program) if plan.record else ""
        text = "\n\n".join(part for part in (claim, plan.message) if part)
        if not text:
            return None
        try:
            hidden = asked.folder()
        except KeyError, OSError:
            hidden = None
        handle, path = tempfile.mkstemp(prefix="steer-it-start-", suffix=".txt", dir=hidden)
        with os.fdopen(handle, "w", encoding="utf-8") as written:
            written.write(text + "\n")
        return path

    def tidy(self, sessions: list[Session]) -> None:
        self.sessions = sessions
        live = {(session.tool, session.name) for session in sessions if session.group is not Group.STOPPED}
        self.stopped &= {name for _, name in live} | {session.id for session in sessions if session.id and session.group is not Group.STOPPED}
        for key, (prompt, opened_at) in list(self.prompts.items()):
            if key in live or time.monotonic() - opened_at >= START_TIMEOUT:
                Path(prompt).unlink(missing_ok=True)
                del self.prompts[key]

    def forget(self) -> None:
        for prompt, _ in self.prompts.values():
            Path(prompt).unlink(missing_ok=True)
        self.prompts = {}

    def _run(self, tool: str, name: str, argv: list[str], prompt: str | None, folder: Path, keyed: bool = True) -> None:
        if self.opener is not None and self.opener.hosting is not None:
            self._host(self.opener, tool, name, argv, prompt, folder, keyed)
            return
        self.told = f"running: {' '.join(argv)}"
        self.running = threading.Thread(target=self._start, args=(argv, prompt, folder), daemon=True)
        self.running.start()

    def _host(self, opener: opening.Opener, tool: str, name: str, argv: list[str], prompt: str | None, folder: Path, keyed: bool) -> None:
        if not folder.is_dir():
            if prompt:
                Path(prompt).unlink(missing_ok=True)
            self.told = f"the folder {folder.name} does not exist"
            return
        if prompt:
            key = (tool, name if keyed else "")
            if key in self.prompts:
                Path(self.prompts[key][0]).unlink(missing_ok=True)
            self.prompts[key] = (prompt, time.monotonic())
        self.told = opener.start(tool, name, argv, folder, keyed)

    def _start(self, argv: list[str], prompt: str | None, folder: Path) -> None:
        try:
            code, said = self._call(argv, folder)
        finally:
            if prompt:
                Path(prompt).unlink(missing_ok=True)
        self.told = said.strip().splitlines()[-1] if said.strip() else f"{argv[0]} exited {code}"

    def _call(self, argv: list[str], folder: Path) -> tuple[int, str]:
        if not folder.is_dir():
            return 1, f"the folder {folder.name} does not exist"
        with tempfile.TemporaryFile("w+") as said:
            try:
                done = subprocess.run(argv, cwd=folder, stdin=subprocess.DEVNULL, stdout=said, stderr=said, timeout=START_TIMEOUT, start_new_session=True, env=os.environ | {engine.FROM_COCKPIT: "1"})
            except FileNotFoundError:
                return 127, f"{argv[0]} is not on PATH"
            except subprocess.TimeoutExpired:
                return 124, f"{argv[0]} gave no result within {START_TIMEOUT} s; check steer needs before you start it again"
            said.seek(0)
            return done.returncode, said.read()


class Known:
    def __init__(self) -> None:
        self.read_at = 0.0
        self.result: needs.Context | None = None
        self.claims = Claims()
        self.goals = Goals()
        self.goals_unread = False
        self.stamps: tuple[tuple[str, int], ...] | None = None
        self.told: dict[tuple[str, str], dict] = {}

    def read(self, sessions: list[Session], board: bool = False) -> needs.Context:
        self.goals.refresh()
        led = self.goals.result
        record, aims, unled = led or (None, {}, [])
        if self.result is None or time.monotonic() - self.read_at >= CONTEXT_EVERY:
            self.result = needs.context(Path.cwd(), led=(None, {}, []))
            self.read_at = time.monotonic()
        if (now := stamps()) != self.stamps:
            self.stamps, self.told = now, reported()
        if board or needs.unreported(sessions, self.told):
            self.claims.refresh()
        held, missed = self.claims.result
        self.goals_unread = led is None and self.result.projects is not None
        reading = [GOALS_NOT_READ] if self.goals_unread else []
        return replace(self.result, told=self.told, record=record, aims=aims, held=held, missed=[*self.result.missed, *reading, *unled, *missed])

    def about(self, session: Session, found: needs.Context) -> dict:
        told = needs.about(session, found)
        waits_for_goals = self.goals_unread and told["role"] == needs.ORCHESTRATOR
        return {**told, "now": needs.now_of(session, found), "question": needs.question_of(session, found), "asked_at": needs.asked_at(session, found.told, time.time()), "task": told["task"] or (NOT_READ if self.claims.unread() or waits_for_goals else None)}


class Beside:
    every = CLAIMS_EVERY

    def __init__(self) -> None:
        self.started_at: float | None = None
        self.reading: threading.Thread | None = None

    def refresh(self) -> None:
        if self.reading is not None and self.reading.is_alive():
            return
        if self.started_at is not None and time.monotonic() - self.started_at < self.every:
            return
        self.started_at = time.monotonic()
        self.reading = threading.Thread(target=self._try, daemon=True)
        self.reading.start()

    def _try(self) -> None:
        try:
            self._read()
        except Exception as error:
            self._failed(f"STEER-IT could not read the tracker: {type(error).__name__}")

    def _read(self) -> None:
        raise NotImplementedError

    def _failed(self, why: str) -> None:
        raise NotImplementedError


class Goals(Beside):
    every = CONTEXT_EVERY

    def __init__(self) -> None:
        super().__init__()
        self.result: needs.Led | None = None

    def _read(self) -> None:
        self.result = needs.led_here(Path.cwd())

    def _failed(self, why: str) -> None:
        self.result = (None, {}, [why])


class Claims(Beside):
    def __init__(self) -> None:
        super().__init__()
        self.result: tuple[dict[str, list[str]], list[str]] = ({}, [])
        self.records: list[dict] | None = None

    def unread(self) -> bool:
        return self.records is None and self.started_at is not None

    def _read(self) -> None:
        records, missed = needs.records_here(Path.cwd())
        self.result = (needs.held_of(records), missed)
        self.records = records

    def _failed(self, why: str) -> None:
        self.result = ({}, [why])
        self.records = []


def board(
    places: list[tuple[str, str | None, list[dict], list[dict]]],
    notes: list[str],
    now: float,
    columns: int,
    rows: int,
    reading: bool,
    inside: bool,
    names: dict[str, str] | None = None,
    scroll: int = 0,
    goals_unread: bool = False,
) -> tuple[list[cockpit.Line], int]:
    lines: list[str] = []
    if not inside:
        lines.append(f"The board needs a workspace, a folder that holds {resolver.FILE}. Run steer watch there.")
    none = f"goal: {NOT_READ}" if goals_unread else "no goal today"
    for name, aim, held, ready in places:
        lines.append(cut(visible(f"{name}  goal: {aim}" if aim else f"{name}  {none}"), columns))
        lines += [cut(visible(f"    {entry['id']}  {entry.get('status')}  {_holder_name(needs.held_by(entry), names or {})}  {entry.get('title') or ''}"), columns) for entry in held]
        lines += [cut(visible(f"    {entry['id']}  ready  {entry.get('title') or ''}"), columns) for entry in ready]
        lines.append("")
    if reading and inside:
        lines.append("reading the tracker records")
    lines += [cut(visible(note), columns) for note in notes]
    page = max(rows - 2, 1)
    start = min(max(scroll, 0), max(len(lines) - page, 0))
    shown = lines[start : start + page]
    clock = time.strftime("%H:%M:%S", time.localtime(now))
    title = f"BOARD: goals and tasks  lines {start + 1}-{start + len(shown)} of {len(lines)}"
    branded = f"{cockpit.BADGE}  {clock} "
    right = branded if columns >= WIDE and len(title) + 1 + len(branded) <= columns else clock
    header = title.ljust(columns - len(right)) + right
    fits = len(title) + 1 + len(right) <= columns
    badge = ((columns - len(right), columns - len(right) + len(cockpit.BADGE), cockpit.SELECTED_LINE),) if fits and right == branded else ()
    top = [cockpit.Line(header if fits else cut(title, columns), cockpit.BOLD, badge), cockpit.Line("─" * columns, cockpit.GREY)]
    return [*top, *(cockpit.Line(line) for line in shown)], start


def _holder_name(holder: str, names: dict[str, str]) -> str:
    if holder in names:
        return names[holder]
    return holder[:8] if SESSION_ID.fullmatch(holder) else holder
