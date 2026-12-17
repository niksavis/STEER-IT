import math
import time
from collections import deque
from dataclasses import dataclass

from steerly import codex_usage, pace
from steerly.cockpit import BOLD, GREEN, GREY, NEEDS_LINE, OWN_TEXT, SELECTED_LINE, Line, Row, clip, heavy
from steerly.needs import visible
from steerly.session import Group, SourceError

READ_EVERY = 10.0
AWAY = 5.0
YEAR = 366 * 86400
KEPT = 50
LEAST = 4
TOOLS = ("claude", "codex")
BAR = 40
FULL, EMPTY = "█", "░"
LABELS = {"five_hour": "5 hours", "seven_day": "7 days"}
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

    def lines(self, room: int, columns: int, now: float) -> list[Line]:
        claude = [_usage(f"claude {label}", self.windows.get(name), columns, now) for name, label in LABELS.items()]
        codex = [_usage(f"codex {label}", None if self.codex is None else self.codex.get(name), columns, now, self.codex is None) for name, label in LABELS.items()]
        usage = next(([_usage_head(columns), *found] for found in (claude + codex, claude) if room >= len(found) + 2), [])
        if not usage:
            return []
        left = room - len(usage) - 3
        if left < 1:
            return [Line(""), *usage]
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


def _usage(label: str, window: dict | None, columns: int, now: float, no_source: bool = False) -> Line:
    if no_source:
        return Line(clip(f" {label:<15}no source: no Codex session file was found", columns), GREY)
    if window is None and label.startswith("codex"):
        return Line(clip(f" {label:<15}not reported by Codex", columns), GREY)
    if window is None:
        return Line(clip(f" {label:<15}unknown: no reading of the last {pace.FRESH_S // 60} minutes", columns), GREY)
    if now >= window["resets_at"]:
        return Line(clip(f" {label:<15}unknown: the window was reset at {_clock(window['resets_at'])}", columns), GREY)
    used = min(max(float(window["used_percentage"]), 0.0), 100.0)
    size = min(BAR, max(columns // 4, 5))
    filled = round(used * size / 100)
    start = f" {label:<15}"
    text = f"{start}{FULL * filled}{EMPTY * (size - filled)} {used:3.0f}%  resets in {_span(window['resets_at'] - now)}, read {_span(now - window['read_at'])} ago"
    color = NEEDS_LINE if used >= HOT else SELECTED_LINE if used >= WARM else GREEN
    return Line(clip(text, columns), "", ((len(start), len(start) + size, color),))


def _span(seconds: float) -> str:
    minutes = max(int(seconds), 0) // 60
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 24 * 60:
        return f"{minutes // 60}h {minutes % 60:02}m"
    return f"{minutes // (24 * 60)}d {minutes // 60 % 24}h"
