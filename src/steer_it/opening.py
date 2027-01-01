import contextlib
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from steer_it import cells, claude, codex, consent, copilot, engine, entries, herdr, keys, kept_tabs, lifecycle, outer_tmux, privacy, seat, tab_name, tab_question, tab_screen, terminal, tracker
from steer_it.session import DID_NOT_START, NAME, Group, Kind, Prompt, Session, SourceError, visible

READ_EVERY = 5.0
HOSTED_READ_EVERY = 1.0
FORGET_AFTER = 30.0
ENDS_WITHIN = 2.0
ATTACH_ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,63}")
WHY_NOT = {
    Kind.WINDOW: "It runs in a terminal window that STEER-IT did not open and cannot find.",
    Kind.BACKGROUND: "It runs in the background and has no window.",
    Kind.RUN: "A program started it for one task, so nobody can write to it.",
    Kind.STARTED: "Another session started it, and it has no window of its own.",
    Kind.UNKNOWN: "STEER-IT cannot tell in which terminal it runs.",
}
ITS_WINDOW = "It runs in the window where {typed} was typed, or in the Herdr tab that it opened. Go there to read it or to write."
ITS_WINDOW_OR_TAB = "It runs in the window where {typed} was typed, in the Herdr tab that it opened, or in a tab of STEER-IT that this cockpit does not show."
TYPED = {"codex": "steer start", "copilot": "steer start or steer attach"}
START_WITHIN = 30.0
ENDED_NOW = "It has ended, so there is no window to go to."
HOSTED_WHERE = "a window of STEER-IT"
GONE_FOR = 60.0
WIDE, HIGH = 200, 200
ASKS = "a question or a permission prompt, in its tab"
NO_WORDS = ("", "permission prompt", "input needed", claude.UNSAID)
CODEX_ENTRY = "codex:entry:"


def of_an_agent(hosting: engine.Engine) -> bool:
    return any(map(hosting.given, tracker.AGENTS))


@dataclass(frozen=True, repr=False)
class CodexTab:
    window: engine.Window
    pid: int
    thread: str


@dataclass(frozen=True)
class Way:
    where: str = ""
    back: str = ""
    tab: str = ""
    command: tuple[str, ...] = ()
    hosted: bool = False
    pane: str = ""
    failed: bool = False


@dataclass(frozen=True, repr=False)
class Begun:
    tool: str
    name: str
    key: str
    at: float
    alike: int = 0
    failed_at: float | None = None
    why: str = ""


@dataclass(frozen=True, repr=False)
class NoWay:
    session: Session
    why: str


