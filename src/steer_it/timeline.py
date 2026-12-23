import math
import time
from dataclasses import dataclass

from steer_it.cells import coloured, width_of
from steer_it.cockpit import Row
from steer_it.frames import HALF, HOT, IDLE, NOW, PAST, PICK, RULE, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.frames import HOUR as FULL
from steer_it.progress import Finished
from steer_it.session import Group
from steer_it.stage import Stage, tint_of

HALF_HOUR, HOUR = 1800, 3600
MIDDLE, SMALL, LEAST = 110, 90, 72
SMALL_WIDTH = 22
SIX_HOURS, THREE_HOURS, TWO_HOURS = 100, 60, 45
WINDOWS = ((1, (600, 1800), 0), (1.5, (1800,), 600), (2, (1800,), 900), (2.5, (1800,), 900), (3, (1800,), 900), (3.5, (3600,), 1800), (4, (3600,), 1800), (4.5, (3600,), 1800), (5, (3600,), 1800), (5.5, (3600,), 1800), (6, (3600,), 1800))
LABELLED, FAINT = 8, 8
WORK, WAIT, NEEDS, DARK, STILL, REST, MARK = "work", "wait", "needs", "dark", "still", "rest", "mark"
DONE, FRESH = "✓", 1200
PLAIN_WAIT = "!"
IDLES = (Group.IDLE, Group.UNKNOWN, "away")
KINDS = {Group.WORKING: WORK, "waits": WAIT, Group.UNKNOWN: DARK, "away": DARK}

WORDS = {WORK: "worked", WAIT: "waited", NEEDS: "needs you", MARK: "finished", REST: "idle", STILL: "quiet", DARK: "no signal"}
SHORT = {WORK: "worked", WAIT: "waited", NEEDS: "needs", MARK: "done", REST: "idle", STILL: "quiet", DARK: "?"}

Part = tuple[str, float, float]


@dataclass(frozen=True)
class Plot:
    left: int
    cells: int
    start: float
    end: float
    gap: int = HALF_HOUR
    faint: int = 0

    def column(self, at: float) -> float:
        return (at - self.start) * self.cells / (self.end - self.start)

    @property
    def shift(self) -> int:
        return round(self.start * self.cells / (self.end - self.start))

    @property
    def line(self) -> int:
        return self.left + self.cells


def width(columns: int) -> int:
    if columns < SMALL:
        return SMALL_WIDTH if columns >= LEAST else 0
    return columns // 2 - 2 if columns >= MIDDLE else columns * 3 // 8


def span(width: int) -> float:
    return HOUR * (6 if width >= SIX_HOURS else 3 if width >= THREE_HOURS else 2 if width >= TWO_HOURS else 1)


def _plot(left: int, width: int, stage: Stage) -> Plot:
    cells = max(width - 2, 1)
    most = span(width)
    for hours, gaps, small in WINDOWS:
        gap = next((one for one in gaps if cells * one >= LABELLED * hours * HOUR), gaps[-1])
        faint = small if cells * small >= FAINT * hours * HOUR else 0
        unit = faint or gap
        step = unit / max(round(cells * unit / (hours * HOUR)), 1)
        last = math.floor(stage.now / step) + 1
        plot = Plot(left, cells, (last - cells) * step, last * step, gap, faint)
        if hours * HOUR >= most or plot.start <= stage.oldest:
            break
    return plot


def _marks(plot: Plot) -> list[tuple[int, float]]:
    return _each(plot, plot.gap)


def faint(plot: Plot) -> list[int]:
    strong_ones = {at for at, _ in _marks(plot)}
    return [at for at, _ in _each(plot, plot.faint) if at not in strong_ones] if plot.faint else []


def _each(plot: Plot, gap: int) -> list[tuple[int, float]]:
    offset = time.localtime(plot.end).tm_gmtoff
    first = math.ceil((plot.start + offset) / gap)
    last = math.floor((plot.end + offset) / gap)
    found = [(round(plot.column(step * gap - offset)), step * gap - offset) for step in range(first, last + 1)]
    return [(at, moment) for at, moment in found if at < plot.cells]


def _is_hour(moment: float) -> bool:
    return time.localtime(moment).tm_min == 0


def heads(canvas: Canvas, top: int, left: int, width: int, stage: Stage) -> None:
    plot, taken = _plot(left, width, stage), []
    for place, moment in sorted(_marks(plot), key=lambda mark: not _is_hour(mark[1])):
        start = plot.left + place - 2
        if start < left or start + 5 > plot.line - 3 or any(abs(start - other) < 7 for other in taken):
            continue
        taken.append(start)
        canvas.put(top, start, time.strftime("%H:%M", time.localtime(moment)), strong(TEXT) if _is_hour(moment) else SOFT)
    canvas.put(top, plot.line - 1, "now", strong(PICK))


def legend(canvas: Canvas, line: int, left: int, width: int, stage: Stage) -> None:
    plot = _plot(left, width, stage)
    seen = {kind for row in stage.view.rows for kind, _, _ in _parts(plot, row, stage)}
    seen |= {REST} if stage.view.rows else set()
    seen |= {MARK} if any(done.at >= plot.start for row in stage.view.rows for done in finished(stage, row)) else set()
    entries = _entries(seen, plot.cells - 2, stage)
    at = plot.line - 1 - _room(entries)
    for mark, words_of, style in entries:
        at = canvas.put(line, canvas.put(line, canvas.put(line, at, " "), mark, style), f" {words_of} ", SOFT)


