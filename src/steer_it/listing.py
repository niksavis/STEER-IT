import time
from collections import Counter
from dataclasses import dataclass, field, replace

from steer_it import scrolling, stage, team, timeline
from steer_it.cockpit import ASKED, GUESSED, WORKS_ON, Key, Row, asked, clip, in_chat, middle, not_confirmed, state_of, tool_of, width_of, works_on
from steer_it.frames import FRAME, IDLE, NEED, NOW, PICK, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.guess import MAY_ASK
from steer_it.needs import visible
from steer_it.phrases import question, told, whole
from steer_it.scrolling import Window
from steer_it.session import Group, Kind
from steer_it.stage import Stage, box_of, named, project_tint, span, tint_of

BAND, ROW, LINE = "band", "row", "line"
CORAL = "coral"
UNDERLINED = f"4;1;{WHITE}"
TASK, GOAL, LIST, SPARE = 40, 50, 60, 3
FIXED = 2
ENDED, ALONE = "ended", "one session each"
SINGLES_WIDER, WIDE = 12, 150
HEADS = (("no", "NO."), ("name", "SESSION"), ("project", "PROJECT"), ("state", "STATE"), ("tool", "TOOL"), ("task", "TASK"))


@dataclass(frozen=True)
class Band:
    name: str
    goal: str
    lead: bool = False
    folds: bool = False


Item = tuple[str, Band | Row | str]


@dataclass(frozen=True)
class Plan:
    first: list[Item]
    rest: list[Item]
    height: int
    heights: dict[Key, int]
    tall: int = 1
    window: Window | None = None
    gaps: tuple[int, ...] = ()
    order: tuple[Key, ...] = ()
    tucked: frozenset[Key] = frozenset()
    singles: frozenset[Key] = frozenset()
    left: int = 0
    folds: bool = False
    scroll: scrolling.Scroll = field(default_factory=scrolling.Scroll)

    @property
    def seen(self) -> list[Item]:
        if self.window is None:
            return self.rest
        shown = self.rest[self.window.first : self.window.last]
        title = self.rest[self.window.title][1] if self.window.title >= 0 else None
        return [(BAND, title), *shown] if isinstance(title, Band) else shown


def items(stage: Stage) -> tuple[list[Item], list[Item]]:
    view = stage.view
    leads = [row for row in view.rows if team.lead(row) and row.session.group is not Group.STOPPED]
    others = [row for row in view.rows if row not in leads]
    with_others = {row.project for row in others}
    lead_goal = next((visible(str(goal)) for row in leads if row.project not in with_others and (goal := view.goals.get(row.project))), "")
    first: list[Item] = [(BAND, Band("ORCHESTRATOR", lead_goal, True)), *((ROW, row) for row in leads)]
    if not any(row.told.get("role") == "orchestrator" for row in leads):
        first.insert(1, (LINE, "No Orchestrator runs. [o] start one: it plans the work and directs the sessions"))
    if not any(row.told.get("role") == "overseer" for row in leads):
        first.append((LINE, "No Overseer runs"))
    rest: list[Item] = []
    for project in dict.fromkeys(box_of(row) for row in others):
        goal = "" if project == ENDED else visible(str(view.goals.get(project) or ""))
        rest.append((BAND, Band(project, goal)))
        rest += [(ROW, row) for row in others if box_of(row) == project]
    if view.ended:
        present = {row.key for row in view.rows}
        gone = [(LINE, f"{visible(name)}  ended {time.strftime('%H:%M', time.localtime(seen))}") for key, name, seen in stage.feed.lanes.gone(stage.now) if key not in present]
        if gone and not any(isinstance(one, Band) and one.name == ENDED for _, one in rest):
            rest.append((BAND, Band(ENDED, "")))
        rest += gone
    return first, rest


