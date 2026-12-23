from dataclasses import dataclass

from steer_it import attention, listing, panels, scrolling, table, team, timeline, tracks
from steer_it.cells import width_of
from steer_it.cockpit import Key, Row, middle, tool_of
from steer_it.counts import sign
from steer_it.frames import FRAME, HALF, HOT, PICK, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.needs import visible
from steer_it.phrases import short
from steer_it.stage import Stage, box_of, number, project_tint, tint_of

PANEL_FROM = 46
LEAST_COLUMNS, LEAST_ROWS = 150, 34
STATE, NUMBER = 14, 6


@dataclass(frozen=True)
class Grid:
    project: int
    number: int
    name: int
    state: int
    lane: int
    right: int


@dataclass(frozen=True)
class Plan:
    cell: int
    rows: list[Row]
    idle: list[Row]
    height: int
    below: int
    window: scrolling.Window | None = None


def fits(columns: int, rows: int) -> bool:
    return columns >= LEAST_COLUMNS and rows >= LEAST_ROWS


def draw(canvas: Canvas, bottom: int, stage: Stage) -> list[str]:
    if stage.rows >= PANEL_FROM:
        high, shown = panels.top(canvas, stage)
    else:
        high = attention.height(stage)
        shown = attention.draw(canvas, 0, high, stage, listing.ended(stage))
    plan = _plan(stage, bottom - high - 1)
    end = _lines(canvas, high, plan, stage) if plan.cell < 4 else _cells(canvas, high, plan, stage)
    if plan.below:
        panels.below(canvas, end + 2, bottom - 1, stage)
    elif bottom - end > 2:
        panels.usage_line(canvas, bottom - 1, stage)
    stage.view.up, stage.view.down = 0, 0
    stage.view.order, stage.view.tucked = tuple(row.key for row in [*plan.rows, *plan.idle]), frozenset[Key]()
    return shown


