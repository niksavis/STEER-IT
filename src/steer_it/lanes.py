import contextlib
import json
import math
import os
import stat
import tempfile
import time
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from itertools import groupby
from pathlib import Path

from steer_it.cockpit import BOLD, GREEN, GREY, KEY, NEEDS_LINE, OWN_TEXT, Line, Row, clip, width_of
from steer_it.needs import visible
from steer_it.privacy import CODEX_OR_COPILOT_TOOLS
from steer_it.session import Group, state_folder

AWAY = 5.0
LONGEST = 3 * 3600
SHORTEST = 1
LABEL = 5
APART = LABEL + 3
NAME, STATE, SCORE = 14, 24, 24
LEAST_CELLS = 10
SAVE_EVERY = 60
HISTORY = "strips.json"
MOST_BYTES = 1 << 20
STEPS = (6, 10, 12, 15, 20, 30, 40, 50, 60, 75, 90, 120, 150, 180, 225, 300, 360, 450, 600, 720, 900, 1200, 1800)
ROUND = (60, 120, 300, 600, 900, 1800, 3600, 7200, 10800)
FAINT, GRID = "38;5;238", ("┊", "38;5;242")
CELLS = {"waits": ("▆", NEEDS_LINE), Group.WORKING: ("▆", GREEN), Group.UNKNOWN: ("▄", GREY), Group.IDLE: ("▁", GREY), "away": ("·", GREY), None: ("┈", FAINT)}
RANK = ("waits", Group.WORKING, Group.UNKNOWN, Group.IDLE, "away", None)
BEHIND_GRID = (Group.IDLE, "away", None)
WORDS = {"waits": ("!", "needs you", NEEDS_LINE), Group.WORKING: ("●", "works", GREEN), Group.UNKNOWN: ("?", "works or waits", GREY), Group.IDLE: ("○", "idle", OWN_TEXT)}

State = Group | str | None


