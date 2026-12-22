import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Protocol

from steer_it import cells, cockpit, tab_screen
from steer_it.cockpit import BOLD, GREY, LEADS, NEEDS_LINE, NEEDS_YOU, OWN_TEXT, SELECTED, SELECTED_LINE, STATES, THIN, Bar, Glimpse, Key, Line, Row, Screen, View, clip, fit, middle, width_of
from steer_it.needs import age, visible
from steer_it.opening import why_not
from steer_it.session import Group, Kind

LEAD, POINTER = "◆", "▶"
TITLE = f"{BOLD};{OWN_TEXT}"
TOOLS = {"claude": "Claude Code", "codex": "Codex", "copilot": "Copilot"}
ALL_KEYS = "?"
SIDE_BY_SIDE, NARROWEST_STRIPS, TWO_COLUMNS, WITH_USAGE = 72, 40, 137, 120
LEAST_LIST, MOST_LIST, LIVE_WIDTH = 26, 76, 83
WITH_STATE, WITH_DOING = 36, 57
NAME, STATE, SINCE = 18, 9, 3
SMALLEST_FRAME, ROOMY, LEAST_LIVE = 7, 14, 8
FEWEST_WAITS, FEWEST_OTHERS, LEAST_RIGHT = 8, 3, 5
QUESTION_LINES = 4
NO_REASON, LOOK = "gives no reason", "; [Enter] shows its screen"

Marks = tuple[tuple[int, int, str], ...]
Part = tuple[str, str]


@dataclass(frozen=True)
class Strips:
    of: Callable[[Key], Line]
    ended: list[tuple[str, str, Key]]
    axis: str
    signs: list[Part]


class Past(Protocol):
    def strips(self, width: int, now: float, with_ended: bool) -> Strips: ...
    def usage(self, columns: int, now: float) -> list[Line]: ...
    def short(self, now: float) -> Part: ...


@dataclass(frozen=True)
class Slid:
    lines: list[Line]
    seen: list[Row]
    up: int = 0
    down: int = 0


def lead(row: Row) -> bool:
    return row.told.get("role") in LEADS


def question(row: Row) -> str:
    saved = row.told.get("question")
    waiting = row.session.group is Group.WAITING
    now = waiting and (row.prompts or row.session.asked or row.session.text not in ("", "input needed"))
    said = visible(saved) if isinstance(saved, str) and saved and not now else cockpit._doing(row)
    return NO_REASON if said in ("", "input needed") else said


def draw(view: View, notes: list[str], now: float, columns: int, rows: int, bottom: list[Line], past: Past | None = None, glimpse: Glimpse | None = None, note: str = "", typing: str = "", below: bool = False) -> Screen:
    bottom = bottom[: max(rows - 2, 0)]
    if notes and (rows >= 20 or (view.failed and rows >= 6)):
        more = f"  (+{len(notes) - 1} more: [b])" if len(notes) > 1 else ""
        text = clip(f" {clip(visible(notes[0]), columns - len(more) - 2)}{more}", columns)
        bottom = [Line(text, GREY, keys=((len(text) - 4, len(text) - 1, "b"),) if text.endswith("[b])") else ()), *bottom]
    history = view.history and past is not None and columns >= NARROWEST_STRIPS
    whole = max(rows - 1 - len(bottom), 0)
    usage = past.usage(columns, now)[: max(whole - ROOMY, 0)] if view.history and past else []
    height = whole - len(usage)
    head = _header(view, columns, now, note, past)
    strips = past.strips(columns - 3 - _list_width(columns, True), now, view.ended) if history and past else None

    def body(room: int, look: Glimpse | None = None) -> tuple[list[Line], list[str], bool]:
        view.sides = {}
        return _body(view, now, max(columns, LEAST_LIST), room, strips, look, below or bool(typing), " to come back: press F12 " if typing else "")

    if columns >= LEAST_LIST and (height >= ROOMY or (height >= SMALLEST_FRAME and len(_listed(body(height)[0])) == len(view.rows))):
        lines, seen, framed = body(height, glimpse)
        return Screen([head, *lines, *usage, *bottom][:rows], seen, framed)
    slid = _plain(view, height, columns, now, _listed(body(max(height, ROOMY))[0]))
    view.sides, view.up, view.down = {}, slid.up, slid.down
    lines = slid.lines or [Line(clip(_nobody(view), columns))]
    return Screen([head, *_padded(lines, height), *usage, *bottom][:rows], _seen(slid.seen, columns))


