import math
import time
from collections import deque
from dataclasses import dataclass

from steerly import codex_usage, copilot_usage, pace
from steerly.cockpit import BOLD, GREEN, GREY, NEEDS_LINE, OWN_TEXT, SELECTED_LINE, Line, Row, clip, heavy
from steerly.needs import visible
from steerly.session import Group, SourceError

READ_EVERY = 10.0
AWAY = 5.0
YEAR = 366 * 86400
KEPT = 50
LEAST = 3
FRESH_FOR = 600
FULL, EMPTY = "█", "░"
WARM, HOT = 60, 85
WORDS = {Group.WORKING: ("●", "started to work"), Group.UNKNOWN: ("?", "works or waits"), Group.IDLE: ("○", "is idle")}
FINISHED = ("○", "finished its turn")
WAITS = ("!", "needs you")

State = Group | str


@dataclass(frozen=True)
class Event:
    at: float
    name: str
    project: str
    state: State
    worked: bool
    took: float | None
    late: bool = False


class Feed:
    def __init__(self, now: float) -> None:
        self.opened = now
        self.updated_at: float | None = None
        self.states: dict[tuple, tuple[State, float | None]] = {}
        self.events: deque[Event] = deque(maxlen=KEPT)
        self.windows: dict[str, dict] = {}
        self.codex: dict[str, dict] | None = None
        self.copilot_reader = copilot_usage.Reader()
        self.copilot: copilot_usage.Month | None = None
        self.limit = copilot_usage.LIMIT
        self.read_at: float | None = None

    def update(self, rows: list[Row], now: float) -> None:
        late = self.updated_at is None or not 0 <= now - self.updated_at <= AWAY
        self.updated_at = now
        present = {row.key for row in rows}
        self.states = {key: value for key, value in self.states.items() if key in present}
        for row in rows:
            if row.session.group is Group.STOPPED:
                self.states.pop(row.key, None)
                continue
            state: State = "waits" if row.waits else row.session.group
            before, since = self.states.get(row.key, (None, None))
            if state == before:
                continue
            self.states[row.key] = (state, None if before is None or late else now)
            if before is not None:
                took = now - since if before is Group.WORKING and since is not None and not late else None
                self.events.append(Event(now, visible(row.session.name) or "-", visible(row.project), state, before is Group.WORKING, took, late))

    def refresh(self, now: float) -> None:
        if self.read_at is not None and 0 <= now - self.read_at < READ_EVERY:
            return
        self.read_at = now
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
        if self.codex is None:
            codex: tuple[str, Cell, Cell] = ("codex", "no source: no Codex session file was found", "")
        else:
            codex = ("codex", _window(self.codex.get("five_hour"), now, "not reported by Codex", FRESH_FOR), _window(self.codex.get("seven_day"), now, "not reported by Codex", FRESH_FOR))
        if self.copilot is None:
            copilot: tuple[str, Cell, Cell] = ("copilot", "no source: no Copilot session folder was found", "")
        else:
            month = self.copilot
            tail = f"≥{month.spent:.0f} of {self.limit:.0f} credits on this machine, resets {_day(month.resets_at)}"
            copilot = ("copilot", "", Meter(min(month.spent * 100 / self.limit, 100.0), True, month.resets_at, month.read_at, tail, f"≥{month.spent:.0f}/{self.limit:.0f} this machine"))
        return [claude, codex, copilot]

    def lines(self, room: int, columns: int, now: float) -> list[Line]:
        if room < LEAST:
            return []
        rows = _rows(self.tools(columns, now), columns, now)
        usage = [Line(""), _usage_head(columns), *rows][-min(room, len(rows) + 2) :]
        left = room - len(usage) - 3
        if left < 1:
            return usage
        told = list(self.events)[: -left - 1 : -1]
        head = heavy("LIVE", columns, GREY, BOLD, f"since {_clock(self.opened)} ")
        events = [_event(event, columns) for event in told] or [Line(clip(" nothing has changed yet", columns), GREY)]
        return [Line(""), head, *events, Line(""), *usage]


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


def _event(event: Event, columns: int) -> Line:
    symbol, word = WAITS if event.state == "waits" else FINISHED if event.state is Group.IDLE and event.worked else WORDS[event.state]
    color = {"waits": NEEDS_LINE, Group.WORKING: GREEN}.get(event.state, OWN_TEXT)
    after = f" after {_span(event.took)}" if event.took is not None else ""
    start = f" {'by ' if event.late else ''}{_clock(event.at)}  {symbol} "
    return Line(clip(f"{start}{event.name} {word}{after}  ({event.project})", columns), "", ((len(start) - 2, len(start) + len(event.name), color),) if len(start) + len(event.name) < columns else ())