@dataclass
class Lane:
    name: str
    changes: list[tuple[float, State]] = field(default_factory=list)
    times: list[float] = field(default_factory=list)
    seen: float = 0.0
    hidden: bool = False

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
        self.saved_at: float | None = None
        self.with_ended = False

    def ended(self, now: float) -> int:
        return len(self._drawn(now)[1])

    def _drawn(self, now: float) -> tuple[list[Lane], list[Lane]]:
        known = [lane for lane in self.lanes.values() if not lane.hidden and lane.changes and lane.seen >= now - LONGEST]
        live = [lane for lane in known if lane.state() is not None]
        live.sort(key=lambda lane: (RANK.index(lane.state()) > 1, -lane.changes[-1][0]))
        return live, sorted((lane for lane in known if lane.state() is None), key=lambda lane: -lane.seen)

    def restore(self, path: Path, now: float) -> None:
        try:
            saved_at, found = _parse(json.loads(_read(path)), now)
        except (OSError, ValueError, TypeError, OverflowError, RecursionError):
            return
        self.lanes = {key: lane for key, lane in found.items() if lane.changes}
        self.updated_at = saved_at if self.lanes else None
        self.opened = min([self.opened, *(lane.changes[0][0] for lane in self.lanes.values())])

    def keep(self, path: Path, now: float) -> None:
        if self.saved_at is None or not 0 <= now - self.saved_at < SAVE_EVERY:
            self.save(path, now)

    def save(self, path: Path, now: float) -> None:
        self.saved_at = now
        text = self._fitted(now)
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _sweep(path.parent)
            if text is None:
                return
            handle, name = tempfile.mkstemp(dir=path.parent, prefix=".strips-", suffix=".part")
        except OSError:
            return
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(text)
            os.replace(name, path)
        except OSError:
            return
        finally:
            Path(name).unlink(missing_ok=True)

    def _fitted(self, now: float) -> str | None:
        floor = now - LONGEST
        text = self._text(floor, now)
        if len(text) <= MOST_BYTES:
            return text
        cuts = [*sorted({at for lane in self.lanes.values() for at in lane.times if floor < at < now}), now]
        low, high = 0, len(cuts) - 1
        if len(self._text(cuts[high], now)) > MOST_BYTES:
            return None
        while low < high:
            middle = (low + high) // 2
            if len(self._text(cuts[middle], now)) <= MOST_BYTES:
                high = middle
            else:
                low = middle + 1
        return self._text(cuts[low], now)

    def _text(self, cutoff: float, now: float) -> str:
        kept = [{"key": list(key), **({"hidden": True} if lane.hidden else {}), "name": "" if key[0] in CODEX_OR_COPILOT_TOOLS else lane.name, "seen": round(lane.seen, 1), "changes": [[round(at, 1), _word(state)] for at, state in _since(lane, cutoff)]} for key, lane in self.lanes.items() if lane.seen >= cutoff and lane.changes and _kept(key)]
        return json.dumps({"at": round(self.updated_at if self.updated_at is not None else now, 1), "lanes": kept})

    def update(self, rows: list[Row], now: float, hidden: list[Row] | None = None) -> None:
        if self.updated_at is not None and not 0 <= now - self.updated_at <= AWAY:
            for lane in self.lanes.values():
                if lane.seen >= self.updated_at and lane.state() is not None:
                    lane.change(self.updated_at, "away")
        self.updated_at = now
        present = set()
        folded = {row.key for row in hidden or []}
        for row in [*rows, *(hidden or [])]:
            if row.session.group is Group.STOPPED:
                continue
            present.add(row.key)
            lane = self.lanes.setdefault(row.key, Lane(""))
            lane.hidden = row.key in folded
            lane.name = row.name or "-"
            lane.change(now, "waits" if row.waits else row.session.group)
            lane.seen = now
        for key, lane in self.lanes.items():
            if key not in present:
                lane.change(now, None)

    def lines(self, room: int, columns: int, now: float) -> list[Line]:
        parts = next(((state, score) for state, score in ((True, True), (True, False), (False, False)) if columns - NAME - 3 - (STATE + 5) * state - SCORE * score >= LEAST_CELLS), None)
        if room < 3 or parts is None:
            return []
        live, ended = self._drawn(now)
        fold = [] if not ended or self.with_ended else [_folded(len(ended), columns)]
        space = room - 1 - len(fold)
        if self.with_ended and len(live) + len(ended) > space:
            space -= 1
            kept = min(len(ended), max((space + 1) // 2, space - len(live)))
            left = len(live) + len(ended) - space
            live, ended = live[: space - kept], ended[:kept]
            fold = [Line(clip(f"  … {left} more do not fit in this window", columns), GREY)]
        drawn = (live + (ended if self.with_ended else []))[:space]
        if not drawn:
            return fold or [Line(clip("  nothing has changed yet", columns), GREY)]
        width = columns - NAME - 3 - (STATE + 5) * parts[0] - SCORE * parts[1]
        first = min(lane.changes[0][0] for lane in drawn)
        span = min(max(now - first, SHORTEST), LONGEST)
        step = next((one for one in STEPS if one * (width - 1) >= span), STEPS[-1])
        start = (now // step + 1) * step - step * width
        grid = _grid(start, step, width, columns)
        lines = [Line(clip(line.text, columns), "", tuple(mark for mark in line.marks if mark[0] < columns)) for line in (self._lane(lane, start, step, width, now, grid, *parts) for lane in drawn)]
        return [*lines, Line(_axis(grid), GREY), *fold]

    def _lane(self, lane: Lane, start: float, step: float, width: int, now: float, grid: dict[int, str], with_state: bool, with_score: bool) -> Line:
        cells = [lane.at(start + index * step, start + (index + 1) * step) for index in range(width)]
        current = lane.state()
        over = current is None
        name = clip(lane.name, NAME)
        head = f"  {name}{' ' * (NAME - width_of(name))} "
        drawn = [GRID if index in grid and state in BEHIND_GRID else CELLS[state] for index, state in enumerate(cells)]
        marks = [(2, 2 + len(name), GREY if over else BOLD)]
        place = len(head)
        for color, group in groupby(color for _, color in drawn):
            end = place + len(list(group))
            marks.append((place, end, GREY if over and color not in (FAINT, GRID[1]) else color))
            place = end
        symbol, word, color = WORDS.get(current, ("×", f"ended {_clock(lane.seen)}", GREY) if over else ("·", "away", GREY))
        tail = f"{symbol} {word} {_age(now - lane.changes[-1][0])}" if current in WORDS else f"{symbol} {word}"
        count, worked = lane.turns(now)
        score = f"{count} turn{'' if count == 1 else 's'} · {_age(worked)} work" if count else "no turn yet"
        place = len(head) + width + 3
        text = f"{head}{''.join(glyph for glyph, _ in drawn)}"
        if with_state:
            text += f"   {tail:<{STATE}}  "
            marks.append((place, place + (len(tail) if over else 1), color))
        if with_score:
            text += score
            marks.append((place + STATE + 2, place + STATE + 2 + len(score), GREY))
        return Line(text.rstrip(), "", tuple(marks))


def _folded(count: int, columns: int) -> Line:
    text = clip(f"  × {count} ended, [l] shows them", columns)
    return Line(text, GREY, tuple((found.start(), found.end(), BOLD) for found in KEY.finditer(text)))


def _grid(start: float, step: float, width: int, columns: int) -> dict[int, str]:
    fitting = [one for one in ROUND if one % step == 0]
    wide = next((one for one in fitting if one // step >= APART), fitting[-1])
    grid = _marks(start, step, width, columns, wide)
    for gap in reversed(fitting[: fitting.index(wide)]):
        if grid:
            break
        grid = dict(list(_marks(start, step, width, columns, gap).items())[-1:])
    return grid


def _marks(start: float, step: float, width: int, columns: int, gap: int) -> dict[int, str]:
    offset = time.localtime(start).tm_gmtoff
    at = math.ceil((start + offset) / gap) * gap - offset
    grid = {}
    while (place := int((at - start) // step)) < width:
        if NAME + 3 + place + LABEL // 2 < columns:
            grid[place] = _clock(at)
        at += gap
    return grid


def _axis(grid: dict[int, str]) -> str:
    text = ""
    for place, label in grid.items():
        text = text.ljust(NAME + 3 + place - LABEL // 2) + label
    return text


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


def history() -> Path:
    return state_folder() / HISTORY


def _sweep(folder: Path) -> None:
    for part in folder.glob(".strips-*.part"):
        with contextlib.suppress(OSError):
            if time.time() - part.lstat().st_mtime > SAVE_EVERY:
                part.unlink()


def _kept(key: tuple) -> bool:
    return key[2] == "" and not any("/" in str(part) for part in key)


def _read(path: Path) -> bytes:
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(handle, "rb") as file:
        about = os.fstat(file.fileno())
        if not stat.S_ISREG(about.st_mode) or about.st_size > MOST_BYTES:
            raise ValueError("the strip history is no small regular file")
        data = file.read(MOST_BYTES + 1)
    if len(data) > MOST_BYTES:
        raise ValueError("the strip history is too large")
    return data


def _since(lane: Lane, cutoff: float) -> list[tuple[float, State]]:
    first = bisect_right(lane.times, cutoff)
    return ([(cutoff, lane.changes[first - 1][1])] if first else []) + lane.changes[first:]


def _word(state: State) -> str | None:
    return state.name if isinstance(state, Group) else state


def _state(word: object) -> State:
    for state in RANK:
        if _word(state) == word:
            return state
    raise ValueError(f"{word!r} is no lane state")


def _time(value: object, now: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"{value!r} is no time")
    return min(float(value), now)


def _parse(found: object, now: float) -> tuple[float, dict[tuple, Lane]]:
    if not isinstance(found, dict) or not isinstance(found.get("lanes"), list):
        raise TypeError("the strip history has no lanes")
    saved_at, cutoff, lanes = _time(found.get("at"), now), now - LONGEST, {}
    for item in found["lanes"]:
        key = item.get("key") if isinstance(item, dict) else None
        if not (isinstance(key, list) and len(key) == 4 and all(isinstance(part, str) for part in key[:3]) and type(key[3]) is int):
            raise TypeError("a lane of the strip history has no key")
        if not isinstance(item.get("name"), str) or not isinstance(item.get("changes"), list):
            raise TypeError("a lane of the strip history has no name or changes")
        lane = Lane(key[0] if key[0] in CODEX_OR_COPILOT_TOOLS else visible(item["name"]) or "-", seen=_time(item.get("seen"), now))
        lane.hidden = key[0] == "codex" and item.get("hidden") is True
        for change in item["changes"]:
            if not (isinstance(change, list) and len(change) == 2):
                raise TypeError("a change of the strip history is no pair")
            at = _time(change[0], now)
            if lane.times and at < lane.times[-1]:
                raise ValueError("the changes of the strip history are out of order")
            lane.changes.append((at, _state(change[1])))
            lane.times.append(at)
        if lane.seen >= cutoff and _kept(tuple(key)):
            lane.changes = _since(lane, cutoff)
            lane.times = [at for at, _ in lane.changes]
            lanes[tuple(key)] = lane
    return saved_at, lanes
