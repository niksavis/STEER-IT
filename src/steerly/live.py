import time
from collections import deque
from dataclasses import dataclass

from steerly import pace
from steerly.cockpit import BOLD, GREEN, GREY, NEEDS_LINE, OWN_TEXT, SELECTED_LINE, Line, Row, clip, heavy
from steerly.needs import visible
from steerly.session import Group, SourceError

READ_EVERY = 10.0
KEPT = 50
USAGE_LINES = 3
LEAST = USAGE_LINES + 1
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


class Feed:
    def __init__(self, now: float) -> None:
        self.opened = now
        self.started = False
        self.states: dict[tuple, tuple[State, float | None]] = {}
        self.events: deque[Event] = deque(maxlen=KEPT)
        self.windows: dict[str, dict] = {}
        self.read_at: float | None = None

    def update(self, rows: list[Row], now: float) -> None:
        first, self.started = not self.started, True
        for row in rows:
            if row.session.group is Group.STOPPED:
                continue
            state: State = "waits" if row.waits else row.session.group
            before, since = self.states.get(row.key, (None, None))
            if state == before:
                continue
            if not first:
                took = now - since if before is Group.WORKING and since is not None else None
                self.events.append(Event(now, visible(row.session.name) or "-", visible(row.project), state, before is Group.WORKING, took))
            self.states[row.key] = (state, None if first else now)

    def refresh(self, now: float) -> None:
        if self.read_at is not None and 0 <= now - self.read_at < READ_EVERY:
            return
        self.read_at = now
        try:
            self.windows = pace.windows(int(now))
        except (SourceError, OSError, ValueError, OverflowError):
            self.windows = {}

    def lines(self, room: int, columns: int, now: float) -> list[Line]:
        if room < LEAST:
            return []
        usage = [_usage_head(self.windows, columns, now), *(_usage(label, self.windows.get(name), columns, now) for name, label in LABELS.items())]
        left = room - len(usage) - 3
        if left < 1:
            return [Line(""), *usage]
        told = list(self.events)[: -left - 1 : -1]
        head = heavy("LIVE", columns, GREY, BOLD, f"since {_clock(self.opened)} ")
        events = [_event(event, columns) for event in told] or [Line(clip(" nothing has changed yet", columns), GREY)]
        return [Line(""), head, *events, Line(""), *usage]


def _clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def _event(event: Event, columns: int) -> Line:
    symbol, word = WAITS if event.state == "waits" else FINISHED if event.state is Group.IDLE and event.worked else WORDS[event.state]
    color = {"waits": NEEDS_LINE, Group.WORKING: GREEN}.get(event.state, OWN_TEXT)
    after = f" after {_span(event.took)}" if event.took is not None else ""
    start = f" {_clock(event.at)}  {symbol} "
    return Line(clip(f"{start}{event.name} {word}{after}  ({event.project})", columns), "", ((len(start) - 2, len(start) + len(event.name), color),) if len(start) + len(event.name) < columns else ())


def _usage_head(windows: dict[str, dict], columns: int, now: float) -> Line:
    read = max((float(window["read_at"]) for window in windows.values()), default=None)
    return heavy("USAGE", columns, GREY, BOLD, f"read {_span(now - read)} ago " if read is not None else "")


def _usage(label: str, window: dict | None, columns: int, now: float) -> Line:
    if window is None:
        return Line(clip(f" {label}  unknown: no reading of the last {pace.FRESH_S // 60} minutes", columns), GREY)
    if now >= window["resets_at"]:
        return Line(clip(f" {label}  unknown: the window was reset at {_clock(window['resets_at'])}", columns), GREY)
    used = min(max(float(window["used_percentage"]), 0.0), 100.0)
    size = min(BAR, max(columns // 4, 5))
    filled = round(used * size / 100)
    start = f" {label:<8}"
    text = f"{start}{FULL * filled}{EMPTY * (size - filled)} {used:3.0f}%  resets in {_span(window['resets_at'] - now)}"
    color = NEEDS_LINE if used >= HOT else SELECTED_LINE if used >= WARM else GREEN
    return Line(clip(text, columns), "", ((len(start), len(start) + size, color),))


def _span(seconds: float) -> str:
    minutes = max(int(seconds), 0) // 60
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 24 * 60:
        return f"{minutes // 60}h {minutes % 60:02}m"
    return f"{minutes // (24 * 60)}d {minutes // 60 % 24}h"
