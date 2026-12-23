import time
from collections import Counter
from dataclasses import dataclass

from steer_it import attention, board, cockpit, listing, live, lower, scrolling, team, timeline
from steer_it.board import lasts, wrap
from steer_it.cells import coloured, width_of
from steer_it.cockpit import ASKED, BUSY, OTHER, Key, Row, asked, clip, middle, tool_of
from steer_it.frames import HALF, HOT, HOUR, IDLE, NOW, PICK, RULE, SOFT, TEXT, WARM, WHITE, Canvas, strong
from steer_it.listing import cut
from steer_it.needs import visible
from steer_it.progress import midnight
from steer_it.session import Group, Latest
from steer_it.stage import Stage, number

LEAST_COLUMNS, LEAST_ROWS = 150, 46
CARDS, CARD, TALL, LOW = 12, 16, 18, 8
FEW, FULL, WIDE, SPLIT, BODY, ROOMY, LONG_BAR = 3, 46, 70, 110, 14, 18, 48
LEAD, STAGE, FULL_LEAD, LONG_LEAD = 6, 10, 14, 20
NO_RECORD = "no task known: the session holds no record. [b] shows the tasks"
NO_TRACKER = "{missing}: this folder has no work tracker. This makes a folder that has one: steer workspace init FOLDER"
NO_GOAL = "no goal for today. To set one: steer goal set --repo {project} --goal TEXT --proof COMMAND"
START_KEYS = (("[s]", "start a session: choose the folder, the tool and the first message"), ("[o]", "start the Orchestrator: it plans the work and directs the sessions"), ("[?]", "all keys"))
ELSEWHERE = "A session that you start in another terminal on this machine appears here by itself."
ACTIVITY_OFF = "[a] shows its last answer and its last calls"
PAST, DONE_TODAY = "38;5;138", "38;5;153"
DIMMED = {NOW: "38;5;65", SOFT: "38;5;243"}
TINTS = ((111, 61), (80, 30), (177, 97), (148, 64), (218, 132), (146, 60))
PLAIN = (247, 241)
STAR = "✦"
DIGITS = tuple(board.DIGITS[str(place)] for place in range(10))

Box = tuple[str, list[Row]]


@dataclass(frozen=True)
class Plan:
    lead: int
    pitch: int
    bands: list[list[Box]]
    full: bool = False


def fits(columns: int, rows: int) -> bool:
    return columns >= LEAST_COLUMNS and rows >= LEAST_ROWS


def draw(canvas: Canvas, bottom: int, stage: Stage) -> list[str]:
    rows, end = board._ordered(stage), bottom - 2
    _head(canvas, stage)
    if not rows:
        _welcome(canvas, end, stage)
        if not stage.view.usage:
            _usage(canvas, bottom - 1, stage)
        return []
    plan = _plan(rows, canvas.columns, end)
    if not _shows_meters(plan, stage):
        _usage(canvas, bottom - 1, stage)
    shown = _with_cards(canvas, plan, rows, end, stage) if plan else _with_table(canvas, rows, end, stage)
    stage.view.up, stage.view.down = 0, 0
    return shown


def _welcome(canvas: Canvas, end: int, stage: Stage) -> None:
    view, room = stage.view, canvas.columns - 6
    _calm(canvas, FULL_LEAD, stage, view.usage)
    line = FULL_LEAD + 3
    canvas.across(line - 1, 3, canvas.columns - 3, HALF)
    canvas.put(line, 3, team.nobody(view).strip(), strong(WHITE))
    if view.failed:
        return
    for key, text in START_KEYS:
        line += 2
        canvas.put(line, 3, key, strong(PICK))
        canvas.put(line, 8, text, TEXT)
    told = [ELSEWHERE] + ([NO_TRACKER.format(missing="No task and no goal")] if not view.tracked else [])
    for text in told:
        line += 1
        for part in wrap(text, room, 2):
            line += 1
            canvas.put(line, 3, part, SOFT)


def _shows_meters(plan: Plan | None, stage: Stage) -> bool:
    return plan is not None and plan.full and stage.view.usage and not stage.waiting


def _plan(rows: list[Row], columns: int, end: int) -> Plan | None:
    count, boxes = len(rows), _boxes(rows)
    if count > CARDS:
        return None
    for pitch in (2, 1):
        least = max(LEAD, STAGE - (count - 1) * (pitch - 1))
        room = end - least - 3 - pitch * (count - 1) - 1
        if _width(count, len(boxes), columns) >= CARD and room >= TALL:
            full = count <= FEW and _width(count, len(boxes), columns) >= FULL
            lead = min(least + max(room - 26, 0), max(FULL_LEAD if full else LONG_LEAD, least))
            return Plan(lead, pitch, [boxes], full)
        if len(boxes) > 1 and room >= 2 * LOW + 1:
            sizes = [len(rows) for _, rows in boxes]
            first = min(range(1, len(boxes)), key=lambda place: (max(sum(sizes[:place]), sum(sizes[place:])), -place))
            bands = [boxes[:first], boxes[first:]]
            if all(_width(sum(len(rows) for _, rows in band), len(band), columns) >= CARD for band in bands):
                return Plan(least + max(room - 25, 0), pitch, bands)
    return None


def _width(count: int, boxes: int, columns: int) -> int:
    return (columns - 1 - 2 * boxes - (count - boxes)) // count


def _boxes(rows: list[Row]) -> list[Box]:
    found: dict[str, list[Row]] = {}
    for row in rows:
        found.setdefault(board._box_of(row), []).append(row)
    return list(found.items())


def _tint(stage: Stage, project: str) -> tuple[str, str]:
    place = stage.view.tints.get(project)
    bright, dark = PLAIN if place is None or project == "ended" else TINTS[place % len(TINTS)]
    return f"38;5;{bright}", f"38;5;{dark}"


def _tint_of(stage: Stage, row: Row) -> tuple[str, str]:
    return _tint(stage, board._box_of(row))


def _sign(row: Row) -> tuple[str, str, str]:
    if row.waits:
        return "!", "WAITS", HOT
    if asked(row):
        return "?", "ASKED", ASKED
    if row.session.fault:
        return "▲", "ERROR", ASKED
    return {Group.WORKING: ("●", "WORKS", NOW), Group.IDLE: ("○", "IDLE", SOFT), Group.STOPPED: ("×", "ENDED", SOFT)}.get(row.session.group, ("×", "NO SIGNAL", SOFT))


