import time

from steer_it import cockpit, frames, team
from steer_it.cells import width_of
from steer_it.cockpit import PRESSED, Row, View, clip, middle
from steer_it.frames import DIM, FRAME, NEED, NOW, RULE, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.needs import visible
from steer_it.session import Group
from steer_it.stage import TYPE, Stage, number, span

NEXT = "w"
TALL, LOW = 7, 5
STEPS, STEP_SECONDS = 10, 120
MOST_CELLS = 4
TEXT_ROOM, SMALL_ROOM = 36, 30
MORE_ROOM = 26


def height(stage: Stage) -> int:
    return LOW if stage.small or stage.low else TALL


def folded(text: str, width: int) -> list[str]:
    lines = []
    while width_of(text) > max(width, 2):
        size, used = 0, 0
        for character in text:
            used += width_of(character)
            if used > max(width, 2):
                break
            size += 1
        at = size if text[size : size + 1] == " " else text.rfind(" ", 1, size)
        at = at if at > 0 else size
        lines.append(text[:at])
        text = text[at + 1 :] if text[at : at + 1] == " " else text[at:]
    return [*lines, text]


def enters(view: View, row: Row) -> str:
    way = view.way_of(row.session)
    if way is None:
        return ""
    return f"open it and {'answer' if row.waits else 'write'}" if way.hosted else "go to its window"


def place_of(row: Row) -> str:
    tool = visible(row.session.tool)
    return f"{tool} in {visible(row.project)}" if row.project != cockpit.OTHER else tool


def draw(canvas: Canvas, top: int, height: int, stage: Stage) -> list[str]:
    if height < 3 or canvas.columns < 12:
        return []
    waiting = stage.waiting
    if not waiting:
        _calm(canvas, top, height, stage)
        return []
    right, bottom = canvas.columns - 1, top + height - 1
    canvas.box(0, top, right, bottom, NEED, 2)
    cells, more = _plan(waiting, canvas.columns - 2, stage.small)
    shown, at = [], 1
    for place, (row, width) in enumerate(cells):
        if place:
            canvas.down(at - 1, top, bottom, NEED, 2)
        shown += _cell(canvas, top + 1, at, width, height - 2, row, stage)
        at += width + 1
    rest = waiting[len(cells) :]
    if more:
        canvas.down(at - 1, top, bottom, NEED, 2)
        _more(canvas, top + 1, at, right - at, height - 2, rest, stage)
    hidden = f", {len(rest)} not shown here" if rest and not more else ""
    end = canvas.title(top, 0, right, [(f"NEEDS YOU: {len(waiting)}{hidden}", strong(NEED))])
    _status(canvas, top, end, right, stage)
    return shown


def _digits(row: Row) -> int:
    return max(frames.big_width(number(row)), STEPS)


def _plan(waiting: list[Row], width: int, small: bool) -> tuple[list[tuple[Row, int]], bool]:
    room = SMALL_ROOM if small else TEXT_ROOM
    for more in (True, False):
        for count in range(min(len(waiting), MOST_CELLS), 0, -1):
            left = len(waiting) - count
            if not left and not more:
                continue
            rows = waiting[:count]
            least = [_digits(row) + 5 + room for row in rows]
            taken = sum(least) + count - 1 + (MORE_ROOM + 1 if left and more else 0)
            if taken <= width:
                share, extra = divmod(width - taken, count)
                return [(row, size + share + (place < extra)) for place, (row, size) in enumerate(zip(rows, least, strict=True))], bool(left and more)
    return [(waiting[0], width)], False


