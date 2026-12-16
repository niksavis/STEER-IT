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
import textwrap
import threading
import time
import tty
import unicodedata
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from steerly import asked, claude, codex, copilot, held, needs, privacy, prompts, resolver
from steerly.needs import age, collect, cut, visible
from steerly.session import Group, Session, newest_first

CHECK_EVERY = 1
CLAUDE_AT_LEAST_EVERY = 30
CONTEXT_EVERY = 30
CLAIMS_EVERY = 60
PROMPT_LINES = 8
PROMPT_INDENT = 9
FULL_TEXT = " … (full text: steerly prompts --json)"
WIDE = 60
START_TIMEOUT = 200
ESCAPE = "\x1b"
TOPIC = set("abcdefghijklmnopqrstuvwxyz0123456789-")
RECORD = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
RECORD_LENGTH = 128
WORKER_PROMPT = (
    "Your first step: claim tracker record {record} for this session. If the claim succeeds, run: "
    "steerly state set --state working --item {record}. If the claim is refused, take no other record: run "
    "steerly state set --state needs-you --item {record} --waiting 'claim of {record} refused: REASON' "
    "with the refusal as REASON, and wait for an order."
)
OVERSEER_PROMPT = "Your first step: run steerly state set --state working --item {record}."
ORCHESTRATOR = "Orchestrator"
SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
OVERSEER = "Overseer"
PART_OF_A_GROUP = 4
ENTER = "\x1b[?1049h\x1b[?25l\x1b[?7l"
LEAVE = "\x1b[?7h\x1b[?25h\x1b[?1049l"
COUNTED = {Group.UNKNOWN: "works or waits", Group.WORKING: "work", Group.IDLE: "idle", Group.STOPPED: "no longer run"}


def run() -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("steerly: steerly watch needs a terminal. Run: steerly needs", file=sys.stderr)
        return 2
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit(0))
    signal.signal(signal.SIGTSTP, signal.SIG_IGN)
    before = termios.tcgetattr(sys.stdin)
    try:
        tty.setcbreak(sys.stdin)
        sys.stdout.write(ENTER)
        _show_until_quit()
    except KeyboardInterrupt:
        pass
    finally:
        with contextlib.suppress(OSError, termios.error):
            sys.stdout.write(LEAVE)
            sys.stdout.flush()
            termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, before)
    return 0


def _show_until_quit() -> None:
    claude_sessions = ClaudeSessions()
    known = Known()
    starter = Starter(Path.cwd())
    gate = held.Held()
    gate.start()
    calls: dict[str, list[dict]] = {}
    showing_board = False
    marked: set[str] = set()
    scroll = 0
    size = None
    drawn: list[str] = []
    while True:
        sessions, problems = claude_sessions.read()
        others, other_problems = collect((codex, copilot))
        shown, notes = privacy.hide(sessions + others)
        new_size = os.get_terminal_size()
        if new_size != size:
            size = new_size
            drawn = []
            sys.stdout.write("\x1b[2J")
        columns, rows = size.columns or 80, size.lines or 24
        found = known.read(shown, showing_board)
        everything = [*problems, *other_problems, *notes, *found.missed]
        if showing_board:
            places = needs.blocks(starter.workspace, found.aims, known.claims.records or []) if starter.workspace else []
            names = {one.id: one.name for one in shown if one.id}
            lines, scroll = board(places, everything, time.time(), columns, rows, known.claims.records is None, starter.workspace is not None, names, scroll)
        else:
            calls = gate.calls()
            shown = held.joined(shown, calls)
            live = asked.open_ids() if any(one.asked for one in shown) else {}
            history = {prompt["id"]: prompt for prompt in prompts.read()} if live else {}
            lines = frame(
                shown,
                everything,
                time.time(),
                columns,
                rows,
                lambda one: needs.about(one, found),
                lambda one: [history[prompt_id] for prompt_id in live.get(one.id or "", []) if prompt_id in history] + calls.get(one.id or "", []),
            )
        lines = lines + [""] * (rows - len(lines))
        if told := starter.line():
            lines[-1] = cut(visible(told), columns)
        lines = [line.ljust(columns) for line in lines]
        _draw(lines, drawn)
        drawn = lines
        if not showing_board and live:
            prompts.shown_now([prompt_id for one in shown if one.asked for prompt_id in live.get(one.id or "", [])], marked)
        if not showing_board and calls:
            prompts.shown_now([call["id"] for one in calls.values() for call in one if _command_shown(call["id"], lines)], marked)
        if select.select([sys.stdin], [], [], CHECK_EVERY)[0]:
            keys = os.read(sys.stdin.fileno(), 1024)
            if not keys:
                return
            for key in keys.decode(errors="replace"):
                if starter.press(key, shown):
                    continue
                if key == "q":
                    return
                if key == "b":
                    showing_board, scroll = not showing_board, 0
                elif showing_board and key in "jk":
                    scroll += (rows - 2) * (1 if key == "j" else -1)