class Opener:
    def __init__(self, hosting: engine.Engine | None = None) -> None:
        self.hosting = hosting
        self.windows: dict[str, engine.Window] = {}
        self.codex_tabs: dict[str, CodexTab] = {}
        self.read_at: float | None = None
        self.herdr_read_at: float | None = None
        self.herdr_answered_at = float("-inf")
        self.tab_screen = tab_screen.TabScreen()
        self.share = 0
        self.tall = 0
        self.places: dict[str, tuple[str, str]] = {}
        self.labels: dict[str, str] = {}
        self.named: dict[tuple[str, str], str] = {}
        self.live_names: Counter[tuple[str, str]] = Counter()
        self.waiting: set[engine.Handle] | None = None
        self.counted: int | None = None
        self.said: str | None = None
        self.order: list[engine.Handle] = []
        self.gone: dict[str, float] = {}
        self.begun: dict[engine.Handle, Begun] = {}
        self.started: Counter[str] = Counter()
        self.failures: list[Session] = []
        self.unread = False
        self.kept: kept_tabs.Tabs | None = None
        self.keeps = False
        self.by_agent = False
        self.numbered = False

    def come_back(self) -> None:
        if self.hosting is not None:
            self.keeps = True
            with contextlib.suppress(engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
                self.kept = kept_tabs.Tabs(self.hosting, of_an_agent(self.hosting))

    def came_back(self) -> str:
        return self.kept.news() if self.kept else ""

    def _keep(self) -> None:
        if self.kept is None and self.keeps:
            self.come_back()
        if self.kept is None:
            return
        if not self.numbered:
            self.numbered = True
            self._number()
        opened = self.kept.open_due(list(self.windows.values()))
        self.begun |= {engine.Handle(handle): self._began(tab) for handle, tab in opened.items() if tab.tool != terminal.TERMINAL}
        if opened:
            self._read_windows()
        there = {window.handle for window in self.windows.values()}
        self.begun |= {engine.Handle(tab.handle): self._began(tab) for tab in self.kept.tabs if tab.stuck and tab.handle in there and tab.handle not in self.begun}
        self.kept.look([window for handle in self.order for window in self.windows.values() if window.handle == handle])

    def _number(self) -> None:
        live = [window for window in sorted(self.windows.values(), key=lambda window: self.order.index(window.handle)) if not window.ended]
        named = [window for window in live if names_codex(window)]
        new = tab_name.doubled([window.name for window in named], {window.name for window in live if not names_codex(window)})
        if self.hosting is not None and new:
            for at, name in new.items():
                with contextlib.suppress(engine.EngineError, OSError, subprocess.SubprocessError):
                    self.hosting.rename(named[at].handle, name)
            self._read_windows()

    def _began(self, tab: kept_tabs.Tab) -> Begun:
        return Begun(tab.tool or "session", tab.name, tab.key, time.time(), self.started[tab.key])

    def refresh(self) -> None:
        if self.hosting is not None:
            if self.read_at is None or time.monotonic() - self.read_at >= HOSTED_READ_EVERY:
                self.read_at = time.monotonic()
                try:
                    self._read_windows()
                    self._keep()
                    self.unread = False
                except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
                    self.windows, self.order, self.unread = {}, [], True
        if not herdr.inside() or (self.herdr_read_at is not None and time.monotonic() - self.herdr_read_at < READ_EVERY):
            return
        self._read_herdr()

    def _read_herdr(self) -> None:
        self.herdr_read_at = time.monotonic()
        try:
            self.places = herdr.session_places(herdr.QUICK_SECONDS)
            self.herdr_answered_at = time.monotonic()
            self.labels = herdr.tab_labels(herdr.QUICK_SECONDS)
        except SourceError:
            if time.monotonic() - self.herdr_answered_at >= FORGET_AFTER:
                self.places, self.labels, self.named = {}, {}, {}
            return
        owned = {tab for tab, _ in self.places.values()}
        self.named = {(tool, name): tab for tab, name, tool in herdr.saved_tabs() if self.labels.get(tab) == name and tab not in owned}

    def know(self, sessions: list[Session]) -> None:
        self.live_names = Counter((session.tool, session.name) for session in sessions if session.group is not Group.STOPPED)

    def at_work(self, sessions: list[Session]) -> None:
        if self.kept:
            with contextlib.suppress(OSError):
                self.kept.at_work([replace(session, pid=_process(session)) for session in sessions], consent.read_sessions())

    def link_codex(self, sessions: list[Session]) -> list[Session]:
        self.codex_tabs.clear()
        panes = {window.pane_pid: window for window in self.windows.values() if names_codex(window) and window.pane_pid and not window.ended}
        if not panes:
            return sessions
        matches = {}
        for session in sessions:
            if session.tool == "codex" and session.pid:
                with contextlib.suppress(OSError):
                    window = panes.get(os.getsid(session.pid))
                    if window:
                        matches[session] = window
        counts = Counter(matches.values())
        for session, window in matches.items():
            if counts[window] == 1 and session.pid and session.id:
                self.codex_tabs[window.handle] = CodexTab(window, session.pid, session.id)
        return [
            replace(session, tab=window.handle, tab_name=window.name)
            if (window := matches.get(session)) and counts[window] == 1 else session
            for session in sessions
        ]

    def failed_starts(self, sessions: list[Session]) -> list[Session]:
        live = [session for session in sessions if session.group is not Group.STOPPED]
        tabs = {session.tab for session in live}
        self.started = Counter(key for session in live if (key := started_key(session.tool, session.name)))
        if self.unread:
            return [one for one in self.failures if one.tab in self.begun]
        windows = {window.handle: window for window in self.windows.values()}
        found = []
        for handle, begun in list(self.begun.items()):
            window = windows.get(handle)
            listed = handle in tabs or self.started[begun.key] > begun.alike
            ran = begun.failed_at is None and time.time() - begun.at > START_WITHIN
            if window is None or ran or listed:
                del self.begun[handle]
            elif window.ended:
                if begun.failed_at is None:
                    self.begun[handle] = begun = replace(begun, failed_at=time.time(), why=self._why(window))
                name = _hidden(Session(Group.WAITING, begun.tool, begun.name, "", "", None)).name
                found.append(Session(Group.WAITING, begun.tool, name, "", f"{DID_NOT_START}; {begun.why}", begun.failed_at, tab=handle, tab_name=window.name))
        self.failures = found
        return found

    def with_waits(self, sessions: list[Session]) -> list[Session]:
        if self.hosting is None or self.unread:
            return sessions
        names = Counter((session.tool, session.name) for session in sessions if session.group is not Group.STOPPED)
        found, unlinked = {}, []
        for window in self.windows.values():
            tool = _tool_in(window)
            if window.ended or tool not in privacy.CODEX_OR_COPILOT_TOOLS or (prompt := self._prompt(window, tool)) is None:
                continue
            live = [session for session in sessions if session.tool == tool and session.group is not Group.STOPPED]
            here = [session for session in live if window.handle == session.tab or _runs_in(session, window)]
            here = here or [session for session in live if window.key and window.key == started_key(tool, session.name) and names[(tool, session.name)] == 1 and _process(session) is None]
            if len(here) == 1:
                found[here[0]] = window, prompt
            else:
                place = _place_of(window)
                unlinked.append(Session(Group.WAITING, tool, window.name, Path(place).name, ASKS, None, place=place, tab=window.handle, tab_name=window.name, wait_began_unseen=True, name_of_tab_only=True, prompt=prompt))
        return [_waiting(session, *found[session]) if session in found else session for session in sessions] + unlinked

    def with_prompts(self, sessions: list[Session]) -> list[Session]:
        if self.hosting is None or self.unread:
            return sessions
        return [self._with_prompt(session) if session.group is Group.WAITING else session for session in sessions]

    def _with_prompt(self, session: Session) -> Session:
        window = self._window(session)
        prompt = self._prompt(window, session.tool, waits=True) if window and not window.ended else None
        silent = session.text in NO_WORDS and not (session.question or session.asked)
        return replace(session, prompt=prompt) if prompt and (prompt.certain or silent) else session

    def _prompt(self, window: engine.Window, tool: str, waits: bool = False) -> Prompt | None:
        try:
            return tab_question.read(*self.hosting.look(window.handle), tool, waits) if self.hosting is not None else None
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return None

    def shows_text(self) -> bool:
        try:
            return self.hosting is not None and self.hosting.shows_text() is True
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return False

    def text_gone(self) -> None:
        if self.hosting is not None:
            with contextlib.suppress(engine.EngineError, OSError, subprocess.SubprocessError):
                self.hosting.text_gone()

    def _why(self, window: engine.Window) -> str:
        try:
            shown = self.hosting.capture(window.handle, WIDE, HIGH) if self.hosting else []
        except (engine.EngineError, OSError, subprocess.SubprocessError):
            return "its tab shows why"
        if shown:
            return "its tab shows why"
        end = f"code {window.exit_code}" if window.exit_code is not None else f"signal {window.signal}"
        return f"it ended with {end} and wrote nothing"

    def failed(self, session: Session) -> bool:
        begun = self.begun.get(session.tab)
        return begun is not None and begun.failed_at is not None and session.group is Group.WAITING

    def forget(self, session: Session) -> str:
        name = session.name or "the session"
        if self.hosting is None or (window := self._window(session)) is None:
            return f"the tab of {name} is closed already"
        try:
            self.hosting.close(window.handle)
            self._read_windows()
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError) as error:
            return f"the tab of {name} did not close: {error}"
        self.begun.pop(window.handle, None)
        return f"closed the tab of {name}, which {DID_NOT_START}"

    def close_codex(self, target: CodexTab) -> bool:
        if self.hosting is None:
            return False
        handle = target.window.handle
        try:
            sessions = codex.read()
            self._read_windows()
            self.link_codex(sessions)
            if self.codex_tabs.get(handle) != target or not self.cockpit_shown():
                return False
            self.hosting.close(handle)
        except (engine.EngineError, OSError, subprocess.SubprocessError, SourceError, ValueError):
            return False
        self.read_at = None
        return True

    def mark(self, waiting_sessions: list[Session]) -> None:
        hosting = self.hosting
        if hosting is None:
            return
        cleared: set[engine.Handle] = set()
        if self.waiting is None:
            try:
                cleared = set(self._read_windows())
            except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
                return
        if len(waiting_sessions) != self.counted:
            with contextlib.suppress(engine.EngineError, OSError, subprocess.SubprocessError):
                hosting.count_waiting(len(waiting_sessions))
                self.counted = len(waiting_sessions)
        waiting = {window.handle for session in waiting_sessions if (window := self._window(session)) is not None}
        for handle in sorted(waiting ^ (self.waiting or set()) | cleared):
            try:
                hosting.mark_waiting(handle, handle in waiting)
            except (engine.EngineError, OSError, subprocess.SubprocessError):
                waiting.discard(handle)
        self.waiting = waiting

    def say(self, words: str) -> None:
        if self.hosting is None or words == self.said:
            return
        with contextlib.suppress(engine.EngineError, OSError, subprocess.SubprocessError):
            self.hosting.say(words)
            self.said = words

    def tab_of(self, session: Session) -> int | None:
        window = self._window(session)
        return self.order.index(window.handle) + 1 if window is not None and window.handle in self.order else None

    def outside(self, session: Session) -> bool:
        pane = self.places.get(session.id, ("", ""))[1] if session.id else ""
        if not pane or self.hosting is None or session.tool != "claude" or session.group is Group.STOPPED or pane == os.environ.get("HERDR_PANE_ID"):
            return False
        window = self._window(session)
        return (window is None or window.ended) and herdr.inside() and consent.read_sessions()

    def screen_of(self, session: Session, columns: int, rows: int) -> list[str] | None:
        hosting = self.hosting
        window = self._window(session)
        if self.outside(session):
            return cells.bottom(self.tab_screen.look(self.places[session.id][1], session.id), columns, rows, cells.coloured())
        self.tab_screen.forget()
        if hosting is None or window is None:
            return None
        try:
            if not self.by_agent:
                return hosting.capture(window.handle, columns, rows)
            whole = tab_screen.safe("\n".join(hosting.capture(window.handle, sys.maxsize, sys.maxsize)))
            return cells.bottom(whole, columns, rows, cells.coloured())
        except (engine.EngineError, OSError, subprocess.SubprocessError):
            return None

    def running(self, session: Session) -> engine.Handle | None:
        window = self._window(session)
        return window.handle if window is not None and not window.ended else None

    def cockpit_shown(self) -> bool:
        if self.hosting is None:
            return True
        try:
            return self.hosting.shown() is None
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return False

    def sight(self) -> frozenset[tuple[int, str, frozenset[int]]]:
        try:
            if self.hosting is not None and self.hosting.shown() is not None:
                return frozenset()
            looks = [(os.getpid(), "")] if self.hosting is None else self.hosting.looks()
            return frozenset((pid, flags, eyes) for pid, flags in looks if (eyes := outer_tmux.eyes(pid)))
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return frozenset()

    def on_screen(self) -> bool:
        try:
            is_watched = self.hosting is None or bool(self.hosting.viewers())
            above = self.hosting is not None and self.hosting.place().above
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return False
        return is_watched and self.cockpit_shown() and self.keyboard_here(above) is not False

    def keyboard_here(self, above: bool = False) -> bool | None:
        try:
            if self.hosting is not None and not above and (self.hosting.docked() is not None or self.hosting.shown() is not None):
                return False
            if self.hosting is None:
                return not herdr.inside() or herdr.focused(os.environ.get("HERDR_PANE_ID", ""))
            people = self.hosting.viewers()
            if not people:
                return True
            with ThreadPoolExecutor(max_workers=len(people)) as pool:
                here = list(pool.map(_keyboard_at, people))
            return None if None in here else any(here)
        except (engine.EngineError, OSError, SourceError, subprocess.SubprocessError, ValueError):
            return None

    def tab_rests(self) -> float | None:
        try:
            if self.hosting is None or self.hosting.docked() is not None or self.hosting.shown() is None:
                return None
            return time.time() - self.hosting.last_key()
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return None

    def dock(self, session: Session) -> str:
        hosting = self.hosting
        window = self._window(session)
        name = session.name or "this session"
        if self.failed(session):
            return f"{name} {DID_NOT_START}; press Enter to see why"
        if hosting is None or window is None or window.ended:
            return f"{name} does not run in {HOSTED_WHERE}; press Enter to open it"
        try:
            hosting.dock(window.handle, share=self.share)
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError) as error:
            return f"{name} did not dock: {error}"
        return ""

    def opens(self, session: Session) -> bool:
        way, window = self.way(session), self._window(session)
        return self.hosting is not None and way is not None and way.hosted and bool(_command(session)) and (window is None or window.ended)

    def attend(self, session: Session) -> str:
        window, command = self._window(session), _command(session)
        if self.hosting is None or not self.opens(session):
            return ""
        try:
            if window is not None:
                self.hosting.close(window.handle)
            self.hosting.open(engine.printable(session.name) or session.tool, list(command), {}, _key(session))
            self._read_windows()
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError) as error:
            return f"{_hidden(session).name or 'this session'} did not open: {error}"
        return ""

    def follow(self, session: Session | None) -> None:
        hosting = self.hosting
        if hosting is None:
            return
        try:
            docked = hosting.docked()
            if docked is None:
                return
            window = self._window(session) if session is not None else None
            if window is None or window.ended:
                hosting.undock()
            elif window.handle != docked:
                hosting.dock(window.handle, typing=False, share=self.share)
                hosting.focus_cockpit()
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return

    def fit(self, share_of: Callable[[int], int]) -> None:
        if self.hosting is None:
            return
        with contextlib.suppress(engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            tall = self.hosting.height()
            if tall != self.tall:
                self.share = share_of(tall)
                self.hosting.fit(self.share)
                self.tall = tall

    def docked(self) -> bool:
        if self.hosting is None:
            return False
        try:
            return self.hosting.docked() is not None
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return False

    def typing(self) -> bool:
        if self.hosting is None:
            return False
        try:
            return self.hosting.typing()
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return False

    def undock(self) -> None:
        if self.hosting is None:
            return
        with contextlib.suppress(engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            self.hosting.undock()

    def in_front(self, sessions: list[Session]) -> tuple[bool, Session | None]:
        if self.hosting is None:
            return False, None
        try:
            shown = self.hosting.shown()
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
            return False, None
        return bool(shown), next((session for session in sessions if shown and (window := self._window(session)) and window.handle == shown), None)

    def turn_to(self, session: Session) -> str:
        hosting, window = self.hosting, self._window(session)
        if hosting is None:
            return ""
        try:
            if window is None or window.ended:
                hosting.undock()
                hosting.show_cockpit()
            elif hosting.docked():
                hosting.dock(window.handle)
            elif hosting.shown():
                hosting.show(window.handle)
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError) as error:
            return f"{_hidden(session).name or 'the session'} did not show: {error}"
        return ""

    def way(self, session: Session) -> Way | None:
        if self.failed(session):
            return Way(HOSTED_WHERE, _hosted_back(), hosted=True, failed=True)
        command = _command(session)
        if self.hosting is not None:
            known = self._window(session)
            if (known is None or known.ended) and (there := self._herdr_way(session)):
                return there
            return Way(HOSTED_WHERE, _hosted_back(), command=command, hosted=True) if command or known is not None else None
        if not herdr.inside():
            return Way("this window", "press Ctrl+Z", command=command) if command else None
        if there := self._herdr_way(session):
            return there
        return Way("a new tab", self._back(), command=command) if command and not self._place(session)[0] else None

    def _place(self, session: Session) -> tuple[str, str]:
        if session.group is Group.STOPPED or not herdr.inside():
            return "", ""
        known = self.places.get(session.id) if session.id else None
        tab = "" if engine.WINDOW_ID.fullmatch(session.tab) else session.tab
        if known or (session.pane and session.pane_tab):
            return known or (session.pane_tab, session.pane)
        return tab or self.named.get((session.tool, session.name), ""), ""

    def _herdr_way(self, session: Session) -> Way | None:
        tab, pane = self._place(session)
        mine = os.environ.get("HERDR_TAB_ID", "")
        if not tab or (tab == mine and not pane):
            return None
        if tab == mine:
            return Way("its pane in this tab", "select the pane of this cockpit", tab=tab, pane=pane)
        return Way(f"the tab {self.labels.get(tab) or visible(_hidden(session).name).removeprefix('tab ')}", self._back(), tab=tab, pane=pane)

    def _back(self) -> str:
        return f"select the tab {self.labels.get(os.environ.get('HERDR_TAB_ID', '')) or 'of this cockpit'}"

    def has_tab(self, session: Session) -> bool:
        if session.group is Group.STOPPED or self.live_names[(session.tool, session.name)] > 1:
            return False
        window = self._window(session) if self.hosting is not None else None
        if window is not None and not window.ended:
            return _is_of(session, window)
        way = self._herdr_way(session)
        return way is not None and bool(way.pane)

    def look(self) -> None:
        if self.hosting is not None:
            with contextlib.suppress(engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
                self._read_windows()
        if herdr.inside():
            self._read_herdr()

    def open(self, session: Session, aside: Callable[[tuple[str, ...]], int]) -> str | NoWay:
        self.look()
        way = self.way(session)
        if way is None:
            return NoWay(_hidden(session), why_not(session, tabs=self.hosting is not None))
        if self.hosting is not None and way.hosted:
            return self._host(self.hosting, session)
        try:
            if way.pane:
                herdr.focus_pane(way.pane)
            elif way.tab:
                herdr.focus(way.tab)
            elif herdr.inside():
                herdr.focus(herdr.open_tab(session.name, session.tool, *way.command))
                self.herdr_read_at = None
            else:
                code = aside(way.command)
                return f"back from {session.name}" if code == 0 else f"{' '.join(way.command)} ended with code {code}; run it in another window to see why"
        except SourceError as error:
            return NoWay(_hidden(session), f"Herdr did not go there: {error}")
        return f"opened {way.where}; to come back here, {way.back}"

    def start(self, tool: str, name: str, argv: list[str], place: Path, keyed: bool = True) -> str:
        hosting = self.hosting
        if hosting is None:
            return f"{name} did not start: this cockpit has no tabs. Run steer without --plain, with tmux 3.2 or later"
        key = started_key(tool, name) if keyed else codex_key(place) if tool == "codex" else ""
        try:
            self._read_windows()
            for handle in [handle for handle, begun in self.begun.items() if (begun.tool, begun.name) == (tool, name) and begun.failed_at and not self._holds(handle)]:
                hosting.close(handle)
                del self.begun[handle]
                self._read_windows()
            before = set(self.order)
            if tool == "codex" and not keyed:
                name = tab_name.free(name, {window.name for window in self.windows.values() if not window.ended})
            there = self.windows.get(key) if key else None
            if there is not None and there.ended and self._holds(there.handle):
                there = None
            self._bring(hosting, there, lambda: hosting.open(name, argv, {} if tool == terminal.TERMINAL else {engine.HOSTED: "1", engine.FROM_COCKPIT: "1"}, key, place))
            opened = [handle for handle in self.order if handle not in before]
            if tool != terminal.TERMINAL:
                self.begun |= {handle: Begun(tool, name, key, time.time(), self.started[key]) for handle in opened}
            if self.kept:
                for handle in opened:
                    self.kept.began(handle, tool, name, key, place, argv)
            if tool == "codex" and kept_tabs.FULL not in argv:
                with contextlib.suppress(engine.EngineError, OSError, subprocess.SubprocessError):
                    for handle in opened:
                        hosting.note(handle, codex.APPROVES_HERE)
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError) as error:
            return f"{name} did not start: {error}"
        return f"starting {name} in {HOSTED_WHERE}; to come back here, {_hosted_back()}"

    def _holds(self, handle: engine.Handle) -> bool:
        return self.kept is not None and self.kept.holds(handle)

    def _host(self, hosting: engine.Engine, session: Session) -> str | NoWay:
        name = _hidden(session).name or "this session"
        command = _command(session)
        opened = (lambda: hosting.open(engine.printable(session.name) or session.tool, list(command), {}, _key(session))) if command else None
        try:
            self._read_windows()
            if self.failed(session) and (window := self._window(session)):
                hosting.show(window.handle)
            elif not self._bring(hosting, self._window(session), opened):
                return NoWay(_hidden(session), why_not(session))
        except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError) as error:
            return f"{name} did not open: {error}"
        return f"showing {name}; to come back here, {_hosted_back()}"

    def _bring(self, hosting: engine.Engine, window: engine.Window | None, opened: Callable[[], engine.Handle] | None) -> bool:
        if window is not None and window.ended:
            hosting.close(window.handle)
            window = None
        if window is not None:
            handle = window.handle
        elif opened is not None:
            handle = opened()
        else:
            return False
        hosting.show(handle)
        self._read_windows()
        return True

    def detached(self, sessions: list[Session], read_at: float) -> list[Session]:
        found = []
        for session in sessions:
            if session.group is Group.STOPPED:
                continue
            if session.pid and seat.gone(session.pid):
                for key in (_key(session), started_key(session.tool, session.name)):
                    self.gone.pop(key, None)
                continue
            names = [_key(session), *([key] if self.live_names[(session.tool, session.name)] == 1 and (key := started_key(session.tool, session.name)) else [])]
            gone = [key for key in names if self.gone.get(key, read_at) < read_at]
            for key in gone:
                del self.gone[key]
            if gone:
                found.append(session)
        self.gone = {key: at for key, at in self.gone.items() if read_at - at < GONE_FOR}
        return found

    def _window(self, session: Session) -> engine.Window | None:
        if engine.WINDOW_ID.fullmatch(session.tab) and (there := next((window for window in self.windows.values() if window.handle == session.tab), None)):
            return there
        found = self.windows.get(_key(session))
        alone = session.group is not Group.STOPPED and self.live_names[(session.tool, session.name)] == 1
        if found is None and alone and (key := started_key(session.tool, session.name)):
            found = self.windows.get(key)
            if found is not None and found.ended and self._holds(found.handle):
                return None
        return found

    def _read_windows(self) -> list[engine.Handle]:
        if self.hosting is None:
            return []
        hosted = self.hosting.windows()
        owners = {window.key: window.handle for window in sorted(hosted, key=lambda window: not window.ended)}
        now = {window.key if not names_codex(window) and owners[window.key] == window.handle else window.handle: window for window in hosted}
        for key, window in self.windows.items():
            if not window.ended and (key not in now or now[key].ended):
                self.gone[key] = time.monotonic()
        self.gone = {key: at for key, at in self.gone.items() if key not in now or now[key].ended}
        self.order = [window.handle for window in hosted]
        self.windows = now
        return self.order


