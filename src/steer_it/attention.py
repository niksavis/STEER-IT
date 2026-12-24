import time

from steer_it import cockpit, letters, team
from steer_it.cells import width_of
from steer_it.cockpit import PRESSED, Row, View, clip, middle
from steer_it.frames import IDLE, NEED, NOW, PICK, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.needs import visible
from steer_it.phrases import folded
from steer_it.session import Group
from steer_it.stage import LIST, TYPE, Stage, number, span

NEXT = "w"
ONE_WAITS, NAMED, NAMED_LOW, TALL_FROM = 5, 4, 2, 34
NAME_ROOM = 20
BESIDE_FROM = 110

Pieces = list[tuple[str, str]]


def height(stage: Stage) -> int:
    waits = len(stage.waiting)
    frame = _own_height(stage) if stage.view.asks and not waits else 1 if not waits else ONE_WAITS if waits == 1 else min(waits, max(NAMED_LOW if stage.rows < TALL_FROM else NAMED, stage.rows // 2 - 4)) + _around(stage)
    return frame + bool(_asking(stage))


def _around(stage: Stage) -> int:
    return 2 if stage.rows < TALL_FROM else 3


def names_all(stage: Stage) -> bool:
    return len(stage.waiting) < 2 or height(stage) - bool(_asking(stage)) - _around(stage) >= len(stage.waiting)


def asked_by_steer_it(text: str) -> tuple[str, str, list[str]]:
    said, *keys = text.split("  [")
    first, mark, rest = said.partition("? ")
    return f"{first}{mark.strip()}", rest, [f"[{key}" for key in keys]


def _own_lines(stage: Stage) -> tuple[int, list[str], list[str]]:
    first, rest, _ = asked_by_steer_it(stage.view.asks)
    at = 3 + letters.width("NEEDS YOU") + 3 if stage.rows >= TALL_FROM and stage.columns >= BESIDE_FROM else 3
    room = stage.columns - 2 - at
    return at, folded(first, room), folded(rest, room)


def _own_height(stage: Stage) -> int:
    at, first, rest = _own_lines(stage)
    return 1 if not rest or stage.mode != LIST else max(len(first) + len(rest), letters.height() if at > 3 else 0) + 3


def _own(canvas: Canvas, top: int, height: int, right: int, stage: Stage, ended: int) -> None:
    said_first, rest, keys = asked_by_steer_it(stage.view.asks)
    if height < 4 or not rest:
        least = 0 if top else _wide(stage.view.forms_beyond()[-1])
        free = right - 1 - (least + 3 if least else 0)
        end = canvas.put(top, 1, f"! {said_first}", strong(NEED), free) + 3
        said(canvas, top, end, free - end, keys)
        end += sum(width_of(key) + 3 for key in keys)
        if not top and (least or end < right - 8):
            _at_the_right(canvas, top, min(end, right - 1 - least), right - 1, stage, ended)
        return
    at, first, others = _own_lines(stage)
    canvas.box(0, top, right, top + height - 1, NEED, 2)
    end = canvas.title(top, 0, right, [("STEER-IT NEEDS YOU", strong(NEED))])
    if not top:
        _at_the_right(canvas, top, end + 1, right - 3, stage, ended)
    if at > 3:
        letters.draw(canvas, top + 1, 3, "NEEDS YOU", NEED)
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
    if stage.view.asks and not waiting:
        _own(canvas, top, height, right, stage, ended)
        return []
    if not waiting or height < 3:
        _calm(canvas, top, right, stage, ended)
        return []
    canvas.box(0, top, right, top + height - 1, NEED, 2)
    end = canvas.title(top, 0, right, [("NEEDS YOU" if len(waiting) == 1 else f"{len(waiting)} SESSIONS NEED YOU", strong(NEED))])
    _at_the_right(canvas, top, end + 1, right - 3, stage, ended)
    if len(waiting) == 1:
        return _one(canvas, top + 1, right, height - 2, waiting[0], stage)
    return _some(canvas, top + 1, right, height + 1 - _around(stage), waiting, stage)


def _asked(canvas: Canvas, line: int, right: int, asking: list[Row], stage: Stage) -> None:
    row, lasted = asking[0], stage.lasted(asking[0])
    canvas.places[line].append((1, right, row.number))
    at = canvas.put(line, 1, f"? {number(row)} ASKED YOU", strong(cockpit.ASKED)) + 2
    at = canvas.put(line, at, middle(team.called(row), NAME_ROOM), strong(WHITE)) + 2
    at = canvas.put(line, at, span(lasted) if lasted is not None else "", strong(cockpit.ASKED)) + 2
    more = f"+{len(asking) - 1} more" if len(asking) > 1 else ""
    room = right - at - (width_of(more) + 2 if more else 0)
    at = canvas.put(line, at, clip(cockpit.asked(row), room), TEXT, room) + 2
    canvas.put(line, at, more, strong(WHITE))


def _one(canvas: Canvas, top: int, right: int, height: int, row: Row, stage: Stage) -> list[str]:
    lasted = stage.lasted(row)
    for line in range(height):
        canvas.places[top + line].append((1, right, row.number))
    asks, words = team.question(row), letters.width("NEEDS YOU") + 3
    large = height >= letters.height() and width_of(asks) <= right - 4 - words
    at = letters.draw(canvas, top, 3, "NEEDS YOU", NEED) + 3 if large else 3
    count = [(f"asks 1 of {len(row.prompts)}", strong(WHITE))] if len(row.prompts) > 1 else []
    named = [(f"{number(row)}  {team.called(row)}", strong(NEED)), (f"waits {_long(lasted)}" if lasted is not None else "waits", strong(WHITE)), *count, (place_of(row), SOFT)]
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
    listed, shown, whole = waiting[: height - 1], [], True
    size = max(len(str(number(row))) for row in listed)
    names = min(max(width_of(team.called(row)) for row in listed), NAME_ROOM, max(right // 3, 6))
    ages = [span(lasted) if (lasted := stage.lasted(row)) is not None else "" for row in listed]
    aged = max(width_of(age) for age in ages)
    left = 3
    for place, (row, age) in enumerate(zip(listed, ages, strict=True)):
        line = top + place
        canvas.places[line].append((1, right, row.number))
        canvas.put(line, 1, "!", strong(NEED))
        at = canvas.put(line, left, f"{number(row):>{size}}", strong(NEED)) + 2
        canvas.put(line, at, middle(team.called(row), names), strong(WHITE), names)
        canvas.put(line, at + names + 2, f"{age:>{aged}}", NEED)
        at += names + 2 + aged + 2
        room, asks = right - 1 - at, team.asks(row)
        canvas.put(line, at, clip(asks, room), TEXT, room)
        if width_of(asks) <= room and room >= cockpit.TEXT_AT_LEAST:
            shown += held(row)
        elif any(prompt.get("id") for prompt in row.prompts):
            whole = False
    chosen = next((row for row in waiting if stage.chosen is not None and stage.chosen.key == row.key), None)
    others = [str(number(row)) for row in waiting[len(listed) :]]
    parts = [f"also {' '.join(others[:8])}{f' and {len(others) - 8} more' if len(others) > 8 else ''}"] if others else []
    if stage.mode == TYPE:
        parts += ["type your answer below" if chosen else "[F12] list"]
    else:
        parts += [f"[{NEXT}] next", *(ways(chosen, stage) if chosen else ["[number] choose"]), *([] if whole else [cockpit.FULL_TEXT.removeprefix(" … (").removesuffix(")")])]
    line, room = top + height - 1, right - 1 - left
    if _around(stage) == 2:
        canvas.put(line, left - 1, " " * min(sum(width_of(part) + 3 for part in parts) - 1, room + 1))
    said(canvas, line, left, room, parts)
    return shown


def ways(row: Row, stage: Stage) -> list[str]:
    own = f"[{number(row)}] choose"
    chosen = stage.chosen is not None and stage.chosen.key == row.key
    if stage.mode == TYPE:
        return ["type your answer below"] if chosen else ["[F12] list", own]
    way, first = stage.view.way_of(row.session), [] if chosen else [own]
    if way and way.failed:
        return [*first, "[Enter] see why", "[x] close its tab"]
    if way:
        return [*first, f"[Enter] open {number(row)} to answer" if way.hosted else "[Enter] go to its window"]
    if any(prompt.get("answer") for prompt in row.prompts):
        return [*first, "[y] its approval page"]
    return ["answer in its own window"]


def _long(seconds: float) -> str:
    minutes = int(seconds) // 60
    return f"{minutes} minute{'' if minutes == 1 else 's'}" if minutes < 60 else span(seconds)


def said(canvas: Canvas, line: int, at: int, room: int, parts: list[str]) -> None:
    end = at + room
    if sum(width_of(part) + 3 for part in parts) - 3 > room:
        parts = [part.removesuffix(" choose") if part[1:2].isdigit() else part for part in parts]
    for part in parts:
        before, opened, rest = part.partition("[")
        key, _, words = rest.partition("]")
        if at + width_of(part) > end:
            words = ""
        if at + width_of(before) + (width_of(key) + 2 if opened else 0) + width_of(words) > end:
            return
        at = canvas.put(line, at, before, TEXT, end - at)
        if opened:
            at = canvas.cap(line, at, key, pressed=PRESSED.get(key, key if len(key) == 1 and not key.isdigit() else ""))
            at = canvas.put(line, at, words, TEXT, end - at)
        at += 3


def _fitting(pieces: Pieces, room: int, least: int = 1) -> Pieces:
    pieces = [piece for piece in pieces if piece[0]]
    while len(pieces) > least and sum(width_of(text) + 3 for text, _ in pieces) - 3 > room:
        pieces.pop(-2 if least == 1 else -1)
    return pieces


def _place(canvas: Canvas, line: int, start: int, right: int, pieces: Pieces) -> None:
    at = start
    for text, style in pieces:
        if at > right:
            return
        at = canvas.put(line, at, middle(text, right + 1 - at), style, right + 1 - at) + 3


def _wide(texts: list[str]) -> int:
    return max(sum(width_of(text) + 3 for text in texts if text) - 3, 0)


def _at_the_right(canvas: Canvas, line: int, start: int, right: int, stage: Stage, ended: int) -> None:
    room, clock = right - start, _clock(stage)
    waits, asks, rest = _counts(stage, ended, room - width_of(clock[0]) - 3)
    pieces = _fitting([*waits, *asks, *rest, clock], room)
    pieces = waits if waits and waits[0] not in pieces else pieces
    size = _wide([text for text, _ in pieces])
    if size <= room:
        canvas.put(line, right - size, " " * (size + 2))
        _place(canvas, line, right - size + 1, right, pieces)


def _counts(stage: Stage, ended: int, room: int) -> tuple[Pieces, Pieces, Pieces]:
    view = stage.view
    rows = [row for row in stage.view.rows if row.session.group is not Group.STOPPED and not row.waits]
    asking = [row for row in rows if cockpit.asked(row)]
    count = sum(row.session.group is not Group.STOPPED for row in stage.view.rows)
    still = sum(stage.still(row) is not None for row in rows)
    groups = [row.session.group for row in rows]
    works, idle, unknown = groups.count(Group.WORKING) - still, groups.count(Group.IDLE) - sum(row.session.group is Group.IDLE for row in asking), groups.count(Group.UNKNOWN)
    forms, least = _asks(asking, stage.columns // 2), view.forms_beyond()[-1]
    asks = next((said for said in forms if _wide([*least, said]) <= room), forms[-1])
    found = [(0 if view.waits_elsewhere else view.elsewhere, view.in_another(), SOFT), (count, f"{count} session{'' if count == 1 else 's'}", TEXT), (works, f"● {works} work", strong(NOW)), (still, f"◐ {still} quiet", TEXT), (idle, f"○ {idle} idle", IDLE), (unknown, f"· {unknown} no signal", SOFT), (ended, f"× {ended} ended", SOFT)]
    rest = [(text, style) for count, text, style in found if count]
    waits = view.beyond_in(room, [*([asks] if asks else []), *(text for text, _ in rest)])
    known = [[(text, strong(cockpit.ASKED)) for text in texts if text] for texts in (waits, [asks])]
    return known[0], known[1], rest


def _asks(asking: list[Row], room: int) -> list[str]:
    if not asking:
        return [""]
    forms = []
    for named in range(len(asking), 0, -1):
        more = f" and {len(asking) - named} more" if named < len(asking) else ""
        said = f"? {', '.join(f'{number(row)} {team.called(row)}' for row in asking[:named])}{more} asked you"
        if width_of(said) <= room:
            forms.append(said)
    forms.append(f"? session{'' if len(asking) == 1 else 's'} {', '.join(str(number(row)) for row in asking[:4])}{', …' if len(asking) > 4 else ''} asked you")
    return [*forms, f"? {len(asking)} sessions asked you"] if len(asking) > 1 else forms


def _clock(stage: Stage) -> tuple[str, str]:
    return time.strftime("%H:%M", time.localtime(stage.now)), strong(WHITE)


def _calm(canvas: Canvas, top: int, right: int, stage: Stage, ended: int) -> None:
    text, style = _clock(stage)
    canvas.put(top, right - width_of(text), text, style)
    brand = [] if stage.view.tabs else [("STEER-IT!", strong(PICK))]
    room = right - width_of(text) - 4
    left = room - sum(width_of(piece) + 3 for piece, _ in brand)
    waits, asks, rest = _counts(stage, ended, left)
    alone, nobody = stage.view.unseen(), team.nobody(stage.view).strip()
    brand = [] if alone and left < width_of(nobody) <= room else brand
    left = left if brand else room
    empty = not any(row.session.group is not Group.STOPPED for row in stage.view.rows)
    if empty and (width_of(nobody) <= left or not (waits or alone)):
        pieces = [(nobody, TEXT)]
    else:
        unread = [("sessions not read", TEXT)] if empty and stage.view.failed else []
        pieces = [*([(alone, TEXT)] if alone else []), *asks, *waits, *unread, *rest]
    pieces = [*brand, *pieces]
    while len(pieces) > len(brand) + 1 and _wide([piece for piece, _ in pieces]) > room:
        pieces.pop()
    _place(canvas, top, 1, right - width_of(text) - 3, pieces)