def _draw(lines: list[str], drawn: list[str]) -> None:
    for number, line in enumerate(lines):
        if drawn[number : number + 1] != [line]:
            style = "\x1b[1m" if number == 0 else ""
            sys.stdout.write(f"\x1b[{number + 1};1H{style}{line}\x1b[0m")
    sys.stdout.flush()


class ClaudeSessions:
    def __init__(self) -> None:
        self.state = None
        self.read_at = 0.0
        self.result: tuple[list[Session], list[str]] = ([], [])

    def read(self) -> tuple[list[Session], list[str]]:
        state = claude.state()
        if state != self.state or time.monotonic() - self.read_at >= CLAUDE_AT_LEAST_EVERY:
            self.result = collect((claude,), every=True)
            self.state = state
            self.read_at = time.monotonic()
        return self.result


class Starter:
    def __init__(self, start: Path) -> None:
        self.workspace = needs.workspace_of(start)
        self.mode = ""
        self.project = ""
        self.topic = ""
        self.record = ""
        self.kind = ""
        self.told = ""
        self.running: threading.Thread | None = None

    def line(self) -> str:
        if self.mode == "menu":
            return "start: w worker  v overseer  o orchestrator  Esc cancels"
        if self.mode == "project":
            listed = "  ".join(f"{number} {project}" for number, project in enumerate(self._projects(), 1))
            return f"start a worker in: {listed}  Esc cancels"
        if self.mode == "topic":
            return f"start worker {self.project}-{self.topic}: type its topic (a-z, 0-9, -) and press Enter, Esc cancels"
        if self.mode == "record":
            return f"start {self._name()}: record id it works on: {self.record}  Enter starts, Enter alone skips, Esc cancels"
        return self.told

    def press(self, key: str, sessions: list[Session]) -> bool:
        if not self.mode:
            if key != "s":
                return False
            self._open()
            return True
        if key == ESCAPE:
            self.mode = ""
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
        elif shutil.which("steerly") is None:
            self.told = "steerly is not on PATH, so the cockpit cannot start a session. Install steerly."
        else:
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
                self._run(["steerly", "start", ORCHESTRATOR, "--role", "orchestrator"])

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
            self._run(["steerly", "start", OVERSEER, "--role", "overseer", *given], prompt)
            return
        self._run(["steerly", "start", self._name(), "--role", "worker", *given], prompt, self._root() / self.project)

    def _prompt_file(self) -> str | None:
        if not self.record:
            return None
        text = (OVERSEER_PROMPT if self.kind == "overseer" else WORKER_PROMPT).format(record=self.record)
        handle, path = tempfile.mkstemp(prefix="steerly-start-", suffix=".txt")
        with os.fdopen(handle, "w", encoding="utf-8") as written:
            written.write(text + "\n")
        return path

    def _run(self, argv: list[str], prompt: str | None = None, folder: Path | None = None) -> None:
        self.told = f"running: {' '.join(argv)}"
        self.running = threading.Thread(target=self._start, args=(argv, prompt, folder), daemon=True)
        self.running.start()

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
                return 124, f"{argv[0]} gave no result within {START_TIMEOUT} s; check steerly needs before you start it again"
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

    def read(self, sessions: list[Session], board: bool = False) -> needs.Context:
        if self.result is None or time.monotonic() - self.read_at >= CONTEXT_EVERY:
            self.result = needs.context(Path.cwd())
            self.read_at = time.monotonic()
        if board or needs.unreported(sessions, self.result.told):
            self.claims.refresh()
        held, missed = self.claims.result
        return replace(self.result, held=held, missed=[*self.result.missed, *missed])


class Claims:
    def __init__(self) -> None:
        self.result: tuple[dict[str, list[str]], list[str]] = ({}, [])
        self.records: list[dict] | None = None
        self.started_at: float | None = None
        self.reading: threading.Thread | None = None

    def refresh(self) -> None:
        if self.reading is not None and self.reading.is_alive():
            return
        if self.started_at is not None and time.monotonic() - self.started_at < CLAIMS_EVERY:
            return
        self.started_at = time.monotonic()
        self.reading = threading.Thread(target=self._read, daemon=True)
        self.reading.start()

    def _read(self) -> None:
        records, missed = needs.records_here(Path.cwd())
        self.result = (needs.held_of(records), missed)
        self.records = records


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
) -> tuple[list[str], int]:
    lines: list[str] = []
    if not inside:
        lines.append(f"The board needs a workspace, a folder that holds {resolver.FILE}. Run steerly watch there.")
    for name, aim, held, ready in places:
        lines.append(cut(visible(f"{name}  goal: {aim}" if aim else f"{name}  no goal today"), columns))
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
    right = f"steerly  {clock}  b list  j k scroll  q quits" if columns >= WIDE else clock
    title = f"BOARD: goals and tasks  lines {start + 1}-{start + len(shown)} of {len(lines)}"
    header = title.ljust(columns - len(right)) + right
    return [header if len(header) <= columns else cut(title, columns), "─" * columns, *shown], start