def _hosted_back() -> str:
    return f"press {keys.now().short(keys.COCKPIT)}"


def _hidden(session: Session) -> Session:
    return privacy.hide([session])[0][0]


def why_not(session: Session, tabs: bool = True) -> str:
    if session.group is Group.STOPPED:
        return ENDED_NOW
    if session.kind in (Kind.WINDOW, Kind.UNKNOWN) and _steer_it_opened(session):
        return (ITS_WINDOW if tabs else ITS_WINDOW_OR_TAB).format(typed=TYPED[session.tool])
    return WHY_NOT[session.kind]


def _steer_it_opened(session: Session) -> bool:
    try:
        if session.tool == "codex":
            return session.pid is not None and lifecycle.of_codex(session.pid) is not None
        return session.tool == "copilot" and bool(session.id) and any(
            entry["conversation"] == session.id and entry["tool"] == session.tool and entries.state(entry) == entries.RUNS for entry in entries.every()[0]
        )
    except (SourceError, OSError):
        return False


def started_key(tool: str, name: str) -> str:
    return f"{tool}:name:{name}" if NAME.fullmatch(name) else ""


def codex_key(folder: Path, name: str = "") -> str:
    return f"{CODEX_ENTRY}{hashlib.sha256(os.fsencode(folder.resolve())).hexdigest()[:12]}:{name}"


