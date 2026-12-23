from dataclasses import dataclass

from steer_it import listing, stage, team, timeline
from steer_it.cockpit import Row, asked, middle, tool_of, width_of
from steer_it.frames import FRAME, NEED, NOW, PICK, SOFT, TEXT, Canvas, strong
from steer_it.needs import visible
from steer_it.scrolling import Item
from steer_it.session import Group
from steer_it.stage import Stage, box_of, project_tint, span, tint_of

LANES, WHOLE, ANY = "lanes", "whole names", "any"
LEAST_CELL, WORDS_FROM = 19, 40
NAMES, WORD, TOOLS, LEAST_LANE, LEGEND = 24, 9, 8, 20, 70


@dataclass(frozen=True)
class Packed:
    entries: tuple[Row | str, ...]
    across: int
    high: int

    @property
    def height(self) -> int:
        return self.high + 2


@dataclass(frozen=True)
class Widths:
    size: int
    digits: int
    ages: int
    names: int
    lane: int
    words: bool
    gap: int


def plan(view_of: Stage, room: int, wanted: str, folded: bool) -> Packed | None:
    view = view_of.view
    if view.details or view.ended or not view.rows:
        return None
    first, rest = listing.items(view_of)
    rows = [one for _, one in [*first, *rest] if isinstance(one, Row)]
    waiting = view_of.waiting
    others = [row for row in rows if not row.waits]
    grouped: list[Row | str] = [*waiting]
    for row in others:
        project = "" if team.lead(row) else box_of(row)
        if project and not any(isinstance(one, Row) and not one.waits and box_of(one) == project and not team.lead(one) for one in grouped):
            grouped.append(project)
        grouped.append(row)
    most = (view_of.columns - 2) // LEAST_CELL
    kinds = ([others] if others else []) if folded else (grouped, [*waiting, *others])
    for across in range(1, most + 1):
        for entries in kinds:
            high = -(-len(entries) // across)
            if high + 2 <= room:
                packed = Packed(tuple(entries), across, high)
                return packed if _good(_widths(view_of, packed), packed, wanted) else None
    return None


def _good(widths: Widths, packed: Packed, wanted: str) -> bool:
    if wanted == LANES:
        return widths.lane > 0
    longest = max(width_of(team.called(row)) for row in packed.entries if isinstance(row, Row))
    return wanted == ANY or widths.names >= min(longest, NAMES)


def _widths(stand: Stage, packed: Packed) -> Widths:
    rows = [one for one in packed.entries if isinstance(one, Row)]
    size, digits = (stand.columns - 2) // packed.across, len(str(stand.last))
    longest = max((width_of(team.called(row)) for row in rows), default=8)
    shapes = []
    for words in ((True, False) if size >= WORDS_FROM else (False,)):
        ages = max((width_of(_age(stand, row, words)) for row in rows), default=2)
        room = size - 5 - digits - ages - (WORD + 1 + TOOLS if words else 3)
        names = min(room, max(longest, 8), NAMES)
        gap = int(room > min(longest, NAMES))
        lane = room - names - 2
        if lane >= LEAST_LANE:
            return Widths(size, digits, ages, names, lane - gap, words, gap)
        shapes.append(Widths(size, digits, ages, room - gap, 0, words, gap))
    return shapes[0]


def draw(canvas: Canvas, top: int, packed: Packed, stand: Stage) -> None:
    view, right, bottom = stand.view, canvas.columns - 1, top + packed.height - 1
    rows = [one for one in packed.entries if isinstance(one, Row)]
    view.up, view.down = 0, 0
    apart = [row for row in stand.waiting if row not in rows]
    view.order, view.tucked, view.folds = tuple(row.key for row in [*apart, *rows]), frozenset(), False
    view.scroll.window([Item(stage.number(row), box_of(row), row.waits) for row in rows], len(rows), stage.number(stand.chosen) if stand.chosen else 0)
    canvas.box(0, top, right, bottom, FRAME, 1)
    canvas.title(top, 0, right, [("SESSIONS", strong(TEXT))])
    widths = _widths(stand, packed)
    size, lane = widths.size - widths.gap, widths.lane
    for place in range(packed.across if lane else 0):
        left = 1 + place * widths.size + size - lane
        timeline.grid(canvas, top, bottom, left, lane, stand)
        timeline.heads(canvas, top, left, lane, stand, " ")
    for place, one in enumerate(packed.entries):
        column, line = divmod(place, packed.high)
        left, line = 1 + column * widths.size, top + 1 + line
        if isinstance(one, str):
            tint = project_tint(stand, one)[0]
            end = canvas.put(line, left + 1, middle(visible(one), size - lane - 4), strong(tint)) + 1
            canvas.across(line, end, left + size - lane - 2, tint) if end < left + size - lane - 2 else None
            continue
        _cell(canvas, line, left, widths, one, stand)
        if lane:
            timeline.lane(canvas, line, left + size - lane, lane, one, stand, solid=False)
    left = min(1 + (packed.across - 1) * widths.size + size - lane, canvas.columns - LEGEND)
    end = timeline.key_line(canvas, bottom, left, right - 1, stand) if lane else right - 1
    listing.foot(canvas, bottom, 2, end, listing.ways(stand))


def _age(stand: Stage, row: Row, words: bool) -> str:
    still = stand.still(row)
    lasted = span(stand.lasted(row) if still is None else still)
    return lasted if words else lasted.partition(" ")[0]


def _cell(canvas: Canvas, line: int, left: int, widths: Widths, row: Row, stand: Stage) -> None:
    digits, names, ages = widths.digits, widths.names, widths.ages
    chosen, number = row.key == stand.view.chosen, str(stage.number(row))
    canvas.places[line].append((left, left + widths.size - widths.gap, row.number))
    if chosen:
        canvas.put(line, left, "█", PICK)
    (said, style), _ = listing.state_words(stand, row, 0)
    sign, _, word = said.partition(" ")
    at = left + 1
    canvas.put(line, at + digits - len(number), number, style if row.waits or asked(row) or row.session.group is Group.WORKING else SOFT)
    if stand.typed and number.startswith(stand.typed) and not chosen:
        canvas.put(line, at + digits - len(number), stand.typed, listing.UNDERLINED)
    at = canvas.put(line, at + digits, sign, style) + 1
    canvas.put(line, at, middle(team.called(row), names), strong(PICK if chosen else NEED if row.waits else tint_of(stand, row)[0]))
    at += names + 1
    if widths.words:
        canvas.put(line, at, middle(word, WORD), style)
        at += WORD + 1
        canvas.put(line, at, f"{_age(stand, row, True):>{ages}}", style if style != strong(NOW) else NOW)
        canvas.put(line, at + ages + 1, tool_of(row, TOOLS), SOFT)
        return
    canvas.put(line, at, tool_of(row, 3), SOFT)
    canvas.put(line, at + 4, f"{_age(stand, row, False):>{ages}}", style if style != strong(NOW) else NOW)
