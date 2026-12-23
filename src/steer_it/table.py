from steer_it import panels, scrolling, team, timeline, tracks
from steer_it.cells import width_of
from steer_it.cockpit import Key, Row, middle, tool_of
from steer_it.counts import sign
from steer_it.frames import FRAME, HALF, HOT, PICK, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.stage import Stage, box_of, number, project_tint, tint_of

PART, SHARE = 38, 12


def draw(canvas: Canvas, top: int, bottom: int, rows: list[Row], stage: Stage) -> None:
    end = bottom - 2
    asleep = [row for row in rows if panels.is_idle(row)]
    busy = [row for row in rows if not panels.is_idle(row)]
    quiet = min(folded(canvas.columns, asleep), max(end - top - 2 - len(busy), 3))
    counted = [name for name, found in panels.boxes(rows) if stage.view.progress.done.get(found[0].project, (0, 0))[1]]
    room = end - top - 2 - quiet - (2 if counted else 0)
    gaps = sum(box_of(one) != box_of(other) for one, other in zip(busy, busy[1:], strict=False))
    if room < len(busy) and counted:
        counted, room = [], room + 2
    items = [scrolling.Item(number(row), "", row.waits) for row in busy]
    window = None
    if room < len(busy):
        busy.sort(key=lambda row: (not row.waits, -(stage.lasted(row) or 0) if row.waits else 0))
        items = [scrolling.Item(number(row), "", row.waits) for row in busy]
        window = stage.view.scroll.window(items, max(room, 3), number(stage.chosen) if stage.chosen else 0)
    else:
        stage.view.scroll.window(items, len(busy), 0)
    shown = busy[window.first : window.last] if window else busy
    stage.view.order, stage.view.tucked = tuple(row.key for row in [*busy, *asleep]), frozenset[Key]()
    above, below = scrolling.words(items, window) if window else ([], [])
    foot = [(words, strong(HOT) if coral else TEXT) for words, coral in [*above, *below]]
    line = _lanes(canvas, top, shown, room >= len(busy) + gaps, foot, stage)
    if asleep:
        idle(canvas, line, quiet, asleep, stage)
    line += quiet
    if counted:
        line = min(line + 1, end)
        _projects(canvas, line, counted, rows, stage)
    if line + 2 + panels.wanted(stage) < bottom:
        panels.below(canvas, line + 2, bottom - 1, stage)
    elif line + 2 + panels.wanted(stage, low=True) < bottom:
        panels.below(canvas, line + 2, bottom - 1, stage, low=True)
    else:
        panels.usage_line(canvas, bottom - 1, stage)


def _lanes(canvas: Canvas, top: int, rows: list[Row], groups: bool, foot: list[tuple[str, str]], stage: Stage) -> int:
    left = tracks.left_of(canvas.columns)
    plot = tracks.axis(canvas, top, left, rows, stage)
    if rows:
        tracks.legend(canvas, top, 2, left - 2, rows, plot, stage)
    line = top + 1
    for place, row in enumerate(rows):
        if place and groups and box_of(rows[place - 1]) != box_of(row):
            tracks.gridded(canvas, line, line, plot)
            line += 1
        tracks.gridded(canvas, line, line, plot)
        _lane(canvas, line, plot, row, stage)
        line += 1
    if foot:
        canvas.across(line, 1, plot.line, HALF)
        canvas.title(line, 1, plot.line, foot)
    return line + 1


def _lane(canvas: Canvas, line: int, plot: timeline.Plot, row: Row, stage: Stage) -> None:
    (mark, _, tone), left = sign(row), plot.left
    canvas.places[line].append((1, plot.line, row.number))
    canvas.put(line, 1, "▌" if panels.is_chosen(stage, row) else "", PICK)
    canvas.put(line, 2, mark, strong(tone))
    panels.right(canvas, line, 6, str(number(row)), strong(tone))
    canvas.put(line, 7, middle(team.called(row), left - 26), strong(HOT if row.waits else tint_of(stage, row)[0]))
    canvas.put(line, left - 17, tool_of(row, 7), SOFT)
    panels.right(canvas, line, left - 2, panels.lasts(stage.lasted(row)), strong(tone))
    tracks.bars(canvas, line, 1, plot, row, False, stage)


def parts(columns: int) -> int:
    return max((columns - 4) // PART, 1)


def folded(columns: int, rows: list[Row]) -> int:
    return -(-len(rows) // parts(columns)) + 2 if rows else 0


def idle(canvas: Canvas, line: int, high: int, rows: list[Row], stage: Stage) -> None:
    canvas.box(1, line, canvas.columns - 2, line + high - 1, FRAME)
    canvas.put(line, 3, f" {len(rows)} IDLE ", strong(SOFT))
    deep, part = high - 2, (canvas.columns - 4) // parts(canvas.columns)
    most = deep * parts(canvas.columns)
    start = next((place // most * most for place, row in enumerate(rows) if panels.is_chosen(stage, row)), 0)
    shown = rows[start : start + most]
    if len(shown) < len(rows):
        canvas.put(line + high - 1, 3, f" {len(rows) - len(shown)} more idle ", TEXT)
    for place, row in enumerate(shown):
        column, down = divmod(place, deep)
        at, own = 3 + column * part, line + 1 + down
        canvas.places[own].append((at, at + part - 2, row.number))
        canvas.put(own, at - 1, "▌" if panels.is_chosen(stage, row) else "", PICK)
        panels.right(canvas, own, at + 3, str(number(row)), strong(SOFT))
        canvas.put(own, at + 4, "▌", tint_of(stage, row)[1])
        canvas.put(own, at + 6, middle(team.called(row), part - 16), SOFT)
        canvas.put(own, at + part - 9, tool_of(row, 7), SOFT)


def _projects(canvas: Canvas, line: int, names: list[str], rows: list[Row], stage: Stage) -> None:
    at, project_of = 3, {box_of(row): row.project for row in rows}
    for place, name in enumerate(names):
        done, every = stage.view.progress.done[project_of[name]]
        said, tint, left = f"{done} of {every}", project_tint(stage, name)[0], len(names) - place
        more = f"+{left} more projects"
        size = width_of(name) + SHARE + width_of(said) + 2
        if at + size + (0 if left == 1 else width_of(more) + 4) > canvas.columns - 2:
            canvas.put(line, at, more, SOFT)
            return
        start = canvas.put(line, at, name, strong(tint)) + 1
        panels.share(canvas, line, start, SHARE, 100 * done / every, tint)
        at = canvas.put(line, start + SHARE + 1, said, strong(WHITE)) + 4