def _plan(stage: Stage, room: int) -> Plan:
    rows, most, least = panels.ordered(stage), panels.wanted(stage) + 2, panels.wanted(stage, 1) + 2
    idle = [row for row in rows if panels.is_idle(row)]
    busy, folded = [row for row in rows if not panels.is_idle(row)], table.folded(stage.columns, idle)
    for cell, below in ((6, most), (5, most), (4, most), (4, least), (4, 0)):
        if cell * len(busy) + 1 + folded + below <= room:
            return Plan(cell, busy, idle, cell * len(busy) + 1, below)
    busy.sort(key=lambda row: (not row.waits, -(stage.lasted(row) or 0) if row.waits else 0))
    for cell, below in ((3, most), (3, least), (2, most), (2, least), (2, 0)):
        tall = _tall(cell, len(busy))
        if tall + folded + below <= room:
            stage.view.scroll.window([scrolling.Item(number(row), "", row.waits) for row in busy], len(busy), 0)
            return Plan(cell, busy, idle, tall, below)
    seen = max((room - folded - 2) // 2, 2)
    window = stage.view.scroll.window([scrolling.Item(number(row), "", row.waits) for row in busy], seen, number(stage.chosen) if stage.chosen else 0)
    return Plan(2, busy, idle, _tall(2, seen), 0, window)


def _tall(cell: int, count: int) -> int:
    return cell * count + (1 if cell == 3 else 2)


def _grid(stage: Stage) -> Grid:
    right = stage.columns - 2
    lane = round(stage.columns * 100 / 168)
    project = round(stage.columns * 27 / 168)
    return Grid(0, project, project + NUMBER, lane - STATE, lane, right)


def _state(stage: Stage, row: Row) -> tuple[str, str]:
    mark, words, tone = sign(row)
    long = f"{mark} {words.lower()} {panels.lasts(stage.lasted(row))}"
    said = f"{mark} {panels.lasts(stage.lasted(row))}" if words in ("WORKS", "NEEDS YOU") or width_of(long) > STATE - 2 else long
    return said, SOFT if panels.is_idle(row) else strong(tone)


def _said(stage: Stage, row: Row, room: int, most: int) -> list[str]:
    return short(panels.task(stage, row), room, most) or short(panels.doing(stage, row), room, most)


def _heads(canvas: Canvas, row: int, grid: Grid, stage: Stage, heads: list[tuple[int, str]]) -> None:
    for at, words in heads:
        canvas.put(row, at, words, SOFT)
    timeline.heads(canvas, row, grid.lane, canvas.columns - grid.lane, stage)


def _cells(canvas: Canvas, top: int, plan: Plan, stage: Stage) -> int:
    grid, first = _grid(stage), top + 1
    end = first + plan.cell * len(plan.rows)
    if not plan.rows and plan.idle:
        return _asleep(canvas, top - 1, plan, stage)
    _heads(canvas, top, grid, stage, [(2, "PROJECT"), (grid.number + 2, "NO."), (grid.name + 2, "SESSION AND TASK"), (grid.state + 2, "STATE")])
    if not plan.rows:
        canvas.put(first, 2, team.nobody(stage.view).strip(), SOFT)
        return first + 1
    boxes: list[tuple[str, int, list[Row]]] = []
    for place, row in enumerate(plan.rows):
        name = box_of(row)
        if not boxes or boxes[-1][0] != name:
            boxes.append((name, first + plan.cell * place, []))
        boxes[-1][2].append(row)
    timeline.grid(canvas, first, end, grid.lane, canvas.columns - grid.lane, stage)
    for at in (grid.name, grid.state):
        canvas.down(at, first, end, HALF)
    for place in range(len(plan.rows)):
        canvas.across(first + plan.cell * place, grid.number, grid.right, HALF)
    for at in (grid.project, grid.number, grid.lane):
        canvas.down(at, first, end, FRAME)
    for line in [start for _, start, _ in boxes] + [end]:
        canvas.across(line, 0, grid.right, FRAME)
    for name, start, rows in boxes:
        _project(canvas, start + 1, plan.cell * len(rows) - 1, grid, name, rows, stage)
    for place, row in enumerate(plan.rows):
        _cell(canvas, first + plan.cell * place, plan.cell, grid, row, stage)
    return _asleep(canvas, end, plan, stage)


def _asleep(canvas: Canvas, end: int, plan: Plan, stage: Stage) -> int:
    if not plan.idle:
        return end
    high = table.folded(canvas.columns, plan.idle)
    table.idle(canvas, end + 1, high, plan.idle, stage)
    return end + high


def _project(canvas: Canvas, top: int, high: int, grid: Grid, name: str, rows: list[Row], stage: Stage) -> None:
    room, tint = grid.number - grid.project - 4, project_tint(stage, name)[0]
    canvas.put(top, 2, middle(name, room), strong(tint))
    if name == "ended":
        return
    at, end, root = top + 1, top + high, rows[0].project
    done, every = stage.view.progress.done.get(root, (0, 0))
    if every:
        panels.share(canvas, at, 2, room, 100 * done / every, tint)
        canvas.put(at + 1, 2, f"{done} of {every}" if at + 1 < end else "", strong(WHITE))
        at += 3
    for line, text in enumerate(short(visible(str(stage.view.goals.get(root) or "")), room, end - at) if end > at else [], at):
        canvas.put(line, 2, text, TEXT)


def _cell(canvas: Canvas, line: int, high: int, grid: Grid, row: Row, stage: Stage) -> None:
    chosen, top = row.key == stage.view.chosen, line + 1
    for place in range(line + 1, line + high):
        canvas.places[place].append((grid.number, canvas.columns, row.number))
    tracks.bars(canvas, line + 1, high - 1, timeline._plot(grid.lane, canvas.columns - grid.lane, stage), row, panels.is_idle(row), stage)
    if row.waits:
        for place in (line, line + high):
            canvas.across(place, grid.number, grid.right - 1, HOT, 2)
        canvas.down(grid.number, line, line + high, HOT, 2)
    if chosen:
        for place in range(line + 1, line + high):
            canvas.put(place, grid.number, "▐" if row.waits else "█", PICK)
    text = str(number(row))
    state, style = _state(stage, row)
    canvas.put(top, grid.number + 2, f"{text:>2}", strong(sign(row)[2]))
    if stage.typed and text.startswith(stage.typed) and not chosen:
        canvas.put(top + 2, grid.number + 2, f"{stage.typed}…"[:4], strong(WHITE))
    room = grid.state - grid.name - 3
    tool = tool_of(row, 8)
    canvas.put(top, grid.name + 2, middle(team.called(row), room - width_of(tool) - 2), strong(HOT) if row.waits else SOFT if panels.is_idle(row) else strong(tint_of(stage, row)[0]))
    canvas.put(top, grid.state - 1 - width_of(tool), tool, SOFT)
    for place, text in enumerate(_said(stage, row, room, high - 2), 1):
        canvas.put(top + place, grid.name + 2, text, SOFT if panels.is_idle(row) else TEXT)
    canvas.put(top, grid.state + 2, state, style, STATE - 2)


def _lines(canvas: Canvas, top: int, plan: Plan, stage: Stage) -> int:
    grid, first = _grid(stage), top + 1
    rows = plan.rows[plan.window.first : plan.window.last] if plan.window else plan.rows
    end = first + _tall(plan.cell, len(rows)) - 1
    names = min(max([width_of(team.called(row)) for row in rows], default=8) + 3, 28)
    at = {"no": 0, "name": 5, "tool": 5 + names, "task": 5 + names + 10, "state": grid.state, "lane": grid.lane}
    _heads(canvas, top, grid, stage, [(1, "NO."), (at["name"] + 2, "SESSION"), (at["tool"] + 2, "TOOL"), (at["task"] + 2, "TASK"), (at["state"] + 2, "STATE")])
    timeline.grid(canvas, first, end, grid.lane, canvas.columns - grid.lane, stage)
    for column in (at["name"], at["tool"], at["task"], at["state"]):
        canvas.down(column, first, end, HALF)
    for column in (0, grid.lane):
        canvas.down(column, first, end, FRAME)
    if plan.cell == 3:
        for place in range(1, len(rows)):
            parts = rows[place - 1].waits and not rows[place].waits
            canvas.across(first + 3 * place, 0, grid.right, FRAME if parts else HALF)
    for line in (first, end):
        canvas.across(line, 0, grid.right, FRAME)
    for place, row in enumerate(rows):
        line = first + 1 + plan.cell * place
        chosen, colour = row.key == stage.view.chosen, HOT if row.waits else tint_of(stage, row)[0]
        for own in (line, line + 1):
            canvas.places[own].append((0, canvas.columns, row.number))
            canvas.put(own, 0, "█" if chosen else "", PICK)
        canvas.put(line, 1, f"{number(row):>3}", strong(sign(row)[2]))
        canvas.put(line, at["name"] + 2, middle(team.called(row), names - 3), strong(colour))
        canvas.put(line, at["tool"] + 2, tool_of(row, 8), SOFT)
        for own, text in enumerate(_said(stage, row, at["state"] - at["task"] - 3, 2), line):
            canvas.put(own, at["task"] + 2, text, TEXT)
        state, tone = _state(stage, row)
        canvas.put(line, at["state"] + 2, state, tone, STATE - 2)
        tracks.bars(canvas, line, 1, timeline._plot(grid.lane, canvas.columns - grid.lane, stage), row, False, stage)
    if plan.window and plan.window.scrolls:
        above, below = scrolling.words([scrolling.Item(number(row), "", row.waits) for row in plan.rows], plan.window)
        canvas.title(end, 0, grid.lane, [(words, strong(HOT) if coral else TEXT) for words, coral in [*above, *below]])
    return _asleep(canvas, end, plan, stage)


def legend(canvas: Canvas, line: int, stage: Stage) -> int:
    left = _grid(stage).lane
    return tracks.legend(canvas, line, left, canvas.columns - 1, stage.view.rows, timeline._plot(left, canvas.columns - left, stage), stage)
