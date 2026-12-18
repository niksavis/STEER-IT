import contextlib
import os
import re
import select
import signal
import subprocess
import tempfile
import sys
import termios
import threading
import time
import tty
from dataclasses import replace
from functools import partial
from pathlib import Path

from steerly import asked, claude, cockpit, consent, codex, copilot, engine, held, lanes, live, mouse, needs, opening, passkey_notice, privacy, prompts, resolver
from steerly.needs import collect, cut, visible
from steerly.session import Group, Session, installed_program
from steerly.state import reported, stamps

CHECK_EVERY = 1
PREVIEW_EVERY = 0.25
CLAUDE_AT_LEAST_EVERY = 30
CONTEXT_EVERY = 30
CLAIMS_EVERY = 60
WIDE = 60
NOTICE_LINES = 2
NOTICE_AT_LEAST = 8
START_TIMEOUT = 200
ESCAPE = "\x1b"
TOPIC = set("abcdefghijklmnopqrstuvwxyz0123456789-")
RECORD = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
RECORD_LENGTH = 128
WORKER_PROMPT = (
    "Your first step: claim tracker record {record} for this session. If the claim succeeds, run: "
    "{program} state set --state working --item {record}. If the claim is refused, take no other record: run "
    "{program} state set --state needs-you --item {record} --waiting 'claim of {record} refused: REASON' "
    "with the refusal as REASON, and wait for an order."
)
OVERSEER_PROMPT = "Your first step: run steerly state set --state working --item {record}."
ORCHESTRATOR = "Orchestrator"
SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
OVERSEER = "Overseer"
PART_OF_A_KEY = re.compile(rb"\x1b[\[O]?[0-9;?<]*\Z")
REST_OF_A_KEY = 0.05
REST_OF_A_CLICK = 1.0
BOARD_STEP = 3
TAB_DIGITS = set("123456789")
NOT_READ = "reading"
GOALS_NOT_READ = "reading the goals of today"
COMMON_KEYS = [("s", "start session"), ("b", "goals, tasks"), ("q", "quit")]
BOARD_KEYS = [("j", "next page"), ("k", "page before"), ("b", "back to the sessions"), ("s", "start session"), ("q", "quit")]
INPUT_MODES_OFF = "\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?2004l\x1b[<u"
ENTER = "\x1b[?1049h\x1b[?25l\x1b[?7l"
SYNC_ON = "\x1b[?2026h"
SYNC_OFF = "\x1b[?2026l"
LEAVE = mouse.OFF + "\x1b[?7h\x1b[?25h\x1b[?1049l"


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