def _listed(lines: list[Line]) -> set[int]:
    return {row for line in lines for _, _, row in line.places} | {line.row for line in lines if line.row}


def _plain(view: View, height: int, columns: int, now: float, framed: set[int]) -> Slid:
    waiting = sum(row.waits and row.number in framed for row in view.rows)
    fits = (_slide(view, view.rows, room, lambda row: Line(""), columns) for room in range(height, 0, -1))
    room = next((height - at for at, slid in enumerate(fits) if len(slid.seen) <= len(framed) and sum(row.waits for row in slid.seen) <= waiting), min(height, 1))
    return _slide(view, view.rows, room, lambda row: _row(view, row, columns, now), columns)


def _list_width(columns: int, history: bool) -> int:
    if columns < SIDE_BY_SIDE:
        return LEAST_LIST if history else columns - 2
    return min(max(columns - LIVE_WIDTH, LEAST_LIST), MOST_LIST)


def _body(view: View, now: float, columns: int, height: int, strips: Strips | None, glimpse: Glimpse | None, below: bool, back: str) -> tuple[list[Line], list[str], bool]:
    waits = [row for row in view.rows if row.waits]
    rest = [row for row in view.rows if not row.waits]
    present = {row.key for row in view.rows}
    ended = [one for one in strips.ended if one[2] not in present] if strips else []
    drawn_ended = ended if view.ended else []
    whole = below and strips is None
    left = columns - 2 if whole else _list_width(columns, strips is not None)
    right = columns - 3 - left if not whole and (columns >= SIDE_BY_SIDE or strips) else 0
    free = height - (3 if waits else 2)
    kept = 0 if whole or strips else LEAST_RIGHT
    block = min(len(waits), max(free // 3, min(FEWEST_WAITS, free - FEWEST_OTHERS), free - max(len(rest) + len(drawn_ended), kept)))
    room = free - block

    def asks(row: Row) -> Line:
        return _asks(view, row, columns - 2, now, strips, left)

    first = _slide(view, waits, block, asks, columns - 2, NEEDS_LINE)
    team = _team(view, rest, room, left, now, left > 2 * WITH_STATE if whole else columns >= TWO_COLUMNS and strips is None)
    spare = max(room - len(team.lines), 0)
    drawn_ended = drawn_ended if len(drawn_ended) <= spare else drawn_ended[: max(spare - 1, 0)]
    others = len(team.lines)
    team = replace(team, lines=[*team.lines, *(_gone(one, left) for one in drawn_ended)])
    if spare and view.ended and (missing := len(ended) - len(drawn_ended)):
        team = replace(team, lines=[*team.lines, Line(fit(f"  ↓ {missing} more ended", left), GREY)])
    _pages(view, waits, first, team)
    seen = [] if strips else _seen(first.seen, columns)
    place = next((place for place, row in enumerate(view.rows, 1) if row.key == view.chosen), 0)
    counted = f" {place} of {len(view.rows)} " if place else ""
    title = _title(view, len(ended), left)
    alone = f"1 of {len(waits)}" if len(first.lines) == 1 < len(waits) else "longest first"
    out = [_top([(f"NEEDS YOU · {alone}", NEEDS_YOU)], columns, NEEDS_LINE)] if waits else []
    out += [_walls([(line, columns - 2)], NEEDS_LINE) for line in first.lines]
    corners = "├┤" if waits else "┌┐"
    framed = False
    if strips:
        by_row = {row.number: row.key for row in rest}
        rows = _padded(team.lines, room)
        gone = {others + index: one[2] for index, one in enumerate(drawn_ended)}
        side = [strips.of(by_row.get(line.row) or gone.get(at)) if line.row or at in gone else Line("") for at, line in enumerate(rows)]
        out.append(_split(corners, "┬", title, strips.signs, left, right))
        out += [_walls([(one, left), (two, right)], GREY) for one, two in zip(rows, side, strict=True)]
        out.append(_floor(counted, left, strips.axis, right))
    elif right:
        about = _right(view, now, right, room, glimpse, columns)
        out.append(_split(corners, "┬", title, about.title, left, right))
        out += [_walls([(one, left), (two, right)], GREY) for one, two in zip(_padded(team.lines, room), _padded(about.lines, room), strict=True)]
        out.append(_floor(counted, left, "", right))
        seen, framed = [*about.shown, *seen], about.live
    else:
        lines = team.lines
        about = None
        if not below and len(rest) <= len([line for line in lines if line.row]) and (under := room - len(lines) - 1) >= LEAST_LIVE:
            about = _right(view, now, left, under, glimpse, columns)
        out.append(_keys_in(_top(title, columns, GREY, corners)))
        if about:
            out += [_walls([(line, left)], GREY) for line in lines]
            out.append(_top(about.title, columns, GREY, "├┤"))
            out += [_walls([(line, left)], GREY) for line in _padded(about.lines, under)]
            seen, framed = [*about.shown, *seen], about.live
        else:
            out += [_walls([(line, left)], GREY) for line in _padded(lines, room)]
        out.append(_floor(counted, left, back, 0))
    return out, list(dict.fromkeys(seen)), framed


def _pages(view: View, waits: list[Row], block: Slid, team: Slid) -> None:
    if any(row.key == view.chosen for row in waits):
        view.up, view.down = block.up, block.down or team.down
    else:
        view.up, view.down = team.up or block.up, team.down


def _seen(rows: list[Row], columns: int) -> list[str]:
    room = columns - 2 - (3 + NAME + 1 + SINCE + 2) - 1
    asking = [row for row in rows if row.prompts and row.session.group is Group.WAITING]
    return [str(row.prompts[0].get("id")) for row in asking if room - width_of(visible(f"{row.prompts[0].get('tool')}: ")) >= cockpit.TEXT_AT_LEAST]


def _padded(lines: list[Line], room: int) -> list[Line]:
    return lines[:room] + [Line("")] * (room - len(lines))


def _pieces(parts: Iterable[Part], columns: int, right: list[Part]) -> Line:
    text, marks = "", []
    for part, style in parts:
        start = len(text) + (3 if text else 1)
        if start + width_of(part) > columns:
            if text:
                break
            start, part = 0, clip(part, columns)
        text = text.ljust(start) + part
        marks.append((start, start + len(part), style))
    while right and width_of(text) + sum(3 + width_of(part) for part, _ in right) > columns - 1:
        right = right[1:]
    at = columns - 1 - sum(width_of(part) for part, _ in right) - 3 * max(len(right) - 1, 0)
    for part, style in right:
        text = text + " " * (at - width_of(text)) + part
        marks.append((len(text) - len(part), len(text), style))
        at += width_of(part) + 3
    return Line(text, "", tuple(marks))


def _header(view: View, columns: int, now: float, note: str, past: Past | None) -> Line:
    count = _need(view)
    if note:
        kept = clip(note, note_room(view, columns))
        return _pieces([(count, NEEDS_YOU), (kept, BOLD)] if count else [(kept, BOLD)], columns, [])
    left = _counted(view.rows)
    nobody = "nobody is known to need you" if left[Group.UNKNOWN] or view.failed else "nobody needs you"
    parts = [(count, NEEDS_YOU) if count else (nobody, BOLD)]
    parts += [(f"{STATES[group][0]} {many} {_told(group, many)}", STATES[group][2]) for group, many in left.items() if many]
    right = [past.short(now)] if past and columns >= WITH_USAGE else []
    if columns >= 90:
        right += [(f"{len(view.rows)} session{'s' if len(view.rows) != 1 else ''}", ""), (time.strftime("%H:%M", time.localtime(now)), "")]
    right += [("STEER-IT!", SELECTED_LINE)] if columns >= 60 else []
    return _pieces(parts if view.rows else [("sessions not read" if view.failed else "no session runs", BOLD)], columns, right)


def note_room(view: View, columns: int) -> int:
    count = _need(view)
    return max(columns - 1 - (len(count) + 3 if count else 0), 0)


def _need(view: View) -> str:
    waiting = sum(row.waits for row in view.rows)
    return f"! {waiting} need{'s' if waiting == 1 else ''} you" if waiting else ""


def _told(group: Group, count: int) -> str:
    if group is Group.UNKNOWN:
        return "works or waits" if count == 1 else "work or wait"
    return "idle" if group is Group.IDLE else "works" if count == 1 else "work"


def _counted(rows: list[Row]) -> dict[Group, int]:
    return {group: sum(not row.waits and row.session.group is group for row in rows) for group in (Group.UNKNOWN, Group.WORKING, Group.IDLE)}


def _title(view: View, ended: int, width: int) -> list[Part]:
    folded = ended or len(view.folded)
    parts = [("TEAM", TITLE)]
    parts += [(f"× {folded} [e]", GREY)] if folded else [("[e] hide ended", GREY)] if view.ended else []
    parts += [(f"○ {len(view.hidden)} [h]", GREY)] if view.hidden else []
    return parts[1:] if len(parts) > 1 and sum(3 + width_of(part) for part, _ in parts) > width else parts


def _nobody(view: View) -> str:
    if view.rows:
        return "No other session runs."
    if view.failed:
        return " The sessions could not be read. The last lines say why."
    return " Only idle helpers remain. [h] shows them." if view.hidden else " No session runs now. [s] starts one."


def _team(view: View, rest: list[Row], room: int, width: int, now: float, wide: bool) -> Slid:
    if not rest:
        return Slid([Line(clip(_nobody(view) if not view.rows else "", width), GREY)], [])

    def made(size: int) -> Callable[[Row], Line]:
        return lambda row: _row(view, row, size, now)

    if len(rest) <= room or not wide:
        slid = _slide(view, rest, room, made(width), width)
        leads = sum(lead(row) for row in rest)
        if len(rest) < room and 0 < leads < len(rest):
            return replace(slid, lines=[*slid.lines[:leads], Line(""), *slid.lines[leads:]])
        return slid
    size = (width - 2) // 2
    slid = _slide(view, rest, 2 * room, made(size), size)
    one, two = slid.lines[:room], _padded(slid.lines[room:], room)
    for left, right in zip(one, two):
        if left.row and right.row:
            view.sides |= {left.row: right.row, right.row: left.row}
    return replace(slid, lines=[_beside(left, size, right) for left, right in zip(one, two)])


def _beside(left: Line, size: int, right: Line) -> Line:
    text = fit(left.text, size) + "  "
    marks = _filled(left.marks, left.style, 0, size) + _moved(_filled(right.marks, right.style, 0, len(right.text)), len(text))
    places = tuple((start, end, line.row) for start, end, line in ((0, size + 1, left), (size + 1, 2 * size + 2, right)) if line.row)
    return Line(text + right.text, "", marks, left.row or right.row, places=places)


def _moved(marks: Marks, by: int) -> Marks:
    return tuple((start + by, end + by, style) for start, end, style in marks)


def _slide(view: View, rows: list[Row], room: int, made: Callable[[Row], Line], width: int, style: str = GREY) -> Slid:
    if len(rows) <= room:
        return Slid([made(row) for row in rows], rows)
    if room < 1:
        return Slid([], [], down=rows[0].number if rows else 0)
    at = next((place for place, row in enumerate(rows) if row.key == view.chosen), 0)
    if room < 3:
        top = min(at, len(rows) - 1)
        size = 1
        lines = [made(rows[top])]
        if room == 2:
            lines.append(_more([*rows[:top], *rows[top + 1 :]], width, "↓" if rows[top + 1 :] else "↑", style))
        return Slid(lines, rows[top : top + 1], rows[max(top - 1, 0)].number if top else 0, rows[top + 1].number if top + 1 < len(rows) else 0)
    top = 0 if at < room - 1 else min(at - (room - 3), len(rows) - (room - 1))
    down = top + room - bool(top) < len(rows)
    size = room - bool(top) - down
    lines = [_more(rows[:top], width, "↑", style)] if top else []
    lines += [made(row) for row in rows[top : top + size]]
    lines += [_more(rows[top + size :], width, "↓", style)] if down else []
    up_to = rows[max(top - size, 0)].number if top else 0
    return Slid(lines, rows[top : top + size], up_to, rows[min(top + 2 * size - 1, len(rows) - 1)].number if down else 0)


def _more(rows: list[Row], width: int, arrow: str, style: str) -> Line:
    if style == NEEDS_LINE:
        return Line(fit(f"  {arrow} {len(rows)} more need{'s' if len(rows) == 1 else ''} you", width), NEEDS_LINE)
    parts = " ".join(f"{STATES[group][0]}{count}" for group, count in _counted(rows).items() if count)
    waiting = sum(row.waits for row in rows)
    return Line(fit(f"  {arrow} {len(rows)} more  {f'!{waiting} ' if waiting else ''}{parts}", width), NEEDS_LINE if waiting else style)


def _since(row: Row, now: float) -> str:
    return age(row.since, now) if row.since else ""


def _called(row: Row) -> str:
    return row.name or f"{TOOLS.get(row.session.tool, row.session.tool)}, no name"


def _asks(view: View, row: Row, width: int, now: float, strips: Strips | None, left: int) -> Line:
    chosen = row.key == view.chosen
    room = NAME if left >= LEAST_LIST else max(left - 8, 1)
    name = (f"{LEAD} " if lead(row) else "") + _called(row)
    text = f"{POINTER if chosen else ' '}! {fit(middle(name, room), room)} {_since(row, now):>{SINCE}} "
    marks: Marks = ((1, 2, NEEDS_YOU), (3, 3 + len(middle(name, room)), BOLD))
    if strips:
        text = fit(text, left + 1)
        strip = strips.of(row.key)
        marks += _moved(strip.marks, len(text))
        return Line(text + strip.text, SELECTED if chosen else "", marks if not chosen else ((0, 1, SELECTED_LINE), *marks), row.number)
    text += " "
    said = question(row)
    unsaid = said == NO_REASON
    said += LOOK if unsaid and view.way_of(row.session) else ""
    start = len(text)
    text += clip(said, max(width - width_of(text) - 1, 0))
    if unsaid:
        marks += ((start, len(text), GREY),) if not chosen else ()
    return Line(fit(text, width), SELECTED if chosen else "", marks if not chosen else ((0, 1, SELECTED_LINE), *marks), row.number)


def _row(view: View, row: Row, width: int, now: float) -> Line:
    chosen = row.key == view.chosen
    symbol, state, style = ("!", "needs you", NEEDS_YOU) if row.waits else STATES[row.session.group]
    with_state, with_doing = width >= WITH_STATE, width >= WITH_DOING
    room = max(width - 3 - 2 - SINCE - (STATE + 1 if with_state else 0), 1) if not with_doing else NAME
    name = middle((f"{LEAD} " if lead(row) else "") + _called(row), room)
    text = f"{POINTER if chosen else ' '}{symbol} "
    marks: list[tuple[int, int, str]] = [(0, 1, SELECTED_LINE)] if chosen else []
    marks.append((1, 2, cockpit.SELECTED_COLOURS.get(style, style) if chosen else style))
    text += f"{fit(name, room)} "
    if with_state:
        at = len(text)
        text += f"{state:<{STATE}} "
        marks.append((at, at + len(state), cockpit.SELECTED_COLOURS.get(style, style) if chosen else style))
    text += f"{_since(row, now):>{SINCE}} "
    if with_doing:
        at = len(text) + 1
        said = question(row) if row.waits else cockpit._doing(row) or TOOLS.get(row.session.tool, row.session.tool)
        text += f" {clip(said, width - width_of(text) - 2)}"
        marks += [(at, len(text), GREY)] if not chosen else []
    return Line(fit(text, width), SELECTED if chosen else "", tuple(marks), row.number)


def _gone(one: tuple[str, str, Key], width: int) -> Line:
    name, told, _ = one
    room = max(width - 4 - width_of(told) - 1, 1)
    return Line(fit(f" × {fit(middle(name, room), room)} {told}", width), GREY)


@dataclass(frozen=True)
class About:
    title: list[Part]
    lines: list[Line]
    shown: list[str]
    live: bool = False


def _right(view: View, now: float, width: int, room: int, glimpse: Glimpse | None, columns: int) -> About:
    row = view.selected()
    if row is None:
        told = "The session you selected is gone. Press ↑ or ↓ to select another one." if view.rows else "Press [s] to start a session. You choose the project, the tool and the model."
        return About([("no session selected" if view.rows else "sessions not read" if view.failed else "nothing runs yet", TITLE)], [Line(""), *_wrapped(told, width, 4)], [])
    lines, shown, live = _about(view, row, width, room, glimpse, columns, now)
    title = [(middle(row.name or "no name", max(min(width // 2, width - 28), 8)), TITLE), (TOOLS.get(row.session.tool, row.session.tool), OWN_TEXT), *([] if live else [(_state(row), OWN_TEXT)]), *_starter(row)]
    last = "live screen" if live else "what is known"
    title += [(last, OWN_TEXT)] if live or sum(width_of(part) + 3 for part, _ in title) + len(last) <= width - 4 else []
    return About(title, lines, shown, live)


def _about(view: View, row: Row, width: int, room: int, glimpse: Glimpse | None, columns: int, now: float) -> tuple[list[Line], list[str], bool]:
    captured = glimpse(row.session, width + 1, room) if glimpse else None
    lines: list[Line] = []
    shown: list[str] = []
    if row.waits and row.prompts:
        answer = row.prompts[0].get("answer")
        address = _wrapped(str(answer), width, 2) if answer else []
        space = max((room - 1 if captured is None else max(room // 2, LEAST_RIGHT)) - len(address), 1)
        each = min(max(3, space // len(row.prompts) - 1), max(space - (2 if len(row.prompts) > 1 else 0), 1))
        for place, prompt in enumerate(row.prompts):
            part = [Line(text, BOLD) for text in cockpit._prompt_lines(prompt, each, width)]
            left = len(row.prompts) - place
            if len(lines) + len(part) + (2 if left > 1 else 0) > space:
                lines.append(Line(clip(f" {left} more prompt{'s' if left > 1 else ''} wait: steer prompts", width), NEEDS_LINE))
                break
            shown.append(str(prompt.get("id")))
            lines += [*part, Line("")]
        if address:
            lines = [*lines[:space], *address, Line("")]
    elif row.waits and (captured is None or width_of(question(row)) > columns - 30):
        lines = [*_wrapped(question(row), width, QUESTION_LINES, BOLD), Line("")]
    if captured is None:
        facts = [line for name, value in _facts(view, row, now) for line in _fact(name, value, width)]
        why = _wrapped(_why(view, row), width, 3, GREY)
        spare = room - len(lines) - len(facts) - 1
        why = why if spare >= len(why) else _wrapped(_why(view, row), width, max(spare, 1), GREY)
        return [*[*lines, *facts, Line("")][: max(room - len(why), 0)], *why], shown, False
    if row.session.group is Group.UNKNOWN and not row.waits:
        lines = [Line(clip(f" works or waits: {TOOLS.get(row.session.tool, row.session.tool)} does not say which", width), GREY)]
    left = max(room - len(lines), 0)
    return [*lines, *(_screened(line, width) for line in (captured[-left:] if left else []))][:room], shown, True


def _state(row: Row) -> str:
    return "needs you" if row.waits else STATES[row.session.group][1]


def _starter(row: Row) -> list[Part]:
    if row.session.kind is not Kind.STARTED:
        return []
    return [(f"started by {middle(visible(row.session.parent), 24)}" if row.session.parent else "started by another session", OWN_TEXT)]


def _facts(view: View, row: Row, now: float) -> list[Part]:
    doing = "" if row.waits else cockpit._doing(row)
    task = row.told.get("task")
    tool = TOOLS.get(row.session.tool, row.session.tool)
    state = "needs you" if row.waits else f"works or waits: {tool} does not say which" if row.session.group is Group.UNKNOWN else STATES[row.session.group][1]
    since = _since(row, now)
    facts = [("State", f"{state}, {since}" if since else state), ("Now" if row.session.group is not Group.IDLE else "Last words", doing), ("Task", str(task) if task else ""), ("Project", row.project if row.project != cockpit.OTHER else "")]
    facts += [("Goal", str(view.goals.get(row.project) or ""))]
    return [(name, visible(value)) for name, value in facts if value]


def _fact(name: str, value: str, width: int) -> list[Line]:
    first, *rest = cockpit._wrapped(value, max(width - 12, 10), 3)
    return [Line(clip(f" {name:<11}{first}", width), "", ((1, 1 + len(name), GREY),)), *(Line(clip(f"{'':12}{part}", width)) for part in rest)]


def _why(view: View, row: Row) -> str:
    way = view.way_of(row.session)
    if way is None:
        return why_not(row.session)
    return f"Its screen does not show here. [Enter] opens it in {way.where}. Way back: {way.back}."


def _wrapped(text: str, width: int, most: int, style: str = "") -> list[Line]:
    return [replace(line, style=style) if style else line for line in cockpit.told_lines(text, width, most)]


def _screened(captured: str, width: int) -> Line:
    row = tab_screen.cells_of(captured)[0]
    room = width - 1
    if sum(cells.cell_width(character) for _, character in row) > room:
        while row and sum(cells.cell_width(character) for _, character in row) > room - 1:
            row = row[:-1]
        row = [*row, (row[-1][0] if row else (), "…")]
    text, marks, start, last = " ", [], 1, ""
    for style, character in [*row, ((), "")]:
        now = ";".join(part for _, part in style)
        if now != last or not character:
            if last and len(text) > start:
                marks.append((start, len(text), last))
            start, last = len(text), now
        text += character
    return Line(text, "", tuple(marks))


def _titled(text: str, title: list[Part], width: int) -> tuple[str, Marks]:
    marks: list[tuple[int, int, str]] = []
    room = width - 2
    for part, style in title:
        between = " · " if marks else ""
        left = room - width_of(text) - len(between)
        if left < min(width_of(part), 4):
            break
        part = clip(part, left)
        text += between
        marks.append((len(text), len(text) + len(part), style))
        text += part
    text += " " if marks else ""
    return text + THIN * (width - width_of(text)), tuple(marks)


def _keys_in(line: Line) -> Line:
    found = tuple((one.start(), one.end(), one.group()[1:-1]) for one in cockpit.KEY.finditer(line.text) if len(one.group()) == 3)
    return replace(line, keys=found)


def _top(title: list[Part], columns: int, edge: str, corners: str = "┌┐") -> Line:
    text, marks = _titled(f"{corners[0]}{THIN} ", title, columns - 1)
    return Line(text + corners[1], edge, marks)


def _split(corners: str, middle_edge: str, one: list[Part], two: list[Part], left: int, right: int) -> Line:
    text, marks = _titled(f"{corners[0]}{THIN} ", one, left + 1)
    more, more_marks = _titled(f"{THIN} ", two, right)
    start = len(text) + 1
    return replace(_keys_in(Line(text)), text=f"{text}{middle_edge}{more}{corners[1]}", style=GREY, marks=(*marks, *_moved(more_marks, start)))


def _floor(counted: str, left: int, foot: str, right: int) -> Line:
    if not right:
        back = f"{foot}{THIN * 2}" if foot and len(foot) + len(counted) + 3 < left else ""
        return Line(f"└{THIN * (left - 1 - len(counted) - len(back))}{back}{counted}{THIN}┘", GREY)
    text = "└" + THIN * (left - 1 - len(counted)) + counted + THIN
    return Line(text + "┴" + foot + THIN * (right - width_of(foot)) + "┘", GREY)


def _walls(parts: list[tuple[Line, int]], edge: str) -> Line:
    text, marks, places = "│", [(0, 1, edge)], []
    for line, width in parts:
        body = clip(line.text, width)
        kept = tuple((start, min(end, len(body)), f"{line.style};{style}" if line.style else style) for start, end, style in line.marks if start < len(body))
        body = fit(body, width)
        start = len(text)
        marks += _moved(_filled(kept, line.style, 0, len(body)), start)
        if line.places:
            places += [(first + start, last + start, row) for first, last, row in line.places]
        elif line.row:
            places.append((start, start + len(body), line.row))
        text += body + "│"
        marks.append((len(text) - 1, len(text), edge))
    keys = tuple((start + 1, end + 1, key) for start, end, key in parts[0][0].keys) if len(parts) == 1 else ()
    return Line(text, "", tuple(marks), places[0][2] if places else 0, keys=keys, places=tuple(places))


def _filled(marks: Marks, style: str, start: int, end: int) -> Marks:
    if not style:
        return marks
    out, at = [], start
    for first, last, inner in marks:
        if first > at:
            out.append((at, first, style))
        out.append((first, last, inner))
        at = last
    return (*out, (at, end, style)) if at < end else tuple(out)


def keys(view: View, typing: str = "") -> Bar:
    if typing:
        return [("F12", f"back to the list; your keys go to {middle(typing, 30)}")]
    chosen = view.selected()
    way = view.way_of(chosen.session) if chosen else None
    bar = [("y", "approval page")] if view.call() else []
    name = middle(chosen.name or "it", 20) if chosen else ""
    if chosen and way and way.failed:
        bar.append(("x", "close its tab"))
    elif chosen and way and way.hosted:
        bar.append(("Tab", f"answer {name}" if chosen.waits else f"type to {name}"))
    bar += [("F6", "next waiting")] if view.next_wait() else []
    bar += [("↑↓←→" if view.sides else "↑↓", "choose")] if len(view.rows) > 1 else []
    bar += [("Enter", "open")] if way else []
    return [*bar, ("s", "new session"), ("l", "back" if view.history else "timeline, usage"), (ALL_KEYS, "all keys")]


def all_keys(view: View, activity: str, mouse: str) -> tuple[str, ...]:
    tabs = view.tabs
    parts = [
        ("↑↓ PgUp PgDn", "choose a session"),
        ("F6 or w", "the session that waits longest" + (", also from a tab" if tabs else "")),
        ("Tab", "type into the selected session" if tabs else ""),
        ("Enter", "open it: full screen, or go to its window"),
        ("F12", "back to the list" if tabs else ""),
        ("F9 F10", "session before, session after" if tabs else ""),
        ("s", "new session"),
        ("Del", "stop the selected session"),
        ("l", "timeline and usage"),
        ("b", "goals and tasks"),
        ("h", "show or hide idle helpers"),
        ("e", "show or hide ended sessions"),
        ("a", activity),
        ("t", mouse),
        ("q", "leave; the sessions keep running" if tabs else "leave"),
    ]
    return ("All keys", *(f"{key:<13} {told}" for key, told in parts if told), "")
