import time
from itertools import product

from steer_it import cockpit, front_task, letters, signs, team
from steer_it.cells import width_of
from steer_it.cockpit import PRESSED, Row, View, clip, middle
from steer_it.frames import IDLE, NEED, NOW, PICK, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.front_task import Focus
from steer_it.guess import ASKS_YOU, MAY_ASK
from steer_it.needs import visible
from steer_it.phrases import folded
from steer_it.session import Group, not_opened, shorter
from steer_it.stage import LIST, TYPE, Stage, number, span

NEXT = "w"
LEFT = 3
HAS_A_TASK = "has a task for you"
FULL_TEXT = cockpit.FULL_TEXT.removeprefix(" … (").removesuffix(")")
ONE_WAITS, NAMED, NAMED_LOW, TALL_FROM = 5, 4, 2, 34
NAME_ROOM, TITLE, LEAST_QUESTION = 20, 14, 12
BESIDE_FROM = 110
LEAST_BESIDE_OWN = 45

Pieces = list[tuple[str, str]]


def height(stage: Stage) -> int:
    waits = len(stage.waiting)
    if found := focus(stage):
        return min(1 + front_task.wants(found.task, _wide(stage)) + len(_others(stage, found)), _most(stage)) + _around(stage) + bool(_asking(stage))
    frame = _own_height(stage) if stage.view.asks and not waits else 1 if not waits else ONE_WAITS if waits == 1 else min(waits, max(NAMED_LOW if stage.rows < TALL_FROM else NAMED, stage.rows // 2 - 4)) + _around(stage)
    return frame + bool(_asking(stage))


def _around(stage: Stage) -> int:
    return 2 if stage.rows < TALL_FROM else 3


def focus(stage: Stage) -> Focus | None:
    return front_task.focus(stage.view) if stage.mode == LIST and not stage.view.covered else None


def _wide(stage: Stage) -> int:
    return stage.columns - 5


def _most(stage: Stage) -> int:
    return stage.rows * 3 // 5 - _around(stage)


def _others(stage: Stage, found: Focus) -> list[Row]:
    return [row for row in stage.waiting if found.row is None or row.key != found.row.key]


def names_all(stage: Stage) -> bool:
    if found := focus(stage):
        return 1 + front_task.wants(found.task, _wide(stage)) + len(_others(stage, found)) <= _most(stage)
    return len(stage.waiting) < 2 or height(stage) - bool(_asking(stage)) - _around(stage) >= len(stage.waiting)


def asked_by_steer_it(text: str) -> tuple[str, str, list[str]]:
    said, *keys = text.split("  [")
    first, mark, rest = said.partition("? ")
    return f"{first}{mark.strip()}", rest, [f"[{key}" for key in keys]


def _own_sign(stage: Stage) -> str:
    if stage.rows < TALL_FROM or stage.columns < BESIDE_FROM:
        return ""
    return signs.large(stage.view, stage.columns - 8 - LEAST_BESIDE_OWN)[0]


def _own_lines(stage: Stage) -> tuple[int, list[str], list[str]]:
    first, rest, _ = asked_by_steer_it(stage.view.asks)
    large = _own_sign(stage)
    at = 3 + letters.width(large) + 3 if large else 3
    room = stage.columns - 2 - at
    return at, folded(first, room), folded(rest, room)


def _own_height(stage: Stage) -> int:
    at, first, rest = _own_lines(stage)
    return 1 if not rest or stage.mode != LIST else max(len(first) + len(rest), letters.height() if at > 3 else 0) + 3


def _own(canvas: Canvas, top: int, height: int, right: int, stage: Stage, ended: int | None) -> None:
    said_first, rest, keys = asked_by_steer_it(stage.view.asks)
    if height < 4 or not rest:
        keyed = sum(width_of(key) + 3 for key in keys)
        lead, room = f"! {signs.words(stage.view, right // 2)}: ", right - 2 - keyed
        if width_of(lead + said_first) > room and signs.known(stage.view) == 1 and not (stage.view.unseen() or stage.view.for_you):
            lead = "! "
        end = canvas.put(top, 1, lead + clip(said_first, max(room - width_of(lead), LEAST_QUESTION)), strong(NEED), right - 1) + 3
        said(canvas, top, end, right - 1 - end, keys)
        end += keyed
        if ended is not None:
            _at_the_right(canvas, top, end, right - 1, stage, ended)
        return
    at, first, others = _own_lines(stage)
    canvas.box(0, top, right, top + height - 1, NEED, 2)
    end = canvas.title(top, 0, right, [(signs.words(stage.view, right - TITLE), strong(NEED))])
    if ended is not None:
        _at_the_right(canvas, top, end + 1, right - 3, stage, ended)
    if at > 3:
        letters.draw(canvas, top + 1, 3, _own_sign(stage), NEED)
    for line, text in enumerate([*first, *others], top + 1):
        canvas.put(line, at, text, strong(WHITE) if line <= top + len(first) else TEXT)
    said(canvas, top + height - 2, at, right - 1 - at, keys)


def _asking(stage: Stage) -> list[Row]:
    asking = [row for row in stage.view.rows if cockpit.asked(row)] if stage.rows >= TALL_FROM else []
    return sorted(asking, key=lambda row: -(stage.lasted(row) or 0))


def enters(view: View, row: Row) -> str:
    way = view.way_of(row.session)
    if way is None:
        return ""
    if way.failed:
        return "see why it did not start"
    return f"open it and {'answer' if row.waits else 'write'}" if way.hosted else "go to its window"


def place_of(row: Row) -> str:
    tool = visible(row.session.tool)
    return f"{tool} in {visible(row.project)}" if row.project != cockpit.OTHER else tool


def acted(row: Row, stage: Stage) -> str:
    return f", {span(max(stage.now - row.session.acted, 0))} ago" if row.session.action and row.session.acted else ""


def draw(canvas: Canvas, top: int, height: int, stage: Stage, ended: int = 0) -> list[str]:
    if canvas.columns < 12:
        return []
    waiting, right = stage.waiting, canvas.columns - 1
    if height > 1 and (asking := _asking(stage)):
        height -= 1
        _asked(canvas, top + height, right, asking, stage)
    if height > 3 and (found := focus(stage)):
        return _task(canvas, top, height, right, found, stage, ended)
    if stage.view.asks and not waiting:
        _own(canvas, top, height, right, stage, ended if top == 0 else None)
        return []
    if not waiting or height < 3:
        _calm(canvas, top, right, stage, ended)
        return []
    canvas.box(0, top, right, top + height - 1, NEED, 2)
    end = canvas.title(top, 0, right, [(signs.words(stage.view, right - TITLE), strong(NEED))])
    _at_the_right(canvas, top, end + 1, right - 3, stage, ended)
    if len(waiting) == 1:
        return _one(canvas, top + 1, right, height - 2, waiting[0], stage)
    return _some(canvas, top + 1, right, height + 1 - _around(stage), waiting, stage)


def _task(canvas: Canvas, top: int, height: int, right: int, found: Focus, stage: Stage, ended: int) -> list[str]:
    row, others, inner = found.row, _others(stage, found), height - _around(stage)
    canvas.box(0, top, right, top + height - 1, NEED, 2)
    end = canvas.title(top, 0, right, [(signs.words(stage.view, right - TITLE), strong(NEED))])
    _at_the_right(canvas, top, end + 1, right - 3, stage, ended)
    lines = front_task.content(found.task, _wide(stage), inner - 1)
    who = whose(found, stage)
    beside = right - 7 - max(_size(who[:2]), *map(_size_of, lines))
    large = signs.large(stage.view, beside)[0] if not others and stage.rows >= TALL_FROM and inner >= letters.height() else ""
    at = letters.draw(canvas, top + 1, 3, large, NEED) + 3 if large else 3
    _place(canvas, top + 1, at, right - 2, _fitting(who, right - 1 - at, 2))
    for line, pieces in enumerate(lines, top + 2):
        write(canvas, line, at, pieces)
    if row is not None:
        for line in range(top + 1, top + 2 + len(lines)):
            canvas.places[line].append((1, right, row.number))
    named = others[: max(inner - 1 - len(lines), 0)]
    shown, whole = _names(canvas, top + 2 + len(lines), right, named, stage) if named else ([], True)
    _keys(canvas, top + height - (1 if _around(stage) == 2 else 2), right, task_ways(found, stage, others[len(named) :], whole), stage, strong(WHITE))
    return shown


def _size_of(pieces: Pieces) -> int:
    return sum(width_of(text) for text, _ in pieces)


def write(canvas: Canvas, line: int, at: int, pieces: Pieces) -> None:
    for text, style in pieces:
        at = canvas.put(line, at, text, style)


def whose(found: Focus, stage: Stage) -> Pieces:
    row, task = found.row, found.task
    lasted = stage.lasted(row) if row is not None and row.waits else None if (at := task.at()) is None else max(stage.now - at, 0.0)
    does = ASKS_YOU if task.asks else HAS_A_TASK
    name = f"{number(row)}  {team.called(row)}" if row is not None else found.given.name
    return [(name, strong(NEED)), (does if lasted is None else f"{does} {_long(lasted)}", strong(WHITE)), *([(found.one_of, strong(WHITE))] if found.one_of else []), *([(place_of(row), SOFT)] if row is not None else [])]


def task_ways(found: Focus, stage: Stage, unnamed: list[Row], whole: bool = True) -> list[str]:
    waiting, chosen = stage.waiting, stage.chosen
    aimed = chosen if chosen is not None and any(row.key == chosen.key for row in waiting) else found.row
    parts = [f"[{front_task.KEY}] {front_task.HERE}", *_also(unnamed)]
    parts += [f"[{NEXT}] next"] if len(waiting) > 1 else []
    parts += [] if whole else [FULL_TEXT]
    if aimed is None:
        return parts
    parts += [] if chosen is not None and chosen.key == aimed.key else [f"[{number(aimed)}] choose"]
    way = stage.view.way_of(aimed.session)
    if way is None:
        return [*parts, "[y] its approval page"] if any(prompt.get("answer") for prompt in aimed.prompts) else parts
    if way.failed:
        return [*parts, "[Enter] see why", "[x] close its tab"]
    return [*parts, f"[Enter] open {number(aimed)}" if way.hosted else "[Enter] go to its window"]


def _also(rows: list[Row]) -> list[str]:
    others = [str(number(row)) for row in rows]
    return [f"also {' '.join(others[:8])}{f' and {len(others) - 8} more' if len(others) > 8 else ''}"] if others else []


def _keys(canvas: Canvas, line: int, right: int, parts: list[str], stage: Stage, first: str = TEXT) -> None:
    room = right - 1 - LEFT
    if _around(stage) == 2:
        canvas.put(line, LEFT - 1, " " * min(sum(width_of(part) + 3 for part in parts) - 1, room + 1))
    said(canvas, line, LEFT, room, parts, first)


def _asked(canvas: Canvas, line: int, right: int, asking: list[Row], stage: Stage) -> None:
    row, lasted = asking[0], stage.lasted(asking[0])
    canvas.places[line].append((1, right, row.number))
    at = canvas.put(line, 1, f"? {number(row)}", cockpit.GUESSED) + 2
    at = canvas.put(line, at, f"{middle(team.called(row), NAME_ROOM)} {MAY_ASK}", cockpit.GUESSED) + 2
    at = canvas.put(line, at, span(lasted) if lasted is not None else "", SOFT) + 2
    more = f"+{len(asking) - 1} more" if len(asking) > 1 else ""
    room = right - at - (width_of(more) + 2 if more else 0)
    at = canvas.put(line, at, clip(cockpit.asked(row), room), SOFT, room) + 2
    canvas.put(line, at, more, SOFT)


def _one(canvas: Canvas, top: int, right: int, height: int, row: Row, stage: Stage) -> list[str]:
    lasted = stage.lasted(row)
    for line in range(height):
        canvas.places[top + line].append((1, right, row.number))
    asks = team.question(row)
    count = [(f"asks 1 of {len(row.prompts)}", strong(WHITE))] if len(row.prompts) > 1 else []
    named = [(f"{number(row)}  {team.called(row)}", strong(NEED)), (f"{ASKS_YOU} {_long(lasted)}" if lasted is not None else ASKS_YOU, strong(WHITE)), *count, (place_of(row), SOFT)]
    far, large = next((way for way in ways(row, stage) if shorter(way) != way), ""), ""
    for needs in dict.fromkeys((far, shorter(far))) if height >= letters.height() else ():
        large = large or signs.large(stage.view, right - 7 - max(width_of(asks), _size(named[:2]), width_of(needs)))[0]
    at = letters.draw(canvas, top, 3, large, NEED) + 3 if large else 3
    room = right - 1 - at
    fitting = _fitting(named, room, 2)
    _place(canvas, top, at, right - 2, fitting)
    is_whole = width_of(asks) <= room
    canvas.put(top + 1, at, clip(asks, room), strong(WHITE), room)
    said(canvas, top + 2, at, room, [*ways(row, stage), *(["cut here: steer prompts"] if row.prompts and not is_whole else []), *(text.removeprefix("asks ") for text, _ in count if text not in dict(fitting))])
    return held(row) if is_whole and room >= cockpit.TEXT_AT_LEAST else []


def held(row: Row) -> list[str]:
    held = row.prompts[0] if row.prompts else None
    return [str(held.get("id"))] if held and held.get("command") else []


def _some(canvas: Canvas, top: int, right: int, height: int, waiting: list[Row], stage: Stage) -> list[str]:
    listed = waiting[: height - 1]
    shown, whole = _names(canvas, top, right, listed, stage)
    chosen = next((row for row in waiting if stage.chosen is not None and stage.chosen.key == row.key), None)
    parts = _also(waiting[len(listed) :])
    if stage.mode == TYPE:
        parts += ["type your answer below" if chosen else "[F12] list"]
    else:
        parts += [] if under_a_page(stage) else [f"[{NEXT}] next", *(ways(chosen, stage) if chosen else ["[number] choose"])]
        parts += [] if whole else [FULL_TEXT]
    _keys(canvas, top + height - 1, right, parts, stage)
    return shown


def _names(canvas: Canvas, top: int, right: int, listed: list[Row], stage: Stage) -> tuple[list[str], bool]:
    shown, whole = [], True
    size = max(len(str(number(row))) for row in listed)
    names = min(max(width_of(team.called(row)) for row in listed), NAME_ROOM, max(right // 3, 6))
    ages = [span(lasted) if (lasted := stage.lasted(row)) is not None else "" for row in listed]
    aged = max(width_of(age) for age in ages)
    for place, (row, age) in enumerate(zip(listed, ages, strict=True)):
        line = top + place
        canvas.places[line].append((1, right, row.number))
        canvas.put(line, 1, "!", strong(NEED))
        at = canvas.put(line, LEFT, f"{number(row):>{size}}", strong(NEED)) + 2
        canvas.put(line, at, middle(team.called(row), names), strong(WHITE), names)
        canvas.put(line, at + names + 2, f"{age:>{aged}}", NEED)
        at += names + 2 + aged + 2
        room, asks = right - 1 - at, team.asks(row)
        canvas.put(line, at, clip(asks, room), TEXT, room)
        if width_of(asks) <= room and room >= cockpit.TEXT_AT_LEAST:
            shown += held(row)
        elif any(prompt.get("id") for prompt in row.prompts):
            whole = False
    return shown, whole


def under_a_page(stage: Stage) -> bool:
    return stage.view.covered and stage.mode == LIST


def ways(row: Row, stage: Stage) -> list[str]:
    own = f"[{number(row)}] choose"
    chosen = stage.chosen is not None and stage.chosen.key == row.key
    if stage.mode == TYPE:
        return ["type your answer below"] if chosen else ["[F12] list", own]
    if under_a_page(stage):
        return []
    way, first = stage.view.way_of(row.session), [] if chosen else [own]
    if (boxed := front_task.boxed(stage.view)) is not None and boxed.key == row.key:
        first = [f"[{front_task.KEY}] {front_task.HERE}", *first]
    if way and way.failed:
        return [*first, "[Enter] see why", "[x] close its tab"]
    if way:
        return [*first, f"[Enter] open {number(row)} to answer" if way.hosted else "[Enter] go to its window"]
    if any(prompt.get("answer") for prompt in row.prompts):
        return [*first, "[y] its approval page"]
    return [*first, not_opened(row.session)] if row.key in stage.view.boxes else [not_opened(row.session)]


def _long(seconds: float) -> str:
    minutes = int(seconds) // 60
    return f"{minutes} minute{'' if minutes == 1 else 's'}" if minutes < 60 else span(seconds)


def said(canvas: Canvas, line: int, at: int, room: int, parts: list[str], first: str = TEXT) -> None:
    end = at + room
    if sum(width_of(part) + 3 for part in parts) - 3 > room:
        parts = [part.removesuffix(" choose") if part[1:2].isdigit() else shorter(part) for part in parts]
    for place, part in enumerate(parts):
        before, opened, rest = part.partition("[")
        key, _, words = rest.partition("]")
        if at + width_of(part) > end:
            words = ""
        if at + width_of(before) + (width_of(key) + 2 if opened else 0) + width_of(words) > end:
            return
        at = canvas.put(line, at, before, TEXT, end - at)
        if opened:
            at = canvas.cap(line, at, key, pressed=PRESSED.get(key, key if len(key) == 1 and not key.isdigit() else ""))
            at = canvas.put(line, at, words, TEXT if place else first, end - at)
        at += 3


def _size(pieces: Pieces) -> int:
    return sum(width_of(text) + 3 for text, _ in pieces) - 3


def _fitting(pieces: Pieces, room: int, least: int) -> Pieces:
    pieces = [piece for piece in pieces if piece[0]]
    while len(pieces) > least and _size(pieces) > room:
        pieces.pop()
    return pieces


def _calls(stage: Stage, lead: Pieces) -> tuple[Pieces, Pieces, Pieces]:
    asking = [row for row in stage.view.rows if cockpit.asked(row)]
    if not asking or _asking(stage):
        return lead, lead, lead
    long, brief = ((_asks(asking, room), cockpit.GUESSED) for room in (stage.columns // 2, 0))
    return [*lead, long], [*lead, brief], lead


def _first_line(stage: Stage, page: Pieces, calls: tuple[Pieces, Pieces, Pieces], calm: Pieces, clock: Pieces, room: int) -> Pieces:
    long, brief, fewest = calls
    sign, counts = [("…", SOFT)] if calm else [], _without_the_total(stage, calm)
    forms = [[*page, *long, *calm, *clock]]
    for lead, kept in product(([*page, *long], [*page, *brief], [*page, *fewest], long, brief, fewest), range(len(counts), -1, -1)):
        gone = counts[kept:]
        forms += [[*lead, *(piece for piece in some if piece not in gone), *sign, *clock] for some in (calm, counts)]
    forms += [[*fewest, *sign], fewest]
    return next((form for form in forms if _size(form) <= room), [])


def _place(canvas: Canvas, line: int, start: int, right: int, pieces: Pieces) -> None:
    at = start
    for text, style in pieces:
        if at > right:
            return
        at = canvas.put(line, at, middle(text, right + 1 - at), style, right + 1 - at) + 3


def _at_the_right(canvas: Canvas, line: int, start: int, right: int, stage: Stage, ended: int) -> None:
    pieces = _first_line(stage, _page(stage), _calls(stage, []), _counts(stage, ended), [_clock(stage)], right - start)
    size = _size(pieces)
    if pieces:
        canvas.put(line, right - size, " " * (size + 2))
        _place(canvas, line, right - size + 1, right, pieces)


def _counts(stage: Stage, ended: int) -> Pieces:
    view = stage.view
    rows = [row for row in stage.view.rows if row.session.group is not Group.STOPPED and not row.waits]
    asking = [row for row in rows if cockpit.asked(row)]
    still = sum(stage.still(row) is not None for row in rows)
    groups = [row.session.group for row in rows if not row.session.fault]
    faults = sum(bool(row.session.fault) for row in rows)
    works, idle, unknown = groups.count(Group.WORKING) - still, groups.count(Group.IDLE) - sum(row.session.group is Group.IDLE for row in asking), groups.count(Group.UNKNOWN)
    found = [(view.elsewhere and not view.waits_elsewhere, view.in_another(), SOFT), (any(row.session.group is not Group.STOPPED for row in stage.view.rows), _sum(stage), TEXT), (works, f"● {works} work", strong(NOW)), (still, f"◐ {still} quiet", TEXT), (idle, f"○ {idle} idle", IDLE), (faults, f"▲ {faults} with an error", cockpit.ASKED), (ended, f"× {ended} ended", SOFT), (unknown, f"· {unknown} no signal", SOFT)]
    return [(text, style) for count, text, style in found if count]


def _without_the_total(stage: Stage, calm: Pieces) -> Pieces:
    return [piece for piece in calm if piece[0] != _sum(stage)]


def _sum(stage: Stage) -> str:
    count = sum(row.session.group is not Group.STOPPED for row in stage.view.rows)
    return f"{count} session{'' if count == 1 else 's'}"


def _asks(asking: list[Row], room: int) -> str:
    for named in range(len(asking), 0, -1):
        more = f" and {len(asking) - named} more" if named < len(asking) else ""
        said = f"? {', '.join(f'{number(row)} {team.called(row)}' for row in asking[:named])}{more} {MAY_ASK}"
        if width_of(said) <= room:
            return said
    return f"? session{'' if len(asking) == 1 else 's'} {', '.join(str(number(row)) for row in asking[:4])}{', …' if len(asking) > 4 else ''} {MAY_ASK}"


def _page(stage: Stage) -> Pieces:
    return [(page, strong(WHITE))] if (page := stage.view.page()) else []


def _clock(stage: Stage) -> tuple[str, str]:
    return time.strftime("%H:%M", time.localtime(stage.now)), strong(WHITE)


def _calm(canvas: Canvas, top: int, right: int, stage: Stage, ended: int) -> None:
    text, style = _clock(stage)
    canvas.put(top, right - width_of(text), text, style)
    brand, page, room = [] if stage.view.tabs else [("STEER-IT!", strong(PICK))], _page(stage), right - width_of(text) - 4
    lead = signs.words(stage.view, room)
    calls, calm = _calls(stage, [(lead, strong(signs.tone(stage.view)))] if lead else []), _counts(stage, ended)
    if not any(row.session.group is not Group.STOPPED for row in stage.view.rows):
        calm = [(stage.view.in_another(), SOFT)] if lead and stage.view.elsewhere and not stage.view.waits_elsewhere else []
        words = team.nobody(stage.view).strip()
        fits = next((form for form in (words, words.removesuffix(" [s] starts one.")) if _size([*page, (form, TEXT)]) <= room), words)
        calls = calls if lead else ([(fits, TEXT)],) * 3
    forms = [[*brand, *page, *calls[0], *calm], [*page, *calls[0], *calm]]
    if stage.view.page() == cockpit.FRONT:
        parts = [*calls[0], *_without_the_total(stage, calm), ("…", SOFT)]
        forms += [[*page, *parts], [*calls[0], *calm], parts]
    pieces = next((form for form in forms if _size(form) <= room), None) or _first_line(stage, page, calls, calm, [], room) or calls[2]
    _place(canvas, top, 1, right - width_of(text) - 3, pieces)
