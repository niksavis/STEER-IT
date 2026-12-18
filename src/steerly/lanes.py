import time
from bisect import bisect_left
from dataclasses import dataclass, field

from steerly.cockpit import BOLD, GREEN, GREY, NEEDS_LINE, OWN_TEXT, Line, Row, clip, width_of
from steerly.needs import visible
from steerly.session import Group

AWAY = 5.0
LONGEST = 3 * 3600
SHORTEST = 1
NAME, STATE, SCORE = 14, 24, 24
LEAST_CELLS = 10
STEPS = (10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)
CELLS = {"waits": ("▆", NEEDS_LINE), Group.WORKING: ("▆", GREEN), Group.UNKNOWN: ("▄", GREY), Group.IDLE: ("▁", GREY), "away": ("·", GREY), None: (" ", "")}
RANK = ("waits", Group.WORKING, Group.UNKNOWN, Group.IDLE, "away", None)
WORDS = {"waits": ("!", "needs you", NEEDS_LINE), Group.WORKING: ("●", "works", GREEN), Group.UNKNOWN: ("?", "works or waits", GREY), Group.IDLE: ("○", "idle", OWN_TEXT)}

State = Group | str | None


@dataclass
class Lane:
    name: str
    changes: list[tuple[float, State]] = field(default_factory=list)
    times: list[float] = field(default_factory=list)
    seen: float = 0.0

    def state(self) -> State:
        return self.changes[-1][1] if self.changes else None

    def change(self, at: float, state: State) -> None:
        at = max(at, self.times[-1]) if self.times else at
        if self.state() != state:
            self.changes.append((at, state))
            self.times.append(at)

    def at(self, start: float, end: float) -> State:
        first, last = bisect_left(self.times, start), bisect_left(self.times, end)
        found = [state for _, state in self.changes[first:last]]
        if first:
            found.append(self.changes[first - 1][1])
        return min(found, key=RANK.index) if found else None

    def turns(self, now: float) -> tuple[int, float]:
        count, worked, inside = 0, 0.0, False
        for (at, state), (until, _) in zip(self.changes, [*self.changes[1:], (now, None)]):
            if state is Group.WORKING:
                count, worked, inside = count + (not inside), worked + until - at, True
            elif state not in ("waits", "away"):
                inside = False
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
                    lane.change(self.updated_at, "away")
        self.updated_at = now
        present = set()
        for row in rows:
            if row.session.group is Group.STOPPED:
                continue
            present.add(row.key)
            lane = self.lanes.setdefault(row.key, Lane(visible(row.session.name) or "-"))
            lane.change(now, "waits" if row.waits else row.session.group)
            lane.seen = now
        for key, lane in self.lanes.items():
            if key not in present:
                lane.change(now, None)

    def lines(self, room: int, columns: int, now: float) -> list[Line]:
        parts = next(((state, score) for state, score in ((True, True), (True, False), (False, False)) if columns - NAME - 3 - (STATE + 5) * state - SCORE * score >= LEAST_CELLS), None)
        if room < 3 or parts is None:
            return []
        width = columns - NAME - 3 - (STATE + 5) * parts[0] - SCORE * parts[1]
        span = min(max(now - self.opened, SHORTEST), LONGEST)
        step = next((one for one in STEPS if one * (width - 1) >= span), STEPS[-1])
        start = (now // step + 1) * step - step * width
        shown = sorted((lane for lane in self.lanes.values() if lane.seen >= start and lane.changes), key=lambda lane: (RANK.index(lane.state()) > 1, -max(at for at, _ in lane.changes)))
        lines = [Line(clip(line.text, columns), "", tuple(mark for mark in line.marks if mark[0] < columns)) for line in (self._lane(lane, start, step, width, now, *parts) for lane in shown[: room - 1])]
        axis = _axis(start, now, width)
        return [*lines, Line(clip(" " * (NAME + 3) + axis, columns), GREY)] if lines else [Line(clip("  nothing has changed yet", columns), GREY)]

    def _lane(self, lane: Lane, start: float, step: float, width: int, now: float, with_state: bool, with_score: bool) -> Line:
        cells = [lane.at(start + index * step, start + (index + 1) * step) for index in range(width)]
        name = clip(lane.name, NAME)
        head = f"  {name}{' ' * (NAME - width_of(name))} "
        marks = [(2, 2 + len(name), BOLD)]
        for index, state in enumerate(cells):
            if index == 0 or state != cells[index - 1]:
                if CELLS[state][1]:
                    end = len(head) + index + next((offset for offset, other in enumerate(cells[index:]) if other != state), len(cells) - index)
                    marks.append((len(head) + index, end, CELLS[state][1]))
        current = lane.state()
        symbol, word, color = WORDS.get(current, ("·", "gone", GREY))
        tail = f"{symbol} {word} {_age(now - lane.changes[-1][0])}" if current in WORDS else f"{symbol} {word}"
        count, worked = lane.turns(now)
        score = f"{count} turn{'' if count == 1 else 's'} · {_age(worked)} work" if count else "no turn yet"
        place = len(head) + width + 3
        text = f"{head}{''.join(CELLS[state][0] for state in cells)}"
        if with_state:
            text += f"   {tail:<{STATE}}  "
            marks.append((place, place + 1, color))
        if with_score:
            text += score
            marks.append((place + STATE + 2, place + STATE + 2 + len(score), GREY))
        return Line(text.rstrip(), "", tuple(marks))


def _axis(start: float, now: float, width: int) -> str:
    left, right = _clock(start), _clock(now)
    middle = _clock((start + now) / 2)
    gap = width - len(left) - len(middle) - len(right)
    if width - len(left) - len(right) < 1:
        return right.rjust(width)[:width]
    if gap < 4:
        return f"{left}{' ' * (width - len(left) - len(right))}{right}"
    return f"{left}{' ' * (gap // 2)}{middle}{' ' * (gap - gap // 2)}{right}"


def _clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def _age(seconds: float) -> str:
    return _span(seconds) if seconds >= 60 else "0m"


def _span(seconds: float) -> str:
    seconds = max(int(seconds), 0)
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    return f"{minutes // 60}h {minutes % 60:02}m"