def _show_until_quit(before: list, feed: live.Feed, strips: Path, told: str = "", hosting: engine.Engine | None = None) -> None:
    opener = opening.Opener(hosting)
    starter = Starter(Path.cwd(), opener)
    try:
        _watch(before, told, opener, starter, feed, strips)
    finally:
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
    asking = consent.Asking(sys.stdin.isatty() and sys.stdout.isatty())
    gate = held.Held()
    gate.start()
    notice = passkey_notice.Notice()
    mice = mouse.Mouse()
    sys.stdout.write(mice.mode())
    woken, waker = os.pipe()
    os.set_blocking(woken, False)
    os.set_blocking(waker, False)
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
    bottom: list[cockpit.Line] = []
    while True:
        if collected_at is None or time.monotonic() - collected_at >= CHECK_EVERY:
            sessions, problems = claude_sessions.read()
            others, other_problems = collect((codex, copilot))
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
        if asked_for and starter.told == told_then and not any(call["id"] == asked_for for held_calls in calls.values() for call in held_calls):
            starter.told = asked_for = ""
        shown = held.joined(listed, calls)
        starter.tidy(shown)
        opener.know(shown)
        found = known.read(shown, showing_board)
        if view.tabs:
            opener.mark([one for one in shown if cockpit.waits(one, known.about(one, found))])
        everything = [*problems, *other_problems, *notes, *found.missed]
        if showing_board:
            bottom = _bottom(starter, confirms + BOARD_KEYS[:-1] + mice.bar() + BOARD_KEYS[-1:], columns, rows, noticed, question(asking, view.call()))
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
            view.update(
                shown,
                keys + cockpit.identities(shown[len(listed) :]),
                lambda one: needs.project_of(one, found),
                lambda one: known.about(one, found),
                lambda one: calls.get(one.id or "", []) + [history[prompt_id] for prompt_id in open_prompts.get(one.id or "", []) if prompt_id in history],
                found.aims,
                starter.workspace.name if starter.workspace else "",
            )
            feed.update(view.rows, time.time())
            feed.lanes.keep(strips, time.time())
            feed.refresh(time.time())
            for _ in range(2):
                bar = view.bar()
                keys_shown = confirms + bar + COMMON_KEYS[:-1] + [consent.key()] + mice.bar() + COMMON_KEYS[-1:]
                bottom = _bottom(starter, keys_shown, columns, rows, noticed, question(asking, view.call()))
                screen = cockpit.draw(view, everything, time.time(), columns, rows, bottom, feed.lines, glimpse)
                if view.bar() == bar:
                    break
            lines, seen, named, framed = screen.lines, screen.shown, view.call(), screen.framed
        drawn = _paint(lines, columns, rows, colour, drawn)
        prompts.shown_now(seen, marked)
        while True:
            wait = max(collected_at + CHECK_EVERY - time.monotonic(), 0)
            ready = select.select([sys.stdin, woken], [], [], min(wait, PREVIEW_EVERY) if framed else wait)[0]
            if ready or not framed or wait <= PREVIEW_EVERY:
                break
            screen = cockpit.draw(view, everything, time.time(), columns, rows, bottom, feed.lines, glimpse)
            lines, framed = screen.lines, screen.framed
            drawn = _paint(lines, columns, rows, colour, drawn)
        if woken in ready:
            with contextlib.suppress(BlockingIOError):
                os.read(woken, 1024)
        if sys.stdin in ready:
            pressed = _pressed(mice)
            if not pressed:
                return
            for key in pressed:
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
                if not starter.mode and not view.call() and (answered := asking.press(key)) is not None:
                    starter.told, collected_at = answered, None
                    break
                if starter.press(key, shown):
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
                if view.tabs and key in TAB_DIGITS:
                    starter.told = opener.show_tab(int(key))
                    continue
                if key == passkey_notice.KEY and confirmable:
                    starter.told = notice.confirm(confirmable)
                    break
                if key == "b":
                    showing_board, scroll = not showing_board, 0
                elif not showing_board and key in "\r\n":
                    if chosen := view.selected():
                        starter.told = opener.open(chosen.session, lambda command: _aside(command, before, mice.mode()))
                        _draw(drawn, [])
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
        sys.stdout.write(INPUT_MODES_OFF + ENTER + mode)
        sys.stdout.flush()


def _wake(waker: int) -> None:
    with contextlib.suppress(OSError):
        os.write(waker, b"x")


def _pressed(mice: mouse.Mouse) -> list[str]:
    read = os.read(sys.stdin.fileno(), 1024)
    while PART_OF_A_KEY.search(read) and select.select([sys.stdin], [], [], REST_OF_A_CLICK if mouse.WAIT.search(read) else REST_OF_A_KEY)[0]:
        more = os.read(sys.stdin.fileno(), 1024)
        if not more:
            break
        read += more
    return cockpit.tokens(mice.clean(read, True).decode(errors="replace"))


def _fits(columns: int, text: str) -> bool:
    return len(cockpit.told_lines(text, columns, NOTICE_LINES + 1)) <= NOTICE_LINES


def question(asking: consent.Asking, call: str) -> str:
    return "" if call else asking.line()


