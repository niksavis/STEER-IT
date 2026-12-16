import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

from steerly import herdr
from steerly.session import Session, SourceError

READ_EVERY = 5.0
ENDS_WITHIN = 2.0
ATTACH_ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,63}")
ELSEWHERE = "runs in the window where it was started; go to that window"


@dataclass(frozen=True)
class Way:
    where: str = ""
    back: str = ""
    tab: str = ""
    command: tuple[str, ...] = ()


class Opener:
    def __init__(self) -> None:
        self.read_at: float | None = None
        self.tabs: dict[str, str] = {}
        self.labels: dict[str, str] = {}
        self.named: dict[tuple[str, str], str] = {}

    def refresh(self) -> None:
        if not herdr.inside() or (self.read_at is not None and time.monotonic() - self.read_at < READ_EVERY):
            return
        self.read_at = time.monotonic()
        try:
            self.tabs, self.labels = herdr.session_tabs(), herdr.tab_labels()
        except SourceError:
            self.tabs, self.labels = {}, {}
        owned = set(self.tabs.values())
        self.named = {(tool, name): tab for tab, name, tool in herdr.saved_tabs() if self.labels.get(tab) == name and tab not in owned}

    def way(self, session: Session) -> Way | None:
        command = _command(session)
        if not herdr.inside():
            return Way("this window", "press Ctrl+Z", command=command) if command else None
        mine = os.environ.get("HERDR_TAB_ID", "")
        back = f"select the tab {self.labels.get(mine) or 'of this cockpit'}"
        tab = (self.tabs.get(session.id) if session.id else None) or session.tab or self.named.get((session.tool, session.name))
        if tab and tab != mine:
            return Way(f"the tab {self.labels.get(tab) or session.name}", back, tab=tab)
        return Way("a new tab", back, command=command) if command and not tab else None

    def open(self, session: Session, aside: Callable[[tuple[str, ...]], int]) -> str:
        way = self.way(session)
        if way is None:
            return f"{session.name or 'this session'} {ELSEWHERE}"
        try:
            if way.tab:
                herdr.focus(way.tab)
            elif herdr.inside():
                herdr.focus(herdr.open_tab(session.name, session.tool, *way.command))
                self.read_at = None
            else:
                code = aside(way.command)
                return f"back from {session.name}" if code == 0 else f"{' '.join(way.command)} ended with code {code}; run it in another window to see why"
        except SourceError as error:
            return f"{session.name} did not open: {error}"
        return f"opened {way.where}; to come back here, {way.back}"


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