def _right(canvas: Canvas, line: int, end: int, text: str, style: str) -> None:
    canvas.put(line, end - width_of(text), text, style)


def _scaled(text: str, size: int) -> int:
    return (4 * len(text) - 1) * size


def _giant(canvas: Canvas, top: int, at: int, text: str, style: str, size: int) -> int:
    cells: dict[tuple[int, int], set[int]] = {}
    for digit in text:
        for row, dots in enumerate(DIGITS[int(digit)].split()):
            for column, dot in enumerate(dots):
                for low in range(size * (dot == "#")):
                    for along in range(size):
                        half = 2 * top + row * size + low
                        cells.setdefault((half // 2, at + column * size + along), set()).add(half % 2)
        at += 4 * size
    for (line, column), halves in cells.items():
        canvas.put(line, column, "█" if len(halves) == 2 else "▀" if 0 in halves else "▄", style)
    return at - size


def _clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def _finishes(stage: Stage, row: Row) -> tuple[str, str]:
    every, start = timeline.finished(stage, row), midnight(stage.now)
    today = [done for done in every if done.at >= start]
    if today:
        return f"{len(today)}, last {_clock(today[0].at)}", f"{len(today)} today"
    return (f"yesterday {_clock(every[0].at)}", "yesterday") if every else ("", "")


def _head(canvas: Canvas, stage: Stage) -> None:
    view, right = stage.view, canvas.columns - 2
    clock = time.localtime(stage.now)
    day = f"{time.strftime('%A', clock)} {clock.tm_mday} {time.strftime('%B', clock)}"
    _right(canvas, 0, right, time.strftime("%H:%M", clock), strong(WHITE))
    _right(canvas, 0, right - 7, day, SOFT)
    end = right - 9 - width_of(day)
    at = 2 if view.tabs else canvas.put(0, 2, "STEER-IT!", strong(PICK)) + 3
    count, projects = len(view.rows), len({row.project for row in view.rows})
    parts = [(f"{count} session{'' if count == 1 else 's'} in {projects} project{'' if projects == 1 else 's'}" if count else "no session yet", SOFT)]
    if stage.note and width_of(stage.note) <= end - at - width_of(parts[0][0]) - 27:
        parts.append((stage.note, WARM))
    signs = Counter(_sign(row)[1] for row in view.rows)
    waits, gone = signs["WAITS"], listing.ended(stage)
    parts = [(f"! {waits} {'NEEDS' if waits == 1 else 'NEED'} YOU", strong(HOT)), *parts] if waits else parts
    parts += [("nobody is known to need you", TEXT)] if view.failed and not waits else []
    today = board._today(stage).total()
    parts += [(f"● {signs['WORKS']} work", strong(NOW))] if waits and signs["WORKS"] else []
    parts += [(f"○ {signs['IDLE']} idle", strong(SOFT))] if signs["IDLE"] else []
    parts += [(f"? {signs['ASKED']} asked and stopped", strong(ASKED))] if signs["ASKED"] else []
    parts += [(f"▲ {signs['ERROR']} with an error", strong(ASKED))] if signs["ERROR"] else []
    parts += [(f"× {signs['NO SIGNAL']} no signal", SOFT)] if signs["NO SIGNAL"] else []
    parts += [(f"× {gone} ended", SOFT)] if gone else []
    parts += [(f"✓ {today} done today", strong(DONE_TODAY))] if waits and view.progress.is_read and view.tracked else []
    parts += [(f"[h] {len(view.hidden)} idle helper{'' if len(view.hidden) == 1 else 's'}", SOFT)] if view.hidden else []
    parts += [(f"{view.runs} helper run{'' if view.runs == 1 else 's'}", SOFT)] if view.runs else []
    for text, style in parts:
        if at + width_of(text) > end:
            break
        at = canvas.put(0, at, text, style) + 3


def _usage(canvas: Canvas, line: int, stage: Stage) -> None:
    if not stage.view.usage:
        return
    runs = {row.session.tool for row in stage.view.rows}
    found = [limit for limit in lower.limits(stage) if isinstance(limit[2], live.Meter) or limit[0] in runs]
    highest = {tool: name for tool, name, _ in sorted(found, key=lambda one: one[2].used if isinstance(one[2], live.Meter) else 0)}
    pieces: list[tuple[str, str]] = []
    for limits, long in ((found, 10), (found, 6), (found, 0), ([one for one in found if highest[one[0]] == one[1]], 0)):
        pieces = _pieces(limits, long, stage)
        if 2 + sum(width_of(text) for text, _ in pieces) <= canvas.columns - 1:
            break
    at = 2
    for text, style in pieces:
        at = canvas.put(line, at, text, style, max(canvas.columns - 1 - at, 0))


def _pieces(limits: list[tuple[str, str, live.Meter | str]], long: int, stage: Stage) -> list[tuple[str, str]]:
    pieces, before = [], ""
    for tool, name, meter in limits:
        if tool != before:
            pieces.append((f"{tool} ", strong(TEXT)))
        before = tool
        if not isinstance(meter, live.Meter):
            pieces.append(("usage unknown   ", SOFT))
            continue
        style = WHITE if meter.used >= board.HOT_FROM else TEXT
        full = min(max(round(meter.used * long / 100), 1), long)
        pieces += [(f"{name} ", SOFT), ("▄" * full, style), ("▁" * (long - full) + " " * bool(long), HALF)]
        pieces += [(f"{board._used(meter)} ", strong(style)), (f"{live._span(meter.resets_at - stage.now)} left   ", SOFT)]
    return pieces and [*pieces[:-1], (pieces[-1][0].rstrip(), pieces[-1][1])]


def _with_cards(canvas: Canvas, plan: Plan, rows: list[Row], end: int, stage: Stage) -> list[str]:
    waiting, lanes = stage.waiting, 2 + plan.pitch * (len(rows) - 1)
    first = plan.lead + lanes + 3
    stage.view.order, stage.view.tucked = tuple(row.key for row in rows), frozenset[Key]()
    if not waiting:
        _calm(canvas, plan.lead, stage, _shows_meters(plan, stage))
        _lanes(canvas, plan.lead + 1, rows, plan.pitch, stage)
        _cards(canvas, plan, first, end, stage)
        return []
    high = plan.lead + (plan.pitch - 1) * (len(rows) - 1)
    shown = _stage(canvas, high, stage)
    _lanes(canvas, high + 1, rows, 1, stage)
    places = _cards(canvas, plan, first, end, stage)
    line, at = places[waiting[0].key]
    _link(canvas, high, line, at)
    return shown


def _link(canvas: Canvas, top: int, bottom: int, at: int) -> None:
    canvas.put(top, 0, "┏", strong(HOT))
    for line in range(top + 1, bottom):
        canvas.put(line, 0, "┃", strong(HOT))
    canvas.put(bottom, 0, f"┗{'━' * (at - 1)}▼" if at > 1 else "┗▶", strong(HOT))


def _finished(stage: Stage, project: str = "") -> list[tuple[str, str, str, str]]:
    rows = {name: row for row in stage.view.rows for name in (row.session.name, row.session.id) if name}
    found = []
    for done in stage.view.progress.finished:
        if stage.now - done.at >= board.DAY or (project and (done.project != project or done.at < midnight(stage.now))):
            continue
        row = rows.get(done.session)
        found.append((_clock(done.at) if done.at >= midnight(stage.now) else time.strftime("%a", time.localtime(done.at)), str(number(row)) if row else "", done.title, _tint(stage, visible(done.project))[0]))
    return found


def _just(canvas: Canvas, top: int, bottom: int, at: int, room: int, stage: Stage) -> None:
    canvas.put(top, at, "JUST FINISHED", strong(WHITE))
    _list(canvas, top + 1, bottom, at, room, _finished(stage), "nothing in the last 24 hours" if stage.view.progress.is_read else "not read yet")


def _list(canvas: Canvas, top: int, bottom: int, at: int, room: int, found: list[tuple[str, str, str, str]], nothing: str) -> None:
    if not found:
        canvas.put(top, at, nothing, SOFT)
    for line, (clock, own, title, tint) in zip(range(top, bottom + 1), found, strict=False):
        canvas.put(line, at, STAR, strong(WHITE))
        canvas.put(line, at + 2, clock, SOFT)
        canvas.put(line, at + 8, f"{own:>2}", strong(tint))
        canvas.put(line, at + 11, cut(title, room - 11), TEXT)


def _meters(canvas: Canvas, high: int, at: int, room: int, stage: Stage) -> None:
    canvas.put(2, at, "USAGE", strong(WHITE))
    used_by = {row.session.tool for row in stage.view.rows}
    limits = [limit for limit in lower.limits(stage) if isinstance(limit[2], live.Meter) or limit[0] in used_by]
    step, long, before = 2 if 2 * len(limits) <= high - 3 else 1, min(max(room - 39, 8), LONG_BAR), ""
    for line, (tool, name, meter) in zip(range(4, high + 1, step), limits, strict=False):
        canvas.put(line, at, tool if tool != before else "", strong(TEXT))
        before = tool
        if not isinstance(meter, live.Meter):
            canvas.put(line, at + 9, "not known yet", SOFT)
            continue
        canvas.put(line, at + 9, name, SOFT)
        full = min(max(round(meter.used * long / 100), 1), long)
        canvas.put(line, at + 17, "▄" * full, WHITE if meter.used >= board.HOT_FROM else TEXT)
        canvas.put(line, at + 17 + full, "▁" * (long - full), HALF)
        _right(canvas, line, at + 17 + long + 6, board._used(meter), strong(WHITE if meter.used >= board.HOT_FROM else TEXT))
        left = f"{live._span(meter.resets_at - stage.now)} left"
        ends = at + 17 + long + 8
        whole = f"{left}, {lower.HERE_ONLY}" if name == "month" else left
        canvas.put(line, ends, whole if ends + width_of(whole) <= at + room else left, SOFT)


def _calm(canvas: Canvas, high: int, stage: Stage, meters: bool = False) -> None:
    view, columns = stage.view, canvas.columns
    works = [row for row in view.rows if row.session.group is Group.WORKING and not row.waits]
    longest = lasts(max((stage.lasted(row) or 0 for row in works), default=None)) if works else ""
    done = str(board._today(stage).total()) if view.progress.is_read and view.tracked else ""
    found = _finished(stage)
    last = found[0][0] if found and int(done or 0) else ""
    tiles = [(str(len(works)), NOW, "● WORK", "longest" if longest else "", longest)]
    if view.tracked:
        tiles.append((done, DONE_TODAY, "✓ DONE TODAY", "last at" if last else "" if done else "not read yet", last))
    at, size = 3, 3 if high >= 11 else 2
    for text, style, title, said, when in tiles:
        end = _giant(canvas, 2, at, text, style, size) if text else at
        if size == 3:
            canvas.put(11, at, title, strong(style))
            canvas.put(12, at, f"{said} {when}".strip() if high >= 12 else "", SOFT)
            at = max(end + 9, at + 19)
            continue
        for line, (words, tone) in enumerate(((title, strong(style)), (said, SOFT), (when, TEXT)), 2):
            canvas.put(line, end + 2, words, tone)
        at = end + 13
    middle_of, right_of = round(columns * 63 / 170) if view.tracked else at + 3, round(columns * 118 / 170)
    if meters:
        alone = not any(view.progress.following.values()) and not any(asked(row) for row in view.rows)
        _meters(canvas, high, middle_of, (columns - 2 if alone else right_of - 3) - middle_of, stage)
    elif view.tracked:
        _just(canvas, 2, high, middle_of, right_of - middle_of - 3, stage)
    _next(canvas, high, right_of, stage)


def _next(canvas: Canvas, high: int, at: int, stage: Stage) -> None:
    line, room = 2, canvas.columns - 2 - at
    asking = sorted((row for row in stage.view.rows if asked(row)), key=lambda row: -(stage.lasted(row) or 0))
    for row in asking[: 2 if high >= 12 else 1]:
        ago = lasts(stage.lasted(row))
        _right(canvas, line, at + room, ago, strong(ASKED))
        name = canvas.put(line, at, f"? {number(row)} ASKED YOU  ", strong(ASKED))
        canvas.put(line, name, middle(team.called(row), at + room - name - width_of(ago) - 2), strong(_tint_of(stage, row)[0]))
        canvas.places[line].append((at, at + room, row.number))
        for text in wrap(asked(row), room, 3 if high >= 12 else 1):
            line += 1
            canvas.put(line, at, text, WHITE)
        line += 2 if high >= 12 else 1
    following = [(project, title) for project, title in stage.view.progress.following.items() if title]
    if not following or line >= high:
        return
    canvas.put(line, at, "COMES NEXT", strong(WHITE))
    names = min(max(width_of(project) for project, _ in following), 14)
    for project, title in following:
        line += 1
        if line > high:
            return
        canvas.put(line, at, middle(visible(project), names), strong(_tint(stage, visible(project))[0]))
        canvas.put(line, at + names + 2, cut(title, room - names - 2), TEXT)


def _stage(canvas: Canvas, high: int, stage: Stage) -> list[str]:
    waiting, right = stage.waiting, canvas.columns - 1
    row, others = waiting[0], [*waiting[1:], *sorted((row for row in stage.view.rows if asked(row)), key=lambda row: -(stage.lasted(row) or 0))]
    canvas.box(1, 1, right, high, HOT, 2)
    inner, text = high - 2, str(number(row))
    size = min(inner * 2 // 5, 7)
    while _scaled(text, size) > 42:
        size -= 1
    tall = -(-5 * size // 2)
    _giant(canvas, 2 + (inner - tall) // 2, 5, text, HOT, size)
    at, side = 5 + _scaled(text, size) + 4, canvas.columns - 44
    room = side - 5 - at
    for line in range(2, high):
        canvas.places[line].append((1, side - 3, row.number))
    lasted = stage.lasted(row)
    ago = lasts(lasted)
    end = canvas.put(2, at, "! WAITS FOR YOU", strong(HOT)) + 3
    end = canvas.put(2, end, f"for {ago}" if ago else "", strong(WHITE)) + 3
    end = canvas.put(2, end, f"since {_clock(stage.now - lasted)}" if lasted is not None else "", SOFT) + 3
    if len(row.prompts) > 1:
        canvas.put(2, end, f"asks 1 of {len(row.prompts)}", strong(WHITE), side - 4 - end)
    end = canvas.put(3, at, middle(team.called(row), 40), strong(_tint_of(stage, row)[0]))
    works = "   works on" if row.session.group is Group.WORKING else ""
    canvas.put(3, end, clip(f"{f' in {visible(row.project)}' if row.project != OTHER else ''}   {tool_of(row, 12)}{works}{f'   {begun}' if (begun := lower.starter(row)) else ''}", side - 4 - end), SOFT)
    asks = team.question(row)
    lines = wrap(asks, room, high - 7)
    for line, words in enumerate(lines, 5):
        canvas.put(line, at, words, strong(WHITE))
    line = 5 + len(lines) + 1
    about = [("Reason", dict(team.facts(stage.view, row, "")).get("Reason", "")), ("Task", board._task(stage, row)[0]), ("Last call", _call(row)[1]), ("Goal", visible(str(stage.view.goals.get(row.project) or "")))]
    for name, words in about:
        if words and words != team.NO_TASK and line < high - 2:
            canvas.put(line, at, name, SOFT)
            canvas.put(line, at + 11, cut(words, room - 11), TEXT)
            line += 1
    own = f"[{number(row)}] choose"
    parts = [own, *(part for part in attention.ways(row, stage) if part != own)]
    attention.said(canvas, high - 1, at, room, parts)
    canvas.down(side - 3, 2, high - 1, HALF)
    _after(canvas, high, side, others, stage)
    return attention.held(row) if " ".join(lines) == asks or "".join(lines) == asks else []


def _after(canvas: Canvas, high: int, at: int, others: list[Row], stage: Stage) -> None:
    end, line = canvas.columns - 2, 4
    canvas.put(2, at, "AFTER THIS", strong(WHITE))
    if not others:
        canvas.put(3, at, "nobody else", SOFT)
        line = 5
    room = high - line
    each = 4 if room >= 4 * len(others) - 1 else 3 if room >= 3 * len(others) - 1 else 2
    fits_in = max((room + 1) // each, 1) if others else 0
    shown = others if len(others) <= fits_in else others[: max(room // each, 1) if room % each else max(room // each - 1, 1)]
    for row in shown:
        sign, _, tone = _sign(row)
        ago = lasts(stage.lasted(row))
        name = canvas.put(line, at, f"{sign} {number(row)} ", strong(tone))
        canvas.put(line, name, middle(team.called(row), end - name - width_of(ago) - 1), strong(_tint_of(stage, row)[0]))
        _right(canvas, line, end, ago, strong(tone))
        canvas.places[line].append((at, end, row.number))
        words = team.asks(row) if row.waits else asked(row)
        for place, text in enumerate(wrap(words, end - at - 2, max(each - 2, 1)), 1):
            canvas.put(line + place, at + 2, text, TEXT)
            canvas.places[line + place].append((at, end, row.number))
        line += each
    if len(shown) < len(others):
        canvas.put(high - 1, at, f"+{len(others) - len(shown)} more", strong(WHITE))
        return
    if high - line >= 3 and stage.view.tracked:
        _just(canvas, line, high - 1, at, end - at, stage)


def _lanes(canvas: Canvas, top: int, rows: list[Row], pitch: int, stage: Stage) -> None:
    names = min(max(width_of(team.called(row)) for row in rows), 22)
    left = 7 + names + 2
    size = canvas.columns - left
    plot = timeline._plot(left, size, stage)
    hours = round((plot.end - plot.start) / timeline.HOUR)
    at = canvas.put(top, 3, f"THE LAST {f'{hours} HOURS' if hours > 1 else 'HOUR'}", strong(SOFT)) + 1
    start = _legend(canvas, top, plot.line, rows, plot, stage)
    canvas.across(top, at, start - 1, RULE)
    timeline.heads(canvas, top + 1, left, size, stage)
    marks = _grid_of(plot)
    for place, row in enumerate(rows):
        line, tint = top + 2 + pitch * place, _tint_of(stage, row)
        tone, hot = _sign(row)[2], row.waits
        canvas.put(line, 1, "▌", tint[0])
        canvas.put(line, 2, "▌" if _is_chosen(stage, row) else "", PICK)
        _right(canvas, line, 6, str(number(row)), strong(tone))
        canvas.put(line, 7, middle(team.called(row), names), strong(HOT) if hot else tint[0])
        _lane(canvas, line, plot, marks, row, pitch > 1, stage)
        canvas.places[line].append((1, plot.line, row.number))
        canvas.put(line, plot.line, "▌", PICK)
        if place + 1 < len(rows):
            for between in range(line + 1, line + pitch):
                for mark, style in marks.items():
                    canvas.put(between, mark, "│", style)
                canvas.put(between, plot.line, "▌", PICK)
                if board._box_of(rows[place + 1]) == board._box_of(row):
                    canvas.put(between, 1, "▌", tint[0])


def _grid_of(plot: timeline.Plot) -> dict[int, str]:
    lines = {plot.left + place: RULE for place in timeline.faint(plot)}
    return lines | {plot.left + place: HOUR if timeline._is_hour(moment) else HALF for place, moment in timeline._marks(plot)}


def _is_chosen(stage: Stage, row: Row) -> bool:
    return stage.chosen is not None and stage.chosen.key == row.key


def _lane(canvas: Canvas, line: int, plot: timeline.Plot, marks: dict[int, str], row: Row, tall: bool, stage: Stage) -> None:
    bright, dark = _tint_of(stage, row)
    for at in range(plot.left, plot.line):
        canvas.put(line, at, "┼" if marks.get(at, RULE) != RULE else "─", HOUR if marks.get(at) == HOUR else HALF)
    high = ("▆", "█") if tall else ("▄", "▆")
    for kind, start, end in timeline._parts(plot, row, stage):
        first = max(min(round(plot.column(start)), plot.cells - 1), 1)
        last = plot.cells if end >= stage.now else max(round(plot.column(end)), first + 1)
        for cell in range(first, last):
            now = kind == timeline.WAIT and end >= stage.now and row.waits
            glyph, style = {
                timeline.WORK: (high[0], bright),
                timeline.WAIT: (high[1] if coloured() else timeline.PLAIN_WAIT, HOT if now else PAST),
                timeline.STILL: ("━", dark),
            }.get(kind, (" " if (cell + plot.shift) % 2 else "·", IDLE))
            canvas.put(line, plot.left + cell, glyph, style)
    for done in timeline.finished(stage, row):
        cell = min(int(plot.column(done.at)), plot.cells - 1)
        if cell >= 1:
            canvas.put(line, plot.left + cell, STAR, strong(WHITE))


def _legend(canvas: Canvas, line: int, end: int, rows: list[Row], plot: timeline.Plot, stage: Stage) -> int:
    seen = {("now" if row.waits and until >= stage.now else "past") if kind == timeline.WAIT else kind for row in rows for kind, _, until in timeline._parts(plot, row, stage)}
    stars = any(done.at >= plot.start for row in rows for done in timeline.finished(stage, row))
    bright = _tint_of(stage, rows[0])[0]
    entries = [(timeline.WORK in seen, "▆▆", bright, "worked"), ("past" in seen, "▆▆", PAST, "waited"), ("now" in seen, "██", HOT, "waits"), (stars, STAR, strong(WHITE), "finished"), (timeline.DARK in seen, "· ·", IDLE, "no signal")]
    shown = [(mark, style, words) for is_seen, mark, style, words in entries if is_seen]
    start = at = end - sum(width_of(mark) + width_of(words) + 4 for mark, _, words in shown) + 2
    for mark, style, words in shown:
        at = canvas.put(line, canvas.put(line, at, mark, style) + 1, words, SOFT) + 3
    return start


def _call(row: Row) -> tuple[str, str]:
    if row.session.action:
        return "last call", visible(row.session.action)
    if row.session.group is Group.WORKING and row.session.text not in ("", BUSY):
        return "last call", visible(row.session.text)
    if told := visible(cockpit._now(row)):
        return "now", told
    if row.session.group is Group.IDLE and row.session.text and not asked(row):
        return "said last", visible(row.session.text)
    return "", ""


def _counts(stage: Stage, name: str, rows: list[Row]) -> tuple[int, int, int]:
    project = rows[0].project if name != "ended" else ""
    done, every = stage.view.progress.done.get(project, (0, 0))
    return done, every, board._today(stage)[project]


def _bricks(canvas: Canvas, top: int, at: int, room: int, most: int, counts: tuple[int, int, int], tint: tuple[str, str], width: int | None) -> tuple[int, str]:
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
    for place in range(count):
        row, column = divmod(place, along)
        glyph = ("▆" if place < now else "▁") * size if size else "▌" if place < now else "▖"
        canvas.put(top + row, at + column * step, glyph, tint[1] if place < before else tint[0] if place < now else HALF)
    return holds, "▆" * size if size else "▌"


def _frame(canvas: Canvas, left: int, top: int, right: int, bottom: int, name: str, tint: tuple[str, str], told: str = "") -> None:
    canvas.box(left, top, right, bottom, tint[0])
    room = right - left - 3 - (width_of(told) + 3 if told else 0)
    canvas.put(top, left + 1, f" {middle(name, room - 2)} ", strong(tint[0]))
    if told:
        _right(canvas, top, right - 1, f" {told} ", SOFT)


def _cards(canvas: Canvas, plan: Plan, top: int, end: int, stage: Stage) -> dict[Key, tuple[int, int]]:
    bands = plan.bands
    room, places = end - top + 1, dict[Key, tuple[int, int]]()
    highs = [room] if len(bands) == 1 else [(room - 1) // 2 + (room - 1) % 2, (room - 1) // 2]
    for band, high in zip(bands, highs, strict=True):
        count = sum(len(rows) for _, rows in band)
        free = canvas.columns - 1 - 2 * len(band) - (count - len(band))
        each, spare = divmod(free, count)
        left, place = 1, 0
        wide = next((name for name, rows in band if len(rows) > 1 and _counts(stage, name, rows)[1]), "")
        laid = list[tuple[str, list[Row], list[int]]]()
        for name, rows in band:
            laid.append((name, rows, [each + (place + step >= count - spare) for step in range(len(rows))]))
            place += len(rows)
        foot = max(_foot(stage, name, rows, sum(sizes) + len(sizes) - 3, high - 3).high for name, rows, sizes in laid) if plan.full else 0
        for name, rows, sizes in laid:
            right = left + sum(sizes) + len(sizes)
            if plan.full:
                _full_project(canvas, left, top, right, top + high - 1, name, rows, sizes, foot, stage)
            else:
                _project(canvas, left, top, right, top + high - 1, name, rows, sizes, len(bands) == 1, name == wide, stage)
            at = left + 1
            for row, size in zip(rows, sizes, strict=True):
                places[row.key] = (top - 1, at + 1)
                at += size + 1
            left = right + 1
        top += high + 1
    return places


def _project(canvas: Canvas, left: int, top: int, right: int, bottom: int, name: str, rows: list[Row], sizes: list[int], tall: bool, explains: bool, stage: Stage) -> None:
    tint, inner = _tint(stage, name), right - left - 1
    counts = _counts(stage, name, rows)
    done, every, today = counts
    count = f"{done} of {every}" if every else ""
    told = "" if tall else f"{count or 'no goal'}{f' done  ✓ {today} today' if today and inner > 40 and every else ''}"
    _frame(canvas, left, top, right, bottom, name, tint, told)
    foot = bottom - 8 if tall else bottom - 2
    at = left + 1
    for place, (row, size) in enumerate(zip(rows, sizes, strict=True)):
        if place:
            canvas.down(at - 1, top + 1, foot - 1 if tall else foot, tint[1])
        for line in range(top + 1, foot + (not tall)):
            canvas.places[line].append((at, at + size, row.number))
        (_card if tall else _low_card)(canvas, at + 1, top + 1, size - 2, foot - 1 if tall else foot + 1, row, tint, stage)
        at += size + 1
    if tall:
        canvas.across(foot, left + 1, right - 1, tint[1])
        goal = visible(str(stage.view.goals.get(rows[0].project) or "")) if name != "ended" else ""
        for line, text in enumerate(wrap(goal, inner - 2, 2) if goal else ["no goal for today"], foot + 1):
            canvas.put(line, left + 2, text, TEXT if goal else SOFT)
        end = canvas.put(foot + 3, left + 2, count, strong(WHITE)) + 2 if count else left + 2
        canvas.put(foot + 3, end, f"✓ {today} today" if today else "", strong(tint[0]))
    if every:
        holds, brick = _bricks(canvas, foot + 4 if tall else bottom - 1, left + 2, inner - 2, 4 if tall else 1, counts, tint, 2 if tall else None)
        if holds > 1:
            canvas.put(bottom, left + 1, f" {brick} = {holds} tasks ", SOFT)
        elif tall and explains and inner >= 32:
            end = canvas.put(bottom, left + 2, " ")
            for mark, style, words in (("▆▆", tint[1], "done before"), ("▆▆", tint[0], "today"), ("▁▁", HALF, "to do")):
                end = canvas.put(bottom, canvas.put(bottom, end, mark, style), f" {words}  " if words != "to do" else f" {words} ", SOFT)


def _full_project(canvas: Canvas, left: int, top: int, right: int, bottom: int, name: str, rows: list[Row], sizes: list[int], high: int, stage: Stage) -> None:
    tint, inner, foot = _tint(stage, name), right - left - 1, bottom - 1 - high
    held = _foot(stage, name, rows, inner - 2, bottom - top - 2)
    _draw_foot(canvas, foot, left + 2, inner - 2, bottom, held, _counts(stage, name, rows), tint, stage)
    _frame(canvas, left, top, right, bottom, name, tint)
    at = left + 1
    for place, (row, size) in enumerate(zip(rows, sizes, strict=True)):
        if place:
            canvas.down(at - 1, top + 1, foot - 1, tint[1])
        for line in range(top + 1, foot):
            canvas.places[line].append((at, at + size, row.number))
        _full_card(canvas, at + 1, top + 1, size - 2, foot - 1, row, tint, stage)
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


def _foot(stage: Stage, name: str, rows: list[Row], room: int, space: int) -> Foot:
    if not stage.view.tracked:
        knows = any(board._task(stage, row)[0] != team.NO_TASK for row in rows)
        words = wrap(NO_TRACKER.format(missing="No goal" if knows else "No task and no goal"), room, 3)
        return Foot(len(words), "", "", words, 0, [], 0)
    own = _own(room)
    project = rows[0].project if name != "ended" else ""
    goal = visible(str(stage.view.goals.get(project) or ""))
    aims = wrap(goal or NO_GOAL.format(project=visible(project)), own, 2) if project else []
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
    canvas.put(line, end, f"✓ {today} today" if today else "", strong(tint[0]))
    if held.bricks:
        holds, brick = _bricks(canvas, line + 1, at, own, 3, counts, tint, 2)
        if holds > 1:
            canvas.put(bottom, at - 1, f" {brick} = {holds} tasks ", SOFT)
    if held.listed:
        beside, first = (at + own + 3, foot + 1) if own < room else (at, line + held.bricks + 2)
        canvas.put(first, beside, "DONE TODAY", strong(WHITE))
        nothing = "nothing yet" if stage.view.progress.is_read else "not read yet"
        _list(canvas, first + 1, bottom - 1, beside, at + room - beside, held.found, nothing)


def _full_card(canvas: Canvas, at: int, top: int, room: int, bottom: int, row: Row, tint: tuple[str, str], stage: Stage) -> None:
    sign, word, tone = _sign(row)
    wide, split = room >= WIDE, room >= SPLIT
    size, high = (3, 8) if wide else (2, 5)
    beside = _giant(canvas, top, at, str(number(row)), _tone(stage, row), size) + 2
    for line in range(top, top + high):
        canvas.put(line, at - 1, "▌" if _is_chosen(stage, row) else "", PICK)
    finishes = next((words for words in _finishes(stage, row) if width_of(words) <= at + room - beside - 2), "")
    facts = [(f"{sign} {word}", strong(tone)), (lasts(stage.lasted(row)), strong(tone) if row.waits else TEXT)]
    facts += [("works on", NOW)] if row.waits and row.session.group is Group.WORKING else []
    facts += [(f"{STAR} {finishes}", SOFT)] if finishes else []
    for line, (text, style) in enumerate(facts, top):
        canvas.put(line, beside, text, style)
    canvas.put(top + high - 1, beside, tool_of(row, 12), SOFT)
    own = _own(room)
    edge, line = (beside + 20, top) if wide else (at, top + high + 1)
    canvas.put(line, edge, middle(team.called(row), at + own - edge), strong(HOT if row.waits else tint[0]))
    task, style = board._task(stage, row)
    if task == team.NO_TASK:
        task, style = (NO_RECORD if stage.view.tracked else ""), SOFT
    begun = lower.starter(row)
    for text in wrap(task, at + own - edge, (high - 1 if wide else 4) - bool(begun)) if task else []:
        line += 1
        canvas.put(line, edge, text, style)
    if begun:
        line += 1
        canvas.put(line, edge, middle(begun, at + own - edge), SOFT)
    line = max(line, top + high - 1) + 2
    latest = row.session.latest
    said = [visible(text) for text in (latest.said if latest else (() if asked(row) or row.session.group is not Group.IDLE else (row.session.text,))) if text]
    if split:
        canvas.down(at + own + 1, top, bottom, HALF)
        _said(canvas, line, bottom, at, own, said, latest)
        _calls(canvas, top, bottom, at + own + 3, room - own - 3, row, latest)
        return
    lines = sum(len(attention.folded(text, room - 2)) for text in said)
    free = bottom - line + 1
    given = min(lines + 2, max((free * 3 + 4) // 5, free - len(latest.calls) - 1 if latest else free)) if said else 0
    _said(canvas, line, line + given - 2, at, room, said, latest)
    _calls(canvas, line + given, bottom, at, room, row, latest)


def _said(canvas: Canvas, top: int, bottom: int, at: int, room: int, said: list[str], latest: Latest | None) -> None:
    if not said or bottom <= top:
        return
    end = canvas.put(top, at, "LAST ANSWER", strong(WHITE)) + 2
    canvas.put(top, end, _clock(latest.said_at) if latest and latest.said_at else "", SOFT)
    lines = [line for text in said for line in attention.folded(text, room - 2)]
    shown = lines[-(bottom - top) :]
    if len(shown) < len(lines):
        shown[0] = f"… {shown[0]}"
    for line, text in enumerate(shown, top + 1):
        canvas.put(line, at, text, TEXT)


def _calls(canvas: Canvas, top: int, bottom: int, at: int, room: int, row: Row, latest: Latest | None) -> None:
    if latest is None:
        name, words = _call(row)
        if words and name != "said last" and top < bottom:
            canvas.put(top, at, name.upper(), strong(WHITE))
            for text in wrap(words, room, min(bottom - top, 3)):
                top += 1
                canvas.put(top, at, text, TEXT)
            top += 2
        if row.session.tool == "claude" and top <= bottom:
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


def _number(canvas: Canvas, top: int, at: int, room: int, row: Row, tone: str, stage: Stage) -> tuple[int, int]:
    text = str(number(row))
    size = 2 if room - _scaled(text, 2) >= 8 else 1
    end, high = _giant(canvas, top, at, text, tone, size), 5 if size == 2 else 3
    for line in range(top, top + high):
        canvas.put(line, at - 1, "▌" if _is_chosen(stage, row) else "", PICK)
    return end + 2, high


def _tone(stage: Stage, row: Row) -> str:
    tone = _sign(row)[2]
    return DIMMED.get(tone, tone) if stage.waiting else tone


def _name(name: str, room: int) -> list[str]:
    if width_of(name) <= room:
        return [name]
    places = [place + 1 for place, character in enumerate(name) if character in "-_. " and place < room]
    return [name[: places[-1]].rstrip(), middle(name[places[-1] :], room)] if places else [middle(name, room)]


def _card(canvas: Canvas, at: int, top: int, room: int, bottom: int, row: Row, tint: tuple[str, str], stage: Stage) -> None:
    sign, word, tone = _sign(row)
    beside, _ = _number(canvas, top, at, room, row, _tone(stage, row), stage)
    for line, text in enumerate([f"{sign} NO", "SIGNAL"] if word == "NO SIGNAL" else [f"{sign} {word}"], top):
        canvas.put(line, beside, text, strong(tone))
    line = top + 2 if word == "NO SIGNAL" else top + 1
    canvas.put(line, beside, lasts(stage.lasted(row)), strong(tone) if row.waits else TEXT)
    if row.waits and row.session.group is Group.WORKING:
        canvas.put(line + 1, beside, "works on", NOW)
    canvas.put(top + 4, beside, tool_of(row, room - (beside - at)), SOFT)
    for line, text in enumerate(reversed(_name(team.called(row), room))):
        canvas.put(top + 6 - line, at, text, strong(HOT if row.waits else tint[0]))
    label, call = _call(row)
    calls = wrap(call, room, 2 if bottom - top < 20 else 4) if call else []
    done = next((words for words in _finishes(stage, row) if width_of(words) <= room - 2), "")
    kept = len(calls) + 1 if calls else 0
    left = bottom - (top + 7) + 1 - kept - bool(done) - bool(calls)
    task, style = board._task(stage, row)
    line = top + 7
    for text in wrap(task, room, max(left, 1)):
        canvas.put(line, at, text, style)
        line += 1
    if done and line < bottom - kept:
        canvas.put(line, at, STAR, strong(WHITE))
        canvas.put(line, at + 2, done, SOFT)
    if calls:
        canvas.put(bottom - len(calls), at, label, SOFT)
        for place, text in enumerate(calls, bottom - len(calls) + 1):
            canvas.put(place, at, text, TEXT)


def _low_card(canvas: Canvas, at: int, top: int, room: int, bottom: int, row: Row, tint: tuple[str, str], stage: Stage) -> None:
    sign, word, tone = _sign(row)
    text = str(number(row))
    beside = _giant(canvas, top, at, text, _tone(stage, row), 1) + 2
    for line in range(top, top + 3):
        canvas.put(line, at - 1, "▌" if _is_chosen(stage, row) else "", PICK)
    width = room - (beside - at)
    canvas.put(top, beside, middle(team.called(row), width), strong(HOT if row.waits else tint[0]))
    said = f"{sign} {word if row.waits else word.lower()} {lasts(stage.lasted(row))}"
    canvas.put(top + 1, beside, cut(said, width), strong(tone) if row.waits else tone)
    canvas.put(top + 2, beside, tool_of(row, width), SOFT)
    task, style = board._task(stage, row)
    call = _call(row)[1]
    last = bottom - 1 if call and bottom - top >= 5 else bottom
    for line, words in enumerate(wrap(task, room, max(last - top - 3, 1)), top + 3):
        canvas.put(line, at, words, style)
    if last < bottom:
        canvas.put(bottom - 1, at, cut(call, room), SOFT)


def _with_table(canvas: Canvas, rows: list[Row], end: int, stage: Stage) -> list[str]:
    waiting = stage.waiting
    idle = [row for row in rows if board._is_idle(row)]
    busy = [row for row in rows if not board._is_idle(row)]
    along = (canvas.columns - 4) // 41
    folded = -(-len(idle) // along) + 2 if idle else 0
    boxes = [(name, found) for name, found in _boxes(rows) if name != "ended" and _counts(stage, name, found)[1]]
    strip, lead = 3 if boxes else 0, STAGE
    gaps = sum(board._box_of(one) != board._box_of(other) for one, other in zip(busy, busy[1:], strict=False))
    spare = end - lead - strip - folded - 3 - len(busy)
    window, pitch, groups = None, 1, False
    if spare < 0:
        busy.sort(key=lambda row: (not row.waits, -(stage.lasted(row) or 0) if row.waits else 0))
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
        more = 3 if strip and spare >= 3 else 0
        strip, lead = strip + more, lead + spare - more
    stage.view.order, stage.view.tucked = tuple(row.key for row in [*busy, *idle]), frozenset[Key]()
    held = _stage(canvas, lead, stage) if waiting else []
    if not waiting:
        _calm(canvas, lead, stage)
    told = f"{window.first + 1}-{window.last} of {len(busy)}" if window else ""
    places, line = _table(canvas, lead + 1, shown, pitch, groups, told, stage)
    if idle:
        _idle(canvas, line, folded, along, idle, stage)
    if boxes:
        _strip(canvas, line + folded, strip, boxes, stage)
    if waiting and waiting[0].key in places:
        canvas.put(lead, 0, "┏", strong(HOT))
        for between in range(lead + 1, places[waiting[0].key]):
            canvas.put(between, 0, "┃", strong(HOT))
        canvas.put(places[waiting[0].key], 0, "┗▶", strong(HOT))
    return held


def _table(canvas: Canvas, top: int, rows: list[Row], pitch: int, groups: bool, told: str, stage: Stage) -> tuple[dict[Key, int], int]:
    left = round(canvas.columns * 100 / 170)
    columns = [1, 7, 30, 40, left - 22, left - 11, left]
    for at, words in ((3, "NO."), (9, "SESSION"), (32, "TOOL"), (42, "TASK"), (left - 20, "DONE"), (left - 9, "STATE")):
        canvas.put(top, at, words, SOFT)
    size = canvas.columns - left
    timeline.heads(canvas, top, left, size, stage)
    plot = timeline._plot(left, size, stage)
    marks = _grid_of(plot)
    places, rules, line = dict[Key, int](), [], top + 2
    for place, row in enumerate(rows):
        places[row.key] = line
        line += 1
        if place + 1 < len(rows) and (pitch == 2 or groups and board._box_of(rows[place + 1]) != board._box_of(row)):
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
    canvas.put(line, 3, f" {told} " if told else "", strong(TEXT))
    for row in rows:
        _table_row(canvas, places[row.key], left, plot, marks, row, stage)
    return places, line + 1


def _table_row(canvas: Canvas, line: int, left: int, plot: timeline.Plot, marks: dict[int, str], row: Row, stage: Stage) -> None:
    sign, _, tone = _sign(row)
    tint, hot = _tint_of(stage, row), row.waits
    canvas.places[line].append((1, plot.line, row.number))
    canvas.put(line, 2, "▌" if _is_chosen(stage, row) else "", PICK)
    _right(canvas, line, 6, str(number(row)), strong(tone))
    canvas.put(line, 9, middle(team.called(row), 20), strong(HOT if hot else tint[0]))
    canvas.put(line, 32, tool_of(row, 7), SOFT)
    task, style = board._task(stage, row)
    canvas.put(line, 42, cut(task, left - 22 - 44), strong(WHITE) if hot else style)
    if count := stage.view.progress.done.get(row.project):
        _right(canvas, line, left - 12, f"{count[0]} of {count[1]}", SOFT)
    canvas.put(line, left - 9, sign, strong(tone))
    canvas.put(line, left - 7, lasts(stage.lasted(row)).replace(" days", "d"), strong(tone) if hot else tone if asked(row) else TEXT)
    _lane(canvas, line, plot, marks, row, False, stage)
    canvas.put(line, plot.line, "▌", PICK)


def _idle(canvas: Canvas, top: int, high: int, along: int, idle: list[Row], stage: Stage) -> None:
    canvas.box(1, top, canvas.columns - 2, top + high - 1, HALF)
    canvas.put(top, 2, f" ○ {len(idle)} IDLE ", strong(SOFT))
    for place, row in enumerate(idle):
        column, line = divmod(place, high - 2)
        at, line = 3 + column * 41, top + 1 + line
        ago = lasts(stage.lasted(row))
        canvas.put(line, at - 1, "▌" if _is_chosen(stage, row) else "", PICK)
        _right(canvas, line, at + 4, str(number(row)), strong(SOFT))
        canvas.put(line, at + 5, "▌", _tint_of(stage, row)[0])
        tool = tool_of(row, 7)
        canvas.put(line, at + 7, middle(team.called(row), 24 - width_of(tool)), SOFT)
        _right(canvas, line, at + 32, tool, SOFT)
        _right(canvas, line, at + 39, ago, SOFT)
        canvas.places[line].append((at, at + 39, row.number))


def _strip(canvas: Canvas, top: int, high: int, boxes: list[Box], stage: Stage) -> None:
    most = (canvas.columns - 1) // 24
    shown = boxes[:most]
    each, spare = divmod(canvas.columns - 1, len(shown))
    left = 1
    for place, (name, rows) in enumerate(shown):
        right = left + each + (place >= len(shown) - spare) - 1
        tint, counts = _tint(stage, name), _counts(stage, name, rows)
        _frame(canvas, left, top, right, top + high - 1, name, tint, f"{counts[0]} of {counts[1]}")
        inner = right - left - 3
        holds, brick = _bricks(canvas, top + high - 2, left + 2, inner, 1, counts, tint, None)
        end = canvas.put(top + high - 1, left + 1, f" ✓ {counts[2]} today " if counts[2] else " none today ", strong(tint[0]) if counts[2] else SOFT)
        if place + 1 == len(shown) and len(boxes) > most:
            canvas.put(top + high - 1, end, f" +{len(boxes) - most} projects ", strong(TEXT), right - end)
        elif holds > 1 and right - end > 13:
            canvas.put(top + high - 1, end + 1, f" {brick} = {holds} tasks ", SOFT)
        if high >= 6:
            goal = visible(str(stage.view.goals.get(rows[0].project) or ""))
            for line, text in enumerate(wrap(goal, inner, high - 4) if goal else ["no goal for today"], top + 1):
                canvas.put(line, left + 2, text, TEXT if goal else SOFT)
            if following := stage.view.progress.following.get(rows[0].project):
                canvas.put(top + high - 3, canvas.put(top + high - 3, left + 2, "next ", SOFT), cut(following, inner - 5), TEXT)
        left = right + 1