def _key(session: Session) -> str:
    if session.tool == "codex" and engine.WINDOW_ID.fullmatch(session.tab):
        return session.tab
    return f"{session.tool}:{session.attach_id or session.id}"


def names_codex(window: engine.Window) -> bool:
    return not window.key or window.key.startswith(CODEX_ENTRY)


def _tool_in(window: engine.Window) -> str:
    return window.key.partition(":")[0] if window.key else "codex"


def _process(session: Session) -> int | None:
    return session.pid or (copilot.processes().get(session.id) if session.tool == "copilot" else None)


def _is_of(session: Session, window: engine.Window) -> bool:
    exact = session.attach_id or session.id
    return bool(exact and window.key == f"{session.tool}:{exact}") or _runs_in(session, window)


def _runs_in(session: Session, window: engine.Window) -> bool:
    process = _process(session)
    try:
        return process is not None and os.getsid(process) == window.pane_pid
    except OSError:
        return False


def waiting_in_tabs(sessions: list[Session]) -> list[Session]:
    try:
        hosting = engine.TmuxEngine(engine.folder())
        if not hosting.running():
            return sessions
        opener = Opener(hosting)
        opener._read_windows()
        return opener.with_waits(sessions)
    except (engine.EngineError, OSError, subprocess.SubprocessError, ValueError):
        return sessions


