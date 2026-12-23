from dataclasses import dataclass

from steer_it import letters, panels, table, team, timeline, tracks
from steer_it.cells import width_of
from steer_it.cockpit import BUSY, Key, Row, _now, asked, middle, tool_of
from steer_it.counts import sign
from steer_it.frames import HOT, PICK, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.needs import visible
from steer_it.panels import FEW, Box
from steer_it.phrases import short, wrap
from steer_it.session import Group
from steer_it.stage import Stage, number, project_tint, tint_of

LEAST_COLUMNS, LEAST_ROWS = 150, 46
TALLEST, LONG_BAR = 8, 24
ROOMY = {1: 18, 2: 13, 3: 11}
START_KEYS = (("[s]", "start a session: choose the folder, the tool and the first message"), ("[o]", "start the Orchestrator: it plans the work and directs the sessions"), ("[?]", "all keys"))
ELSEWHERE = "A session that you start in another terminal on this machine appears here by itself."


@dataclass(frozen=True)
class Level:
    between: int
    gap: int
    most: int


LEVELS = (Level(1, 1, 5), Level(0, 1, 5), Level(0, 1, 4), Level(0, 1, 3), Level(0, 0, 3), Level(0, 0, 2), Level(0, 0, 1))


def fits(columns: int, rows: int) -> bool:
    return columns >= LEAST_COLUMNS and rows >= LEAST_ROWS


def draw(canvas: Canvas, bottom: int, stage: Stage) -> list[str]:
    stage.view.up, stage.view.down = 0, 0
    line, shown = panels.top(canvas, stage)
    rows = panels.ordered(stage)
    if not rows:
        _welcome(canvas, bottom - 2, stage)
        return []
    boxes, below = panels.boxes(rows), panels.wanted(stage)
    found = _level(stage, boxes, bottom - line - 1, below)
    if found is None:
        table.draw(canvas, line, bottom, rows, stage)
        return shown
    level, has_below = found
    free = bottom - line - 2 - _size(stage, boxes, level) - (1 + below if has_below else 0)
    talls = _talls(stage, rows, level, free)
    stage.view.order, stage.view.tucked = tuple(row.key for row in rows), frozenset[Key]()
    last = _frames(canvas, line, boxes, level, talls, stage)
    if has_below:
        last = panels.below(canvas, last + 2, bottom - 1, stage)
        if len(rows) <= FEW:
            panels.answer(canvas, last + 2, bottom - 1, stage)
    else:
        panels.usage_line(canvas, bottom - 1, stage)
    return shown


def _welcome(canvas: Canvas, end: int, stage: Stage) -> None:
    view, room = stage.view, canvas.columns - 6
    letters.draw(canvas, 3, 3, "STEER-IT!", PICK, 3)
    line = 13
    canvas.put(line, 3, team.nobody(view).strip(), strong(WHITE))
    if view.failed:
        return
    for key, text in START_KEYS:
        line += 2
        canvas.put(line, 3, key, strong(PICK))
        canvas.put(line, 8, text, TEXT)
    for text in [ELSEWHERE, *(panels.NO_TRACKER if not view.tracked else ())]:
        line += 1
        for part in wrap(text, room, 2):
            line += 1
            canvas.put(line, 3, part, SOFT)
    if view.usage:
        panels.meters(canvas, line + 2, end, 3, stage)


def _quiet(row: Row) -> bool:
    return row.session.group in (Group.IDLE, Group.STOPPED, Group.UNKNOWN) and not asked(row) and not row.waits and not row.session.fault


def _task(stage: Stage, row: Row, most: int) -> list[str]:
    return [] if _quiet(row) or most < 1 else short(panels.task(stage, row), tracks.left_of(stage.columns) - 9, most)


def _call(row: Row) -> str:
    if row.session.action:
        return visible(row.session.action)
    if row.session.group is Group.WORKING and row.session.text not in ("", BUSY):
        return visible(row.session.text)
    return visible(_now(row))


def _high(stage: Stage, row: Row, most: int) -> int:
    return 1 if _quiet(row) else min(max(1 + len(_task(stage, row, most - 1)), 3), most)


def _size(stage: Stage, boxes: list[Box], level: Level) -> int:
    return sum(2 + sum(_high(stage, row, level.most) for row in rows) + level.gap * (len(rows) - 1) for _, rows in boxes) + level.between * (len(boxes) - 1)


