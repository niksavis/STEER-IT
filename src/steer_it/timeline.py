import math
import time
from dataclasses import dataclass

from steer_it.cells import width_of
from steer_it.cockpit import Row
from steer_it.frames import BEFORE, NEED, NOW, SOFT, WHITE, Canvas, strong
from steer_it.session import Group
from steer_it.stage import Stage

HALF_HOUR, HOUR = 1800, 3600
WIDE, MIDDLE, SMALL, LEAST = 150, 110, 90, 72
SMALL_WIDTH = 22
FULL_LINE, HALF_LINE = "38;5;242", "38;5;238"
WORK, WAIT, DARK, STILL = "work", "wait", "dark", "still"
KINDS = {Group.WORKING: WORK, "waits": WAIT, Group.UNKNOWN: DARK, "away": DARK}

Part = tuple[str, float, float]


@dataclass(frozen=True)
class Plot:
    left: int
    cells: int
    start: float
    now: float

    def column(self, at: float) -> float:
        return (at - self.start) * self.cells / (self.now - self.start)

    @property
    def line(self) -> int:
        return self.left + self.cells


def width(columns: int) -> int:
    if columns < SMALL:
        return SMALL_WIDTH if columns >= LEAST else 0
    return columns // 2 - 2 if columns >= MIDDLE else columns * 3 // 8


def span(columns: int) -> float:
    return HOUR * (3 if columns >= WIDE else 2 if columns >= MIDDLE else 1)


def _plot(left: int, width: int, stage: Stage) -> Plot:
    margin = 2 if stage.columns >= SMALL else 0
    return Plot(left + margin, max(width - margin - 2, 1), stage.now - span(stage.columns), stage.now)


def _marks(plot: Plot) -> list[tuple[int, float]]:
    offset = time.localtime(plot.now).tm_gmtoff
    first = math.ceil((plot.start + offset) / HALF_HOUR)
    last = math.floor((plot.now + offset) / HALF_HOUR)
    found = [(int(plot.column(step * HALF_HOUR - offset)), step * HALF_HOUR - offset) for step in range(first, last + 1)]
    return [(at, moment) for at, moment in found if at < plot.cells]


def _is_hour(moment: float) -> bool:
    return time.localtime(moment).tm_min == 0


def heads(canvas: Canvas, top: int, left: int, width: int, stage: Stage) -> None:
    plot, taken = _plot(left, width, stage), []
    for place, moment in sorted(_marks(plot), key=lambda mark: not _is_hour(mark[1])):
        start = plot.left + place - 2
        if start < left or start + 5 >= plot.line - 1 or any(abs(start - other) < 6 for other in taken):
            continue
        taken.append(start)
        canvas.put(top, start, time.strftime("%H:%M", time.localtime(moment)), strong(WHITE) if _is_hour(moment) else SOFT)
    canvas.put(top, plot.line - 1, "now", strong(WHITE))


def legend(canvas: Canvas, line: int, right: int, stage: Stage, left: int = 0) -> int:
    plot, seen = _plot(0, width(stage.columns), stage), set()
    for row in stage.view.rows:
        parts = _parts(plot, row, stage)
        turn = _turn(parts, plot.now)
        seen |= {"now" if kind == WORK and start >= turn else kind for kind, start, _ in parts}
    entries = [(kind, mark, words, style) for kind, mark, words, style in (("now", "█", "works", NOW), (WORK, "█", "worked", BEFORE), (WAIT, "█", "waited for you", NEED), (STILL, "━━", "quiet", NOW), (DARK, "··", "no signal", SOFT)) if kind in seen]
    sizes = [width_of(mark) + 1 + width_of(words) + 2 for _, mark, words, _ in entries]
    while entries and sum(sizes) - 2 > right + 1 - left:
        entries.pop()
        sizes.pop()
    first = at = right + 1 - (sum(sizes) - 2 if sizes else 0)
    for _, mark, words, style in entries:
        at = canvas.put(line, canvas.put(line, at, mark, style) + 1, words, SOFT) + 2
    return first


def grid(canvas: Canvas, top: int, bottom: int, left: int, width: int, stage: Stage) -> None:
    plot = _plot(left, width, stage)
    for line in range(top, bottom + 1):
        for place, moment in _marks(plot):
            canvas.put(line, plot.left + place, "│", FULL_LINE if _is_hour(moment) else HALF_LINE)
        canvas.put(line, plot.line, "┃", SOFT)


def _parts(plot: Plot, row: Row, stage: Stage) -> list[Part]:
    lane = stage.feed.lanes.lanes.get(row.key)
    if lane is None:
        return []
    found: list[Part] = []
    quiet = stage.still(row)
    for (at, state), (until, _) in zip(lane.changes, [*lane.changes[1:], (plot.now, None)], strict=False):
        kind = KINDS.get(state) if state is not None else None
        start, end = max(at, plot.start), min(until, plot.now)
        if kind is None or end <= start:
            continue
        silent = max(plot.now - quiet, start) if quiet is not None and kind == WORK and end == plot.now else end
        if start < silent:
            found.append((kind, start, silent))
        if silent < end:
            found.append((STILL, silent, end))
    return found


def _turn(parts: list[Part], now: float) -> float:
    begins = now
    for kind, start, end in reversed(parts):
        if end < begins or kind not in (WORK, WAIT):
            break
        begins = start
    return begins


def lane(canvas: Canvas, line: int, left: int, width: int, row: Row, stage: Stage, loose: bool = False) -> None:
    plot = _plot(left, width, stage)
    parts = _parts(plot, row, stage)
    turn = _turn(parts, plot.now)
    lines = {at for at, _ in _marks(plot)}
    halves: list[tuple[str, str] | None] = [None] * (2 * plot.cells)
    for kind, start, end in parts:
        style = {WAIT: NEED, STILL: NOW, DARK: SOFT}.get(kind, NOW if start >= turn else BEFORE)
        first = min(round(2 * plot.column(start)), 2 * plot.cells - 1)
        last = max(round(2 * plot.column(end)), first + 1)
        halves[first:last] = [(kind, style)] * (last - first)
    for cell in range(plot.cells):
        glyph, style = _cell(halves[2 * cell], halves[2 * cell + 1], loose)
        if glyph and (glyph != "·" or cell % 2 == 0 and cell not in lines):
            canvas.put(line, plot.left + cell, glyph, style)


def _cell(before: tuple[str, str] | None, after: tuple[str, str] | None, loose: bool) -> tuple[str, str]:
    solid = [half for half in (before, after) if half and half[0] in (WORK, WAIT)]
    if solid:
        style = next((style for kind, style in solid if kind == WAIT), solid[-1][1])
        return "▆" if not loose else "█" if len(solid) == 2 else "▐" if solid[0] is after else "▌", style
    if found := before or after:
        return "━" if found[0] == STILL else "·", found[1]
    return "", ""