def plan(stage: Stage, room: int, one_line: bool = False) -> Plan:
    first, rest = items(stage)
    least = 2 if stage.view.details and not one_line else 1
    while len(first) > _count(first) + 1 and _needed(first, _joined(rest)[0], 1) > room:
        first.pop(max(at for at, (kind, _) in enumerate(first) if kind == LINE))
    if len(first) == 1 and rest:
        first = []
    if one_line or _each(first, rest, room) < 2:
        singles, tucked = frozenset[Key](), frozenset[Key]()
        if least == 1:
            rest, singles = _joined(rest)
        folds = _needed(first, rest, least) > room
        order = tuple(one.key for _, one in [*first, *rest] if isinstance(one, Row))
        if folds and not stage.view.idles:
            rest, tucked = _folded(stage, rest, singles)
        return replace(_planned(stage, room, first, rest, least, one_line, singles, tucked, order), folds=folds)
    return _planned(stage, room, first, rest, least, one_line, frozenset(), frozenset())


def _count(found: list[Item]) -> int:
    return sum(kind == ROW for kind, _ in found)


def _needed(first: list[Item], rest: list[Item], least: int) -> int:
    return FIXED + len(first) + len(rest) + (least - 1) * (_count(first) + _count(rest))


def _each(first: list[Item], rest: list[Item], room: int) -> int:
    rows = _count(first) + _count(rest)
    return (room - _needed(first, rest, 0)) // max(rows, 1)


def _boxes(rest: list[Item]) -> list[list[Item]]:
    found: list[list[Item]] = []
    for item in rest:
        if isinstance(item[1], Band) or not found:
            found.append([])
        found[-1].append(item)
    return found


def _joined(rest: list[Item]) -> tuple[list[Item], frozenset[Key]]:
    boxes = _boxes(rest)
    alone = [box for box in boxes if len(box) == 2 and isinstance(box[1][1], Row) and box[1][1].session.group is not Group.STOPPED]
    if len(alone) < 2:
        return rest, frozenset()
    kept = [item for box in boxes if box not in alone for item in box]
    ended = [item for item in kept if item[0] == BAND and isinstance(item[1], Band) and item[1].name == ENDED]
    rows = [box[1] for box in alone]
    least = min(one.number for _, one in rows if isinstance(one, Row))
    later = [box[0] for box in boxes if box not in alone and any(isinstance(one, Row) and one.number > least for _, one in box[:2])]
    at = kept.index([*later, *ended][0]) if later or ended else len(kept)
    return [*kept[:at], (BAND, Band(ALONE, "")), *rows, *kept[at:]], frozenset(one.key for _, one in rows if isinstance(one, Row))


def _is_idle(stage: Stage, row: Row) -> bool:
    return row.session.group is Group.IDLE and not row.waits and not asked(row) and not row.session.fault and row.key != stage.view.chosen


def _folded(stage: Stage, rest: list[Item], singles: frozenset[Key]) -> tuple[list[Item], frozenset[Key]]:
    found: list[Item] = []
    tail: list[Item] = []
    asleep: list[Row] = []
    tucked: set[Key] = set()
    projects = 0
    for box in _boxes(rest):
        rows = [one for _, one in box if isinstance(one, Row)]
        idle = [row for row in rows if _is_idle(stage, row)]
        band = box[0][1]
        if isinstance(band, Band) and band.name == ENDED:
            tail += box
        elif rows and all(row.key in singles for row in rows):
            asleep, projects = [*asleep, *idle], projects + len(idle)
            box = [item for item in box if item[1] not in idle]
            found += box if len(box) > 1 else []
        elif rows and len(idle) == len(rows):
            asleep, projects = [*asleep, *idle], projects + 1
        elif len(idle) > 1:
            tucked |= {row.key for row in idle}
            found += [*(item for item in box if item[1] not in idle), (LINE, f"+{len(idle)} idle")]
        else:
            found += box
    if asleep:
        tucked |= {row.key for row in asleep}
        found.append((BAND, Band(f"{len(asleep)} idle in {projects} project{'' if projects == 1 else 's'}", "", folds=True)))
    return [*found, *tail], frozenset(tucked)