def _level(stage: Stage, boxes: list[Box], room: int, below: int) -> tuple[Level, bool] | None:
    for level in LEVELS[:4]:
        if _size(stage, boxes, level) + 1 + below <= room:
            return level, True
    found = next((level for level in LEVELS if _size(stage, boxes, level) <= room - 1), None)
    return None if found is None else (found, False)


def _talls(stage: Stage, rows: list[Row], level: Level, free: int) -> dict[Key, int]:
    talls = {row.key: _high(stage, row, level.most) for row in rows}
    for busy in ([row.key for row in rows if not _quiet(row)], [row.key for row in rows if row.waits], [row.key for row in rows if row.waits and panels.is_chosen(stage, row)]):
        for most in range(2, ROOMY.get(len(rows), TALLEST) + 1):
            lower_ones = [key for key in busy if talls[key] < most]
            if len(lower_ones) > free:
                break
            free -= len(lower_ones)
            talls |= dict.fromkeys(lower_ones, most)
    return talls


def _frames(canvas: Canvas, line: int, boxes: list[Box], level: Level, talls: dict[Key, int], stage: Stage) -> int:
    left, rows = tracks.left_of(canvas.columns), [row for _, rows in boxes for row in rows]
    plot = tracks.axis(canvas, line, left, rows, stage)
    tracks.legend(canvas, line, 2, left - 2, rows, plot, stage)
    line += 1
    for name, rows in boxes:
        high = 2 + sum(talls[row.key] for row in rows) + level.gap * (len(rows) - 1)
        _frame(canvas, line, line + high - 1, name, rows, stage)
        tracks.gridded(canvas, line + 1, line + high - 2, plot)
        at = line + 1
        for row in rows:
            _session(canvas, at, talls[row.key], row, plot, stage)
            at += talls[row.key] + level.gap
        line += high + level.between
    return line - level.between - 1


def _session(canvas: Canvas, line: int, tall: int, row: Row, plot: timeline.Plot, stage: Stage) -> None:
    mark, _, tone = sign(row)
    left, quiet, tint = plot.left, _quiet(row), tint_of(stage, row)
    for place in range(line, line + tall):
        canvas.places[place].append((1, plot.line, row.number))
        canvas.put(place, 1, "▌" if panels.is_chosen(stage, row) else "", PICK)
    canvas.put(line, 2, mark, strong(tone))
    panels.right(canvas, line, 6, str(number(row)), strong(tone))
    canvas.put(line, 7, middle(team.called(row), left - 26), strong(HOT) if row.waits else SOFT if quiet else strong(tint[0]))
    canvas.put(line, left - 17, tool_of(row, 7), SOFT)
    panels.right(canvas, line, left - 2, panels.lasts(stage.lasted(row)), SOFT if quiet else strong(tone))
    tracks.bars(canvas, line, tall, plot, row, quiet, stage)
    lines = _task(stage, row, tall - 1)
    for place, text in enumerate(lines, line + 1):
        canvas.put(place, 7, text, TEXT)
    doing = short(_call(row), left - 9) if len(stage.view.rows) <= FEW and not quiet and not row.waits and tall - len(lines) >= 4 else []
    for text in doing:
        canvas.put(line + len(lines) + 2, 7, text, SOFT)


def _frame(canvas: Canvas, line: int, last: int, name: str, rows: list[Row], stage: Stage) -> None:
    end, tint = canvas.columns - 1, project_tint(stage, name)
    canvas.box(0, line, end, last, tint[1])
    at = canvas.put(line, 2, f" {middle(name, 30)} ", strong(tint[0]))
    project = rows[0].project if name != "ended" else ""
    done, every = stage.view.progress.done.get(project, (0, 0))
    start = end - 1
    if every:
        told = f" {done} of {every} "
        start = end - 2 - width_of(told) - LONG_BAR
        canvas.put(line, start - 1, " ")
        panels.share(canvas, line, start, LONG_BAR, 100 * done / every, tint[0])
        canvas.put(line, start + LONG_BAR, told, strong(WHITE))
    goal = visible(str(stage.view.goals.get(project) or ""))
    if said := short(goal, start - at - 4):
        canvas.put(line, at, f" {said[0]} ", TEXT)
