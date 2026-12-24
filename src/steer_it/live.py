import math
import time
from contextlib import suppress
from dataclasses import dataclass

from steer_it import codex_usage, consent, copilot_usage, lanes, pace
from steer_it.cockpit import Row
from steer_it.session import SourceError, state_folder

READ_EVERY = 10.0
NOT_READ = "off: STEER-IT reads no {tool} session file. To show it: steer activity on"
YEAR = 366 * 86400
FRESH_FOR = 600
WARM, HOT = 60, 85
HIDDEN, LISTED = "usage-hidden", "changes-shown"
DETAILED, BOARD = "board-details", "board-first"


def usage_shown() -> bool:
    return not (state_folder() / HIDDEN).exists()


def changes_shown() -> bool:
    return (state_folder() / LISTED).exists()


def details_shown() -> bool:
    return (state_folder() / DETAILED).exists()


def board_shown() -> bool:
    return (state_folder() / BOARD).exists()


def keep(usage: bool | None = None, changes: bool | None = None, details: bool | None = None, board: bool | None = None) -> None:
    for name, there in ((HIDDEN, None if usage is None else not usage), (LISTED, changes), (DETAILED, details), (BOARD, board)):
        if there is None:
            continue
        place = state_folder() / name
        with suppress(OSError):
            if there:
                place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                place.touch(mode=0o600)
            else:
                place.unlink(missing_ok=True)


class Feed:
    def __init__(self, now: float) -> None:
        self.lanes = lanes.Lanes(now)
        self.windows: dict[str, dict] = {}
        self.codex: dict[str, dict] | None = None
        self.copilot_reader = copilot_usage.Reader()
        self.copilot: copilot_usage.Month | None = None
        self.limit = copilot_usage.LIMIT
        self.read_at: float | None = None
        self.reading: bool | None = None

    def update(self, rows: list[Row], now: float, hidden: list[Row] | None = None) -> None:
        self.lanes.update(rows, now, hidden)

    def refresh(self, now: float) -> None:
        reading = consent.read_sessions()
        if reading == self.reading and self.read_at is not None and 0 <= now - self.read_at < READ_EVERY:
            return
        self.read_at, self.reading = now, reading
        try:
            found = pace.windows(int(now))
        except (SourceError, OSError, ValueError, OverflowError, RecursionError, TypeError, KeyError):
            found = {}
        self.windows = {name: window for name, window in found.items() if _plausible(window, now)}
        try:
            codex = codex_usage.windows()
        except (OSError, ValueError, RecursionError, TypeError, OverflowError, KeyError, AttributeError):
            codex = None
        self.codex = None if codex is None else {name: window for name, window in codex.items() if _plausible(window, now)}
        try:
            self.copilot = self.copilot_reader.month(now)
        except (OSError, ValueError, RecursionError, TypeError, OverflowError, KeyError, AttributeError):
            self.copilot = None
        try:
            self.limit = copilot_usage.limit(pace.settings())
        except (SourceError, OSError, ValueError):
            self.limit = copilot_usage.LIMIT

    def tools(self, columns: int, now: float) -> list[tuple[str, Cell, Cell]]:
        fresh = f"unknown: no reading of the last {pace.FRESH_S // 60} minutes"
        claude = ("claude", _window(self.windows.get("five_hour"), now, fresh, None), _window(self.windows.get("seven_day"), now, fresh, None))
        if self.reading is False:
            codex: tuple[str, Cell, Cell] = ("codex", NOT_READ.format(tool="Codex"), "")
        elif self.codex is None:
            codex = ("codex", "no source: no Codex session file was found", "")
        else:
            codex = ("codex", _window(self.codex.get("five_hour"), now, "not reported by Codex", FRESH_FOR), _window(self.codex.get("seven_day"), now, "not reported by Codex", FRESH_FOR))
        if self.reading is False:
            copilot: tuple[str, Cell, Cell] = ("copilot", NOT_READ.format(tool="Copilot"), "")
        elif self.copilot is None:
            copilot = ("copilot", "no source: no Copilot session folder was found", "")
        else:
            month = self.copilot
            tail = f"≥{month.spent:.0f} of {self.limit:.0f} credits on this machine, resets {_day(month.resets_at)}"
            copilot = ("copilot", "", Meter(min(month.spent * 100 / self.limit, 100.0), True, month.resets_at, month.read_at, tail, f"≥{month.spent:.0f}/{self.limit:.0f} this machine"))
        return [claude, codex, copilot]


def _plausible(window: object, now: float) -> bool:
    if not isinstance(window, dict):
        return False
    values = [window.get(key) for key in ("used_percentage", "resets_at", "read_at")]
    if not all(isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value) for value in values):
        return False
    return all(abs(float(value) - now) <= YEAR for value in values[1:])


def _day(at: float) -> str:
    return time.strftime("%b %d", time.localtime(at)).replace(" 0", " ")


def _clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


@dataclass(frozen=True)
class Meter:
    used: float
    floor: bool
    resets_at: float
    read_at: float
    tail: str
    short: str = ""


Cell = Meter | str


def _window(window: dict | None, now: float, missing: str, floor_after: float | None) -> Cell:
    if window is None:
        return missing
    if now >= window["resets_at"]:
        return f"unknown: reset at {_clock(window['resets_at'])}"
    used = min(max(float(window["used_percentage"]), 0.0), 100.0)
    floor = floor_after is not None and now - float(window["read_at"]) > floor_after
    return Meter(used, floor, float(window["resets_at"]), float(window["read_at"]), f"in {_span(window['resets_at'] - now)}")


def _span(seconds: float) -> str:
    minutes = max(int(seconds), 0) // 60
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 24 * 60:
        return f"{minutes // 60}h {minutes % 60:02}m"
    return f"{minutes // (24 * 60)}d {minutes // 60 % 24}h"
