import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass

from steer_it import beside, doctor, version

KEY = "c"
LABEL = "load it"
IS_NEWER = "STEER-IT {new} is installed, and this cockpit runs {runs}"
BY_HAND = "STEER-IT {new} is installed, this cockpit runs {runs}: press q, then run steer"
LOOK_EVERY = 20
ASKS_AT_MOST = 5
ANSWERS_WITHIN = 10
SAID = re.compile(r"STEER-IT ([0-9][0-9A-Za-z.+!-]{0,40})\s*")


@dataclass(frozen=True)
class Installed:
    interpreter: str
    version: str


def installed() -> Installed | None:
    interpreter = doctor.installed_interpreter()
    if interpreter is None:
        return None
    interpreter = os.path.join(os.path.realpath(os.path.dirname(interpreter)), os.path.basename(interpreter))
    try:
        said = subprocess.run([interpreter, "-P", "-m", "steer_it", "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=ANSWERS_WITHIN)
    except OSError, subprocess.SubprocessError, ValueError:
        return None
    found = SAID.fullmatch(said.stdout)
    return Installed(interpreter, found[1]) if found and said.returncode == 0 else None


def newer() -> Installed | None:
    runs, found = version.running(), None if beside.name() else installed()
    return found if runs and found and version.order(found.version) > version.order(runs) else None


def _stamp() -> tuple[str, int, int, int] | None:
    script = doctor.installed_script()
    if script is None:
        return None
    try:
        found = os.stat(script)
    except OSError:
        return None
    return os.path.realpath(script), found.st_ino, found.st_mtime_ns, found.st_size


class Notice:
    def __init__(self) -> None:
        self.new = ""
        self._seen: tuple[str, int, int, int] | None = None
        self._asked = 0
        self._looked_at: float | None = None
        self._looks: threading.Thread | None = None

    def refresh(self, every: float = LOOK_EVERY) -> None:
        if self._looks is not None and self._looks.is_alive() or self._looked_at is not None and time.monotonic() - self._looked_at < every:
            return
        self._looked_at = time.monotonic()
        if version.running() and not beside.name():
            self._looks = threading.Thread(target=self._look, daemon=True)
            self._looks.start()

    def _look(self) -> None:
        stamp = _stamp()
        if stamp != self._seen:
            self._seen, self._asked = stamp, 0
        elif self.new or self._asked >= ASKS_AT_MOST:
            return
        self._asked += 1
        found = newer() if stamp else None
        self.new = found.version if found else ""

    def sure(self) -> bool:
        if self._looks is not None and self._looks.is_alive():
            return False
        if _stamp() == self._seen:
            return True
        self._looked_at = None
        return False

    def shown(self, loads: bool) -> str:
        new = self.new
        return (IS_NEWER if loads else BY_HAND).format(new=new, runs=version.running()) if new else ""