def _planned(stage: Stage, room: int, first: list[Item], rest: list[Item], least: int, one_line: bool, singles: frozenset[Key], tucked: frozenset[Key], order: tuple[Key, ...] = ()) -> Plan:
    rows = [one for _, one in [*first, *rest] if isinstance(one, Row)]
    order = order or tuple(row.key for row in rows)
    needed = _needed(first, rest, least)
    if needed <= room:
        _, scroll = stage.view.scroll.planned(_scrolled(rest, least), least * len(rest), _chosen(stage))
        free = needed if one_line else room
        each, more = divmod(free - _needed(first, rest, 0), max(len(rows), 1))
        most, breaks = 4 if stage.view.details else 3, sum(isinstance(one, Band) for _, one in rest) + 1
        if each >= most:
            each, more = most, min(more + (each - most) * len(rows), breaks)
            free = _needed(first, rest, 0) + each * len(rows) + more
        found = [*first, *rest]
        apart = {one.key for (_, one), (after, _) in zip(found, found[1:], strict=False) if isinstance(one, Row) and after == ROW} if each == 2 else set()
        apart = apart if len(apart) <= more else set()
        more -= len(apart)
        spread = min(more, (SPARE if each < 2 else SPARE - 1) * breaks)
        gaps = tuple(spread // breaks + (place < spread % breaks) for place in range(breaks))
        heights = {row.key: each + (row.key in apart) + (place < more - spread) for place, row in enumerate(rows)}
        return Plan(first, rest, free, heights, 1 if singles else each, gaps=gaps, order=order, tucked=tucked, singles=singles, scroll=scroll)
    space = room - FIXED
    taken = sum(least if kind == ROW else 1 for kind, _ in first)
    before = _count(first)
    while len(first) > 2 and space - taken < 4:
        out = max(place for place, (_, one) in enumerate(first) if place and not (isinstance(one, Row) and one.key == stage.view.chosen))
        taken -= least if first[out][0] == ROW else 1
        first = [*first[:out], *first[out + 1 :]]
    window, scroll = stage.view.scroll.planned(_scrolled(rest, least), max(space - taken, 1), _chosen(stage))
    return Plan(first, rest, room, {row.key: least for row in rows}, least, window, order=order, tucked=tucked, singles=singles, left=before - _count(first), scroll=scroll)


def _chosen(stage: Stage) -> int:
    chosen = stage.chosen
    return stage_number(chosen) if chosen else 0


def _scrolled(rest: list[Item], tall: int) -> list[scrolling.Item]:
    found, project = [], ""
    for _, one in rest:
        project = one.name if isinstance(one, Band) else project
        found.append(scrolling.Item(stage_number(one) if isinstance(one, Row) else 0, project, isinstance(one, Row) and one.waits, tall if isinstance(one, Row) else 1, isinstance(one, str)))
    return found


def _columns(stage: Stage, width: int, plan: Plan) -> dict[str, tuple[int, int]]:
    rows, tall = [row for row in stage.view.rows if row.key not in plan.tucked], plan.tall
    names = max((width_of(team.called(row)) for row in rows), default=8)
    states = max((sum(width_of(text) + 1 for text, _ in state_words(stage, row, 99 if width >= 58 else 0)) for row in rows), default=8)
    number = 6 if stage.last > 99 else 5
    if tall > 1:
        tool, state = 10, max(states + 2, 12)
        sizes = {"no": number, "name": max(width - number - tool - state - 1, 10), "state": state, "tool": tool}
    else:
        sizes = {"no": number, "name": min(max(names + 3, 12), max(width // 3, 14)), "state": max(states, 6) + (3 if width >= 70 else 2), "tool": 9}
        if plan.singles:
            named = max(width_of(visible(row.project)) for row in rows if row.key in plan.singles)
            sizes = {"no": number, "name": min(sizes["name"], 24), "project": min(max(named + 2, 9), 16), "state": sizes["state"], "tool": 9 if width >= 70 else 0}
        sizes["task"] = max(width - 2 - sum(sizes.values()), 0)
    found, at = {}, 1
    for name, size in sizes.items():
        if size >= 20 or size and name != "task":
            found[name] = (at, size)
        at += size
    return found


def _record(row: Row) -> str:
    return visible(str(row.told.get("task") or ""))


def _place(stage: Stage, row: Row) -> str:
    if row.session.kind is Kind.STARTED:
        parent = next((stage_row for stage_row in stage.view.rows if stage_row.name == row.session.parent), None)
        return f"helper of {stage_number(parent)}" if parent else f"helper of {visible(row.session.parent)}" if row.session.parent else "helper"
    way = stage.view.way_of(row.session)
    return "here" if way is not None and way.hosted else "own window" if way is None or way.where else ""


def stage_number(row: Row) -> int:
    return stage.number(row)


def state_words(stage: Stage, row: Row, room: int) -> list[tuple[str, str]]:
    still = stage.still(row)
    lasted = span(stage.lasted(row) if still is None else still)
    time_of = lasted if width_of(lasted) + 13 <= room or not row.waits or asked(row) else lasted.partition(" ")[0]
    if asked(row):
        asks, works = (f"? {MAY_ASK}", GUESSED), works_on(row)
        forms = [[asks, (time_of, SOFT), (WORKS_ON, NOW)], [asks, (WORKS_ON, NOW)], [asks, ("●", NOW)]] if works else [[asks, (time_of, SOFT)]]
        return next((form for form in forms if sum(width_of(text) + 1 for text, _ in form) <= room + 1), forms[-1])
    if row.waits:
        also = [[(f"? {MAY_ASK}", GUESSED)], [("?", GUESSED)]] if in_chat(row) else [[]]
        said = [(f"! {state_of(row)[1].upper()}", strong(NEED)), (time_of, strong(NEED))]
        return next(([*said, *more] for more in also if sum(width_of(text) + 1 for text, _ in [*said, *more]) <= room + 1), [*said, *also[-1]])
    if row.session.fault:
        return [("▲ error", ASKED), (time_of, ASKED)]
    if still is not None:
        return [("◐ quiet", TEXT), (time_of, TEXT)]
    if row.session.group is Group.WORKING:
        return [("● works", strong(NOW)), (time_of, NOW)]
    sign, word, _ = state_of(row)
    return [(f"{'○' if row.session.group is Group.IDLE else '·' if row.session.group is Group.UNKNOWN else sign} {word}", IDLE), (time_of, IDLE)]


def _strip(canvas: Canvas, stage: Stage, cells: dict[str, tuple[int, int]], top: int, right: int, plan: Plan, row: Row) -> None:
    high, chosen, two = plan.heights[row.key], row.key == stage.view.chosen, plan.tall > 1
    line = top
    for place in range(top, top + max(high - 1, 1 + two)):
        canvas.places[place].append((0, canvas.columns, row.number))
        if chosen:
            canvas.put(place, 0, "▌", PICK)
    number, tint = str(stage_number(row)), tint_of(stage, row)[0]
    tone = NEED if row.waits else GUESSED if asked(row) else ASKED if row.session.fault else NOW if row.session.group is Group.WORKING else SOFT
    at, width = cells["no"]
    first = at + width - 1 - len(number)
    canvas.put(line, first, number, strong(tone))
    if stage.typed and number.startswith(stage.typed) and not chosen:
        canvas.put(line, first, stage.typed, UNDERLINED)
    at, width = cells["name"]
    canvas.put(line, at + 1, middle(team.called(row), width - 2), named(row))
    at, end = cells["state"][0] + 1, sum(cells["state"])
    for text, style in state_words(stage, row, end - at):
        at = canvas.put(line, at, text, style, max(end - at, 0)) + 1
    if (left := not_confirmed(row)) and width_of(left) <= end - at:
        canvas.put(line, at, left, SOFT)
    if "tool" in cells:
        at, width = cells["tool"]
        canvas.put(line, at + 1, tool_of(row, max(width - 2, 3)), SOFT)
    if "project" in cells and row.key in plan.singles:
        at, width = cells["project"]
        canvas.put(line, at + 1, middle(visible(row.project), width - 2), tint)
    record, title = team.task(stage.view, row)
    at, width = (cells["name"][0] + 1, right - cells["name"][0] - 2) if two else (cells["task"][0] + 1, min(cells["task"][1] - 2, TASK)) if "task" in cells else (0, 0)
    if width >= 18:
        asks = in_chat(row)
        canvas.put(line + two, at, "".join(question(asks, width) if asks else told(team.NO_TASK if title is None else title, width)), GUESSED if asks else SOFT if title in (None, record) else TEXT)
    if stage.view.details and two and line + 2 < top + high:
        facts = " · ".join(part for part in (_record(row) if title != record else "", _place(stage, row), visible(team.action(row))) if part)
        canvas.put(line + 2, at, clip(facts, width), SOFT)


def _right(columns: int, plan: Plan) -> int:
    wide = timeline.width(columns) - (SINGLES_WIDER if plan.singles and columns >= WIDE else 0)
    return min(LIST - 1, columns - wide - 1) if plan.tall > 1 else columns - wide - 3


def shows_tasks(stage: Stage, plan: Plan) -> bool:
    return plan.tall > 1 or "task" in _columns(stage, _right(stage.columns, plan) + 1, plan)


def _table(canvas: Canvas, stage: Stage, plan: Plan, top: int, tail: list[tuple[str, str, str]]) -> None:
    right = _right(canvas.columns, plan)
    clock, end = right + 1 if plan.tall > 1 else right + 3, top + plan.height - 1
    wide = canvas.columns - clock
    cells = _columns(stage, right + 1, plan)
    boxes: list[tuple[int, Band]] = []
    timeline.heads(canvas, top, clock, wide, stage)
    timeline.grid(canvas, top + 1, end, clock, wide, stage)
    canvas.down(0, top + 1, end, FRAME)
    canvas.across(end, 0, right, FRAME, 2)
    at = top + 1
    for _, one in [*plan.first, *plan.seen]:
        if isinstance(one, Band):
            at += plan.gaps[len(boxes) - 1] if boxes and plan.gaps else 0
            boxes.append((at, one))
            canvas.across(at, 0, right, _tone(one, plan, stage), 2)
        elif isinstance(one, Row):
            high = plan.heights[one.key]
            _strip(canvas, stage, cells, at, right, plan, one)
            timeline.lane(canvas, at + (plan.tall > 1), clock, wide, one, stage, solid=high > 1)
            at += high - 1
        else:
            _said(canvas, at, cells["name"][0] + 1, right - 1, str(one))
        at += 1
    timeline.legend(canvas, end, clock, wide, stage)
    above, below = scrolling.words(_scrolled(plan.rest, plan.tall), plan.window) if plan.window else ([], [])
    waiting = below[1:]
    told = sum(width_of(words) + 3 for words, _ in above)
    for place, (start, band) in enumerate(boxes):
        if band.folds:
            foot(canvas, start, 2, right - 1, [("", band.name, ""), ("i", "show", "i")])
            continue
        room = right - 7 - width_of(band.name) - (told if place == bool(plan.first) else 0)
        goal = whole(f"goal: {band.goal}", room) if band.goal and room > 12 else []
        canvas.title(start, 0, right, [(band.name, strong(_tone(band, plan, stage))), *((text, SOFT) for text in goal)])
    feet = [*_told(waiting), *tail]
    short = [(key, words.removeprefix("show ").removeprefix("hide the "), pressed) for key, words, pressed in feet]
    brief = [(key, words.partition(":")[0], pressed) for key, words, pressed in short]
    kinds = [feet, short, brief, [piece for piece in brief if piece[0] in ("", "e")]]
    hidden = [[("", words, "")] for words in _hidden(plan, stage)] or [[]]
    feet = next((found for said in hidden for way in kinds if _long(found := [*said, *way]) <= right - 2), hidden[-1])
    foot(canvas, end, 2, right - 1, feet)
    for key, words in HEADS:
        if key in cells:
            at, width = cells[key]
            canvas.put(top, at + (key != "no"), clip(words, width - 1) if width > 7 or key == "no" else "", SOFT)
    if plan.left:
        foot(canvas, boxes[0][0], max(right - 12, 14), right + 1, [("", f"+{plan.left} more", "")])
    if above and len(boxes) > bool(plan.first):
        foot(canvas, boxes[bool(plan.first)][0], max(right - told, 14), right + 1, _told(above))
    if plan.window:
        _bar(canvas, top + 1 + sum(plan.tall if kind == ROW else 1 for kind, _ in plan.first), right + (plan.tall == 1), end - 1, plan)


def _hidden(plan: Plan, stage: Stage) -> list[str]:
    if not plan.left and not (plan.window and plan.window.scrolls):
        return []
    shown = {one.key for _, one in [*plan.first, *plan.seen] if isinstance(one, Row)}
    rows = [row for row in stage.view.rows if row.key in {*plan.order, *plan.tucked} - shown]
    asking = [row for row in rows if asked(row)]
    groups = Counter("waits" if row.waits else "error" if row.session.fault else row.session.group for row in rows if row not in asking)
    parts = [f"{len(asking)} {MAY_ASK}"] if asking else []
    parts += [f"{groups[kind]} {word}" for kind, word in (("waits", "waiting"), (Group.WORKING, "work"), (Group.IDLE, "idle"), ("error", "with an error"), (Group.UNKNOWN, "no signal"), (Group.STOPPED, "ended")) if groups[kind]]
    first = [f"{len(rows)} hidden: {parts[0]}, {len(rows) - len(asking)} more"] if asking and len(parts) > 1 else []
    return [f"{len(rows)} hidden: {', '.join(parts)}", *first, f"{len(rows)} hidden"] if rows else []


def _tone(band: Band, plan: Plan, stage: Stage) -> str:
    if band.lead:
        return next((tint_of(stage, one)[0] for _, one in plan.first if isinstance(one, Row)), SOFT)
    return SOFT if band.folds or band.name in (ALONE, ENDED) else project_tint(stage, band.name)[0]


def _said(canvas: Canvas, row: int, at: int, right: int, words: str) -> None:
    before, bracket, after = words.partition("[o]")
    at = canvas.put(row, at, clip(before, right - at), SOFT)
    if bracket and at + 4 < right:
        at = canvas.cap(row, at, "o", pressed="o")
        canvas.put(row, at, after if width_of(after) <= right - at else after.partition(":")[0], SOFT, right - at)


def _told(pieces: list[tuple[str, bool]]) -> list[tuple[str, str, str]]:
    return [("", words, CORAL if coral else "") for words, coral in pieces]


def _bar(canvas: Canvas, top: int, at: int, bottom: int, plan: Plan) -> None:
    if plan.window is None or not plan.window.scrolls:
        return
    looks = {"track": ("│", SOFT), "thumb": ("┃", strong(WHITE)), "waits": ("█", NEED)}
    for place, kind in enumerate(scrolling.bar(_scrolled(plan.rest, plan.tall), plan.window, max(bottom - top + 1, 0))):
        canvas.put(top + place, at, *looks[kind])


def _long(foot: list[tuple[str, str, str]]) -> int:
    return sum(width_of(words) + 3 + (len(key) + 3 if key else 0) for key, words, _ in foot)


def foot(canvas: Canvas, row: int, at: int, right: int, tail: list[tuple[str, str, str]]) -> None:
    for key, words, pressed in tail:
        size = width_of(words) + 2 + (len(key) + 3 if key else 0)
        if at + size > right:
            break
        if key:
            at = canvas.cap(row, canvas.put(row, at, " "), key, pressed=pressed)
        at = canvas.put(row, at, f" {words} ", strong(NEED) if pressed == CORAL else TEXT) + 1


def ended(stage: Stage) -> int:
    present = {row.key for row in stage.view.rows}
    return len({key for key, _, _ in stage.feed.lanes.gone(stage.now)} | stage.view.stopped - present)


def hides(plan: Plan) -> bool:
    return bool(plan.tucked or plan.left or (plan.window and plan.window.scrolls))


def ways(stage: Stage) -> list[tuple[str, str, str]]:
    view = stage.view
    tail: list[tuple[str, str, str]] = []
    if count := ended(stage):
        tail.append(("e", f"hide the {count} ended" if view.ended else f"{count} ended", "e"))
    if view.hidden or view.helpers:
        tail.append(("h", "hide idle helpers" if view.helpers else f"{len(view.hidden)} idle helper{'' if len(view.hidden) == 1 else 's'}", "h"))
    return tail


def draw(canvas: Canvas, top: int, plan: Plan, stage: Stage) -> None:
    view = stage.view
    tail = ways(stage)
    if view.idles and plan.folds:
        tail.append(("i", "fold the idle", "i"))
    elif plan.tucked and not any(isinstance(one, Band) and one.folds for _, one in plan.rest):
        tail.append(("i", f"show {len(plan.tucked)} idle", "i"))
    view.up, view.down = 0, 0
    view.scroll = plan.scroll
    view.order, view.tucked, view.folds = plan.order, plan.tucked, plan.folds
    _table(canvas, stage, plan, top, tail)
