import time
from collections import Counter
from dataclasses import dataclass

from steer_it import attention, letters, listing, live, lower, scrolling, signs, team, timeline
from steer_it.cockpit import ASKED, OTHER, TOOL_COLOURS, Key, Row, asked, clip, middle, state_of, tool_of, width_of, works_on
from steer_it.counts import head
from steer_it.frames import FRAME, HALF, HOT, HOUR, NOW, PICK, SOFT, TEXT, USED, WHITE, Canvas, strong
from steer_it.lanes import LONGEST
from steer_it.live import Meter
from steer_it.needs import visible
from steer_it.phrases import cut, wrap
from steer_it.progress import midnight
from steer_it.session import Group
from steer_it.stage import Stage, box_of, number, project_tint, tint_of

PANEL, PANEL_FROM = 6, 46
LEAST_COLUMNS, LEAST_ROWS = 150, 34
STATE, NUMBER = 14, 6
USAGE, BAR = 60, 11
LEAST_BELOW, LOOSE_BELOW = 6, 9
LEAST_BESIDE_SIGN = 44
NAME_ROOM = 24
NOTHING_TO_ANSWER = "Nothing to answer."
DAY = 86400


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
    folded: int = 0


def fits(columns: int, rows: int) -> bool:
    return columns >= LEAST_COLUMNS and rows >= LEAST_ROWS


def draw(canvas: Canvas, bottom: int, stage: Stage) -> list[str]:
    tall = stage.rows >= PANEL_FROM
    asks = bool(stage.view.asks) and not stage.waiting
    high = attention.height(stage) + 1 if tall and asks else PANEL + 1 if tall else attention.height(stage)
    if tall:
        head(canvas, stage, _today(stage).total())
    shown = attention.draw(canvas, 1, high - 1, stage) if tall and asks else _waits(canvas, canvas.columns - 1, stage) if tall else attention.draw(canvas, 0, high, stage, listing.ended(stage))
    plan = _plan(stage, bottom - high - 1)
    end = _lines(canvas, high, plan, stage) if plan.cell < 3 else _cells(canvas, high, plan, stage)
    if plan.below:
        _below(canvas, end + 1, bottom - 1, stage)
    stage.view.up, stage.view.down = 0, 0
    stage.view.order, stage.view.tucked, stage.view.folds = tuple(row.key for row in [*plan.rows, *plan.idle]), frozenset[Key](), False
    return shown