def _holder_name(holder: str, names: dict[str, str]) -> str:
    if holder in names:
        return names[holder]
    return holder[:8] if SESSION_ID.fullmatch(holder) else holder


def _prompt_lines(prompt: dict, each: int, columns: int) -> list[str]:
    width = max(columns - PROMPT_INDENT, 10)
    text = visible(str(prompt.get("command") or ""))
    if any(unicodedata.east_asian_width(character) in "WF" for character in text):
        width //= 2
    command = textwrap.wrap(text, width) or [""]
    lines = [cut(f"{'':7}prompt {visible(str(prompt.get('id')))}  {visible(str(prompt.get('tool')))}", columns)]
    if answer := prompt.get("answer"):
        lines.append(f"{'':{PROMPT_INDENT}}{visible(str(answer))}")
    lines += [f"{'':{PROMPT_INDENT}}{text}" for text in command]
    if len(lines) > each:
        lines = lines[:each]
        lines[-1] = cut(lines[-1], max(columns - len(FULL_TEXT), 1)).rstrip() + FULL_TEXT
    return [cut(line, columns) for line in lines]


def _command_shown(prompt_id: str, lines: list[str]) -> bool:
    for number, line in enumerate(lines):
        if f"prompt {prompt_id} " in line:
            return len(lines) > number + 2 and not any(FULL_TEXT in near for near in lines[number : number + 2])
    return False


def frame(
    sessions: list[Session],
    notes: list[str],
    now: float,
    columns: int,
    rows: int,
    about: Callable[[Session], dict] | None = None,
    prompts_of: Callable[[Session], list[dict]] | None = None,
) -> list[str]:
    sessions = newest_first(sessions)
    groups = {group: [session for session in sessions if session.group is group] for group in Group}
    waiting = groups.pop(Group.WAITING)
    clock = time.strftime("%H:%M:%S", time.localtime(now))
    right = f"steerly  {clock}  q quits" if columns >= WIDE else clock
    title = f"{len(waiting)} {'WAITS' if len(waiting) == 1 else 'WAIT'} FOR YOU"
    header = title.ljust(columns - len(right)) + right
    lines = [header if len(header) <= columns else cut(title, columns), "─" * columns]
    names = min(max((len(visible(session.name)) for session in sessions), default=0), columns // 4)

    def row(session: Session, text: str) -> str:
        name = cut(visible(session.name), names).ljust(names)
        if about is None:
            return cut(f"{age(session.since, now):>5}  {session.tool:<7}  {name}  {visible(text)}".rstrip(), columns)
        told = about(session)
        role, task, goal = (visible(str(told.get(key) or "")) for key in ("role", "task", "goal"))
        aim = f"  goal: {goal}" if goal else ""
        return cut(f"{age(session.since, now):>5}  {session.tool:<7}  {name}  {role or '-':<12}  {task or '-':<16}  {visible(text)}{aim}".rstrip(), columns)

    room = rows - len(lines) - 1
    detailed = []
    opened = {session.id: prompts_of(session) if prompts_of else [] for session in waiting}
    count = sum(len(found) for found in opened.values())
    least = 3 if any(prompt.get("answer") for found in opened.values() for prompt in found) else 2
    each = min(PROMPT_LINES, max(least, (rows // 2) // count)) if count else 0
    for session in waiting:
        detailed.append(row(session, session.text))
        if opened.get(session.id):
            for prompt in opened[session.id]:
                detailed += _prompt_lines(prompt, each, columns)
        elif session.asked:
            detailed.append(cut(f"{'':7}{visible(session.asked)}", columns))
    short = [row(session, session.asked or session.text) for session in waiting]
    lines += (detailed if len(detailed) <= room else short)[: max(room, 0)]
    counted = []
    for group, members in groups.items():
        room = rows - len(lines) - 1
        block = ["", cut(group.value, columns), *(row(session, session.text) for session in members)]
        if members and len(block) <= room:
            lines += block
        elif members and room >= PART_OF_A_GROUP:
            lines += [*block[: room - 1], f"  … {len(block) - room + 1} more"]
        elif members:
            counted.append(f"{len(members)} {COUNTED[group]}")
    if counted:
        lines.append(cut(" · ".join(counted), columns))
    for note in notes:
        if len(lines) + 2 <= rows:
            lines += ["", cut(note, columns)]
    return lines[:rows]
