import time
from dataclasses import dataclass, field

from steerly.cockpit import BOLD, GREEN, GREY, NEEDS_LINE, OWN_TEXT, Line, Row, clip
from steerly.needs import visible
from steerly.session import Group

AWAY = 5.0
LONGEST = 3 * 3600
SHORTEST = 1
NAME, STATE, SCORE = 14, 13, 22
CELLS = {"waits": ("▇", NEEDS_LINE), Group.WORKING: ("█", GREEN), Group.UNKNOWN: ("▒", GREY), Group.IDLE: ("▁", GREY), "away": ("·", GREY), None: (" ", "")}
RANK = ("waits", Group.WORKING, Group.UNKNOWN, Group.IDLE, "away", None)
WORDS = {"waits": ("!", "needs you", NEEDS_LINE), Group.WORKING: ("●", "works", GREEN), Group.UNKNOWN: ("?", "works or waits", GREY), Group.IDLE: ("○", "idle", OWN_TEXT)}

State = Group | str | None


@dataclass
class Lane:
    name: str
    changes: list[tuple[float, State]] = field(default_factory=list)
    seen: float = 0.0

    def state(self) -> State:
        return self.changes[-1][1] if self.changes else None

    def at(self, start: float, end: float) -> State:
        found = [state for at, state in self.changes if start <= at < end]
        before = [state for at, state in self.changes if at < start]
        if before:
            found.append(before[-1])
        if self.seen < start:
            found.append(None)
        return min(found, key=RANK.index) if found else None

    def turns(self, now: float) -> tuple[int, float]:
        count, worked, last = 0, 0.0, None
        for (at, state), (until, _) in zip(self.changes, [*self.changes[1:], (now, None)]):
            if state is Group.WORKING:
                count, worked = count + (last is not Group.WORKING), worked + until - at
            if state != "away":
                last = state
        return count, worked


class Lanes:
    def __init__(self, now: float) -> None:
        self.opened = now
        self.lanes: dict[tuple, Lane] = {}
        self.updated_at: float | None = None

    def update(self, rows: list[Row], now: float) -> None:
        if self.updated_at is not None and not 0 <= now - self.updated_at <= AWAY:
            for lane in self.lanes.values():
                if lane.seen >= self.updated_at and lane.state() is not None:
                    lane.changes.append((self.updated_at, "away"))
        self.updated_at = now
        for row in rows:
            if row.session.group is Group.STOPPED:
                continue
            state: State = "waits" if row.waits else row.session.group
            lane = self.lanes.setdefault(row.key, Lane(visible(row.session.name) or "-"))
            if lane.state() != state:
                lane.changes.append((now, state))
            lane.seen = now

    def lines(self, room: int, columns: int, now: float) -> list[Line]:
        width = columns - NAME - STATE - SCORE - 6
        if room < 3 or width < 10:
            return []
        span = min(max(now - self.opened, SHORTEST), LONGEST)
        start = now - span
        step = span / width
        shown = sorted((lane for lane in self.lanes.values() if lane.seen >= start and lane.changes), key=lambda lane: (RANK.index(lane.state()) > 1, -max(at for at, _ in lane.changes)))
        lines = [self._lane(lane, start, step, width, now) for lane in shown[: room - 1]]
        axis = _axis(start, now, width)
        return [*lines, Line(clip(" " * (NAME + 3) + axis, columns), GREY)] if lines else [Line(clip("  nothing has changed yet", columns), GREY)]

    def _lane(self, lane: Lane, start: float, step: float, width: int, now: float) -> Line:
        cells = [lane.at(start + index * step, start + (index + 1) * step) for index in range(width)]
        head = f"  {clip(lane.name, NAME):<{NAME}} "
        marks, place = [(2, 2 + len(clip(lane.name, NAME)), BOLD)], len(head)
        for index, state in enumerate(cells):
            if index == 0 or state != cells[index - 1]:
                if CELLS[state][1]:
                    end = len(head) + index + next((offset for offset, other in enumerate(cells[index:]) if other != state), len(cells) - index)
                    marks.append((len(head) + index, end, CELLS[state][1]))
        current = lane.state() if lane.seen >= now - AWAY else None
        since = next((at for at, state in reversed(lane.changes) if state != current), None)
        symbol, word, color = WORDS.get(current, ("·", "gone", GREY))
        tail = f"{symbol} {word} {_span(now - lane.changes[-1][0])}" if current in WORDS else f"{symbol} {word}"
        count, worked = lane.turns(now)
        score = f"{count} turn{'' if count == 1 else 's'} · {_span(worked)} work" if count else "no turn yet"
        place = len(head) + width + 3
        text = f"{head}{''.join(CELLS[state][0] for state in cells)}   {tail:<{STATE}}  {score}"
        marks.append((place, place + 1, color))
        marks.append((place + STATE + 2, place + STATE + 2 + len(score), GREY))
        return Line(text, "", tuple(marks))


def _axis(start: float, now: float, width: int) -> str:
    left, right = _clock(start), _clock(now)
    middle = _clock((start + now) / 2)
    gap = width - len(left) - len(middle) - len(right)
    if gap < 4:
        return f"{left}{' ' * (width - len(left) - len(right))}{right}"
    return f"{left}{' ' * (gap // 2)}{middle}{' ' * (gap - gap // 2)}{right}"


def _clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def _span(seconds: float) -> str:
    seconds = max(int(seconds), 0)
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    return f"{minutes // 60}h {minutes % 60:02}m"
