import time

from steer_it import cockpit, frames, team, team_map
from steer_it.cells import width_of
from steer_it.cockpit import PRESSED, Row, View, clip, middle
from steer_it.frames import NEED, NOW, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.needs import visible
from steer_it.session import Group
from steer_it.stage import TYPE, Stage, number, span
from steer_it.timeline import width as side

NEXT = "w"
TALL, LOW = 7, 5
FEWEST = 110
NAME_ROOM = 20
ONE = (" ██ ", "███ ", " ██ ", " ██ ", "████")

Pieces = list[tuple[str, str]]


def height(stage: Stage) -> int:
    return LOW if stage.small else TALL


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


def acted(row: Row, stage: Stage) -> str:
    return f", {span(max(stage.now - row.session.acted, 0))} ago" if row.session.action and row.session.acted else ""


def draw(canvas: Canvas, top: int, height: int, stage: Stage) -> list[str]:
    if height < 3 or canvas.columns < 12:
        return []
    waiting, right, bottom = stage.waiting, canvas.columns - 1, top + height - 1
    if stage.low and canvas.columns >= FEWEST:
        left = canvas.columns - side(canvas.columns)
        team_map.draw(canvas, top, bottom, left, right, stage)
        right = left - 3
    if not waiting:
        _calm(canvas, top, right, stage)
        if stage.low and canvas.columns < FEWEST:
            team_map.draw(canvas, top + 1, bottom, 1, right, stage)
        return []
    canvas.box(0, top, right, bottom, NEED, 2)
    end = canvas.title(top, 0, right, [(f"{len(waiting)} {'NEEDS' if len(waiting) == 1 else 'NEED'} YOU", strong(NEED))])
    _at_the_right(canvas, top, end + 1, right - 3, [*_counts(stage), _sessions(stage), _clock(stage)])
    if len(waiting) == 1:
        return _one(canvas, top + 1, right, height - 2, waiting[0], stage)
    return _some(canvas, top + 1, right, height - 2, waiting, stage)


def _one(canvas: Canvas, top: int, right: int, height: int, row: Row, stage: Stage) -> list[str]:
    lasted, at = stage.lasted(row), 3
    if right >= 40 and height >= 3:
        at = _digits(canvas, top, 4, number(row), height) + 4
    room = right - 1 - at
    for line in range(height):
        canvas.places[top + line].append((1, right, row.number))
    named = [(team.called(row), strong(WHITE)), (f"waits {_long(lasted)}" if lasted is not None else "waits", strong(NEED)), (place_of(row), SOFT)]
    if at == 3:
        named.insert(0, (str(number(row)), strong(NEED)))
    if len(row.prompts) > 1:
        named.append((f"asks 1 of {len(row.prompts)}", SOFT))
    _place(canvas, top, at, right - 2, _fitting(named, room, 2))
    asks, space = team.question(row), max(height - 2, 0)
    lines = folded(asks, room)
    is_whole = len(lines) <= space
    if not is_whole:
        lines = [*lines[: space - 1], _cut(lines[space - 1], room)] if space else []
    first = top + 1 + (len(lines) <= space - 2)
    for place, line in enumerate(lines):
        canvas.put(first + place, at, line, strong(WHITE), room)
    _said(canvas, top + height - 1, at, room, _ways(row, stage))
    return _held(row) if is_whole and room >= cockpit.TEXT_AT_LEAST else []


def _held(row: Row) -> list[str]:
    held = row.prompts[0] if row.prompts else None
    return [str(held.get("id"))] if held and held.get("command") else []


