import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

from steerly import herdr
from steerly.session import Group, Session, SourceError

READ_EVERY = 5.0
RESUME = re.compile(r"claude attach ([0-9A-Za-z-]{1,64})")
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

    def refresh(self) -> None:
        if not herdr.inside() or (self.read_at is not None and time.monotonic() - self.read_at < READ_EVERY):
            return
        self.read_at = time.monotonic()
        try:
            self.tabs, self.labels = herdr.session_tabs(), herdr.tab_labels()
        except SourceError:
            self.tabs, self.labels = {}, {}

    def way(self, session: Session) -> Way | None:
        command = _command(session)
        if not herdr.inside():
            return Way("this window", "press Ctrl+Z", command=command) if command else None
        mine = os.environ.get("HERDR_TAB_ID", "")
        back = f"select the tab {self.labels.get(mine) or 'of this cockpit'}"
        tab = (self.tabs.get(session.id) if session.id else None) or session.tab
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
    if session.tool != "claude":
        return ()
    if session.group is Group.STOPPED:
        found = RESUME.fullmatch(session.resume_with)
        return ("claude", "attach", found[1]) if found and shutil.which("claude") else ()
    return ("steerly", "attach", "--tool", "claude", "--", session.name) if session.background and shutil.which("steerly") else ()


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
        child.wait()
        return 0
    finally:
        signal.signal(signal.SIGINT, interrupted)
