import subprocess
import sys
import tempfile
from pathlib import Path

from steer_it import clean, clean_log, clean_saved, consent
from steer_it.clean_judge import shown_size
from steer_it.kept_tabs import PROGRAM
from steer_it.progress import midnight
from steer_it.session import visible

EVERY = 600
FIRST_AFTER = 60
SETTING = "clean"
QUIET = (clean_saved.BUSY, clean.NOWHERE, clean.ONLY_A_PERSON)


def switched_on() -> bool:
    try:
        found = consent.found(SETTING)
    except (OSError, ValueError):
        return False
    return found is None or (isinstance(found, dict) and found.get("auto", True) is True)


class Cleaner:
    def __init__(self, now: float) -> None:
        self.next_at = now + FIRST_AFTER
        self.running: subprocess.Popen | None = None
        self.failed = ""
        self.root: Path | None = None
        self.stamp: int | None = None
        self.log = clean_log.Log()

    def refresh(self, now: float) -> None:
        if self.running is not None:
            if self.running.poll() is None:
                return
            self._ended()
        if now < self.next_at:
            return
        self.next_at = now + EVERY
        if switched_on():
            self._start()

    def line(self, now: float) -> str:
        if self.failed:
            return f"The clean-up did not run: {self.failed}"
        if self.root is None:
            return ""
        self._read()
        if not self.log.ran_at:
            return ""
        asks = f", {self.log.asks} wait for your decision: steer clean --dry-run" if self.log.asks else ""
        unread = f" It could not check {len(self.log.problems)} of the repositories." if self.log.problems else ""
        return f"Cleaned up today: {shown_size(self.log.freed(midnight(now)))}. Side products use {shown_size(self.log.held)} now{asks}.{unread}"

    def _start(self) -> None:
        said = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
        try:
            self.root = clean.root(Path.cwd())
            self.running = subprocess.Popen([sys.executable, *PROGRAM, "clean"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=said, start_new_session=True)
            self.said = said
        except Exception as error:
            self.root = None
            said.close()
            self.failed = "" if str(error) in QUIET else visible(str(error))

    def _ended(self) -> None:
        code = self.running.returncode
        self.running = None
        with self.said as said:
            said.seek(0)
            lines = said.read().splitlines()
        why = lines[0].removeprefix("steer: ") if lines else f"it ended with code {code}"
        self.failed = "" if code == 0 or why in QUIET else visible(why)

    def _read(self) -> None:
        try:
            stamp = clean_log.path(self.root).stat().st_mtime_ns
        except OSError:
            stamp = None
        if stamp != self.stamp:
            self.stamp, self.log = stamp, clean_log.read(self.root)