def _some(canvas: Canvas, top: int, right: int, height: int, waiting: list[Row], stage: Stage) -> list[str]:
    listed, shown = waiting[: height - 1], []
    size = max(len(str(number(row))) for row in listed)
    names = min(max(width_of(team.called(row)) for row in listed), NAME_ROOM, max(right // 3, 6))
    ages = [span(lasted) if (lasted := stage.lasted(row)) is not None else "" for row in listed]
    aged = max(width_of(age) for age in ages)
    for place, (row, age) in enumerate(zip(listed, ages, strict=True)):
        line = top + place
        canvas.places[line].append((1, right, row.number))
        at = canvas.put(line, 3, f"{number(row):>{size}}", strong(NEED)) + 2
        canvas.put(line, at, middle(team.called(row), names), strong(WHITE), names)
        canvas.put(line, at + names + 2, f"{age:>{aged}}", NEED)
        at += names + 2 + aged + 2
        room, asks = right - 1 - at, team.question(row)
        canvas.put(line, at, clip(asks, room), TEXT, room)
        if width_of(asks) <= room and room >= cockpit.TEXT_AT_LEAST:
            shown += _held(row)
    chosen = next((row for row in waiting if stage.chosen is not None and stage.chosen.key == row.key), None)
    parts = [f"+{len(waiting) - len(listed)} more"] if len(waiting) > len(listed) else []
    if stage.mode == TYPE:
        parts += ["type your answer below" if chosen else "[F12] list"]
    else:
        parts += [f"[{NEXT}] next", *([f"{way} {number(chosen)}" if way == "[Enter] answer" else way for way in _ways(chosen, stage)] if chosen else ["[number] choose"])]
    _said(canvas, top + height - 1, 3, right - 4, parts)
    return shown


def _ways(row: Row, stage: Stage) -> list[str]:
    own = f"[{number(row)}] choose"
    chosen = stage.chosen is not None and stage.chosen.key == row.key
    if stage.mode == TYPE:
        return ["type your answer below"] if chosen else ["[F12] list", own]
    way, first = stage.view.way_of(row.session), [] if chosen else [own]
    if way:
        return [*first, "[Enter] answer" if way.hosted else "[Enter] answer in its window"]
    if any(prompt.get("answer") for prompt in row.prompts):
        return [*first, "[y] its approval page"]
    return ["answer in its own window"]


def _digits(canvas: Canvas, top: int, at: int, value: int, height: int) -> int:
    if height < 5:
        return canvas.big(top, at, value, NEED, 3)
    for digit in str(value):
        lit = frames.SEGMENTS[digit]
        rows = ONE if digit == "1" else (_bar("a" in lit) or _posts("f" in lit, "b" in lit), _posts("f" in lit, "b" in lit), _bar("g" in lit) or _posts("f" in lit, "b" in lit), _posts("e" in lit, "c" in lit), _bar("d" in lit) or _posts("e" in lit, "c" in lit))
        for place, dots in enumerate(rows):
            for column, dot in enumerate(dots):
                if dot != " ":
                    canvas.put(top + place, at + column, dot, NEED)
        at += 6 if digit == "1" else 8
    return at - 2


def _bar(is_lit: bool) -> str:
    return "██████" if is_lit else ""


def _posts(left: bool, right: bool) -> str:
    return f"{'██' if left else '  '}  {'██' if right else '  '}"


def _long(seconds: float) -> str:
    minutes = int(seconds) // 60
    return f"{minutes} minute{'' if minutes == 1 else 's'}" if minutes < 60 else span(seconds)


def _cut(text: str, room: int) -> str:
    return f"{text} …" if width_of(text) + 2 <= room else clip(f"{text}……", room)


def _said(canvas: Canvas, line: int, at: int, room: int, parts: list[str]) -> None:
    end = at + room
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


def _at_the_right(canvas: Canvas, line: int, start: int, right: int, pieces: Pieces) -> None:
    pieces = _fitting(pieces, right - start)
    size = sum(width_of(text) + 3 for text, _ in pieces) - 3
    if size <= right - start:
        canvas.put(line, right - size, " " * (size + 2))
        _place(canvas, line, right - size + 1, right, pieces)


def _counts(stage: Stage) -> Pieces:
    rows = [row for row in stage.view.rows if row.session.group is not Group.STOPPED and not row.waits]
    asked = sum(bool(cockpit.asked(row)) for row in rows)
    still = sum(stage.still(row) is not None for row in rows)
    groups = [row.session.group for row in rows]
    works, idle, unknown = groups.count(Group.WORKING) - still, groups.count(Group.IDLE) - asked, groups.count(Group.UNKNOWN)
    found = [(works, f"● {works} work", strong(NOW)), (asked, f"? {asked} question{'' if asked == 1 else 's'} for you", strong(cockpit.ASKED)), (still, f"◐ {still} quiet", TEXT), (idle, f"○ {idle} idle", TEXT), (unknown, f"× {unknown} no signal", SOFT)]
    return [(text, style) for count, text, style in found if count]


def _sessions(stage: Stage) -> tuple[str, str]:
    count = sum(row.session.group is not Group.STOPPED for row in stage.view.rows)
    return f"{count} session{'' if count == 1 else 's'}", SOFT


def _clock(stage: Stage) -> tuple[str, str]:
    return time.strftime("%H:%M", time.localtime(stage.now)), strong(WHITE)


def _calm(canvas: Canvas, top: int, right: int, stage: Stage) -> None:
    text, style = _clock(stage)
    canvas.put(top, right - width_of(text), text, style)
    if any(row.session.group is not Group.STOPPED for row in stage.view.rows):
        said = "nobody is known to need you" if stage.view.failed else "nobody needs you"
        pieces = [("STEER-IT", strong(WHITE)), (said, TEXT), *_counts(stage)]
    else:
        pieces = [("STEER-IT", strong(WHITE)), (team.nobody(stage.view).strip(), TEXT)]
    pieces = _fitting(pieces, right - width_of(text) - 4, 2)
    _place(canvas, top, 1, right - width_of(text) - 3, [pieces[0], *pieces[2:], pieces[1]])