def _place_of(window: engine.Window) -> str:
    try:
        return os.readlink(f"/proc/{window.pane_pid}/cwd") if window.pane_pid else ""
    except OSError:
        return ""


def _waiting(session: Session, window: engine.Window, prompt: Prompt) -> Session:
    place = session.place or _place_of(window)
    session = replace(session, tab=window.handle, tab_name=window.name, prompt=prompt, place=place, folder=session.folder or Path(place).name)
    session = copilot.with_tab_names([session])[0] if session.tool == "copilot" else session
    return session if session.group is Group.WAITING else replace(session, group=Group.WAITING, text=ASKS, wait_began_unseen=True)


def _keyboard_at(pid: int) -> bool | None:
    try:
        place = herdr.place_of(pid)
        return place is None or herdr.focused(*place)
    except (OSError, SourceError, ValueError):
        return None


def _command(session: Session) -> tuple[str, ...]:
    known = session.tool == "claude" and ATTACH_ID.fullmatch(session.attach_id)
    return ("claude", "attach", session.attach_id) if known and shutil.which("claude") else ()


def wait_for(command: tuple[str, ...]) -> int:
    ignored = signal.signal(signal.SIGTSTP, signal.SIG_DFL)
    try:
        child = subprocess.Popen(command)
    except OSError:
        return 127
    finally:
        signal.signal(signal.SIGTSTP, ignored)
    interrupted = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        _, status = os.waitpid(child.pid, os.WUNTRACED)
        if not os.WIFSTOPPED(status):
            child.returncode = os.waitstatus_to_exitcode(status)
            return child.returncode
        child.terminate()
        child.send_signal(signal.SIGCONT)
        try:
            child.wait(ENDS_WITHIN)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        return 0
    finally:
        signal.signal(signal.SIGINT, interrupted)
