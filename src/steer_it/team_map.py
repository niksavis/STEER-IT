from steer_it import cockpit
from steer_it.cells import width_of
from steer_it.cockpit import Row, clip
from steer_it.frames import HOT, NEED, NOW, PICK, SOFT, TEXT, Canvas, strong
from steer_it.needs import visible
from steer_it.session import Group
from steer_it.stage import Stage, number

WAITS = "!"
SIGNS = {Group.WORKING: ("●", NOW), Group.IDLE: ("○", TEXT), Group.UNKNOWN: ("×", SOFT)}
LONG, SHORT = 16, 8

Block = tuple[str, list[Row]]
Mark = tuple[int, int, Row]
Name = tuple[int, int, str]
Placed = tuple[list[Name], list[Mark], int]


def sign(row: Row, stage: Stage) -> tuple[str, str]:
    if row.waits:
        return WAITS, strong(NEED)
    if row.session.fault:
        return "×", HOT
    if cockpit.asked(row):
        return "?", cockpit.ASKED
    return ("◐", NOW) if stage.still(row) is not None else SIGNS.get(row.session.group, ("×", SOFT))


def draw(canvas: Canvas, top: int, bottom: int, left: int, right: int, stage: Stage) -> int:
    rows = [row for row in stage.view.rows if row.session.group is not Group.STOPPED]
    lines, room = bottom - top + 1, right - left + 1
    if not rows or lines < 1 or room < 12:
        return 0
    digits = len(str(max(number(row) for row in rows)))
    names, marks, step = _arranged(rows, lines, room, digits)
    hidden = len(rows) - len(marks)
    for line, at, text in names:
        canvas.put(top + line, left + at, text, SOFT)
    for line, at, row in marks:
        glyph, style = sign(row, stage)
        chosen = stage.chosen is not None and stage.chosen.key == row.key
        end = canvas.put(top + line, left + at, glyph, style)
        end = canvas.put(top + line, end + (step == digits + 4), f"{number(row):<{digits}}", strong(NEED) if row.waits else strong(PICK) if chosen else TEXT)
        canvas.places[top + line].append((left + at, end, row.number))
    if hidden:
        text = f"+{hidden}"
        canvas.put(bottom, right + 1 - width_of(text), text, SOFT)
    return hidden


def _arranged(rows: list[Row], lines: int, room: int, digits: int) -> Placed:
    blocks: list[Block] = [(project, [row for row in rows if visible(row.project) == project]) for project in dict.fromkeys(visible(row.project) for row in rows)]
    if len(blocks) <= lines and (found := _listed(blocks, room, digits + 4)):
        return found
    for names, step in ((LONG, digits + 4), (LONG, digits + 2), (SHORT, digits + 2), (0, digits + 2)):
        if found := _flowing(blocks, lines, room, names, step):
            return found
    kept = list(rows)
    while len(kept) > 1:
        kept.remove(next((row for row in reversed(kept) if not row.waits), kept[-1]))
        if found := _flowing([("", kept)], lines, room - len(str(len(rows))) - 2, 0, digits + 2):
            return found
    return [], [], 0


def _listed(blocks: list[Block], room: int, step: int) -> Placed | None:
    size = min(max(width_of(name) for name, _ in blocks), LONG) + 2
    if any(size + len(rows) * step - 2 > room for _, rows in blocks):
        return None
    return [(line, 0, clip(name, LONG)) for line, (name, _) in enumerate(blocks)], [(line, size + place * step, row) for line, (_, rows) in enumerate(blocks) for place, row in enumerate(rows)], step


def _flowing(blocks: list[Block], lines: int, room: int, longest: int, step: int) -> Placed | None:
    names: list[Name] = []
    marks: list[Mark] = []
    line, at = 0, 0
    for name, rows in blocks:
        text = clip(name, longest) if longest else ""
        if text:
            if at + width_of(text) + 1 + step - 1 > room:
                line, at = line + 1, 0
            names.append((line, at, text))
            at += width_of(text) + 1
        for row in rows:
            if at + step - 1 > room:
                line, at = line + 1, 0
            marks.append((line, at, row))
            at += step
        at += 1 if longest else 0
    return (names, marks, step) if line < lines else None