def _plan(stage: Stage, room: int) -> Plan:
    rows, count = _ordered(stage), len(stage.view.rows)
    for cell in (6, 5, 4):
        if cell * count + 1 <= room - (LEAST_BELOW if cell == 4 else max(room // 3, LOOSE_BELOW)):
            return Plan(cell, rows, [], cell * count + 1, room - cell * count - 1)
    idle = [row for row in rows if _is_idle(row)]
    busy = sorted((row for row in rows if not _is_idle(row)), key=lambda row: (not row.waits, -(stage.lasted(row) or 0) if row.waits else 0))
    folded = min(_idle_height(stage, idle), max(room - 2 - min(len(busy), 3), 3))
    for cell, below in ((2, LOOSE_BELOW), (2, LEAST_BELOW), (1, LOOSE_BELOW), (1, LEAST_BELOW), (1, 0)):
        tall = cell * len(busy) + (1 if cell == 2 else 2)
        if tall + folded + below <= room:
            stage.view.scroll.window([scrolling.Item(number(row), "", row.waits) for row in busy], len(busy), 0)
            return Plan(cell, busy, idle, tall, room - tall - folded, folded=folded)
    seen = max(room - folded - 2, 3)
    window = stage.view.scroll.window([scrolling.Item(number(row), "", row.waits) for row in busy], seen, number(stage.chosen) if stage.chosen else 0)
    return Plan(1, busy, idle, seen + 2, 0, window, folded)


def _ordered(stage: Stage) -> list[Row]:
    leads = [row for row in stage.view.rows if team.lead(row) and row.session.group is not Group.STOPPED]
    others = [row for row in stage.view.rows if row not in leads]
    names = dict.fromkeys(box_of(row) for row in others)
    return [*leads, *(row for name in names for row in others if box_of(row) == name)]


def _is_idle(row: Row) -> bool:
    return row.session.group in (Group.IDLE, Group.STOPPED) and not row.waits and not asked(row) and not row.session.fault


def lasts(seconds: float | None) -> str:
    if seconds is None:
        return ""
    minutes = int(seconds) // 60
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60}h {minutes % 60:02}m" if minutes < 48 * 60 else f"{minutes // 1440} days"


def _grid(stage: Stage) -> Grid:
    right = stage.columns - 2
    lane = round(stage.columns * 100 / 168)
    project = round(stage.columns * 27 / 168)
    return Grid(0, project, project + NUMBER, lane - STATE, lane, right)


def running(stage: Stage) -> str:
    count = sum(row.session.group is not Group.STOPPED for row in stage.view.rows)
    return f"{count} session{'' if count == 1 else 's'}" if count else "No session runs"


def _waits(canvas: Canvas, right: int, stage: Stage) -> list[str]:
    waiting = stage.waiting
    asking = [row for row in stage.view.rows if asked(row)]
    if asking and not waiting:
        _asked(canvas, right, asking, stage)
        return []
    if not waiting:
        canvas.box(0, 1, right, PANEL, FRAME)
        said, size, _ = signs.large(stage.view, right - LEAST_BESIDE_SIGN)
        at = letters.draw(canvas, 2, 3, said, signs.tone(stage.view), size) + 4 if said else 3
        calm = signs.calm(stage.view)
        for line, text in enumerate([*_history(stage), running(stage)] if calm else wrap(signs.why(stage.view), right - 2 - at, PANEL - 2), 2):
            canvas.put(line, at, clip(text, right - 2 - at), strong(TEXT) if text == NOTHING_TO_ANSWER else SOFT)
        return []
    canvas.box(0, 1, right, PANEL, HOT, 2)
    canvas.title(1, 0, right, [(f"! {signs.words(stage.view, right - 8)}", strong(HOT))])
    large = signs.large(stage.view, right // 2)[0] or signs.large(stage.view, right - LEAST_BESIDE_SIGN)[0]
    at = letters.draw(canvas, 2, 3, large, HOT, 1) + 3 if large else 3
    every = [*waiting, *asking]
    if len(every) == 1:
        return _one(canvas, at, right, waiting[0], stage)
    shown, listed = [], every[: PANEL - 3]
    names = min(max(width_of(team.called(row)) for row in listed), 26)
    for line, row in enumerate(listed, 2):
        canvas.places[line].append((1, right, row.number))
        ago, style = lasts(stage.lasted(row)), strong(ASKED if asked(row) else HOT)
        canvas.put(line, at, f"{number(row):>3}", style)
        canvas.put(line, at + 5, middle(team.called(row), names), style)
        room = right - 3 - width_of(ago) - (at + names + 7)
        asks = asked(row) or team.asks(row)
        canvas.put(line, at + names + 7, clip(asks, room), WHITE)
        canvas.put(line, right - 2 - width_of(ago), ago, style)
        if width_of(asks) <= room and not asked(row):
            shown += attention.held(row)
    more = [f"+{len(every) - len(listed)} more"] if len(every) > len(listed) else []
    chosen = next((row for row in waiting if stage.chosen is not None and stage.chosen.key == row.key), None)
    keys = [f"[{attention.NEXT}] next", *(attention.ways(chosen, stage) if chosen else [f"[{number(waiting[0])}] choose the oldest"])]
    attention.said(canvas, PANEL - 1, at + 2, right - 4 - at, [*more, *keys])
    return shown


def _asked(canvas: Canvas, right: int, asking: list[Row], stage: Stage) -> None:
    row, at = max(asking, key=lambda one: stage.lasted(one) or 0), 3
    canvas.box(0, 1, right, PANEL, ASKED)
    canvas.title(1, 0, right, [(f"? {signs.words(stage.view, right - 8)}", strong(ASKED))])
    for line in range(2, PANEL):
        canvas.places[line].append((1, right, row.number))
    ago, room = f"{lasts(stage.lasted(row))} ago, {'works on' if works_on(row) else 'then stopped'}", right - 2 - at
    end = canvas.put(2, at, f"{number(row)}  {middle(team.called(row), 40)}", strong(ASKED))
    more = f"   and {len(asking) - 1} more: {', '.join(str(number(one)) for one in asking if one is not row)}" if len(asking) > 1 else ""
    canvas.put(2, end, clip(f"{f' in {visible(row.project)}' if row.project != OTHER else ''}{more}", right - end - width_of(ago) - 4), SOFT)
    canvas.put(2, right - 2 - width_of(ago), ago, ASKED)
    for line, text in enumerate(wrap(asked(row), room, 2)):
        canvas.put(3 + line, at, text, strong(WHITE))
    chosen = stage.chosen is not None and stage.chosen.key == row.key
    attention.said(canvas, PANEL - 1, at, room, ["[Enter] answer"] if chosen else [f"[{number(row)}] choose"])


def _one(canvas: Canvas, at: int, right: int, row: Row, stage: Stage) -> list[str]:
    for line in range(2, PANEL):
        canvas.places[line].append((1, right, row.number))
    ago, room = f"for {lasts(stage.lasted(row))}" if stage.lasted(row) is not None else "", right - 2 - at
    end = canvas.put(2, at, f"{number(row)}  {middle(team.called(row), 40)}", strong(HOT))
    end = canvas.put(2, end, f" in {visible(row.project)}" if row.project != OTHER else "", SOFT)
    if begun := lower.starter(row):
        end = canvas.put(2, end + 3, begun, SOFT, max(right - 3 - width_of(ago) - end - 3, 0))
    if len(row.prompts) > 1:
        canvas.put(2, end + 3, f"asks 1 of {len(row.prompts)}", strong(WHITE))
    canvas.put(2, right - 2 - width_of(ago), ago, strong(HOT))
    asks = team.question(row)
    lines = wrap(asks, room, 2)
    for line, text in enumerate(lines):
        canvas.put(3 + line, at, text, strong(WHITE))
    attention.said(canvas, PANEL - 1, at, room, attention.ways(row, stage))
    return attention.held(row) if " ".join(lines) == asks or "".join(lines) == asks else []


def questions(stage: Stage) -> list[tuple[float, float, str]]:
    return [(event.at - lasted, event.at, event.name) for event in stage.feed.lanes.events(stage.now) if event.at > stage.now - LONGEST and event.before == "waits" and event.state in (Group.WORKING, Group.IDLE) and (lasted := event.lasted) is not None]


def _history(stage: Stage) -> list[str]:
    found = questions(stage)
    if not found:
        return []
    asked_at, closed, name = max(found, key=lambda one: one[1])
    total = sum(end - start for start, end, _ in found)
    count = len(found)
    return [NOTHING_TO_ANSWER, f"Last question closed at {time.strftime('%H:%M', time.localtime(closed))}, {middle(visible(name), NAME_ROOM)} waited {lasts(closed - asked_at)}.", f"The last 3 hours: {count} question{'' if count == 1 else 's'}, {lasts(total)} of waiting in all."]


def _tone(stage: Stage, row: Row) -> str:
    return HOT if row.waits else ASKED if asked(row) else NOW if row.session.group is Group.WORKING else SOFT


def _state(stage: Stage, row: Row) -> list[tuple[str, str]]:
    ago, still = lasts(stage.lasted(row)), stage.still(row)
    works = [("  ● works on", NOW)] if works_on(row) else []
    if row.waits:
        works = [("● works on", NOW)] if row.session.group in (Group.WORKING, Group.UNKNOWN) else []
        return [(f"! {state_of(row)[1].upper()}", strong(HOT)), (f"  {ago}", strong(HOT)), *works]
    if asked(row):
        return [("? asks", strong(ASKED)), (f"  {ago}", ASKED), *works]
    if row.session.fault:
        return [("▲ error", strong(ASKED)), (f"  {ago}", SOFT)]
    if still is not None:
        return [("◐ quiet", TEXT), (f"  {lasts(still)}", TEXT)]
    if row.session.group is Group.WORKING:
        return [(f"● {ago}", TEXT)]
    return [({Group.IDLE: f"○ {state_of(row)[1]}", Group.STOPPED: "× ended"}.get(row.session.group, "· no signal"), SOFT), (f"  {ago}", SOFT)]


def _heads(canvas: Canvas, row: int, grid: Grid, stage: Stage, heads: list[tuple[int, str]]) -> None:
    for at, words in heads:
        canvas.put(row, at, words, SOFT)
    timeline.heads(canvas, row, grid.lane, canvas.columns - grid.lane, stage)


def _task(stage: Stage, row: Row) -> tuple[str, str]:
    title = team.task(stage.view, row)[1]
    fault = f"{visible(row.session.text)}" if row.session.fault else ""
    return (fault or (team.NO_TASK if title is None else title)), ASKED if fault else SOFT if title is None or _is_idle(row) else TEXT


def _cells(canvas: Canvas, top: int, plan: Plan, stage: Stage) -> int:
    grid, first = _grid(stage), top + 1
    end = first + plan.cell * len(plan.rows)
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
    return end


def _project(canvas: Canvas, top: int, high: int, grid: Grid, name: str, rows: list[Row], stage: Stage) -> None:
    room, view = grid.number - grid.project - 4, stage.view
    canvas.put(top, 2, middle(name, room), strong(WHITE))
    root = rows[0].project
    at, end = top + 1, top + high
    if name == "ended":
        return
    today = _today(stage)[root]
    said = f"✓ {today} today" if today else ""
    if count := view.progress.done.get(root):
        done, every = count
        _share(canvas, at, 2, room, 100 * done / max(every, 1), USED)
        words = next((text for text in (f"{done} of {every} done", f"{done} of {every}") if width_of(text) + width_of(said) < room), "")
        canvas.put(at + 1, 2, words, SOFT)
        at += 1
    canvas.put(at, 2 + room - width_of(said) if count else 2, said, strong(NOW))
    at += 2 if count or today else 0
    goal = visible(str(view.goals.get(root) or ""))
    if not goal:
        canvas.put(at if at < end else end, 2, "no goal for today" if at < end else "", SOFT)
        at += 2
    lines = [f"goal: {text}" for text in wrap(goal, room - 6, 1)] if end - at == 1 else wrap(f"goal: {goal}", room, end - at)
    for text in lines if goal and end > at else []:
        canvas.put(at, 2, text, SOFT)
        at += 1
    if (following := view.progress.following.get(root)) and end - at >= 4:
        canvas.put(at + 1, 2, "NEXT", strong(TEXT))
        for line, text in enumerate(wrap(following, room, end - at - 2), at + 2):
            canvas.put(line, 2, text, SOFT)


def _share(canvas: Canvas, line: int, at: int, size: int, percent: float, style: str) -> None:
    full = min(max(round(size * percent / 100), 1 if percent else 0), size)
    canvas.put(line, at, "▄" * full, style)
    canvas.put(line, at + full, "▁" * (size - full), HALF)


def _cell(canvas: Canvas, line: int, high: int, grid: Grid, row: Row, stage: Stage) -> None:
    chosen, top = row.key == stage.view.chosen, line + 1
    for place in range(line + 1, line + high):
        canvas.places[place].append((grid.number, canvas.columns, row.number))
    timeline.lane(canvas, top + 1, grid.lane, canvas.columns - grid.lane, row, stage, above=True)
    if row.waits:
        for place in (line, line + high):
            canvas.across(place, grid.number, grid.right - 1, HOT, 2)
        canvas.down(grid.number, line, line + high, HOT, 2)
    if chosen:
        for place in range(line + 1, line + high):
            canvas.put(place, grid.number, "▐" if row.waits else "█", PICK)
    text = str(number(row))
    style = _tone(stage, row)
    canvas.put(top, grid.number + 2, f"{text:>2}", strong(style))
    if stage.typed and text.startswith(stage.typed) and not chosen:
        canvas.put(top + 2, grid.number + 2, f"{stage.typed}…"[:4], strong(WHITE))
    room = grid.state - grid.name - 3
    tool = tool_of(row, 8)
    canvas.put(top, grid.name + 2, middle(team.called(row), room - width_of(tool) - 2), strong(PICK if chosen else HOT if row.waits else tint_of(stage, row)[0]))
    canvas.put(top, grid.state - 1 - width_of(tool), tool, TOOL_COLOURS.get(row.session.tool, SOFT))
    words, colour = _task(stage, row)
    for place, text in enumerate(wrap(words, room, high - 2), 1):
        canvas.put(top + place, grid.name + 2, text, colour)
    for place, (text, tone) in enumerate(_state(stage, row)):
        sign, _, rest = text.partition(" ")
        if sign == "●":
            canvas.put(top + place, canvas.put(top + place, grid.state + 2, "● ", strong(NOW)), rest, tone)
        else:
            canvas.put(top + place, grid.state + 2, text, tone, STATE - 2)


def _today(stage: Stage) -> Counter[str]:
    return stage.view.progress.since(midnight(stage.now))


def _lines(canvas: Canvas, top: int, plan: Plan, stage: Stage) -> int:
    grid, first = _grid(stage), top + 1
    rows = plan.rows[plan.window.first : plan.window.last] if plan.window else plan.rows
    end = first + (plan.cell * len(rows) if plan.cell == 2 else len(rows) + 1)
    names = min(max([width_of(team.called(row)) for row in rows], default=8) + 3, 28)
    at = {"no": 0, "name": 5, "tool": 5 + names, "task": 5 + names + 10, "done": grid.state - 11, "state": grid.state, "lane": grid.lane}
    _heads(canvas, top, grid, stage, [(1, "NO."), (at["name"] + 2, "SESSION"), (at["tool"] + 2, "TOOL"), (at["task"] + 2, "TASK"), (at["done"] + 2, "DONE"), (at["state"] + 2, "STATE")])
    timeline.grid(canvas, first, end, grid.lane, canvas.columns - grid.lane, stage)
    for column in (at["name"], at["tool"], at["task"], at["done"], at["state"]):
        canvas.down(column, first, end, HALF)
    for column in (0, grid.lane):
        canvas.down(column, first, end, FRAME)
    if plan.cell == 2:
        for place in range(1, len(rows)):
            parts = rows[place - 1].waits and not rows[place].waits
            canvas.across(first + 2 * place, 0, grid.right, FRAME if parts else HALF)
    for line in (first, end):
        canvas.across(line, 0, grid.right, FRAME)
    for place, row in enumerate(rows):
        line = first + 1 + plan.cell * place
        chosen, colour = row.key == stage.view.chosen, HOT if row.waits else tint_of(stage, row)[0]
        canvas.places[line].append((0, canvas.columns, row.number))
        if chosen:
            canvas.put(line, 0, "█", PICK)
        canvas.put(line, 1, f"{number(row):>3}", strong(_tone(stage, row)))
        canvas.put(line, at["name"] + 2, middle(team.called(row), names - 3), strong(PICK if chosen else colour))
        canvas.put(line, at["tool"] + 2, tool_of(row, 8), TOOL_COLOURS.get(row.session.tool, SOFT))
        words, tone = _task(stage, row)
        canvas.put(line, at["task"] + 2, cut(words, at["done"] - at["task"] - 3), WHITE if row.waits else tone)
        if count := stage.view.progress.done.get(row.project):
            said = f"{count[0]} of {count[1]}"
            canvas.put(line, at["state"] - 1 - width_of(said), said, SOFT)
        state = " ".join(text.strip() for text, _ in _state(stage, row)).replace("ASKS ", "").replace("WAITING ", "").replace("asks ", "").replace("no signal ", "")
        sign, _, rest = state.partition(" ")
        canvas.put(line, at["state"] + 2, f"{sign} {rest}", strong(HOT) if row.waits else _state(stage, row)[0][1], STATE - 2)
        if sign == "●":
            canvas.put(line, at["state"] + 2, "●", strong(NOW))
        timeline.lane(canvas, line, grid.lane, canvas.columns - grid.lane, row, stage, solid=plan.cell == 2)
    if plan.window and plan.window.scrolls:
        above, below = scrolling.words([scrolling.Item(number(row), "", row.waits) for row in plan.rows], plan.window)
        canvas.title(end, 0, grid.lane, [(words, strong(HOT) if coral else TEXT) for words, coral in [*above, *below]])
    if plan.idle:
        return _asleep(canvas, end + 1, plan.folded - 2, plan.idle, stage)
    return end


def _idle_columns(stage: Stage, idle: list[Row]) -> tuple[int, int, int]:
    names = min(max([width_of(team.called(row)) for row in idle], default=8), 24)
    wide = names + 19
    columns = max((stage.columns - 3) // wide, 1)
    return names, (stage.columns - 3) // columns, columns


def _idle_height(stage: Stage, idle: list[Row]) -> int:
    return -(-len(idle) // _idle_columns(stage, idle)[2]) + 2 if idle else 0


def fitting(idle: list[Row], cells: int, stage: Stage) -> tuple[list[Row], int]:
    if len(idle) <= cells:
        return idle, 0
    chosen = next((place for place, row in enumerate(idle) if row.key == stage.view.chosen), 0)
    room = cells - 1
    start = min(max(chosen - room // 2, 0), len(idle) - room)
    return idle[start : start + room], len(idle) - room


def _asleep(canvas: Canvas, top: int, high: int, idle: list[Row], stage: Stage) -> int:
    names, wide, columns = _idle_columns(stage, idle)
    shown, left = fitting(idle, high * columns, stage)
    canvas.box(0, top, canvas.columns - 1, top + high + 1, FRAME)
    canvas.title(top, 0, canvas.columns - 1, [("○ IDLE", strong(SOFT))])
    if left:
        canvas.put(top + high, 1 + (columns - 1) * wide + 5, f"+{left} more idle", TEXT)
    for place, row in enumerate(shown):
        column, line = divmod(place, high)
        at, line = 1 + column * wide, top + 1 + line
        chosen = row.key == stage.view.chosen
        canvas.places[line].append((at, at + wide - 1, row.number))
        if chosen:
            canvas.put(line, at, "█", PICK)
        canvas.put(line, at + 1, f"{number(row):>3}", strong(SOFT))
        canvas.put(line, at + 5, middle(team.called(row), names), strong(PICK) if chosen else HOUR)
        canvas.put(line, at + names + 6, tool_of(row, 7), TOOL_COLOURS.get(row.session.tool, SOFT))
        ago = lasts(stage.lasted(row)).replace(" min", "m").split(" ")[0]
        canvas.put(line, at + wide - 3 - width_of(ago), ago, SOFT)
        if column:
            canvas.put(line, at - 1, "│", HALF)
    return top + high + 1


def _below(canvas: Canvas, top: int, bottom: int, stage: Stage) -> None:
    if bottom - top < 2:
        return
    right = canvas.columns - 1
    usage = right - USAGE + 1 if stage.view.usage else right + 2
    middle_of = round((usage - 2) * 71 / 116)
    _finished(canvas, top, bottom, middle_of - 1, stage)
    _following(canvas, top, bottom, middle_of + 1, usage - 2, stage)
    if stage.view.usage:
        _usage(canvas, top, bottom, usage, right, stage)


def _finished(canvas: Canvas, top: int, bottom: int, right: int, stage: Stage) -> None:
    canvas.box(0, top, right, bottom, FRAME)
    canvas.title(top, 0, right, [("JUST FINISHED", strong(WHITE))])
    progress = stage.view.progress
    found = [done for done in progress.finished if stage.now - done.at < DAY][: bottom - top - 1]
    if not found:
        canvas.put(top + 1, 2, progress.empty("nothing in the last 24 hours"), SOFT)
        return
    numbers = {name: row for row in stage.view.rows for name in (row.session.name, row.session.id) if name}
    called = [team.called(numbers[done.session]) if done.session in numbers else done.session.replace("-", "", 1) if done.session == "-" else visible(done.session) for done in found]
    names = min(max((width_of(name) for name in called), default=0), 22)
    for line, (done, name) in enumerate(zip(found, called, strict=True), top + 1):
        fresh, row = stage.now - done.at <= timeline.FRESH, numbers.get(done.session)
        canvas.put(line, 2, "✓", strong(WHITE))
        canvas.put(line, 4, time.strftime("%H:%M", time.localtime(done.at)), strong(WHITE) if fresh else SOFT)
        canvas.put(line, 10, f"{number(row) if row else '':>3}", strong(project_tint(stage, visible(done.project))[0]))
        canvas.put(line, 14, middle(name or visible(done.project), names), project_tint(stage, visible(done.project))[0])
        canvas.put(line, 16 + names, cut(done.title, right - 17 - names), WHITE if fresh else SOFT)


def _following(canvas: Canvas, top: int, bottom: int, left: int, right: int, stage: Stage) -> None:
    canvas.box(left, top, right, bottom, FRAME)
    canvas.title(top, left, right, [("NEXT TASKS", strong(WHITE))])
    progress = stage.view.progress
    order = dict.fromkeys([*(row.project for row in stage.view.rows), *progress.following])
    found = [(name, progress.following[name]) for name in order if name in progress.following]
    if not found:
        canvas.put(top + 1, left + 2, progress.empty("no record is ready"), SOFT)
        return
    names = min(max(width_of(name) for name, _ in found), 14)
    line, room = top + 1, right - left - names - 5
    spare = bottom - top - 1 - len(found)
    for name, title in found:
        if line >= bottom:
            return
        lines = wrap(title, room, 1 + min(max(spare, 0), 1))
        spare -= len(lines) - 1
        canvas.put(line, left + 2, middle(visible(name), names), strong(TEXT))
        for text in lines:
            canvas.put(line, left + 4 + names, text, SOFT)
            line += 1


def _usage(canvas: Canvas, top: int, bottom: int, left: int, right: int, stage: Stage) -> None:
    canvas.box(left, top, right, bottom, FRAME)
    canvas.title(top, left, right, [("USAGE", strong(WHITE))])
    limits, before = lower.limits(stage), ""
    room = bottom - top - 1
    if room < 2 * len(limits) - 1:
        _pairs(canvas, top + 1, bottom, left, limits, stage)
        return
    for line, (tool, name, meter) in zip(range(top + 1, bottom, 2), limits, strict=False):
        if tool != before:
            canvas.put(line, left + 2, tool, strong(TOOL_COLOURS.get(tool, WHITE)))
        before = tool
        if not isinstance(meter, Meter):
            canvas.put(line, left + 10, clip(meter, right - left - 11), SOFT)
            continue
        canvas.put(line, left + 10, name, TEXT)
        said = _used(meter)
        if lower.is_spent(meter):
            ends = canvas.put(line, left + 18, said, strong(WHITE)) + 1
            canvas.put(line, ends, lower.reading(stage, name, meter, right - 1 - ends), WHITE)
            continue
        _share(canvas, line, left + 18, BAR, meter.used, lower.heat(meter))
        canvas.put(line, left + 34 - width_of(said), said, strong(lower.heat(meter)))
        canvas.put(line, left + 35, lower.reading(stage, name, meter, right - left - 36), lower.heat(meter, SOFT))


def _pairs(canvas: Canvas, top: int, bottom: int, left: int, limits: list[tuple[str, str, Meter | str]], stage: Stage) -> None:
    tools = list(dict.fromkeys(tool for tool, _, _ in limits))
    step = 2 if bottom - top >= 2 * len(tools) - 1 else 1
    for line, tool in zip(range(top, bottom, step), tools, strict=False):
        canvas.put(line, left + 2, tool, strong(TOOL_COLOURS.get(tool, WHITE)))
        mine = [(name, meter) for one, name, meter in limits if one == tool]
        for place, (name, meter) in enumerate(mine[:2]):
            at = left + 10 + 24 * place
            if not isinstance(meter, Meter):
                canvas.put(line, at, clip(meter, USAGE - 11), SOFT)
                break
            canvas.put(line, at, {"5 hours": "5h", "week": "7d", "month": "mo"}.get(name, name[:2]), TEXT)
            if lower.is_spent(meter):
                canvas.put(line, canvas.put(line, at + 3, _used(meter), strong(WHITE)) + 1, lower.used_of(meter), WHITE)
                continue
            _share(canvas, line, at + 3, 6, meter.used, lower.heat(meter))
            canvas.put(line, at + 14 - width_of(_used(meter)), _used(meter), strong(lower.heat(meter)))
            age = lower.age_of(stage, meter)
            canvas.put(line, at + 15, "high" if lower.is_high(meter) else f"{age.partition(' ')[0]} old" if age else "used", lower.heat(meter, SOFT))


def _used(meter: Meter) -> str:
    return f"{'≥' if meter.floor else ''}{meter.used:.0f}%"


def legend(canvas: Canvas, line: int, stage: Stage) -> int:
    return timeline.key_line(canvas, line, _grid(stage).lane, canvas.columns - 1, stage)