def _bottom(starter: Starter, keys: cockpit.Bar, columns: int, rows: int, notice: str = "", question: str = "") -> list[cockpit.Line]:
    most = cockpit.most_key_lines(rows)
    warned = [replace(line, style=cockpit.NEEDS_YOU) for text in (notice, question) if text for line in cockpit.told_lines(text, columns, NOTICE_LINES)]
    if starter.mode:
        return warned + cockpit.told_lines(starter.line(), columns, most)
    lines = cockpit.key_lines(keys, columns, most)
    told = [line for part in starter.told.splitlines() for line in cockpit.told_lines(part, columns, 1)] if rows > 3 else []
    return warned + told + lines


def _paint(lines: list[cockpit.Line], columns: int, rows: int, colour: bool, drawn: list[str]) -> list[str]:
    painted = [cockpit.painted(line, columns, colour) for line in lines[:rows]]
    painted += [cockpit.painted(cockpit.Line(""), columns, colour)] * (rows - len(painted))
    _draw(painted, drawn)
    return painted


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
    def __init__(self, start: Path, opener: opening.Opener | None = None) -> None:
        self.workspace = needs.workspace_of(start)
        self.opener = opener
        self.prompts: dict[str, tuple[str, float]] = {}
        self.mode = ""
        self.project = ""
        self.topic = ""
        self.record = ""
        self.kind = ""
        self.told = ""
        self.program = ""
        self.running: threading.Thread | None = None

    def line(self) -> str:
        if self.mode == "menu":
            return "start: [w] worker  [v] overseer  [o] orchestrator  [Esc] cancel"
        if self.mode == "project":
            listed = "  ".join(f"[{number}] {project}" for number, project in enumerate(self._projects(), 1))
            return f"start a worker in: {listed}  [Esc] cancel"
        if self.mode == "topic":
            return f"start worker {self.project}-{self.topic}: type its topic (a-z, 0-9, -)  [Enter] next  [Esc] cancel"
        if self.mode == "record":
            return f"start {self._name()}: record id it works on: {self.record}  [Enter] start, also without a record  [Esc] cancel"
        return self.told

    def press(self, key: str, sessions: list[Session]) -> bool:
        if not self.mode:
            if self.running is None or not self.running.is_alive():
                self.told = ""
            if key != "s":
                return False
            self._open()
            return True
        if key == ESCAPE:
            self.mode = ""
        elif len(key) > 1:
            return True
        elif self.mode == "menu":
            self._choose(key, sessions)
        elif self.mode == "project":
            projects = self._projects()
            if key.isdigit() and 1 <= int(key) <= len(projects):
                self.project, self.topic, self.mode = projects[int(key) - 1], "", "topic"
        elif self.mode == "topic":
            self._type(key)
        elif self.mode == "record":
            self._type_record(key)
        return True

    def _open(self) -> None:
        if self.running is not None and self.running.is_alive():
            self.told = "a start still runs; wait for its result"
        elif self.workspace is None:
            self.told = f"the cockpit starts sessions only in a workspace, a folder that holds {resolver.FILE}"
        elif not (program := installed_program()):
            self.told = "steer is not on PATH, so the cockpit cannot start a session. Install steer-it."
        else:
            self.program = program
            self.mode = "menu"

    def _choose(self, key: str, sessions: list[Session]) -> None:
        if key == "w":
            self.mode = "project"
        elif key == "v":
            self.mode = ""
            if any(session.name == OVERSEER and session.group is not Group.STOPPED for session in sessions):
                self.told = "an Overseer is live, so the cockpit starts no second one"
            else:
                self.kind, self.record, self.mode = "overseer", "", "record"
        elif key == "o":
            self.mode = ""
            if any(session.name == ORCHESTRATOR and session.group is not Group.STOPPED for session in sessions):
                self.told = "an Orchestrator is live, so the cockpit starts no second one"
            else:
                self._run(ORCHESTRATOR, [self.program, "start", ORCHESTRATOR, "--role", "orchestrator"])

    def _type(self, key: str) -> None:
        if key in "\r\n" and self.topic:
            self.kind, self.record, self.mode = "worker", "", "record"
        elif key in ("\x7f", "\b"):
            self.topic = self.topic[:-1]
        elif key in TOPIC:
            self.topic += key

    def _name(self) -> str:
        return OVERSEER if self.kind == "overseer" else f"{self.project}-{self.topic}"

    def _type_record(self, key: str) -> None:
        if key in "\r\n":
            self.mode = ""
            self._launch()
        elif key in ("\x7f", "\b"):
            self.record = self.record[:-1]
        elif key in RECORD and len(self.record) < RECORD_LENGTH and (self.record or key.isalnum()):
            self.record += key

    def _launch(self) -> None:
        prompt = self._prompt_file()
        given = ["--prompt", prompt] if prompt else []
        if self.kind == "overseer":
            self._run(OVERSEER, [self.program, "start", OVERSEER, "--role", "overseer", *given], prompt)
            return
        self._run(self._name(), [self.program, "start", self._name(), "--role", "worker", *given], prompt, self._root() / self.project)

    def _prompt_file(self) -> str | None:
        if not self.record:
            return None
        text = (OVERSEER_PROMPT if self.kind == "overseer" else WORKER_PROMPT).format(record=self.record, program=self.program)
        handle, path = tempfile.mkstemp(prefix="steerly-start-", suffix=".txt")
        with os.fdopen(handle, "w", encoding="utf-8") as written:
            written.write(text + "\n")
        return path

    def tidy(self, sessions: list[Session]) -> None:
        live = {session.name for session in sessions if session.tool == "claude" and session.group is not Group.STOPPED}
        for name, (prompt, opened_at) in list(self.prompts.items()):
            if name in live or time.monotonic() - opened_at >= START_TIMEOUT:
                Path(prompt).unlink(missing_ok=True)
                del self.prompts[name]

    def forget(self) -> None:
        for prompt, _ in self.prompts.values():
            Path(prompt).unlink(missing_ok=True)
        self.prompts = {}

    def _run(self, name: str, argv: list[str], prompt: str | None = None, folder: Path | None = None) -> None:
        if self.opener is not None and self.opener.hosting is not None:
            self._host(self.opener, name, argv, prompt, folder)
            return
        self.told = f"running: {' '.join(argv)}"
        self.running = threading.Thread(target=self._start, args=(argv, prompt, folder), daemon=True)
        self.running.start()

    def _host(self, opener: opening.Opener, name: str, argv: list[str], prompt: str | None, folder: Path | None) -> None:
        if folder and not folder.is_dir():
            if prompt:
                Path(prompt).unlink(missing_ok=True)
            self.told = f"the project folder {folder.name} does not exist in the workspace"
            return
        if prompt:
            if name in self.prompts:
                Path(self.prompts[name][0]).unlink(missing_ok=True)
            self.prompts[name] = (prompt, time.monotonic())
        self.told = opener.start("claude", name, argv, folder or self._root())

    def _start(self, argv: list[str], prompt: str | None = None, folder: Path | None = None) -> None:
        try:
            code, said = self._call(argv, folder)
        finally:
            if prompt:
                Path(prompt).unlink(missing_ok=True)
        self.told = said.strip().splitlines()[-1] if said.strip() else f"{argv[0]} exited {code}"

    def _call(self, argv: list[str], folder: Path | None = None) -> tuple[int, str]:
        if folder and not folder.is_dir():
            return 1, f"the project folder {folder.name} does not exist in the workspace"
        with tempfile.TemporaryFile("w+") as said:
            try:
                done = subprocess.run(argv, cwd=folder or self._root(), stdin=subprocess.DEVNULL, stdout=said, stderr=said, timeout=START_TIMEOUT, start_new_session=True)
            except FileNotFoundError:
                return 127, f"{argv[0]} is not on PATH"
            except subprocess.TimeoutExpired:
                return 124, f"{argv[0]} gave no result within {START_TIMEOUT} s; check steer needs before you start it again"
            said.seek(0)
            return done.returncode, said.read()

    def _root(self) -> Path:
        return self.workspace or Path.cwd()

    def _projects(self) -> list[str]:
        return needs.projects_of(self._root())[:9]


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