def _cell(canvas: Canvas, top: int, left: int, width: int, height: int, row: Row, stage: Stage) -> list[str]:
    lasted = stage.lasted(row)
    digits = 4 if height >= 5 else 3
    room = width - _digits(row) - 4
    if room < 12 or height < 3:
        at, room = left + 1, width - 2
        at = canvas.put(top, at, f"{number(row)} ", strong(NEED), room)
        room -= at - left - 1
    else:
        canvas.big(top, left + 1, number(row), NEED, digits)
        if height > digits and lasted is not None:
            steps = min(int(lasted) // STEP_SECONDS + 1, STEPS)
            canvas.put(top + digits, left + 1, "━" * steps, strong(NEED))
            canvas.put(top + digits, left + 1 + steps, "━" * (STEPS - steps), RULE)
        at = left + _digits(row) + 3
    for line in range(height):
        canvas.places[top + line].append((left, left + width, row.number))
    waits = f"WAITS {span(lasted)}" if lasted is not None else "WAITS"
    asks = team.question(row)
    kind = "asks for permission" if row.prompts else "gives no reason" if asks == team.NO_REASON else "needs an answer"
    if len(row.prompts) > 1:
        kind = f"asks 1 of {len(row.prompts)}"
    name = team.called(row)
    first = [(waits, strong(NEED)), (name, strong(WHITE))]
    second = [(place_of(row), TEXT), (kind, strong(NEED))]
    whole = height >= 5
    _pieces(canvas, top, at, room, first if whole else [*first, *second])
    if whole:
        _pieces(canvas, top + 1, at, room, second)
    lines = folded(asks, room) if asks != team.NO_REASON else []
    space = height - 3 if whole else height - 2
    is_whole = len(lines) <= space
    if not is_whole:
        lines = [*lines[: space - 1], _cut(lines[space - 1], room)]
    for place, line in enumerate(lines):
        canvas.put(top + (2 if whole else 1) + place, at, line, strong(WHITE), room)
    _answer(canvas, top + height - 1, at, room, row, stage)
    held = row.prompts[0] if row.prompts else None
    return [str(held.get("id"))] if held and held.get("command") and is_whole and room >= cockpit.TEXT_AT_LEAST else []


def _cut(text: str, room: int) -> str:
    return f"{text} …" if width_of(text) + 2 <= room else clip(f"{text}……", room)


def _pieces(canvas: Canvas, row: int, at: int, room: int, pieces: list[tuple[str, str]]) -> None:
    end = at + room
    for place, (text, style) in enumerate(pieces):
        if place > 1 and width_of(text) > end - at:
            return
        at = canvas.put(row, at, middle(text, end - at), style, end - at) + 2
        if at >= end:
            return


def _answer(canvas: Canvas, line: int, at: int, room: int, row: Row, stage: Stage) -> None:
    view, own = stage.view, str(number(row))
    chosen = stage.chosen is not None and stage.chosen.key == row.key
    if stage.mode == TYPE:
        if chosen:
            canvas.put(line, at, "type your answer below", TEXT, room)
        else:
            _said(canvas, line, at, room, ["[F12],", f"then [{own}]"])
        return
    following = view.next_wait()
    is_next = following is not None and following.key == row.key
    way, call = view.way_of(row.session), any(prompt.get("answer") for prompt in row.prompts)
    first = [] if chosen else [f"[{NEXT}] or [{own}], then" if is_next else f"[{own}], then"]
    if way:
        last = "[Enter] to answer" if way.hosted else "[Enter] to answer in its window"
    elif call:
        last = "[y] for its approval page"
    else:
        first, last = [], "answer in its own window"
    _said(canvas, line, at, room, [*first, last])


def _said(canvas: Canvas, line: int, at: int, room: int, parts: list[str]) -> None:
    text = " ".join(parts)
    if width_of(text) > room and " or [" in text:
        text = "[" + text.partition(" or [")[2]
    if width_of(text) > room:
        text = text.removesuffix(" in its window")
    if width_of(text) > room:
        text = text.removesuffix(" to answer")
    end = at + room
    while text and at < end:
        before, opened, rest = text.partition("[")
        at = canvas.put(line, at, before, TEXT, end - at)
        if not opened:
            return
        key, _, text = rest.partition("]")
        if at + width_of(key) + 2 > end:
            return
        at = canvas.cap(line, at, key, pressed=PRESSED.get(key, key if len(key) == 1 and not key.isdigit() else ""))


def _more(canvas: Canvas, top: int, left: int, width: int, height: int, rows: list[Row], stage: Stage) -> None:
    canvas.put(top, left + 1, f"+{len(rows)} MORE", strong(NEED), width - 2)
    room = height - 1
    listed = rows if len(rows) <= room else rows[: room - 1]
    for place, row in enumerate(listed, 1):
        lasted = stage.lasted(row)
        age = span(lasted) if lasted is not None else ""
        at = canvas.put(top + place, left + 1, f"{number(row):>3} ", strong(NEED))
        space = left + width - 1 - at - width_of(age) - 1
        canvas.put(top + place, at, middle(team.called(row), space), strong(WHITE), space)
        canvas.put(top + place, left + width - 1 - width_of(age), age, NEED)
        canvas.places[top + place].append((left, left + width, row.number))
    if len(listed) < len(rows):
        others = rows[len(listed) :]
        numbers = ", ".join(str(number(row)) for row in others)
        text = f"and {numbers}"
        canvas.put(top + height - 1, left + 1, text if width_of(text) <= width - 2 else f"and {len(others)} others", NEED, width - 2)


def _counts(stage: Stage) -> tuple[int, int, int, int, int]:
    rows = [row for row in stage.view.rows if row.session.group is not Group.STOPPED]
    groups = [row.session.group for row in rows if not row.waits]
    still = sum(stage.still(row) is not None for row in rows)
    return groups.count(Group.WORKING) - still, still, groups.count(Group.IDLE), groups.count(Group.UNKNOWN), len(rows)


def _status(canvas: Canvas, row: int, start: int, right: int, stage: Stage) -> None:
    works, still, idle, unknown, count = _counts(stage)
    clock = time.strftime("%H:%M", time.localtime(stage.now))
    pieces = [(f"● {works} work", strong(NOW)), (f"◐ {still} quiet", TEXT), (f"○ {idle} idle", TEXT), (f"· {unknown} no signal", SOFT), (f"{count} session{'' if count == 1 else 's'}", TEXT)]
    pieces = [piece for piece, wanted in zip(pieces, (works, still, idle, unknown, count), strict=True) if wanted]
    pieces.append((clock if stage.small else f"STEER-IT  {clock}", strong(WHITE)))
    while pieces and sum(width_of(text) + 3 for text, _ in pieces) + 1 > right - start:
        pieces.pop(-2 if len(pieces) > 1 else 0)
    at = right - sum(width_of(text) + 3 for text, _ in pieces)
    for text, style in pieces:
        at = canvas.put(row, at, f" {text} ", style) + 1


def _news(stage: Stage) -> list[tuple[str, Row | None, str]]:
    found: list[tuple[str, Row | None, str]] = []
    rows = {row.key: row for row in stage.view.rows}
    works = [row for row in stage.view.rows if row.session.group is Group.WORKING and stage.still(row) is None and stage.lasted(row) is not None]
    if longest := max(works, key=lambda row: stage.lasted(row) or 0, default=None):
        last = visible(longest.session.action)
        done = f", last action: {last}{acted(longest, stage)}" if last else ""
        found.append(("Works longest", longest, f"{number(longest)} {team.called(longest)}, {span(stage.lasted(longest))}{done}"))
    events = stage.feed.lanes.events(stage.now)
    turned = next((event for event in events if event.state is Group.IDLE and event.before is Group.WORKING and event.key in rows and rows[event.key].session.group is Group.IDLE), None)
    if turned:
        row = rows[turned.key]
        worked = f", it worked {span(turned.lasted)}" if turned.lasted else ""
        found.append(("Idle last", row, f"{number(row)} {team.called(row)}, {span(stage.now - turned.at)} ago{worked}"))
    if gone := max(stage.feed.lanes.gone(stage.now), key=lambda one: one[2], default=None):
        found.append(("Ended last", None, f"{visible(gone[1])}, {span(stage.now - gone[2])} ago"))
    return found


def _mark(row: Row, stage: Stage) -> str:
    if row.session.fault:
        return f"error: {visible(row.session.fault)}"
    if (still := stage.still(row)) is not None:
        last = visible(team.action(row))
        return f"quiet {span(still)}{f', last action: {last}' if last else ''}{acted(row, stage)}"
    return f"asked: {cockpit.asked(row)}"


def acted(row: Row, stage: Stage) -> str:
    return f", {span(max(stage.now - row.session.acted, 0))} ago" if row.session.action and row.session.acted else ""


def _calm(canvas: Canvas, top: int, height: int, stage: Stage) -> None:
    right = canvas.columns - 1
    canvas.box(0, top, right, top + height - 1, FRAME)
    _status(canvas, top, 1, right, stage)
    works, still, idle, unknown, count = _counts(stage)
    room = canvas.columns - 5
    if not count:
        canvas.put(top + 1, 3, team.nobody(stage.view).strip(), TEXT, room)
        return
    said = [f"{works} work{'s' if works == 1 else ''}"] * bool(works) + [f"{still} quiet"] * bool(still) + [f"{idle} idle"] * bool(idle) + [f"{unknown} without a signal"] * bool(unknown)
    at = canvas.put(top + 1, 3, "Nobody needs you.", strong(WHITE), room)
    canvas.put(top + 1, at + 1, f"{', '.join(said)}.", TEXT, right - 2 - at)
    marked = [row for row in stage.view.rows if row.session.fault or cockpit.asked(row) or stage.still(row) is not None]
    marked.sort(key=lambda row: not row.session.fault)
    space = height - 3
    for place, row in enumerate(marked[: space if len(marked) <= space else space - 1], 2):
        at = canvas.put(top + place, 3, f"{number(row):>3}  ", SOFT)
        at = canvas.put(top + place, at, middle(team.called(row), 24), strong(TEXT)) + 2
        canvas.put(top + place, at, clip(_mark(row, stage), right - 2 - at), SOFT, right - 2 - at)
        canvas.places[top + place].append((1, right, row.number))
    if len(marked) > space > 0:
        others = ", ".join(str(number(row)) for row in marked[space - 1 :])
        canvas.put(top + height - 2, 3, clip(f"     also: {others}", room), DIM, room)
        return
    news = _news(stage)[: max(space - len(marked), 0)]
    for place, (said, row, text) in enumerate(news, 2 + len(marked)):
        at = canvas.put(top + place, 3, f"{said:<15}", SOFT)
        canvas.put(top + place, at, clip(text, right - 2 - at), TEXT, right - 2 - at)
        if row:
            canvas.places[top + place].append((1, right, row.number))
