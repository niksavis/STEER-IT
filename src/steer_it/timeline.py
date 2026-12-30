import math
import time
from dataclasses import dataclass

from steer_it.cells import coloured, width_of
from steer_it.cockpit import GUESSED, Row, asked
from steer_it.frames import HALF, HOT, IDLE, PAST, PICK, RULE, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.frames import HOUR as FULL
from steer_it.guess import ASKS_YOU, MAY_ASK
from steer_it.lanes import IDLES
from steer_it.progress import Finished
from steer_it.session import Group
from steer_it.stage import Stage, tint_of

HALF_HOUR, HOUR = 1800, 3600
MIDDLE, SMALL, LEAST = 110, 90, 72
SMALL_WIDTH = 22
SIX_HOURS, THREE_HOURS, TWO_HOURS = 100, 60, 45
WINDOWS = ((1, (600, 1800), 0), (1.5, (1800,), 600), (2, (1800,), 900), (2.5, (1800,), 900), (3, (1800,), 900), (3.5, (3600,), 1800), (4, (3600,), 1800), (4.5, (3600,), 1800), (5, (3600,), 1800), (5.5, (3600,), 1800), (6, (3600,), 1800))
LABELLED, FAINT = 8, 8
WORK, WAIT, NEEDS, ASKS, DARK, STILL, REST, MARK = "work", "wait", "needs", "asks", "dark", "still", "rest", "mark"
DONE, FRESH = "✓", 1200
PLAIN_WAIT, PLAIN_ASKS = "!", "?"
KINDS = {Group.WORKING: WORK, "waits": WAIT, Group.UNKNOWN: DARK, "away": DARK}

WORDS = {WORK: "worked", WAIT: "waited", NEEDS: ASKS_YOU, ASKS: MAY_ASK, MARK: "finished", REST: "idle", STILL: "quiet", DARK: "no signal"}
SHORT = {WORK: "worked", WAIT: "waited", NEEDS: ASKS_YOU, ASKS: MAY_ASK, MARK: "done", REST: "idle", STILL: "quiet", DARK: "?"}

Part = tuple[str, float, float]
Entry = tuple[list[tuple[str, str]], str]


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


def heads(canvas: Canvas, top: int, left: int, width: int, stage: Stage, side: str = "") -> None:
    plot, taken, before = _plot(left, width, stage), [], width_of(side)
    for place, moment in sorted(_marks(plot), key=lambda mark: not _is_hour(mark[1])):
        start = plot.left + place - 2
        if start < left or start + 5 > plot.line - 3 or any(abs(start - other) < 7 for other in taken):
            continue
        taken.append(start)
        canvas.put(top, start - before, f"{side}{time.strftime('%H:%M', time.localtime(moment))}{side}", strong(TEXT) if _is_hour(moment) else SOFT)
    canvas.put(top, plot.line - 1 - before, f"{side}now", strong(PICK))


def legend(canvas: Canvas, line: int, left: int, width: int, stage: Stage) -> None:
    plot = _plot(left, width, stage)
    entries = _entries(plot, canvas.lanes, plot.cells - 2, stage)
    _explain(canvas, line, plot.line - 1 - _room(entries), entries)


def key_line(canvas: Canvas, line: int, left: int, right: int, stage: Stage) -> int:
    plot = _plot(left, canvas.columns - left, stage)
    entries = _entries(plot, canvas.lanes, plot.cells + 10, stage)
    start = right - _room(entries)
    _explain(canvas, line, start, entries)
    return start


def _explain(canvas: Canvas, line: int, at: int, entries: list[Entry]) -> None:
    for marks, words in entries:
        at = canvas.put(line, at, " ")
        for mark, style in marks:
            at = canvas.put(line, at, mark, style)
        at = canvas.put(line, at, f" {words} ", SOFT)


def block(kind: str) -> str:
    return "██" if coloured() else PLAIN_ASKS if kind == ASKS else PLAIN_WAIT


def kinds(plot: Plot, rows: list[Row], stage: Stage) -> dict[str, list[Row]]:
    found: dict[str, list[Row]] = {}
    for row in rows:
        for kind in {kind for kind, _, _ in _parts(plot, row, stage)}:
            found.setdefault(kind, []).append(row)
    return found


def samples(glyph: str, rows: list[Row], shade: int, stage: Stage) -> list[tuple[str, str]]:
    styles = list(dict.fromkeys(tint_of(stage, row)[shade] for row in rows))
    return [(glyph * (2 if len(styles) == 1 else 1), style) for style in styles]


def _entries(plot: Plot, rows: list[Row], room: int, stage: Stage) -> list[Entry]:
    seen = kinds(plot, rows, stage)
    ended = any(done.at >= plot.start for row in rows for done in finished(stage, row))
    marks: tuple[tuple[str, list[tuple[str, str]]], ...] = (
        (WORK, samples("▄", seen.get(WORK, []), 0, stage)),
        (WAIT, [(block(WAIT), PAST)] if WAIT in seen else []),
        (NEEDS, [(block(NEEDS), HOT)] if NEEDS in seen else []),
        (ASKS, [(block(ASKS), GUESSED)] if ASKS in seen else []),
        (MARK, [(DONE, strong(WHITE))] if ended else []),
        (REST, [("──", HALF)] if rows else []),
        (STILL, samples("━", seen.get(STILL, []), 1, stage)),
        (DARK, [("· ·", IDLE)] if DARK in seen else []),
    )
    entries: list[Entry] = []
    for words in (WORDS, SHORT):
        entries = [(shown, words[kind]) for kind, shown in marks if shown]
        if _room(entries) <= room:
            break
    while entries and _room(entries) > room:
        entries.pop()
    return entries


def _room(entries: list[Entry]) -> int:
    return sum(width_of("".join(mark for mark, _ in marks)) + width_of(words) + 3 for marks, words in entries)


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
        kind = ASKS if state is Group.IDLE and until >= stage.now and asked(row) else KINDS.get(state) if state is not None else None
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
    canvas.lanes.append(row)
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
        elif kind == ASKS:
            canvas.put(line, plot.left + cell, PLAIN_ASKS if not coloured() else "█" if solid else "▆", GUESSED)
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
