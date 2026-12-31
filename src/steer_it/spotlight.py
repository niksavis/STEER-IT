import time
from dataclasses import dataclass

from steer_it import attention, board, cockpit, front_task, guess_page, letters, live, lower, scrolling, signs, team, timeline
from steer_it.board import lasts
from steer_it.cells import coloured, width_of
from steer_it.cockpit import ASKED, BUSY, GUESSED, Key, Row, asked, clip, middle, tool_of, works_on
from steer_it.counts import head, sign
from steer_it.frames import HALF, HOT, HOUR, IDLE, NOW, PICK, RULE, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.guess import ASKS_YOU, MAY_ASK
from steer_it.needs import visible
from steer_it.phrases import SENTENCE, cut, folded, question, short, told, whole, wrap
from steer_it.progress import midnight
from steer_it.session import Group, Latest
from steer_it.stage import Stage, beside_name, box_of, named, number, project_tint, span, tint_of

LEAST_COLUMNS, LEAST_ROWS, LEAST_BESIDE = 150, 46, 36
CARDS, CARD, TALL, LOW = 12, 16, 18, 8
FEW, FULL, SPLIT, BODY, ROOMY, LONG_BAR = 3, 46, 110, 14, 18, 48
STAGE, LONG_LEAD, EASE = 10, 13, 6
SIGN, LEAST_BESIDE_SIGN, ROOM_TO_NAME, FACTS = 4, 22, 24, 5
NO_RECORD = "no task known: the session holds no record. [b] shows the tasks"
NO_TRACKER = "{missing}: this folder has no work tracker. This makes a folder that has one: steer workspace init FOLDER"
SEE_GOALS = "{words}. [b] opens the page of goals"
START_KEYS = (("[s]", "start a session: choose the folder, the tool and the first message"), ("[o]", "start the Orchestrator: it plans the work and directs the sessions"), ("[?]", "all keys"))
ELSEWHERE = "A session that you start in another terminal on this machine appears here by itself."
ACTIVITY_OFF = "[a] shows its last answer and its last calls"
UNTIMED = "times not known"
FRESH, ABOUT, AREA = 600, 3, 20
WHOLE, NAMED, BESIDE_NAME = 3, 24, 13
VERBS = {"Edit": "edits ", "MultiEdit": "edits ", "Write": "writes ", "Read": "reads ", "Grep": "searches ", "Glob": "searches "}

Box = tuple[str, list[Row]]
Piece = tuple[str, str]
Column = tuple[int, int, int]
NO_MARK: Piece = ("✓", SOFT)


@dataclass(frozen=True)
class Plan:
    lead: int
    pitch: int
    groups: bool
    bands: list[list[Box]]
    full: bool = False


def fits(columns: int, rows: int) -> bool:
    return columns >= LEAST_COLUMNS and rows >= LEAST_ROWS


def draw(canvas: Canvas, bottom: int, stage: Stage) -> list[str]:
    rows, end = board._ordered(stage), bottom - 2
    head(canvas, stage, board._today(stage).total())
    least, found = _least(canvas, end, stage), attention.focus(stage)
    if not rows:
        if stage.view.asks:
            _steer_it(canvas, STAGE, stage)
        elif found:
            _task(canvas, least, found, stage)
        _welcome(canvas, end, stage, least + 2 if stage.view.asks or found else 3)
        if not stage.view.usage:
            _usage(canvas, bottom - 1, stage)
        return []
    under = _under(rows, canvas.columns, stage)
    if under and _plan(rows, canvas.columns, end, least) and not _plan(rows, canvas.columns, end - under, least):
        under = 0
    _task_and_goal(canvas, end - under + 2, end, stage)
    end -= under
    plan = _plan(rows, canvas.columns, end, least)
    if not _shows_meters(plan, stage):
        _usage(canvas, bottom - 1, stage)
    shown = _with_cards(canvas, plan, rows, end, stage) if plan else _with_table(canvas, rows, end, stage, least)
    stage.view.up, stage.view.down = 0, 0
    return shown


def _both(stage: Stage, row: Row) -> list[tuple[str, str, str]]:
    title, goal = team.task(stage.view, row)[1], visible(str(stage.view.goals.get(row.project) or ""))
    return [(name, label, words) for name, label, words in ((f"{number(row)} {team.called(row)}", "Task", title or ""), (visible(row.project), "Goal", goal)) if words]


def _named_by(rows: list[Row]) -> int:
    return min(max(width_of(name) for row in rows for name in (f"{number(row)} {team.called(row)}", visible(row.project))), NAMED)


def _under(rows: list[Row], columns: int, stage: Stage) -> int:
    room = columns - _named_by(rows) - BESIDE_NAME
    high = max(sum(len(wrap(words, room, WHOLE)) for _, _, words in _both(stage, row)) for row in rows)
    return high + 1 if high else 0


def _task_and_goal(canvas: Canvas, top: int, end: int, stage: Stage) -> None:
    row = stage.chosen
    if row is None or top > end:
        return
    named, line = _named_by(board._ordered(stage)), top
    for name, label, words in _both(stage, row):
        canvas.put(line, 3, middle(name, named), strong(WHITE))
        canvas.put(line, 3 + named + 2, label, SOFT)
        for text in wrap(words, canvas.columns - named - BESIDE_NAME, WHOLE):
            canvas.put(line, 1, "▌", PICK)
            canvas.put(line, 3 + named + 8, text, TEXT)
            line += 1


def _welcome(canvas: Canvas, end: int, stage: Stage, top: int = 3) -> None:
    view, room = stage.view, canvas.columns - 6
    letters.draw(canvas, top, 3, "STEER-IT!", PICK, 3)
    line = top + 10
    canvas.put(line, 3, team.nobody(view).strip(), strong(WHITE))
    if view.failed:
        return
    for key, text in START_KEYS:
        line += 2
        canvas.put(line, 3, key, strong(PICK))
        canvas.put(line, 8, text, TEXT)
    for text in [ELSEWHERE] + ([NO_TRACKER.format(missing="No task and no goal")] if not view.tracked else []):
        line += 1
        for part in wrap(text, room, 2):
            line += 1
            canvas.put(line, 3, part, SOFT)
    if view.usage:
        _meters(canvas, line + 2, end, 3, 90, stage)


def _shows_meters(plan: Plan | None, stage: Stage) -> bool:
    return plan is not None and plan.full and stage.view.usage and not stage.waiting and not stage.view.asks and attention.focus(stage) is None


