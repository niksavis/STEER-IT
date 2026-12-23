import time
from collections import Counter
from dataclasses import dataclass

from steer_it import attention, listing, live, lower, scrolling, team, timeline
from steer_it.cockpit import ASKED, OTHER, TOOL_COLOURS, Key, Row, asked, clip, middle, tool_of, width_of
from steer_it.frames import FRAME, HALF, HOT, HOUR, IDLE, NAME, NOW, PICK, SOFT, TEXT, USED, WARM, WHITE, Canvas, strong
from steer_it.lanes import LONGEST
from steer_it.listing import cut
from steer_it.live import Meter
from steer_it.needs import visible
from steer_it.progress import midnight
from steer_it.session import Group
from steer_it.stage import Stage, number

DIGITS = {
    "0": "### #.# #.# #.# ###",
    "1": ".#. ##. .#. .#. ###",
    "2": "### ..# ### #.. ###",
    "3": "### ..# ### ..# ###",
    "4": "#.# #.# ### ..# ..#",
    "5": "### #.. ### ..# ###",
    "6": "### #.. ### #.# ###",
    "7": "### ..# ..# ..# ..#",
    "8": "### #.# ### #.# ###",
    "9": "### #.# ### ..# ###",
}
TILES, TILES_FROM = 8, 46
LEAST_COLUMNS, LEAST_ROWS = 150, 34
STATE, NUMBER = 14, 8
USAGE, BAR = 50, 11
LEAST_BELOW, LOOSE_BELOW = 6, 9
HOT_FROM = 85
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


def fits(columns: int, rows: int) -> bool:
    return columns >= LEAST_COLUMNS and rows >= LEAST_ROWS


def draw(canvas: Canvas, bottom: int, stage: Stage) -> list[str]:
    high = TILES + 1 if stage.rows >= TILES_FROM else attention.height(stage)
    shown = _tiles(canvas, stage) if stage.rows >= TILES_FROM else attention.draw(canvas, 0, high, stage, listing.ended(stage))
    plan = _plan(stage, bottom - high - 1)
    end = _lines(canvas, high, plan, stage) if plan.cell < 3 else _cells(canvas, high, plan, stage)
    if plan.below:
        _below(canvas, end + 1, bottom - 1, stage)
    stage.view.up, stage.view.down = 0, 0
    stage.view.order, stage.view.tucked = tuple(row.key for row in [*plan.rows, *plan.idle]), frozenset[Key]()
    return shown


