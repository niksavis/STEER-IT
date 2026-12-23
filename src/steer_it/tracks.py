import time

from steer_it import timeline
from steer_it.cells import coloured, width_of
from steer_it.cockpit import Row
from steer_it.frames import HALF, HOT, HOUR, IDLE, PAST, PICK, RULE, SOFT, WHITE, Canvas, strong
from steer_it.stage import Stage, tint_of


def left_of(columns: int) -> int:
    return round(columns * 62 / 168)


def axis(canvas: Canvas, line: int, left: int, rows: list[Row], stage: Stage) -> timeline.Plot:
    size = canvas.columns - 1 - left
    plot = timeline._plot(left, size, stage)
    timeline.heads(canvas, line, left, size, stage)
    since = f"since {time.strftime('%H:%M', time.localtime(plot.start))}"
    if all(canvas.glyphs[line][at] == " " for at in range(left, left + len(since) + 2)):
        canvas.put(line, left, since, SOFT)
    return plot


def grid_of(plot: timeline.Plot) -> dict[int, str]:
    lines = {plot.left + place: RULE for place in timeline.faint(plot)}
    return lines | {plot.left + place: HOUR if timeline._is_hour(moment) else HALF for place, moment in timeline._marks(plot)}


def gridded(canvas: Canvas, top: int, bottom: int, plot: timeline.Plot) -> None:
    for line in range(top, bottom + 1):
        for mark, style in grid_of(plot).items():
            canvas.put(line, mark, "│", style)
        canvas.put(line, plot.line, "▌", PICK)


def legend(canvas: Canvas, line: int, start: int, end: int, rows: list[Row], plot: timeline.Plot, stage: Stage) -> int:
    seen = {kind for row in rows for kind, _, _ in timeline._parts(plot, row, stage)}
    stars = any(done.at >= plot.start for row in rows for done in timeline.finished(stage, row))
    entries = [(timeline.WORK in seen, "▆▆", tint_of(stage, rows[0])[0], "worked"), (timeline.STILL in seen, "━━", tint_of(stage, rows[0])[1], "quiet"), (timeline.DARK in seen, "· ·", IDLE, "no signal"), (timeline.WAIT in seen, "▆▆", PAST, "waited"), (stars, timeline.DONE, strong(WHITE), "finished"), (timeline.NEEDS in seen, "▆▆", HOT, "needs you")]
    shown = [(mark, style, words) for is_seen, mark, style, words in entries if is_seen]
    while shown and (size := sum(width_of(mark) + width_of(words) + 4 for mark, _, words in shown) - 2) > end - start:
        shown = shown[1:]
    first = at = end - size if shown else end
    for mark, style, words in shown:
        at = canvas.put(line, canvas.put(line, at, mark, style) + 1, words, SOFT) + 3
    return first


def bars(canvas: Canvas, line: int, tall: int, plot: timeline.Plot, row: Row, quiet: bool, stage: Stage) -> None:
    bright, dark = tint_of(stage, row)
    own, marks = dark if quiet else bright, grid_of(plot)
    centre = line + (tall // 2 if tall > 4 else (tall - 1) // 2)
    for at in range(plot.left, plot.line):
        canvas.put(centre, at, "┼" if marks.get(at, RULE) != RULE else "─", HOUR if marks.get(at) == HOUR else HALF)
    rows = [(centre, "▆")] if tall < 3 else [(centre - 1, "▄"), (centre, "█")] if tall < 5 else [(place, "█") for place in range(line + 1, line + tall - 1)]
    for kind, start, stop in timeline._parts(plot, row, stage):
        style = {timeline.WORK: own, timeline.NEEDS: HOT, timeline.WAIT: PAST}.get(kind)
        first = max(min(round(plot.column(start)), plot.cells - 1), 1)
        last = plot.cells if stop >= stage.now else max(round(plot.column(stop)), first + 1)
        for cell in range(first, last):
            if style is None:
                glyph = "━" if kind == timeline.STILL else " " if (cell + plot.shift) % 2 else "·"
                canvas.put(centre, plot.left + cell, glyph, dark if kind == timeline.STILL else IDLE)
                continue
            for place, glyph in rows:
                canvas.put(place, plot.left + cell, glyph if kind == timeline.WORK or coloured() else timeline.PLAIN_WAIT, style)
    for done in timeline.finished(stage, row):
        cell = min(int(plot.column(done.at)), plot.cells - 1)
        if cell >= 1:
            canvas.put(line + tall - 1 if tall > 4 else centre + (tall > 2), plot.left + cell, timeline.DONE, strong(WHITE))