def _least(canvas: Canvas, end: int, stage: Stage) -> int:
    found = attention.focus(stage)
    if found is None:
        return STAGE
    return max(STAGE, min(FACTS + 2 + front_task.wants(found.task, _shape(canvas, STAGE)[1]), end * 3 // 5))


def _plan(rows: list[Row], columns: int, end: int, least: int = STAGE) -> Plan | None:
    count, boxes = len(rows), _boxes(rows)
    if count > CARDS:
        return None
    wide = _width(count, len(boxes), columns)
    for pitch, groups in ((2, False), (1, True), (1, False)):
        room = end - least - 4 - (_places(rows, 0, pitch, groups)[-1])
        if wide >= CARD and room >= TALL:
            return Plan(min(least + max(room - 26, 0), max(LONG_LEAD, least) if count > FEW else least), pitch, groups, [boxes], count <= FEW and wide >= FULL)
        if len(boxes) > 1 and room >= 2 * LOW + EASE * (pitch > 1):
            sizes = [len(rows) for _, rows in boxes]
            first = min(range(1, len(boxes)), key=lambda place: (max(sum(sizes[:place]), sum(sizes[place:])), -place))
            bands = [boxes[:first], boxes[first:]]
            if all(_width(sum(len(rows) for _, rows in band), len(band), columns) >= CARD for band in bands):
                return Plan(min(least + max(room - 24, 0), max(LONG_LEAD, least)), pitch, groups, bands)
    return None


def _places(rows: list[Row], top: int, pitch: int, groups: bool) -> list[int]:
    lines = [top]
    for one, other in zip(rows, rows[1:], strict=False):
        lines.append(lines[-1] + pitch + (groups and box_of(one) != box_of(other)))
    return lines


def _width(count: int, boxes: int, columns: int) -> int:
    return (columns - 1 - 2 * boxes - (count - boxes)) // count


def _boxes(rows: list[Row]) -> list[Box]:
    found: dict[str, list[Row]] = {}
    for row in rows:
        found.setdefault(box_of(row), []).append(row)
    return list(found.items())


def _right(canvas: Canvas, line: int, end: int, text: str, style: str) -> None:
    canvas.put(line, end - width_of(text), text, style)


def _clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def _finishes(stage: Stage, row: Row) -> tuple[str, str]:
    every, start = timeline.finished(stage, row), midnight(stage.now)
    today = [done for done in every if done.at >= start]
    if today:
        return f"{len(today)}, last {_clock(today[0].at)}", f"{len(today)} today"
    return (f"yesterday {_clock(every[0].at)}", "yesterday") if every else ("", "")


def _usage(canvas: Canvas, line: int, stage: Stage) -> None:
    if not stage.view.usage:
        return
    runs = {row.session.tool for row in stage.view.rows}
    found = [limit for limit in lower.limits(stage) if isinstance(limit[2], live.Meter) or limit[0] in runs]
    highest = {tool: name for tool, name, _ in sorted(found, key=lambda one: one[2].used if isinstance(one[2], live.Meter) else 0)}
    pieces: list[tuple[str, str]] = []
    only = [one for one in found if highest[one[0]] == one[1]]
    every, most = {(tool, name) for tool, name, _ in found}, set(highest.items())
    for limits, long, resets in ((found, 10, every), (found, 6, every), (found, 10, most), (found, 6, most), (found, 10, set()), (found, 6, set()), (only, 0, most), (only, 0, set())):
        pieces = _pieces(limits, long, resets, stage)
        if 2 + sum(width_of(text) for text, _ in pieces) <= canvas.columns - 1:
            break
    at = 2
    for text, style in pieces:
        at = canvas.put(line, at, text, style, max(canvas.columns - 1 - at, 0))


def _pieces(limits: list[tuple[str, str, live.Meter | str]], long: int, resets: set[tuple[str, str]], stage: Stage) -> list[tuple[str, str]]:
    pieces, before = [], ""
    for tool, name, meter in limits:
        if tool != before:
            pieces.append((f"{tool} ", strong(TEXT)))
        before = tool
        if not isinstance(meter, live.Meter):
            pieces.append(("usage unknown   ", SOFT))
            continue
        style, used = lower.heat(meter), lower.used_of(meter)
        full = min(max(round(meter.used * long / 100), 1), long)
        pieces += [(f"{name} ", SOFT), ("▄" * full, style), ("▁" * (long - full) + " " * bool(long), HALF)]
        age = lower.age_of(stage, meter)
        said = f"{used}, read {age} ago" if age else f"{used}, {lower.resets_of(stage, name, meter)}" if (tool, name) in resets else used
        pieces += [(f"{board._used(meter)} ", strong(style)), (f"{said}   ", lower.heat(meter, SOFT))]
    return pieces and [*pieces[:-1], (pieces[-1][0].rstrip(), pieces[-1][1])]


def _with_cards(canvas: Canvas, plan: Plan, rows: list[Row], end: int, stage: Stage) -> list[str]:
    stage.view.order, stage.view.tucked, stage.view.folds = tuple(row.key for row in rows), frozenset[Key](), False
    found = attention.focus(stage)
    shown = [] if found or not stage.waiting else _stage(canvas, plan.lead, stage)
    if found:
        _task(canvas, plan.lead, found, stage)
    elif stage.view.asks and not stage.waiting:
        _steer_it(canvas, plan.lead, stage)
    elif not stage.waiting:
        _calm(canvas, plan.lead, stage, _shows_meters(plan, stage))
    lines = _places(rows, plan.lead + 3, plan.pitch, plan.groups)
    _lanes(canvas, plan.lead + 1, rows, lines, stage)
    _cards(canvas, plan, lines[-1] + 2, end, stage)
    return shown


def _finished(stage: Stage, project: str = "") -> list[tuple[str, str, str, str]]:
    rows = {name: row for row in stage.view.rows for name in (row.session.name, row.session.id) if name}
    found = []
    for done in stage.view.progress.finished:
        if stage.now - done.at >= board.DAY or (project and (done.project != project or done.at < midnight(stage.now))):
            continue
        row = rows.get(done.session)
        found.append((_clock(done.at) if done.at >= midnight(stage.now) else time.strftime("%a", time.localtime(done.at)), str(number(row)) if row else "", done.title, project_tint(stage, visible(done.project))[0]))
    return found


def _just(canvas: Canvas, top: int, bottom: int, at: int, room: int, stage: Stage) -> None:
    canvas.put(top, at, "JUST FINISHED", strong(WHITE))
    _list(canvas, top + 1, bottom, at, room, _finished(stage), stage.view.progress.empty("nothing in the last 24 hours"))


def _list(canvas: Canvas, top: int, bottom: int, at: int, room: int, found: list[tuple[str, str, str, str]], nothing: str) -> None:
    if not found:
        canvas.put(top, at, nothing, SOFT)
    line = top
    for clock, own, title, tint in found:
        lines = told(title, room - 11, 2)
        if line + len(lines) - 1 > bottom:
            return
        canvas.put(line, at, timeline.DONE, strong(WHITE))
        canvas.put(line, at + 2, clock, SOFT)
        canvas.put(line, at + 8, f"{own:>2}", strong(tint))
        for text in lines:
            canvas.put(line, at + 11, text, TEXT)
            line += 1


def _limits(stage: Stage) -> list[tuple[str, str, live.Meter | str]]:
    used_by = {row.session.tool for row in stage.view.rows}
    return [limit for limit in lower.limits(stage) if isinstance(limit[2], live.Meter) or limit[0] in used_by]


def _meters(canvas: Canvas, top: int, high: int, at: int, room: int, stage: Stage) -> None:
    canvas.put(top, at, "USAGE", strong(WHITE))
    limits = _limits(stage)
    step, long, before = 2 if 2 * len(limits) - 1 <= high - top else 1, min(max(room - 47 - 10 * any(isinstance(meter, live.Meter) and lower.is_spent(meter) for _, _, meter in limits), 8), LONG_BAR), ""
    for line, (tool, name, meter) in zip(range(top + 1, high + 1, step), limits, strict=False):
        canvas.put(line, at, tool if tool != before else "", strong(TEXT))
        before = tool
        if not isinstance(meter, live.Meter):
            canvas.put(line, at + 9, "not known yet", SOFT)
            continue
        canvas.put(line, at + 9, name, SOFT)
        full = min(max(round(meter.used * long / 100), 1), long)
        canvas.put(line, at + 17, "▄" * full, lower.heat(meter))
        canvas.put(line, at + 17 + full, "▁" * (long - full), HALF)
        _right(canvas, line, at + 17 + long + 6, board._used(meter), strong(lower.heat(meter)))
        ends = at + 17 + long + 7
        canvas.put(line, ends, lower.reading(stage, name, meter, at + room - ends), lower.heat(meter, SOFT))


def _shape(canvas: Canvas, high: int) -> tuple[int, int, int]:
    side = canvas.columns - 44
    room = side - 5 - SIGN
    return side, room, 2 if high >= 12 else 1


def _sign(canvas: Canvas, room: int, most: int, stage: Stage, sums: bool = True) -> tuple[int, int, bool]:
    said, size, named = signs.large(stage.view, room, most, LEAST_BESIDE_SIGN, sums)
    if not said:
        return canvas.put(3, SIGN, signs.words(stage.view, room), strong(signs.tone(stage.view)), room) + 4, size, named
    return letters.draw(canvas, 2, SIGN, said, signs.tone(stage.view), size) + 4, size, named


def _beside(canvas: Canvas, beside: int, room: int, row: Row, large: int, facts: list[str], named: bool, leads: bool = False) -> bool:
    if not named and room - beside >= ROOM_TO_NAME:
        return _named(canvas, beside, room, row, large, facts, leads)
    if not named or any(beside + width_of(text) > room for text in facts):
        return False
    for step, text in enumerate(facts):
        canvas.put(2 + step, beside, text, strong(WHITE) if leads == (step == 0) else SOFT)
    return True


def _below(canvas: Canvas, line: int, room: int, row: Row, facts: list[str]) -> bool:
    end = canvas.put(line, SIGN, f"{number(row)}  ", strong(HOT))
    end = canvas.put(line, end, middle(team.called(row), room // 2), strong(WHITE)) + 3
    said = "   ".join(text for text in facts if text)
    canvas.put(line, end, clip(said, SIGN + room - end), SOFT)
    return end + width_of(said) <= SIGN + room


def _calm(canvas: Canvas, high: int, stage: Stage, meters: bool = False) -> None:
    view, right = stage.view, canvas.columns - 1
    side, room, _ = _shape(canvas, high)
    last = high - 1
    canvas.box(1, 1, right, high, ASKED if signs.tone(view) == ASKED else SOFT)
    line = _nobody(canvas, room, stage)
    for row in [row for row in view.rows if sign(row)[1] == "ERROR"][: last - line + 1]:
        _line_of(canvas, line, SIGN, room, row, stage)
        line += 1
    following = [(project, title) for project, title in view.progress.following.items() if title]
    half = room // 2 if meters and following else 0
    if meters:
        _meters(canvas, line, last, SIGN, min(half - 4 if half else room, 100), stage)
    if following and last - line >= 1:
        _next(canvas, _columns(canvas, line, SIGN + half, room - half, stage), last, following, stage)
    elif not meters and not following and last - line >= 1:
        _so_far(canvas, line, last, SIGN, min(room, SPLIT // 2), stage)
    if view.tracked or any(asked(row) for row in view.rows):
        canvas.down(side - 3, 2, last, HALF)
        _after(canvas, high, side, [], stage)


def _columns(canvas: Canvas, top: int, at: int, room: int, stage: Stage) -> list[Column]:
    calm = signs.calm(stage.view)
    beside = SIGN + (letters.width(_quiet(stage)) + 7 if calm else _unread_width(room, stage) + 3)
    if at != SIGN or beside + LEAST_BESIDE > SIGN + room:
        return [(top, at, room)]
    first = 2 + (len(_last_question(stage)) + 2 if calm and board.questions(stage) else 0)
    return [(top, at, beside - at - 3), (first, beside, SIGN + room - beside)]


def _unread_width(room: int, stage: Stage) -> int:
    said, size, _ = signs.large(stage.view, room, 1)
    return letters.width(said, size) if said else width_of(signs.words(stage.view, room))


def _quiet(stage: Stage) -> str:
    return (signs.words(stage.view) or board.running(stage)).upper()


def _nobody(canvas: Canvas, room: int, stage: Stage) -> int:
    if not signs.calm(stage.view):
        _sign(canvas, room, 1, stage)
        lines = wrap(signs.why(stage.view), _unread_width(room, stage), 2)
        for line, text in enumerate(lines, 6):
            canvas.put(line, SIGN, text, strong(WHITE))
        return 7 + len(lines)
    words = _quiet(stage)
    size = letters.width(words) + 4
    line, beside = letters.cut_out(canvas, 2, SIGN, size, words, SOFT), SIGN + size + 3
    for at, (text, style) in enumerate(_last_question(stage, SIGN + room - beside), 3):
        canvas.put(at, beside, clip(text, SIGN + room - beside), style)
    return line + 1


def _last_question(stage: Stage, room: int = 0) -> list[tuple[str, str]]:
    found = board.questions(stage)
    if not found:
        return []
    start, end, name = max(found, key=lambda one: one[1])
    waited = f" waited {lasts(end - start)}"
    return [("no known question" if any(asked(row) for row in stage.view.rows) else "nothing to answer", strong(TEXT)), (f"last question closed at {_clock(end)}", SOFT), (f"{middle(visible(name), room - width_of(waited))}{waited}", SOFT)]


def _line_of(canvas: Canvas, line: int, at: int, room: int, row: Row, stage: Stage) -> None:
    mark, _, tone = sign(row)
    ago = lasts(stage.lasted(row))
    name = canvas.put(line, at, f"{mark} {number(row):>2} ", strong(tone))
    canvas.put(line, name, middle(team.called(row), at + room - name - width_of(ago) - 1), named(row))
    _right(canvas, line, at + room, ago, tone)
    canvas.places[line].append((at, at + room, row.number))


def _so_far(canvas: Canvas, top: int, high: int, at: int, room: int, stage: Stage) -> bool:
    faults = [row for row in stage.view.rows if sign(row)[1] == "ERROR"]
    works = sorted((row for row in stage.view.rows if sign(row)[1] == "WORKS"), key=lambda row: -(stage.lasted(row) or 0))
    line = top
    for row in faults[: high - line + 1]:
        _line_of(canvas, line, at, room, row, stage)
        line += 1
    given = min(len(works), max(high - line, 0))
    if given:
        canvas.put(line, at, "LONGEST AT WORK", strong(WHITE))
        for row in works[:given]:
            line += 1
            _line_of(canvas, line, at, room, row, stage)
    return bool(faults or given)


def _next(canvas: Canvas, columns: list[Column], high: int, following: list[tuple[str, str]], stage: Stage) -> None:
    top, at, _ = columns[0]
    room = columns[-1][1] + columns[-1][2] - at
    names, half = min(max(width_of(project) for project, _ in following), 18), room // 2 - 2
    ways = [[(top, at, room)], *([column] for column in columns[1:])]
    if room >= SPLIT // 2 and all(whole(title, half - names - 2, 1) for _, title in following):
        ways.insert(1, [(top, at, half), (top, at + half + 4, half)])
    found = [(way, _filled(way, high, names, following, extra)) for extra in (1, 0) for way in ways]
    (first, *_), placed = max(found, key=lambda one: (bool(one[1]) and not one[1][0][3][-1].endswith("…"), len(one[1])))
    after = canvas.put(first[0], first[1], "NEXT TASKS", strong(WHITE)) + 2
    if len(placed) < len(following):
        canvas.put(first[0], after, f"+{len(following) - len(placed)} more, [b] shows all", SOFT)
    for line, left, project, lines in placed:
        canvas.put(line, left, middle(visible(project), names), strong(project_tint(stage, visible(project))[0]))
        for step, text in enumerate(lines):
            canvas.put(line + step, left + names + 2, text, TEXT)


def _filled(columns: list[Column], high: int, names: int, following: list[tuple[str, str]], extra: int) -> list[tuple[int, int, str, list[str]]]:
    free, found = [top + 1 for top, _, _ in columns], []
    for project, title in following:
        for place, (_, at, room) in enumerate(columns):
            lines = told(title, room - names - 2, 1 + extra if found else 3 + extra)
            if free[place] + len(lines) - 1 <= high:
                found.append((free[place], at, project, lines))
                free[place] += len(lines)
                break
    return found


def _named(canvas: Canvas, beside: int, room: int, row: Row, large: int, facts: list[str], leads: bool = False) -> bool:
    size, name = room - beside, team.called(row)
    lines = letters.folded(f"{number(row)} {name.upper()}", size, large)
    for step, text in enumerate(lines):
        letters.draw(canvas, 2 + 3 * step, beside, text, strong(WHITE))
    if not lines:
        named = canvas.put(1 + large, beside, f"{number(row)}  ", strong(HOT))
        canvas.put(1 + large, named, middle(name, room - named), strong(WHITE))
    first, at = (2 + large, beside) if not lines else (5, beside) if large > 1 else (3, beside + letters.width(lines[0]) + 4)
    if len(lines) > 1 or any(at + width_of(text) > room for text in facts):
        return False
    for step, text in enumerate(facts):
        canvas.put(first + step, at, text, strong(WHITE) if leads == (step == 0) else SOFT)
    return True


def _stage(canvas: Canvas, high: int, stage: Stage) -> list[str]:
    waiting, right = stage.waiting, canvas.columns - 1
    row, at = waiting[0], SIGN
    canvas.box(1, 1, right, high, HOT, 2)
    side, room, large = _shape(canvas, high)
    for line in range(2, high):
        canvas.places[line].append((1, side - 3, row.number))
    beside, large, named = _sign(canvas, room, large, stage)
    lasted = stage.lasted(row)
    since = f"for {lasts(lasted)}, since {_clock(stage.now - lasted)}" if lasted is not None else ""
    place, asks = attention.place_of(row), team.question(row)
    about = [("Reason", dict(team.facts(stage.view, row, "")).get("Reason", "")), ("Task", board._task(stage, row)[0]), ("asks", f"1 of {len(row.prompts)}" if len(row.prompts) > 1 else ""), ("Doing", _call(stage, row)), ("Goal", visible(str(stage.view.goals.get(row.project) or "")))]
    known = [(name, words) for name, words in about if words and words != team.NO_TASK]
    lines, line, both = [asks], 2 + letters.height(large) + 1, f"{place}   {since}".strip()
    beneath = [[both], [place], []] if known else [[]]
    placed = next((facts for facts in beneath if large == 1 and _beside(canvas, beside, side - 4, row, large, [asks, *facts], named, True)), None)
    stands = placed == [both]
    if placed == [] and not known:
        canvas.put(line, at, clip(both, room), SOFT)
        stands, line = width_of(both) <= room, line + 1
    if placed is None:
        stands = _beside(canvas, beside, side - 4, row, large, [place, since], named)
        if not stands and (named or side - 4 - beside < ROOM_TO_NAME):
            stands, line = _below(canvas, line, room, row, [place, since]), line + 1
        lines = wrap(asks, room, high - 1 - line)
        for words in lines:
            canvas.put(line, at, words, strong(WHITE))
            line += 1
    for place, (name, words) in enumerate(known):
        kept = sum(later in ("Reason", "Task") for later, _ in known[place + 1 :])
        most = min(ABOUT if name in ("Reason", "Task") else 1, high - 1 - line - kept)
        for step, text in enumerate(told(words, room - 8, most) if most > 0 else []):
            canvas.put(line, at, name if step == 0 else "", SOFT)
            canvas.put(line, at + 8, text, TEXT)
            line += 1
    latest = row.session.latest
    if high - 3 - line >= 3 and latest:
        _said(canvas, line + 1, min(high - 2, line + 6), at, min(room, SPLIT), [visible(text) for text in latest.said if text], latest)
    own = f"[{number(row)}] choose"
    attention.said(canvas, high - 1, at, room, [own, *(part for part in attention.ways(row, stage) if part != own)])
    _right(canvas, high - 1, SIGN + room, "" if stands else since, strong(WHITE))
    canvas.down(side - 3, 2, high - 1, HALF)
    _after(canvas, high, side, waiting[1:], stage)
    return attention.held(row) if " ".join(lines) == asks or "".join(lines) == asks else []


def _steer_it(canvas: Canvas, high: int, stage: Stage) -> None:
    first, rest, keys = attention.asked_by_steer_it(stage.view.asks)
    side, room, large = _shape(canvas, high)
    wide = canvas.columns - 3 - SIGN
    shapes = ((large, room, 1), (1, room, 1), (1, room, 0), (1, wide, 0))
    size, room, gap = next((shape for shape in shapes if len(folded(first, shape[1])) + len(folded(rest, shape[1])) <= high - 2 - letters.height(shape[0]) - shape[2] - 1), shapes[-1])
    canvas.box(1, 1, canvas.columns - 1, high, HOT, 2)
    beside, size, named = _sign(canvas, room, size, stage)
    canvas.put(2, beside, "one question" if named else signs.OWN, strong(HOT))
    canvas.put(3, beside, "" if named else "asks one question", TEXT)
    opened = folded(first, room)
    for line, text in enumerate([*opened, *folded(rest, room)], 2 + letters.height(size) + gap):
        canvas.put(line, SIGN, text, strong(WHITE) if line < 2 + letters.height(size) + gap + len(opened) else TEXT)
    attention.said(canvas, high - 1, SIGN, room, keys)
    if room != wide:
        canvas.down(side - 3, 2, high - 1, HALF)
        _after(canvas, high, side, [], stage)


def _task(canvas: Canvas, high: int, found: front_task.Focus, stage: Stage) -> None:
    side, room, _ = _shape(canvas, high)
    row, who = found.row, attention.whose(found, stage)
    others = [one for one in stage.waiting if row is None or one.key != row.key]
    canvas.box(1, 1, canvas.columns - 1, high, HOT, 2)
    if row is not None:
        for line in range(2, high):
            canvas.places[line].append((1, side - 3, row.number))
    beside, _, named = _sign(canvas, room, 1, stage, False)
    facts = ["   ".join(text for text, _ in who[1 : 2 + bool(found.one_of)]), *([attention.place_of(row)] if row is not None else [])]
    top = FACTS
    if row is None or not _beside(canvas, beside, side - 4, row, 1, facts, named, True):
        at = canvas.put(FACTS, SIGN, who[0][0], strong(HOT), room) + 3
        canvas.put(FACTS, at, "   ".join(facts), strong(WHITE), max(SIGN + room - at, 0))
        top += 1
    for line, pieces in enumerate(front_task.content(found.task, room, high - 1 - top), top):
        attention.write(canvas, line, SIGN, pieces)
    attention.said(canvas, high - 1, SIGN, room, attention.task_ways(found, stage, []), strong(WHITE))
    canvas.down(side - 3, 2, high - 1, HALF)
    _after(canvas, high, side, others, stage)


def _after(canvas: Canvas, high: int, at: int, others: list[Row], stage: Stage) -> None:
    end, line, last = canvas.columns - 2, 2, high - 1
    asking = sorted((row for row in stage.view.rows if asked(row)), key=lambda row: -(stage.lasted(row) or 0))
    rest, heads = [*others, *asking], {}
    if asking:
        heads[asking[0].key] = (f"{len(asking)} {MAY_ASK.upper()}", GUESSED)
    if others:
        heads[others[0].key] = (f"{len(others)} MORE WAITING", strong(HOT))
    room = last - line + 1 - len(heads)
    shown = rest if len(rest) <= room else rest[: max(room - 1, 0)]
    free = room - len(shown) - (len(shown) < len(rest))
    for row in shown:
        if row.key in heads:
            canvas.put(line, at, *heads[row.key])
            line += 1
        _line_of(canvas, line, at, end - at, row, stage)
        most = min(free, 2)
        lines = whole(team.asks(row), end - at - 5, most) if row.waits else question(asked(row), end - at - 5, most) if most else []
        for place, text in enumerate(lines, line + 1):
            canvas.put(place, at + 5, text, SOFT)
            canvas.places[place].append((at, end, row.number))
        line, free = line + 1 + len(lines), free - len(lines)
    if len(shown) < len(rest):
        waits = rest[len(shown)].waits
        canvas.put(line, at, f"+{len(rest) - len(shown)} more", strong(HOT) if waits else GUESSED)
        return
    line += bool(rest)
    if last - line >= 2 and stage.view.tracked:
        _just(canvas, line, last, at, end - at, stage)


def _lanes(canvas: Canvas, top: int, rows: list[Row], lines: list[int], stage: Stage) -> None:
    names = min(max(width_of(team.called(row)) for row in rows), 22)
    left = 7 + names + 2
    size = canvas.columns - left
    plot = timeline._plot(left, size, stage)
    halves = round(2 * (plot.end - plot.start) / timeline.HOUR)
    hours = f"{halves // 2}{'½' if halves % 2 else ''} HOURS" if halves > 2 else "HOUR"
    at = canvas.put(top, 3, f"THE LAST {hours}", strong(SOFT)) + 1
    start = _legend(canvas, top, plot.line, rows, plot, stage)
    canvas.across(top, at, start - 1, RULE)
    timeline.heads(canvas, top + 1, left, size, stage)
    marks = _grid_of(plot)
    tall = len(lines) > 1 and lines[-1] - lines[0] == 2 * (len(lines) - 1)
    for place, (row, line) in enumerate(zip(rows, lines, strict=True)):
        tint = tint_of(stage, row)
        tone = sign(row)[2]
        canvas.put(line, 1, "▌", tint[0])
        canvas.put(line, 2, "▌" if _is_chosen(stage, row) else "", WHITE)
        canvas.put(line, 3, sign(row)[0], strong(tone))
        _right(canvas, line, 6, str(number(row)), strong(tone))
        canvas.put(line, 7, middle(team.called(row), names), named(row))
        _lane(canvas, line, plot, marks, row, tall, stage)
        canvas.places[line].append((1, plot.line, row.number))
        canvas.put(line, plot.line, "▌", PICK)
        if place + 1 < len(rows):
            for between in range(line + 1, lines[place + 1]):
                for mark, style in marks.items():
                    canvas.put(between, mark, "│", style)
                canvas.put(between, plot.line, "▌", PICK)
                if box_of(rows[place + 1]) == box_of(row):
                    canvas.put(between, 1, "▌", tint[0])


def _grid_of(plot: timeline.Plot) -> dict[int, str]:
    lines = {plot.left + place: RULE for place in timeline.faint(plot)}
    return lines | {plot.left + place: HOUR if timeline._is_hour(moment) else HALF for place, moment in timeline._marks(plot)}


def _is_chosen(stage: Stage, row: Row) -> bool:
    return stage.chosen is not None and stage.chosen.key == row.key


def _lane(canvas: Canvas, line: int, plot: timeline.Plot, marks: dict[int, str], row: Row, tall: bool, stage: Stage) -> None:
    bright, dark = tint_of(stage, row)
    for at in range(plot.left, plot.line):
        canvas.put(line, at, "┼" if marks.get(at, RULE) != RULE else "─", HOUR if marks.get(at) == HOUR else HOT if row.waits else HALF)
    high = ("▆", "█") if tall else ("▄", "▆")
    for kind, start, end in timeline._parts(plot, row, stage):
        if kind == timeline.WAIT:
            continue
        first = max(min(round(plot.column(start)), plot.cells - 1), 1)
        last = plot.cells if end >= stage.now else max(round(plot.column(end)), first + 1)
        for cell in range(first, last):
            glyph, style = {
                timeline.WORK: (high[0], bright),
                timeline.NEEDS: (high[1] if coloured() else timeline.PLAIN_WAIT, HOT),
                timeline.ASKS: (high[1] if coloured() else timeline.PLAIN_ASKS, GUESSED),
                timeline.STILL: ("━", dark),
            }.get(kind, (" " if (cell + plot.shift) % 2 else "·", IDLE))
            canvas.put(line, plot.left + cell, glyph, style)
    for done in timeline.finished(stage, row):
        cell = min(int(plot.column(done.at)), plot.cells - 1)
        if cell >= 1:
            canvas.put(line, plot.left + cell, timeline.DONE, strong(WHITE))


def _legend(canvas: Canvas, line: int, end: int, rows: list[Row], plot: timeline.Plot, stage: Stage) -> int:
    seen = timeline.kinds(plot, rows, stage)
    stars = any(done.at >= plot.start for row in rows for done in timeline.finished(stage, row))
    entries = [(timeline.samples("▆", seen.get(timeline.WORK, []), 0, stage), "worked"), ([(timeline.block(timeline.NEEDS), HOT)] if timeline.NEEDS in seen else [], ASKS_YOU), ([(timeline.block(timeline.ASKS), GUESSED)] if timeline.ASKS in seen else [], MAY_ASK), ([(timeline.DONE, strong(WHITE))] if stars else [], "finished"), (timeline.samples("━", seen.get(timeline.STILL, []), 1, stage), "quiet"), ([("· ·", IDLE)] if timeline.DARK in seen else [], "no signal")]
    shown = [(marks, words) for marks, words in entries if marks]
    start = at = end - sum(width_of("".join(mark for mark, _ in marks)) + width_of(words) + 4 for marks, words in shown) + 2
    for marks, words in shown:
        for mark, style in marks:
            at = canvas.put(line, at, mark, style)
        at = canvas.put(line, at + 1, words, SOFT) + 3
    return start


def _call(stage: Stage, row: Row) -> str:
    known = row.session.text if row.session.group is Group.WORKING and row.session.text not in ("", BUSY) else ""
    said = visible(row.session.action or known) or (visible(cockpit._now(row)) if _fresh(stage, row) else "")
    if not said and row.session.group is Group.IDLE and not asked(row):
        return visible(row.session.text)
    tool, colon, rest = said.partition(":")
    if " " in tool:
        return said
    return VERBS.get(tool, "") + rest.strip() if colon and rest.strip() else ""


def _fresh(stage: Stage, row: Row) -> bool:
    at, began = row.told.get("now_at"), stage.feed.lanes.changed(row)
    return isinstance(at, int | float) and at >= max(began or 0, stage.now - FRESH)


def _counts(stage: Stage, name: str, rows: list[Row]) -> tuple[int, int, int]:
    project = rows[0].project if name != "ended" else ""
    done, every = stage.view.progress.done.get(project, (0, 0))
    return done, every, board._today(stage)[project]


def _bricks(canvas: Canvas, top: int, at: int, room: int, most: int, counts: tuple[int, int, int], tint: tuple[str, str], width: int | None) -> tuple[int, Piece, Piece]:
    done, every, today = counts
    today = min(today, done)
    size = min(3, (room + 1) // every - 1) if width is None else width
    size = size if size >= 1 else 0
    step, holds = size + 1, 1
    along = (room + (size > 0)) // step
    while -(-every // holds) > along * most:
        holds += 1
    count, before, now = -(-every // holds), (done - today) // holds, done // holds
    now = count if done == every else now
    before = now - 1 if today and before == now and now else before
    full, rest = ("▆" * size, "▁" * size) if size else ("▌", "▖")
    marks = [(full, tint[1])] * before + [(full, tint[0])] * (now - before) + [(rest, HALF)] * (count - now)
    for place, (mark, style) in enumerate(marks):
        row, column = divmod(place, along)
        canvas.put(top + row, at + column * step, mark, style)
    return holds, marks[0], (full if now > before else "✓", strong(tint[0]))


def _scale(canvas: Canvas, line: int, at: int, holds: int, first: Piece) -> None:
    mark, style = first
    canvas.put(line, canvas.put(line, canvas.put(line, at, " "), mark, style), f" = {holds} tasks ", SOFT)


def _frame(canvas: Canvas, left: int, top: int, right: int, bottom: int, name: str, tint: tuple[str, str], told: str = "") -> None:
    canvas.box(left, top, right, bottom, tint[0])
    told = next((said for said in (told, told.replace(" of ", "/")) if width_of(name) + width_of(said) + 7 <= right - left), "") if told else ""
    room = right - left - 3 - (width_of(told) + 3 if told else 0)
    canvas.put(top, left + 1, f" {middle(name, room - (1 if told else 2))} ", strong(tint[0]))
    if told:
        _right(canvas, top, right - 1, f" {told} ", SOFT)


def _cards(canvas: Canvas, plan: Plan, top: int, end: int, stage: Stage) -> dict[Key, tuple[int, int]]:
    bands = plan.bands
    room, places = end - top + 1, dict[Key, tuple[int, int]]()
    highs = [room] if len(bands) == 1 else [room // 2 + room % 2, room // 2]
    for band, high in zip(bands, highs, strict=True):
        count = sum(len(rows) for _, rows in band)
        free = canvas.columns - 1 - 2 * len(band) - (count - len(band))
        each, spare = divmod(free, count)
        left, place = 1, 0
        laid = list[tuple[str, list[Row], list[int]]]()
        for name, rows in band:
            laid.append((name, rows, [each + (place + step >= count - spare) for step in range(len(rows))]))
            place += len(rows)
        aims = _aims(laid, high, stage) if len(bands) == 1 and not plan.full else 0
        foot = max(_foot(stage, name, rows, sum(sizes) + len(sizes) - 3, high - 3).high for name, rows, sizes in laid) if plan.full else 0
        for name, rows, sizes in laid:
            right = left + sum(sizes) + len(sizes)
            if plan.full:
                _full_project(canvas, left, top, right, top + high - 1, name, rows, sizes, foot, stage)
            else:
                _project(canvas, left, top, right, top + high - 1, name, rows, sizes, aims, stage)
            at = left + 1
            for row, size in zip(rows, sizes, strict=True):
                places[row.key] = (top - 1, at + 1)
                at += size + 1
            left = right + 1
        top += high
    return places


def _aims(laid: list[tuple[str, list[Row], list[int]]], high: int, stage: Stage) -> int:
    goals = max(len(wrap(_goal(stage, name, rows), sum(sizes) + len(sizes) - 3, high)) for name, rows, sizes in laid)
    cards = max(5 + works_on(row) + len(wrap(board._task(stage, row)[0], size - 2, high)) for _, rows, sizes in laid for row, size in zip(rows, sizes, strict=True))
    return max(min(goals, max(high - 5 - cards, 5)), 2)


def _goal(stage: Stage, name: str, rows: list[Row]) -> str:
    goal = visible(str(stage.view.goals.get(rows[0].project) or "")) if name != "ended" else ""
    return f"goal: {goal}" if goal else stage.view.no_goal


def _project(canvas: Canvas, left: int, top: int, right: int, bottom: int, name: str, rows: list[Row], sizes: list[int], aims: int, stage: Stage) -> None:
    tint, inner = project_tint(stage, name), right - left - 1
    counts = _counts(stage, name, rows)
    done, every, today = counts
    count = f"{done} of {every}" if every else ""
    tall, goal = bool(aims), _goal(stage, name, rows)
    foot = bottom - max(aims + 3, 8) if tall else bottom - 2
    lines = wrap(goal, inner - 2, aims) if tall else []
    count_at = foot + 1 + max(len(lines), 2)
    holds, first, mark = _bricks(canvas, count_at + 1 if tall else bottom - 1, left + 2, inner - 2, min(bottom - count_at - 1, 4) if tall else 1, counts, tint, 2 if tall else None) if every else (1, NO_MARK, NO_MARK)
    told = next((text for text in (f"{count} done", count) if width_of(name + text) + 7 <= inner), count) if every else "no goal"
    _frame(canvas, left, top, right, bottom, name, tint, "" if tall else told)
    at = left + 1
    for place, (row, size) in enumerate(zip(rows, sizes, strict=True)):
        if place:
            canvas.down(at - 1, top + 1, foot - 1 if tall else foot, tint[1])
        for line in range(top + 1, foot + (not tall)):
            canvas.places[line].append((at, at + size, row.number))
        _edge(canvas, at, top + 1, foot + (not tall), row)
        (_card if tall else _low_card)(canvas, at + 1, top + 1, size - 2, foot - 1 if tall else foot + 1, row, tint, stage)
        if row.waits:
            _red(canvas, at - 1, top, at + size, foot, tall)
        at += size + 1
    if tall:
        canvas.across(foot, left + 1, right - 1, tint[1])
        for line, text in enumerate(lines, foot + 1):
            canvas.put(line, left + 2, text, TEXT if goal.startswith("goal: ") else SOFT)
        _done(canvas, count_at, left + 2, inner - 2, counts, mark if every else ("✓", strong(tint[0])))
    at = left + 1 if tall or not (every and today) else canvas.put(bottom, left + 1, f" {mark[0]} {today} today ", mark[1])
    if holds > 1 and at + width_of(f" {first[0]} = {holds} tasks ") <= right:
        _scale(canvas, bottom, at, holds, first)


def _edge(canvas: Canvas, at: int, top: int, end: int, row: Row) -> None:
    mark, tone = _solid(row), sign(row)[2]
    for line in range(top, end if mark and not row.waits else top):
        canvas.put(line, at, "▌" if mark == "█" else "┃", tone)


def _solid(row: Row) -> str:
    return "█" if row.waits else "━" if asked(row) or row.session.fault or row.session.group is Group.WORKING else ""


def _fill(canvas: Canvas, line: int, start: int, end: int, row: Row) -> None:
    canvas.put(line, start + 1, _solid(row) * max(end - start - 1, 0), sign(row)[2])


def _red(canvas: Canvas, left: int, top: int, right: int, bottom: int, closed: bool) -> None:
    canvas.across(top, left, right, HOT, 2)
    canvas.down(left, top, bottom, HOT, 2)
    canvas.down(right, top, bottom, HOT, 2)
    if closed:
        canvas.across(bottom, left, right, HOT, 2)


def _full_project(canvas: Canvas, left: int, top: int, right: int, bottom: int, name: str, rows: list[Row], sizes: list[int], high: int, stage: Stage) -> None:
    tint, inner, foot = project_tint(stage, name), right - left - 1, bottom - 1 - high
    held = _foot(stage, name, rows, inner - 2, bottom - top - 2)
    _draw_foot(canvas, foot, left + 2, inner - 2, bottom, held, _counts(stage, name, rows), tint, stage)
    _frame(canvas, left, top, right, bottom, name, tint)
    at = left + 1
    for place, (row, size) in enumerate(zip(rows, sizes, strict=True)):
        if place:
            canvas.down(at - 1, top + 1, foot - 1, tint[1])
        for line in range(top + 1, foot):
            canvas.places[line].append((at, at + size, row.number))
        _edge(canvas, at, top + 1, foot, row)
        _full_card(canvas, at + 1, top + 1, size - 2, foot - 1, row, tint, stage)
        if row.waits:
            _red(canvas, at - 1, top, at + size, foot, True)
        at += size + 1
    canvas.across(foot, left + 1, left + inner, tint[1])


@dataclass(frozen=True)
class Foot:
    high: int
    project: str
    goal: str
    aims: list[str]
    bricks: int
    found: list[tuple[str, str, str, str]]
    listed: int


def _done(canvas: Canvas, line: int, at: int, room: int, counts: tuple[int, int, int], fresh: Piece) -> None:
    done, every, today = counts
    mark, style = fresh
    finished = f"{mark} {today} today" if today else ""
    totals = (f"{done} of {every} done  ", f"{done} of {every}  ", f"{done} of {every} ", f"{done}/{every} ") if every else ("",)
    total = next((text for text in totals if width_of(text + finished) <= room), None)
    if total is None:
        total, finished = totals[-2], ""
    canvas.put(line, canvas.put(line, at, total, strong(WHITE), room), finished, style, room)


def _foot(stage: Stage, name: str, rows: list[Row], room: int, space: int) -> Foot:
    if not stage.view.tracked:
        knows = any(board._task(stage, row)[0] != team.NO_TASK for row in rows)
        words = wrap(NO_TRACKER.format(missing="No goal" if knows else "No task and no goal"), room, 3)
        return Foot(len(words), "", "", words, 0, [], 0)
    own = _own(room)
    project = rows[0].project if name != "ended" else ""
    goal = visible(str(stage.view.goals.get(project) or ""))
    aims = wrap(f"goal: {goal}" if goal else SEE_GOALS.format(words=stage.view.no_goal), own, 4) if project else []
    bricks = min(-(-_counts(stage, name, rows)[1] * 3 // (own + 1)), 3)
    found = _finished(stage, project) if project else []
    high, listed = len(aims) + 1 + bricks, max(len(found), 1) + 1
    if own < room:
        listed = min(listed, high + 3, space - BODY)
        return Foot(max(high, listed), project, goal, aims, bricks, found, listed if project and listed > 1 else 0)
    listed = min(listed + 1, 8, space - ROOMY - high)
    listed = listed if project and listed > 2 else 0
    return Foot(high + listed, project, goal, aims, bricks, found, listed)


def _own(room: int) -> int:
    return room * 54 // 100 if room >= SPLIT else room


def _draw_foot(canvas: Canvas, foot: int, at: int, room: int, bottom: int, held: Foot, counts: tuple[int, int, int], tint: tuple[str, str], stage: Stage) -> None:
    line, own = foot + 1, _own(room)
    for text in held.aims:
        canvas.put(line, at, text, TEXT if held.goal else SOFT)
        line += 1
    if not stage.view.tracked:
        return
    done, every, today = counts
    end = canvas.put(line, at, f"{done} of {every} done", strong(WHITE)) + 3 if every else at
    mark, style = "✓", strong(tint[0])
    if held.bricks:
        holds, first, (mark, style) = _bricks(canvas, line + 1, at, own, 3, counts, tint, 2)
        if holds > 1:
            _scale(canvas, bottom, at - 1, holds, first)
    canvas.put(line, end, f"{mark} {today} today" if today else "", style)
    if held.listed:
        beside, first = (at + own + 3, foot + 1) if own < room else (at, line + held.bricks + 2)
        canvas.put(first, beside, "DONE TODAY", strong(WHITE))
        nothing = stage.view.progress.empty("nothing yet")
        _list(canvas, first + 1, bottom - 1, beside, at + room - beside, held.found, nothing)


def _full_card(canvas: Canvas, at: int, top: int, room: int, bottom: int, row: Row, tint: tuple[str, str], stage: Stage) -> None:
    sign_of, word, tone = sign(row)
    split, own = room >= SPLIT, _own(room)
    for line in range(top, top + 3):
        canvas.put(line, at - 1, "▌" if _is_chosen(stage, row) else "", WHITE)
    end = canvas.put(top, at, f"{number(row)} ", named(row))
    canvas.put(top, end, middle(team.called(row), at + own - end), named(row))
    end = canvas.put(top + 1, at, f"{sign_of} {word}", strong(tone)) + 2
    end = canvas.put(top + 1, end, lasts(stage.lasted(row)), strong(tone) if row.waits else TEXT) + 2
    if row.waits and row.session.group is Group.WORKING:
        end = canvas.put(top + 1, end, "works on", NOW) + 2
    elif not row.waits and row.session.group is Group.UNKNOWN and end + width_of(UNTIMED) <= at + own:
        canvas.put(top + 1, end, UNTIMED, SOFT)
    _fill(canvas, top + 1, end - 2, at + own, row)
    end = canvas.put(top + 2, at, tool_of(row, 12), SOFT) + 2
    finishes = next((words for words in _finishes(stage, row) if width_of(words) <= at + own - end - 2), "")
    canvas.put(top + 2, end, f"{timeline.DONE} {finishes}" if finishes else "", SOFT)
    line = top + 3
    task, style = board._task(stage, row)
    if task == team.NO_TASK:
        task, style = (NO_RECORD if stage.view.tracked else ""), SOFT
    begun = lower.starter(row)
    for text in wrap(task, own, 4 - bool(begun)) if task else []:
        line += 1
        canvas.put(line, at, text, style)
    if begun:
        line += 1
        canvas.put(line, at, middle(begun, own), SOFT)
    line += 2
    latest = row.session.latest
    said = [visible(text) for text in (latest.said if latest else (() if asked(row) or row.session.group is not Group.IDLE else (row.session.text,))) if text]
    if split:
        canvas.down(at + own + 1, top, bottom, HALF)
        _said(canvas, line, bottom, at, own, said, latest)
        _calls(canvas, top, bottom, at + own + 3, room - own - 3, row, latest, stage)
        return
    lines = sum(len(folded(text, room - 2)) for text in said)
    free = bottom - line + 1
    given = min(lines + 2, max((free * 3 + 4) // 5, free - len(latest.calls) - 1 if latest else free)) if said else 0
    _said(canvas, line, line + given - 2, at, room, said, latest)
    _calls(canvas, line + given, bottom, at, room, row, latest, stage)


def _said(canvas: Canvas, top: int, bottom: int, at: int, room: int, said: list[str], latest: Latest | None) -> None:
    if not said or bottom <= top:
        return
    end = canvas.put(top, at, "LAST ANSWER", strong(WHITE)) + 2
    canvas.put(top, end, _clock(latest.said_at) if latest and latest.said_at else "", SOFT)
    parts, high = [SENTENCE.split(text) for text in said], bottom - top
    while (count := sum(map(len, parts))) and len(shown := [line for part in parts for line in folded(" ".join(part), room - 2)]) > high:
        if count == 1:
            shown = [f"… {shown[-high]}", *shown[len(shown) - high + 1 :]]
            break
        parts = [parts[0][1:], *parts[1:]] if len(parts[0]) > 1 else parts[1:]
    for line, text in enumerate(shown, top + 1):
        canvas.put(line, at, text, TEXT)


def _calls(canvas: Canvas, top: int, bottom: int, at: int, room: int, row: Row, latest: Latest | None, stage: Stage) -> None:
    if latest is None:
        words = _call(stage, row)
        if words and row.session.group is not Group.IDLE and top < bottom:
            canvas.put(top, at, "DOING", strong(WHITE))
            for text in wrap(words, room, min(bottom - top, 3)):
                top += 1
                canvas.put(top, at, text, TEXT)
            top += 2
        if row.session.tool == "claude" and top <= bottom and not stage.feed.reading:
            canvas.put(top, at, clip(ACTIVITY_OFF, room), SOFT)
    if latest is None or not latest.calls or bottom <= top:
        return
    canvas.put(top, at, "LAST CALLS", strong(WHITE))
    for place, (line, call) in enumerate(zip(range(top + 1, bottom + 1), latest.calls, strict=False)):
        is_open = place == 0 and call.took is None
        took = ("waits" if row.session.group is Group.WAITING else "now" if row.session.group is Group.WORKING else "") if is_open else _took(call.took)
        canvas.put(line, at, _clock(call.at) if call.at is not None else "", SOFT)
        canvas.put(line, at + 7, cut(visible(call.text), room - 15), TEXT)
        _right(canvas, line, at + room, took, strong(HOT if took == "waits" else NOW) if is_open else SOFT)


def _took(seconds: float | None) -> str:
    return "" if seconds is None else f"{max(round(seconds), 1)} s" if seconds < 60 else lasts(seconds)


def _name(name: str, room: int) -> list[str]:
    if width_of(name) <= room:
        return [name]
    places = [place + 1 for place, character in enumerate(name) if character in "-_. " and place < room]
    return [name[: places[-1]].rstrip(), middle(name[places[-1] :], room)] if places else [middle(name, room)]


def _asks(text: str, room: int, most: int) -> tuple[list[str], bool]:
    lines = question(text, room, max(most, 1))
    if "".join(lines).replace(" ", "") == text.replace(" ", ""):
        return lines, True
    return lines if lines[-1].endswith("…") else [*lines[:-1], cut(f"{lines[-1]} …", room)], False


def _read_all(canvas: Canvas, line: int, at: int, end: int, row: Row, stage: Stage) -> int:
    chosen = _is_chosen(stage, row)
    keys = "[d]" if chosen else f"[{number(row)}] [d]"
    words = lower.READ_ALL if at + width_of(f"{keys} {lower.READ_ALL}") <= end else ""
    start = end - width_of(f"{keys} {words}".rstrip())
    place = start if chosen else canvas.cap(line, start, str(number(row))) + 1
    canvas.cap(line, place, "d", words, SOFT, "d" if chosen else "")
    return start


def _card(canvas: Canvas, at: int, top: int, room: int, bottom: int, row: Row, tint: tuple[str, str], stage: Stage) -> None:
    mark, word, tone = sign(row)
    for line in range(top, top + 4):
        canvas.put(line, at - 1, "▌" if _is_chosen(stage, row) else "", WHITE)
    beside = canvas.put(top, at, f"{number(row)} ", named(row))
    for line, text in enumerate(_name(team.called(row), at + room - beside), top):
        canvas.put(line, beside, text, named(row))
    filled = canvas.put(top + 2, at, f"{mark} {word}", strong(tone))
    tool, ago = tool_of(row, 7), lasts(stage.lasted(row)).replace(" days", "d")
    end = canvas.put(top + 3, at, ago, strong(tone) if row.waits else TEXT)
    _right(canvas, top + 3, at + room, tool if end + 1 + width_of(tool) <= at + room else "", SOFT)
    also = works_on(row)
    works = "● works on" if also else ""
    is_tight = also and bottom - top < 8 and width_of(f"{mark} {word} {works}") <= room
    if is_tight:
        _right(canvas, top + 2, at + room, works, NOW)
    else:
        _fill(canvas, top + 2, filled, at + room, row)
        canvas.put(top + 4, at, works, NOW)
    head_at = top + 5 + (also and not is_tight) - (bool(asked(row)) and bottom - top < 7)
    most = 3 if bottom - top < 20 else 4
    free = bottom - head_at + 1
    calls, is_whole = _asks(asked(row), room, min(most, free - 2)) if asked(row) else ([], True)
    is_whole = is_whole and not (asked(row) and guess_page.tells_more(row))
    done = next((words for words in _finishes(stage, row) if width_of(words) <= room - 2), "")
    task, style = board._task(stage, row)
    lines = wrap(task, room, max(free - (len(calls) + 2 if calls else 0), 1))[: max(free - len(calls) - 1, 0) if calls else None]
    line = head_at
    for text in lines:
        canvas.put(line, at, text, style)
        line += 1
    left = bottom - line - 1 - bool(done)
    if not calls and left > 0:
        calls = short(_call(stage, row), room, min(most, left))
    if calls:
        line += line + len(calls) < bottom
        canvas.put(line, at, MAY_ASK if asked(row) else "last step", SOFT)
        if not is_whole:
            _read_all(canvas, line, at + width_of(MAY_ASK) + 1, at + room, row, stage)
        for text in calls:
            line += 1
            canvas.put(line, at, text, TEXT)
        line += 1
    if done and line <= bottom and not _did(canvas, line, bottom, at, room, row, stage):
        line += line < bottom
        canvas.put(line, at, timeline.DONE, strong(WHITE))
        canvas.put(line, at + 2, done, SOFT)


def _did(canvas: Canvas, top: int, last: int, at: int, room: int, row: Row, stage: Stage) -> bool:
    every, start = timeline.finished(stage, row), midnight(stage.now)
    today = sum(done.at >= start for done in every)
    line, shown = top, False
    for done in every:
        lines = whole(done.title, room, min(last - line - 1, 4))
        if not lines:
            break
        line += 1
        clock = _clock(done.at) if done.at >= start else f"yesterday {_clock(done.at)}"
        canvas.put(line, at, timeline.DONE, strong(WHITE))
        end = canvas.put(line, at + 2, clock, TEXT)
        count = "" if shown or not today else f"{today} today"
        _right(canvas, line, at + room, count if end + 1 + width_of(count) <= at + room else "", SOFT)
        for text in lines:
            line += 1
            canvas.put(line, at, text, SOFT)
        line, shown = line + 1, True
    return shown


def _low_card(canvas: Canvas, at: int, top: int, room: int, bottom: int, row: Row, tint: tuple[str, str], stage: Stage) -> None:
    mark, word, tone = sign(row)
    beside = canvas.put(top, at, f"{number(row)} ", named(row))
    for line in range(top, top + 3):
        canvas.put(line, at - 1, "▌" if _is_chosen(stage, row) else "", WHITE)
    width = room
    canvas.put(top, beside, middle(team.called(row), at + room - beside), named(row))
    ago = lasts(stage.lasted(row))
    word, brief = word if row.waits else word.lower(), span(stage.lasted(row))
    task, style = board._task(stage, row)
    free = max(bottom - top - 3, 1)
    calls, is_whole = _asks(asked(row), room, min(free - 1, 3)) if asked(row) else (short(_call(stage, row), room, 3), True)
    works = "● works" if works_on(row) else ""
    said = next((text for text in (f"{mark} {word} {ago}", f"{mark} {word} {brief}", f"{mark} {word} {brief.partition(' ')[0]}", f"{mark} {word}", f"{mark} {ago}") if width_of(text) <= width), mark)
    filled = canvas.put(top + 1, at, said, named(row))
    _fill(canvas, top + 1, filled, at + width, row)
    lines = wrap(task, room, max(free - len(calls), 1))[: free - len(calls)] if asked(row) else wrap(task, room, free)
    calls = calls if len(lines) + len(calls) <= free else []
    edge = at + width if is_whole else _read_all(canvas, top + 2, at + width_of(tool_of(row, width)) + 1, at + width, row, stage) - 1
    end = canvas.put(top + 2, at, tool_of(row, width) if at + width_of(tool_of(row, width)) <= edge else "", SOFT)
    canvas.put(top + 2, end + 1, works if end + 8 <= edge else "", NOW)
    line = top + 3 + (len(lines) + len(calls) + 1 + bool(calls) <= free)
    for words in lines:
        canvas.put(line, at, words, style)
        line += 1
    line += len(lines) + len(calls) + 1 <= free
    for words in calls:
        canvas.put(line, at, words, TEXT if asked(row) else SOFT)
        line += 1


def _with_table(canvas: Canvas, rows: list[Row], end: int, stage: Stage, least: int = STAGE) -> list[str]:
    waiting, task = stage.waiting, attention.focus(stage)
    idle = [row for row in rows if board._is_idle(row)]
    busy = [row for row in rows if not board._is_idle(row)]
    along = (canvas.columns - 4) // 41
    natural = -(-len(idle) // along) + 2 if idle else 0
    known = [(name, found) for name, found in _boxes(rows) if name != "ended"]
    boxes = [(name, found) for name, found in known if _counts(stage, name, found)[1]]
    strip, lead = 3 if boxes else 0, least
    folded = min(natural, max(end - lead - strip - 3 - min(len(busy), 3), 3))
    gaps = sum(box_of(one) != box_of(other) for one, other in zip(busy, busy[1:], strict=False))
    spare = end - lead - strip - folded - 3 - len(busy)
    window, pitch, groups, joint = None, 1, False, 0
    if spare < 0:
        seen = max(len(busy) + spare, 3)
        window = stage.view.scroll.window([scrolling.Item(number(row), "", row.waits) for row in busy], seen, number(stage.chosen) if stage.chosen else 0)
        shown = busy[window.first : window.last]
    else:
        shown = busy
        stage.view.scroll.window([scrolling.Item(number(row), "", row.waits) for row in busy], len(busy), 0)
        if spare >= len(busy) - 1:
            pitch, spare = 2, spare - (len(busy) - 1)
        elif spare >= gaps:
            groups, spare = True, spare - gaps
        more = min(spare, 4) if strip and spare >= 3 else 0
        joint = int(spare - more >= 3)
        strip, lead = strip + more, lead + spare - more - 3 * joint
    stage.view.order, stage.view.tucked, stage.view.folds = tuple(row.key for row in [*busy, *idle]), frozenset[Key](), False
    held = [] if task or not waiting else _stage(canvas, lead, stage)
    if task:
        _task(canvas, lead, task, stage)
    elif stage.view.asks and not waiting:
        _steer_it(canvas, lead, stage)
    elif not waiting:
        _calm(canvas, lead, stage)
    above, below = (window.first, len(busy) - window.last) if window else (0, 0)
    foot = "   ".join(text for text in (f"↑ {above} more" if above else "", f"↓ {below} more" if below else "") if text)
    line = _table(canvas, lead + 1 + joint, shown, pitch, groups, foot, [row for row in busy if row not in shown], stage) + joint
    if idle:
        _idle(canvas, line, folded, along, idle, stage)
    if boxes:
        _strip(canvas, line + folded + joint * bool(idle), strip, boxes, len(known) - len(boxes), stage)
    return held


def _table(canvas: Canvas, top: int, rows: list[Row], pitch: int, groups: bool, foot: str, unseen: list[Row], stage: Stage) -> int:
    left = round(canvas.columns * 108 / 170)
    columns = [1, 7, 34, 44, left - 11, left]
    for at, words in ((3, "NO."), (10, "SESSION"), (36, "TOOL"), (46, "TASK"), (left - 9, "STATE")):
        canvas.put(top, at, words, SOFT)
    size = canvas.columns - left
    timeline.heads(canvas, top, left, size, stage)
    plot = timeline._plot(left, size, stage)
    marks = _grid_of(plot)
    places, rules, line = dict[Key, int](), [], top + 2
    for place, row in enumerate(rows):
        places[row.key] = line
        line += 1
        if place + 1 < len(rows) and (pitch == 2 or groups and box_of(rows[place + 1]) != box_of(row)):
            rules.append(line)
            line += 1
    for at in columns:
        canvas.down(at, top + 1, line, HALF)
    canvas.across(top + 1, 1, plot.line, HALF)
    canvas.across(line, 1, plot.line, HALF)
    for rule in rules:
        canvas.across(rule, 1, plot.line, RULE)
        canvas.put(rule, plot.line, "▌", PICK)
    start = _legend(canvas, line, plot.line, rows, plot, stage) if rows else plot.line
    canvas.put(line, start - 1, " ")
    at = canvas.put(line, 3, f" {foot}: " if foot else "", strong(TEXT))
    before = ""
    for row in sorted(unseen, key=lambda row: (not row.waits, not asked(row), sign(row)[0], number(row))):
        words = f"{sign(row)[0]} {number(row)} " if sign(row)[0] != before else f"{number(row)} "
        if at + width_of(words) + 1 >= start - 1:
            canvas.put(line, at, "… ", SOFT)
            break
        before, at = sign(row)[0], canvas.put(line, at, words, named(row))
    for row in rows:
        _table_row(canvas, places[row.key], left, plot, marks, row, stage)
    return line + 1


def _table_row(canvas: Canvas, line: int, left: int, plot: timeline.Plot, marks: dict[int, str], row: Row, stage: Stage) -> None:
    mark, _, tone = sign(row)
    hot = row.waits
    canvas.places[line].append((1, plot.line, row.number))
    canvas.put(line, 2, "▌" if _is_chosen(stage, row) else "", WHITE)
    canvas.put(line, 3, mark, strong(tone))
    _right(canvas, line, 6, str(number(row)), strong(tone))
    canvas.put(line, 8, *beside_name(stage, row))
    canvas.put(line, 10, middle(team.called(row), 23), named(row))
    canvas.put(line, 36, tool_of(row, 7), SOFT)
    task, style = board._task(stage, row)
    canvas.put(line, 46, "".join(told(task, left - 11 - 47)), strong(WHITE) if hot else style)
    canvas.put(line, left - 9, mark, strong(tone))
    canvas.put(line, left - 7, lasts(stage.lasted(row)).replace(" days", "d"), strong(tone) if hot else tone if asked(row) else TEXT)
    _lane(canvas, line, plot, marks, row, False, stage)
    canvas.put(line, plot.line, "▌", PICK)


def _idle(canvas: Canvas, top: int, high: int, along: int, idle: list[Row], stage: Stage) -> None:
    canvas.box(1, top, canvas.columns - 2, top + high - 1, HALF)
    canvas.put(top, 2, f" ○ {len(idle)} IDLE ", strong(SOFT))
    shown, left = board.fitting(idle, along * (high - 2), stage)
    for place, row in enumerate(shown):
        column, line = divmod(place, high - 2)
        at, line = 3 + column * 41, top + 1 + line
        ago = lasts(stage.lasted(row))
        canvas.put(line, at - 1, "▌" if _is_chosen(stage, row) else "", WHITE)
        _right(canvas, line, at + 4, str(number(row)), strong(SOFT))
        canvas.put(line, at + 5, "▌", tint_of(stage, row)[0])
        tool = tool_of(row, 7)
        canvas.put(line, at + 7, middle(team.called(row), 24 - width_of(tool)), SOFT)
        _right(canvas, line, at + 32, tool, SOFT)
        _right(canvas, line, at + 39, ago, SOFT)
        canvas.places[line].append((at, at + 39, row.number))
    if left:
        canvas.put(top + high - 2, 3 + (along - 1) * 41 + 5, f"+{left} more idle", TEXT)


def _strip(canvas: Canvas, top: int, high: int, boxes: list[Box], bare: int, stage: Stage) -> None:
    most = (canvas.columns - 1) // AREA
    shown = boxes if len(boxes) <= most else boxes[: most - 1]
    count = min(len(boxes), most)
    each, spare = divmod(canvas.columns - 1, count)
    left = 1
    if others := [name for name, _ in boxes[len(shown) :]]:
        start = 1 + each * (count - 1) + max(spare - 1, 0)
        canvas.box(start, top, canvas.columns - 1, top + high - 1, SOFT)
        canvas.title(top, start, canvas.columns - 1, [(f"+{len(others)} project{'s' if len(others) > 1 else ''}", strong(TEXT))])
        for line, text in enumerate(wrap(", ".join(visible(name) for name in others), each - 4, high - 2), top + 1):
            canvas.put(line, start + 2, text, TEXT)
    for place, (name, rows) in enumerate(shown):
        right = left + each + (place >= count - spare) - 1
        tint, counts = project_tint(stage, name), _counts(stage, name, rows)
        _frame(canvas, left, top, right, top + high - 1, name, tint, f"{counts[0]} of {counts[1]}")
        inner = right - left - 3
        holds, first, (mark, style) = _bricks(canvas, top + high - 2, left + 2, inner, 1, counts, tint, None)
        end = canvas.put(top + high - 1, left + 1, f" {mark} {counts[2]} today " if counts[2] else " none today ", style if counts[2] else SOFT)
        rest = f" +{bare} without tasks " if bare else ""
        if place + 1 == len(shown) and rest and end + 1 + width_of(rest) < right:
            canvas.put(top + high - 1, end + 1, rest, SOFT)
        elif holds > 1 and end + 1 + width_of(f" {first[0]} = {holds} tasks ") < right:
            _scale(canvas, top + high - 1, end + 1, holds, first)
        if high >= 6:
            goal = visible(str(stage.view.goals.get(rows[0].project) or ""))
            lines = told(f"goal: {goal}", inner, 2) if goal else [stage.view.no_goal]
            for line, text in enumerate(lines, top + 1):
                canvas.put(line, left + 2, text, TEXT if goal else SOFT)
            following, line = stage.view.progress.following.get(rows[0].project) or "", top + 1 + len(lines)
            coming = whole(following, inner - 5, top + high - 2 - line)
            canvas.put(line, left + 2, "next" if coming else "", SOFT)
            for place_of, text in enumerate(coming, line):
                canvas.put(place_of, left + 7, text, TEXT)
        left = right + 1