def _plan(stage: Stage, room: int) -> Plan:
    rows, count = _ordered(stage), len(stage.view.rows)
    for cell in (6, 5, 4):
        if cell * count + 1 <= room - (LEAST_BELOW if cell == 4 else max(room // 3, LOOSE_BELOW)):
            return Plan(cell, rows, [], cell * count + 1, room - cell * count - 1)
    idle = [row for row in rows if _is_idle(row)]
    busy = sorted((row for row in rows if not _is_idle(row)), key=lambda row: (not row.waits, -(stage.lasted(row) or 0) if row.waits else 0))
    folded = _idle_height(stage, idle)
    for cell, below in ((2, LOOSE_BELOW), (2, LEAST_BELOW), (1, LOOSE_BELOW), (1, LEAST_BELOW), (1, 0)):
        tall = cell * len(busy) + (1 if cell == 2 else 2)
        if tall + folded + below <= room:
            stage.view.scroll.window([scrolling.Item(number(row), "", row.waits) for row in busy], len(busy), 0)
            return Plan(cell, busy, idle, tall, room - tall - folded)
    seen = max(room - folded - 2, 3)
    window = stage.view.scroll.window([scrolling.Item(number(row), "", row.waits) for row in busy], seen, number(stage.chosen) if stage.chosen else 0)
    return Plan(1, busy, idle, seen + 2, 0, window)


def _ordered(stage: Stage) -> list[Row]:
    leads = [row for row in stage.view.rows if team.lead(row) and row.session.group is not Group.STOPPED]
    others = [row for row in stage.view.rows if row not in leads]
    names = dict.fromkeys(_box_of(row) for row in others)
    return [*leads, *(row for name in names for row in others if _box_of(row) == name)]


def _box_of(row: Row) -> str:
    return "ended" if row.session.group is Group.STOPPED else visible(row.project)


def _is_idle(row: Row) -> bool:
    return row.session.group in (Group.IDLE, Group.STOPPED) and not row.waits and not asked(row) and not row.session.fault


def lasts(seconds: float | None) -> str:
    if seconds is None:
        return ""
    minutes = int(seconds) // 60
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60}h {minutes % 60:02}m" if minutes < 48 * 60 else f"{minutes // 1440} days"


def wrap(text: str, width: int, most: int) -> list[str]:
    lines = attention.folded(text, width)
    return lines if len(lines) <= most else [*lines[: most - 1], cut(" ".join(lines[most - 1 :]), width)]


def _large(canvas: Canvas, top: int, at: int, value: int, style: str) -> int:
    for digit in str(value):
        for row, dots in enumerate(DIGITS[digit].split()):
            for column, dot in enumerate(dots):
                if dot == "#":
                    canvas.put(top + row, at + 2 * column, "██", style)
        at += 8
    return at


def _medium(canvas: Canvas, top: int, at: int, value: int, style: str) -> int:
    for digit in str(value):
        dots = [*DIGITS[digit].split(), "..."]
        for row in range(3):
            for column in range(3):
                above, below = dots[2 * row][column] == "#", dots[2 * row + 1][column] == "#"
                if above or below:
                    canvas.put(top + row, at + column, "█" if above and below else "▀" if above else "▄", style)
        at += 4
    return at


def _grid(stage: Stage) -> Grid:
    right = stage.columns - 2
    lane = round(stage.columns * 100 / 168)
    project = round(stage.columns * 27 / 168)
    return Grid(0, project, project + NUMBER, lane - STATE, lane, right)


def _tiles(canvas: Canvas, stage: Stage) -> list[str]:
    view, right = stage.view, canvas.columns - 1
    projects = len({row.project for row in view.rows})
    count = len(view.rows)
    said = f"{count} session{'' if count == 1 else 's'} in {projects} project{'' if projects == 1 else 's'}" if count else "no session yet"
    at = 1 if view.tabs else canvas.put(0, 1, "STEER-IT!", strong(PICK)) + 2
    at = canvas.put(0, at, said, SOFT) + 3
    asking = [str(number(row)) for row in view.rows if asked(row)]
    if asking and stage.waiting:
        at = canvas.put(0, at, f"? {len(asking)} question{'' if len(asking) == 1 else 's'} for you: {', '.join(asking[:4])}{', …' if len(asking) > 4 else ''}", strong(ASKED)) + 3
    if silent := sum(row.session.group is Group.UNKNOWN for row in view.rows):
        at = canvas.put(0, at, f"× {silent} no signal", IDLE) + 3
    if gone := listing.ended(stage):
        at = canvas.put(0, canvas.cap(0, at, "e") + 1, f"{gone} ended", IDLE) + 3
    if view.hidden:
        at = canvas.put(0, canvas.cap(0, at, "h") + 1, f"{len(view.hidden)} idle helper{'' if len(view.hidden) == 1 else 's'}", IDLE) + 3
    if view.runs:
        at = canvas.put(0, at, f"{view.runs} helper run{'' if view.runs == 1 else 's'}", IDLE) + 3
    if stage.note and width_of(stage.note) <= right - at - 32:
        canvas.put(0, at, stage.note, WARM)
    clock = time.localtime(stage.now)
    day = f"{time.strftime('%A', clock)} {clock.tm_mday} {time.strftime('%B', clock)}"
    canvas.put(0, right - 7 - width_of(day), day, SOFT)
    canvas.put(0, right - 5, time.strftime("%H:%M", clock), strong(WHITE))
    wide = _grid(stage).lane - 1
    shown = _waits(canvas, wide, stage)
    third = (right - wide - 3) // 3
    works = sorted((row for row in view.rows if row.session.group is Group.WORKING and not row.waits), key=lambda row: -(stage.lasted(row) or 0))
    rests = sorted((row for row in view.rows if row.session.group is Group.IDLE and not asked(row)), key=lambda row: -(stage.lasted(row) or 0))
    today = _today(stage)
    done = today.total() if view.progress.is_read else None
    left = wide + 2
    _tile(canvas, left, left + third - 1, "● WORK", len(works), NOW, _longest(stage, works, third))
    _tile(canvas, left + third + 1, left + 2 * third, "○ IDLE", len(rests), SOFT, _longest(stage, rests, third))
    _tile(canvas, left + 2 * third + 2, right, "✓ DONE TODAY", done, TEXT, [] if view.progress.is_read else ["not", "read yet"])
    if away := today.total() - sum(today[name] for name in {row.project for row in view.rows}):
        canvas.title(TILES, left + 2 * third + 2, right, [(f"{away} in other projects" if third >= 26 else f"{away} elsewhere", SOFT)])
    return shown


def _longest(stage: Stage, rows: list[Row], third: int) -> list[str]:
    if not rows:
        return []
    name = team.called(rows[0])
    return [name if len(rows) == 1 and width_of(name) <= third - 13 else "longest", lasts(stage.lasted(rows[0]))]


def _tile(canvas: Canvas, left: int, right: int, title: str, count: int | None, style: str, words: list[str]) -> None:
    canvas.box(left, 1, right, TILES, FRAME)
    canvas.title(1, left, right, [(title, strong(style))])
    at = left + 3
    if count is not None:
        at = _large(canvas, 3, at, count, style) if 8 * len(str(count)) + 2 <= right - left - 2 else _medium(canvas, 4, at, count, style)
    for line, text in enumerate(words):
        if right - at - 1 >= width_of(text):
            canvas.put(4 + line, at + 1, text, SOFT if line else TEXT)


def _waits(canvas: Canvas, right: int, stage: Stage) -> list[str]:
    waiting = stage.waiting
    asking = [row for row in stage.view.rows if asked(row)]
    if asking and not waiting:
        _asked(canvas, right, asking, stage)
        return []
    if not waiting:
        canvas.box(0, 1, right, TILES, FRAME)
        canvas.title(1, 0, right, [("WAITS FOR YOU", strong(TEXT))])
        at = _large(canvas, 3, 4, 0, HALF) + 1
        canvas.put(4, at, "Nobody is known to wait for you." if stage.view.failed else "Nobody waits for you.", strong(WHITE))
        for line, text in enumerate(_history(stage)):
            canvas.put(6 + line, at, clip(text, right - at - 1), SOFT)
        return []
    canvas.box(0, 1, right, TILES, HOT, 2)
    canvas.title(1, 0, right, [("! WAITS FOR YOU", strong(HOT))])
    at = _large(canvas, 3, 4, len(waiting), HOT) + 1
    if len(waiting) == 1:
        return _one(canvas, at, right, waiting[0], stage)
    shown, listed = [], waiting[:4]
    names = min(max(width_of(team.called(row)) for row in listed), 26)
    for line, row in enumerate(listed, 3):
        canvas.places[line].append((1, right, row.number))
        ago = lasts(stage.lasted(row))
        canvas.put(line, at, f"{number(row):>3}", strong(HOT))
        canvas.put(line, at + 5, middle(team.called(row), names), strong(HOT))
        room = right - 3 - width_of(ago) - (at + names + 7)
        asks = team.asks(row)
        canvas.put(line, at + names + 7, clip(asks, room), WHITE)
        canvas.put(line, right - 2 - width_of(ago), ago, strong(HOT))
        if width_of(asks) <= room:
            shown += attention.held(row)
    more = [f"+{len(waiting) - 4} more"] if len(waiting) > 4 else []
    chosen = next((row for row in waiting if stage.chosen is not None and stage.chosen.key == row.key), None)
    keys = [f"[{attention.NEXT}] next", *(attention.ways(chosen, stage) if chosen else [f"[{number(waiting[0])}] choose the oldest"])]
    attention.said(canvas, 7, at, right - 2 - at, [*more, *keys])
    return shown


def _asked(canvas: Canvas, right: int, asking: list[Row], stage: Stage) -> None:
    row = max(asking, key=lambda one: stage.lasted(one) or 0)
    canvas.box(0, 1, right, TILES, ASKED)
    canvas.title(1, 0, right, [("? ASKED YOU, THEN STOPPED", strong(ASKED))])
    at = _large(canvas, 3, 4, len(asking), ASKED) + 1
    for line in range(2, TILES):
        canvas.places[line].append((1, right, row.number))
    ago, room = f"{lasts(stage.lasted(row))} ago", right - 2 - at
    end = canvas.put(3, at, f"{number(row)}  {middle(team.called(row), 40)}", strong(ASKED))
    more = f"   and {len(asking) - 1} more: {', '.join(str(number(one)) for one in asking if one is not row)}" if len(asking) > 1 else ""
    canvas.put(3, end, clip(f"{f' in {visible(row.project)}' if row.project != OTHER else ''}{more}", right - end - width_of(ago) - 4), SOFT)
    canvas.put(3, right - 2 - width_of(ago), ago, ASKED)
    for line, text in enumerate(wrap(asked(row), room, 2)):
        canvas.put(4 + line, at, text, strong(WHITE))
    chosen = stage.chosen is not None and stage.chosen.key == row.key
    attention.said(canvas, 7, at, room, ["[Enter] answer"] if chosen else [f"[{number(row)}] choose"])


def _one(canvas: Canvas, at: int, right: int, row: Row, stage: Stage) -> list[str]:
    for line in range(3, 8):
        canvas.places[line].append((1, right, row.number))
    ago, room = f"for {lasts(stage.lasted(row))}" if stage.lasted(row) is not None else "", right - 2 - at
    end = canvas.put(3, at, f"{number(row)}  {middle(team.called(row), 40)}", strong(HOT))
    end = canvas.put(3, end, f" in {visible(row.project)}" if row.project != OTHER else "", SOFT)
    if begun := lower.starter(row):
        end = canvas.put(3, end + 3, begun, SOFT, max(right - 3 - width_of(ago) - end - 3, 0))
    if len(row.prompts) > 1:
        canvas.put(3, end + 3, f"asks 1 of {len(row.prompts)}", strong(WHITE))
    canvas.put(3, right - 2 - width_of(ago), ago, strong(HOT))
    asks = team.question(row)
    lines = wrap(asks, room, 2)
    for line, text in enumerate(lines):
        canvas.put(4 + line, at, text, strong(WHITE))
    attention.said(canvas, 7, at, room, attention.ways(row, stage))
    return attention.held(row) if " ".join(lines) == asks or "".join(lines) == asks else []


def _history(stage: Stage) -> list[str]:
    found = [(at, at + lasted, event.name) for event in stage.feed.lanes.events(stage.now) if event.at > stage.now - LONGEST and event.before == "waits" and (lasted := event.lasted) is not None for at in (event.at - lasted,)]
    if not found:
        return []
    asked_at, answered, name = max(found)
    total = sum(end - start for start, end, _ in found)
    count = len(found)
    return [f"Last question: {visible(name)} at {time.strftime('%H:%M', time.localtime(asked_at))}, answered after {lasts(answered - asked_at)}.", f"The last 3 hours: {count} question{'' if count == 1 else 's'}, {lasts(total)} of waiting in all."]


def _tone(stage: Stage, row: Row) -> str:
    return HOT if row.waits else ASKED if asked(row) else NOW if row.session.group is Group.WORKING else SOFT


def _state(stage: Stage, row: Row) -> list[tuple[str, str]]:
    ago, still = lasts(stage.lasted(row)), stage.still(row)
    if row.waits:
        works = [("● works on", NOW)] if row.session.group in (Group.WORKING, Group.UNKNOWN) else []
        return [("! WAITS", strong(HOT)), (f"  {ago}", strong(HOT)), *works]
    if asked(row):
        return [("? asked you", strong(ASKED)), (f"  {ago}", ASKED)]
    if row.session.fault:
        return [("× error", strong(HOT)), (f"  {ago}", SOFT)]
    if still is not None:
        return [("◐ quiet", TEXT), (f"  {lasts(still)}", TEXT)]
    if row.session.group is Group.WORKING:
        return [(f"● {ago}", TEXT)]
    return [({Group.IDLE: "○ idle", Group.STOPPED: "× ended"}.get(row.session.group, "× no signal"), SOFT), (f"  {ago}", SOFT)]


def _heads(canvas: Canvas, row: int, grid: Grid, stage: Stage, heads: list[tuple[int, str]]) -> None:
    for at, words in heads:
        canvas.put(row, at, words, SOFT)
    timeline.heads(canvas, row, grid.lane, canvas.columns - grid.lane, stage)


def _task(stage: Stage, row: Row) -> tuple[str, str]:
    title = team.task(stage.view, row)[1]
    fault = f"{visible(row.session.text)}" if row.session.fault else ""
    return (fault or (team.NO_TASK if title is None else title)), HOT if fault else SOFT if title is None or _is_idle(row) else TEXT


def _cells(canvas: Canvas, top: int, plan: Plan, stage: Stage) -> int:
    grid, first = _grid(stage), top + 1
    end = first + plan.cell * len(plan.rows)
    _heads(canvas, top, grid, stage, [(2, "PROJECT"), (grid.number + 2, "NO."), (grid.name + 2, "SESSION AND TASK"), (grid.state + 2, "STATE")])
    if not plan.rows:
        canvas.put(first, 2, team.nobody(stage.view).strip(), SOFT)
        return first + 1
    boxes: list[tuple[str, int, list[Row]]] = []
    for place, row in enumerate(plan.rows):
        name = _box_of(row)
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
    for text in wrap(goal, room, end - at) if goal and end > at else []:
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
    if len(text) == 1:
        _medium(canvas, top, grid.number + 3, number(row), style)
    else:
        _medium(canvas, top, grid.number + 1 if len(text) == 2 else grid.number, number(row), style) if len(text) == 2 else canvas.put(top, grid.number + 2, text, strong(style))
    if stage.typed and text.startswith(stage.typed) and not chosen:
        canvas.put(top + 2, grid.number + 2, f"{stage.typed}…"[:4], strong(WHITE))
    room = grid.state - grid.name - 3
    tool = tool_of(row, 8)
    canvas.put(top, grid.name + 2, middle(team.called(row), room - width_of(tool) - 2), strong(PICK if chosen else HOT if row.waits else NAME))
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
        chosen, colour = row.key == stage.view.chosen, HOT if row.waits else NAME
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
        state = " ".join(text.strip() for text, _ in _state(stage, row)).replace("WAITS ", "").replace("asked you ", "").replace("no signal ", "")
        sign, _, rest = state.partition(" ")
        canvas.put(line, at["state"] + 2, f"{sign} {rest}", strong(HOT) if row.waits else _state(stage, row)[0][1], STATE - 2)
        if sign == "●":
            canvas.put(line, at["state"] + 2, "●", strong(NOW))
        timeline.lane(canvas, line, grid.lane, canvas.columns - grid.lane, row, stage, solid=plan.cell == 2)
    if plan.window and plan.window.scrolls:
        above, below = scrolling.words([scrolling.Item(number(row), "", row.waits) for row in plan.rows], plan.window, len(plan.rows))
        canvas.title(end, 0, grid.lane, [(words, strong(HOT) if coral else TEXT) for words, coral in [*above, *below]])
    if plan.idle:
        return _asleep(canvas, end + 1, plan.idle, stage)
    return end


def _idle_columns(stage: Stage, idle: list[Row]) -> tuple[int, int, int]:
    names = min(max([width_of(team.called(row)) for row in idle], default=8), 24)
    wide = names + 19
    columns = max((stage.columns - 3) // wide, 1)
    return names, (stage.columns - 3) // columns, columns


def _idle_height(stage: Stage, idle: list[Row]) -> int:
    return -(-len(idle) // _idle_columns(stage, idle)[2]) + 2 if idle else 0


def _asleep(canvas: Canvas, top: int, idle: list[Row], stage: Stage) -> int:
    names, wide, columns = _idle_columns(stage, idle)
    high = -(-len(idle) // columns)
    canvas.box(0, top, canvas.columns - 1, top + high + 1, FRAME)
    canvas.title(top, 0, canvas.columns - 1, [("○ IDLE", strong(SOFT))])
    for place, row in enumerate(idle):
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
    usage = right - USAGE + 1
    middle_of = round((usage - 2) * 71 / 116)
    _finished(canvas, top, bottom, middle_of - 1, stage)
    _following(canvas, top, bottom, middle_of + 1, usage - 2, stage)
    _usage(canvas, top, bottom, usage, right, stage)


def _finished(canvas: Canvas, top: int, bottom: int, right: int, stage: Stage) -> None:
    canvas.box(0, top, right, bottom, FRAME)
    canvas.title(top, 0, right, [("JUST FINISHED", strong(WHITE))])
    progress = stage.view.progress
    found = [done for done in progress.finished if stage.now - done.at < DAY][: bottom - top - 1]
    if not found:
        canvas.put(top + 1, 2, "nothing in the last 24 hours" if progress.is_read else "not read yet", SOFT)
        return
    numbers = {name: row for row in stage.view.rows for name in (row.session.name, row.session.id) if name}
    called = [team.called(numbers[done.session]) if done.session in numbers else done.session.replace("-", "", 1) if done.session == "-" else visible(done.session) for done in found]
    names = min(max((width_of(name) for name in called), default=0), 22)
    for line, (done, name) in enumerate(zip(found, called, strict=True), top + 1):
        fresh, row = stage.now - done.at <= timeline.FRESH, numbers.get(done.session)
        canvas.put(line, 2, "✓", strong(WHITE if fresh else NOW))
        canvas.put(line, 4, time.strftime("%H:%M", time.localtime(done.at)), strong(WHITE) if fresh else SOFT)
        canvas.put(line, 10, f"{number(row) if row else '':>3}", strong(NAME) if fresh else HOUR)
        canvas.put(line, 14, middle(name or visible(done.project), names), strong(NAME) if fresh else HOUR)
        canvas.put(line, 16 + names, cut(done.title, right - 17 - names), WHITE if fresh else SOFT)


def _following(canvas: Canvas, top: int, bottom: int, left: int, right: int, stage: Stage) -> None:
    canvas.box(left, top, right, bottom, FRAME)
    canvas.title(top, left, right, [("COMES NEXT", strong(WHITE))])
    progress = stage.view.progress
    order = dict.fromkeys([*(row.project for row in stage.view.rows), *progress.following])
    found = [(name, progress.following[name]) for name in order if name in progress.following]
    if not found:
        canvas.put(top + 1, left + 2, "no record is ready" if progress.is_read else "not read yet", SOFT)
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
    start = top + 1 + (room - 2 * len(limits) + 1) // 2
    for line, (tool, name, meter) in zip(range(start, bottom, 2), limits, strict=False):
        if tool != before:
            canvas.put(line, left + 2, tool, strong(TOOL_COLOURS.get(tool, WHITE)))
        before = tool
        if not isinstance(meter, Meter):
            canvas.put(line, left + 10, clip(meter, right - left - 11), SOFT)
            continue
        canvas.put(line, left + 10, name, TEXT)
        _share(canvas, line, left + 18, BAR, meter.used, _heat(meter))
        said = _used(meter)
        canvas.put(line, left + 34 - width_of(said), said, strong(TEXT if _heat(meter) == USED else _heat(meter)))
        rest = f"until {live._day(meter.resets_at)}" if name == "month" else f"{live._span(meter.resets_at - stage.now)} left"
        canvas.put(line, left + 36, clip(rest, right - left - 37), SOFT)


def _pairs(canvas: Canvas, top: int, bottom: int, left: int, limits: list[tuple[str, str, Meter | str]], stage: Stage) -> None:
    tools = list(dict.fromkeys(tool for tool, _, _ in limits))
    step = 2 if bottom - top >= 2 * len(tools) - 1 else 1
    for line, tool in zip(range(top, bottom, step), tools, strict=False):
        canvas.put(line, left + 2, tool, strong(TOOL_COLOURS.get(tool, WHITE)))
        mine = [(name, meter) for one, name, meter in limits if one == tool]
        for place, (name, meter) in enumerate(mine[:2]):
            at = left + 10 + 20 * place
            if not isinstance(meter, Meter):
                canvas.put(line, at, clip(meter, USAGE - 11), SOFT)
                break
            canvas.put(line, at, {"5 hours": "5h", "week": "7d", "month": "mo"}.get(name, name[:2]), TEXT)
            _share(canvas, line, at + 3, 6, meter.used, _heat(meter))
            canvas.put(line, at + 14 - width_of(_used(meter)), _used(meter), strong(TEXT if _heat(meter) == USED else _heat(meter)))
            canvas.put(line, at + 15, live._span(meter.resets_at - stage.now).split(" ")[0], SOFT)


def _heat(meter: Meter) -> str:
    return WHITE if meter.used >= HOT_FROM else USED


def _used(meter: Meter) -> str:
    return f"{'≥' if meter.floor else ''}{meter.used:.0f}%"


def legend(canvas: Canvas, line: int, stage: Stage) -> int:
    return timeline.key_line(canvas, line, _grid(stage).lane, canvas.columns - 1, stage)