def _usage_head(columns: int) -> Line:
    return heavy("USAGE", columns, GREY, BOLD)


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


def _bar(used: float, size: int) -> int:
    return min(size, max(round(used * size / 100), 1 if used > 0 else 0))


def _color(meter: Meter) -> str:
    if meter.used >= HOT:
        return NEEDS_LINE
    if meter.used >= WARM:
        return SELECTED_LINE
    return GREY if meter.floor else GREEN


def _cell(label: str, cell: Cell, size: int, short: bool = False) -> tuple[str, tuple[tuple[int, int, str], ...]]:
    if isinstance(cell, str):
        text = cell if cell.startswith("no source") else f"{label} {cell}" if cell else ""
        return text, ((0, len(text), GREY),) if text else ()
    filled = _bar(cell.used, size)
    start = len(label) + 1
    percent = f"{'≥' if cell.floor else ''}{cell.used:.0f}%"
    text = f"{label} {FULL * filled}{EMPTY * (size - filled)} {percent:>5}  {cell.short if short and cell.short else cell.tail}"
    return text, ((start, start + filled, _color(cell)), (start + filled, start + size, GREY))


def _rows(tools: list[tuple[str, Cell, Cell]], columns: int, now: float) -> list[Line]:
    size = max(5, min(24, (columns - 70) // 3))
    meters = [(cell, name) for name, *cells in tools for cell in cells if isinstance(cell, Meter)]
    closest = max(meters, key=lambda pair: (pair[0].used, -pair[0].resets_at))[1] if meters else None
    layouts = [_layout(tools, size, closest, now, short, both, aged) for short, both, aged in ((False, True, True), (False, True, False), (True, True, False), (True, False, False))]
    chosen = next((layout for layout in layouts if max(len(text) for text, _ in layout) <= columns), layouts[-1])
    return [Line(clip(text, columns), "", tuple(mark for mark in marks if mark[0] < columns)) for text, marks in chosen]


def _tightest(first: Cell, second: Cell) -> tuple[str, Cell]:
    meters = [(label, cell) for label, cell in (("5h", first), ("7d", second)) if isinstance(cell, Meter)]
    if meters:
        return max(meters, key=lambda pair: pair[1].used)
    return ("7d", second) if second else ("5h", first)


def _layout(tools: list[tuple[str, Cell, Cell]], size: int, closest: str | None, now: float, short: bool, both: bool, aged: bool) -> list[tuple[str, tuple]]:
    cells = []
    for name, first, second in tools:
        whole = isinstance(first, str) and first.startswith("no source")
        if whole:
            cells.append((name, ("", ()), _cell("", first, size, short), first, second, True))
        elif both:
            cells.append((name, _cell("5h", first, size, short), _cell("mo" if name == "copilot" else "7d", second, size, short), first, second, False))
        else:
            label, cell = _tightest(first, second)
            cells.append((name, ("", ()), _cell("mo" if name == "copilot" else label, cell, size, short), first, second, False))
    one_width = max((len(text) for _, (text, _), _, _, _, whole in cells if not whole), default=0)
    two_width = max((len(text) for _, _, (text, _), _, _, whole in cells if not whole), default=0)
    rows = []
    for name, (one, one_marks), (two, two_marks), first, second, whole in cells:
        ages = [cell.read_at for cell in (first, second) if isinstance(cell, Meter)]
        age = f"read {_span(now - min(ages))} ago" if ages and aged else ""
        head = f"{'▸' if name == closest else ' '} {name:<8} "
        gap = "   " if one_width and not whole else ""
        at = len(head) + (0 if whole else one_width) + len(gap)
        text = f"{head}{two}" if whole else f"{head}{one:<{one_width}}{gap}{two:<{two_width}}   {age}".rstrip()
        marks = ((2, 2 + len(name), BOLD),) + tuple((len(head) + a, len(head) + b, c) for a, b, c in one_marks) + tuple((at + a, at + b, c) for a, b, c in two_marks)
        if age:
            marks += ((at + two_width + 3, at + two_width + 3 + len(age), GREY),)
        rows.append((text, marks))
    return rows


def _span(seconds: float) -> str:
    minutes = max(int(seconds), 0) // 60
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 24 * 60:
        return f"{minutes // 60}h {minutes % 60:02}m"
    return f"{minutes // (24 * 60)}d {minutes // 60 % 24}h"