def key_line(canvas: Canvas, line: int, left: int, right: int, stage: Stage) -> int:
    plot = _plot(left, canvas.columns - left, stage)
    seen = {kind for row in stage.view.rows for kind, _, _ in _parts(plot, row, stage)} | {REST}
    seen |= {MARK} if any(done.at >= plot.start for row in stage.view.rows for done in finished(stage, row)) else set()
    entries = _entries(seen, plot.cells + 10, stage)
    start = at = right - _room(entries)
    for mark, words, style in entries:
        at = canvas.put(line, canvas.put(line, canvas.put(line, at, " "), mark, style), f" {words} ", SOFT)
    return start


def _entries(seen: set[str], room: int, stage: Stage) -> list[tuple[str, str, str]]:
    bright, dark = tint_of(stage, next((row for row in stage.view.rows if row.session.group is not Group.STOPPED), stage.view.rows[0])) if stage.view.rows else (NOW, NOW)
    block = "██" if coloured() else PLAIN_WAIT
    marks = ((WORK, "▄▄", bright), (WAIT, block, PAST), (NEEDS, block, HOT), (MARK, DONE, strong(WHITE)), (REST, "──", HALF), (STILL, "━━", dark), (DARK, "· ·", IDLE))
    entries: list[tuple[str, str, str]] = []
    for words in (WORDS, SHORT):
        entries = [(mark, words[kind], style) for kind, mark, style in marks if kind in seen]
        if _room(entries) <= room:
            break
    while entries and _room(entries) > room:
        entries.pop()
    return entries


def _room(entries: list[tuple[str, str, str]]) -> int:
    return sum(width_of(mark) + width_of(words) + 3 for mark, words, _ in entries)


def grid(canvas: Canvas, top: int, bottom: int, left: int, width: int, stage: Stage) -> None:
    plot = _plot(left, width, stage)
    canvas.across(top, plot.left, plot.line, HALF)
    canvas.across(bottom, plot.left, plot.line, HALF)
    canvas.down(plot.left, top, bottom, HALF)
    for place in faint(plot):
        canvas.down(plot.left + place, top + 1, bottom - 1, RULE)
    for place, moment in sorted(_marks(plot), key=lambda mark: _is_hour(mark[1])):
        canvas.down(plot.left + place, top, bottom, FULL if _is_hour(moment) else HALF)
    canvas.down(plot.line, top, bottom, PICK, 2)


def _parts(plot: Plot, row: Row, stage: Stage) -> list[Part]:
    lane = stage.feed.lanes.lanes.get(row.key)
    if lane is None:
        return []
    found: list[Part] = []
    quiet, changes = stage.still(row), lane.settled(stage.now, IDLES)
    for (at, state), (until, _) in zip(changes, [*changes[1:], (stage.now, None)], strict=False):
        kind = KINDS.get(state) if state is not None else None
        start, end = max(at, plot.start), min(until, plot.end)
        if kind is None or end <= start:
            continue
        kind = NEEDS if kind == WAIT and row.waits and end >= stage.now else kind
        silent = max(stage.now - quiet, start) if quiet is not None and kind == WORK and end == stage.now else end
        if start < silent:
            found.append((kind, start, silent))
        if silent < end:
            found.append((STILL, silent, end))
    return found


def lane(canvas: Canvas, line: int, left: int, width: int, row: Row, stage: Stage, above: bool = False, solid: bool = True) -> None:
    plot = _plot(left, width, stage)
    marks, (bright, dark) = _marks(plot), tint_of(stage, row)
    canvas.across(line, plot.left, plot.line, HALF)
    for at, moment in marks:
        if _is_hour(moment):
            canvas.tick(line, plot.left + at, FULL)
    lines, cells = {at for at, _ in marks}, dict[int, str]()
    for kind, start, end in _parts(plot, row, stage):
        first = min(round(plot.column(start)), plot.cells - 1)
        last = plot.cells if end >= stage.now else max(round(plot.column(end)), first + 1)
        cells |= dict.fromkeys(range(max(first, 1), last), kind)
    for cell, kind in cells.items():
        if kind == WORK:
            canvas.put(line, plot.left + cell, "▄", bright)
        elif kind in (WAIT, NEEDS):
            canvas.put(line, plot.left + cell, PLAIN_WAIT if not coloured() else "█" if solid else "▆", HOT if kind == NEEDS else PAST)
        elif kind == STILL:
            canvas.put(line, plot.left + cell, "━", dark)
        elif cell not in lines:
            canvas.put(line, plot.left + cell, " " if (cell + plot.shift) % 2 else "·", IDLE)
    for done in finished(stage, row):
        cell = min(int(plot.column(done.at)), plot.cells - 1)
        if cell >= 1:
            canvas.put(line - above, plot.left + cell, DONE, strong(WHITE))


def finished(stage: Stage, row: Row) -> list[Finished]:
    return stage.view.progress.of((row.session.name, row.session.id or ""))
