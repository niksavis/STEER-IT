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
SIDE_BY_SIDE, TWO_COLUMNS, WITH_USAGE = 72, 137, 120
LEAST_LIST, MOST_LIST, LIVE_WIDTH = 26, 76, 83
WITH_STATE, WITH_DOING = 36, 57
NAME, STATE, SINCE = 18, 9, 3
SMALLEST_FRAME, ROOMY, LEAST_LIVE = 7, 14, 8
FEWEST_WAITS, FEWEST_OTHERS, LEAST_RIGHT = 8, 3, 5
QUESTION_LINES = 4
LEAST_DETAIL, LEAST_DOING, TEXT_AT = 6, 20, 13
COLUMNS = (("tool", 8), ("record", 17), ("strip", 25), ("turns", 23), ("kind", 11))
KINDS = {Kind.WINDOW: "window", Kind.BACKGROUND: "background", Kind.STARTED: "helper", Kind.UNKNOWN: "-"}
UNTOLD = "no record and no goal told"
NO_REASON, LOOK = "gives no reason", "; [Enter] shows its screen"

Marks = tuple[tuple[int, int, str], ...]
Part = tuple[str, str]


@dataclass(frozen=True)
class Strips:
    of: Callable[[Key], Line]
    ended: list[tuple[str, str, Key]]
    axis: str
    signs: list[Part]
    turns: Callable[[Key], str]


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
    height = max(rows - 1 - len(bottom), 0)
    head = _header(view, columns, now, note, past)

    def body(room: int, look: Glimpse | None = None) -> tuple[list[Line], list[str], bool]:
        view.sides = {}
        size = max(columns, LEAST_LIST)
        if view.opened or below or typing:
            return _body(view, now, size, room, look, below or bool(typing), " to come back: press F12 " if typing else "", _ended_count(view, _ended_lanes(view, past, now)))
        return *_main(view, now, size, room, past), False

    if columns >= LEAST_LIST and (height >= ROOMY or (height >= SMALLEST_FRAME and len(_listed(body(height)[0])) == len(view.rows))):
        lines, seen, framed = body(height, glimpse)
        return Screen([head, *lines, *bottom][:rows], seen, framed)
    slid = _plain(view, height, columns, now, _listed(body(max(height, ROOMY))[0]))
    view.sides, view.up, view.down = {}, slid.up, slid.down
    lines = slid.lines or [Line(clip(_nobody(view), columns))]
    return Screen([head, *_padded(lines, height), *bottom][:rows], _seen(slid.seen, columns))


def _listed(lines: list[Line]) -> set[int]:
    return {row for line in lines for _, _, row in line.places} | {line.row for line in lines if line.row}


def _plain(view: View, height: int, columns: int, now: float, framed: set[int]) -> Slid:
    waiting = sum(row.waits and row.number in framed for row in view.rows)
    fits = (_slide(view, view.rows, room, lambda row: Line(""), columns) for room in range(height, 0, -1))
    room = next((height - at for at, slid in enumerate(fits) if len(slid.seen) <= len(framed) and sum(row.waits for row in slid.seen) <= waiting), min(height, 1))
    return _slide(view, view.rows, room, lambda row: _row(view, row, columns, now), columns)


def _list_width(columns: int) -> int:
    if columns < SIDE_BY_SIDE:
        return columns - 2
    return min(max(columns - LIVE_WIDTH, LEAST_LIST), MOST_LIST)


def _body(view: View, now: float, columns: int, height: int, glimpse: Glimpse | None, below: bool, back: str, ended: int) -> tuple[list[Line], list[str], bool]:
    waits = [row for row in view.rows if row.waits]
    rest = [row for row in view.rows if not row.waits]
    left = columns - 2 if below else _list_width(columns)
    right = columns - 3 - left if not below and columns >= SIDE_BY_SIDE else 0
    free = height - (3 if waits else 2)
    block = min(len(waits), max(free // 3, min(FEWEST_WAITS, free - FEWEST_OTHERS), free - max(len(rest), 0 if below else LEAST_RIGHT)))
    room = free - block
    under = 0 if below or right else max(room - 1 - len(rest), min(LEAST_LIVE, room - 1 - FEWEST_OTHERS))
    under = under if under >= LEAST_RIGHT else 0
    first = _slide(view, waits, block, lambda row: _asks(view, row, columns - 2, now, left), columns - 2, NEEDS_LINE)
    team = _team(view, rest, room - (under + 1 if under else 0), left, now, left > 2 * WITH_STATE if below else columns >= TWO_COLUMNS)
    _pages(view, waits, first, team)
    seen, framed = _seen(first.seen, columns), False
    counted, title = _placed(view), _title(view, ended, left)
    out = _asking(first, waits, columns)
    corners = "├┤" if waits else "┌┐"
    if right:
        about = _right(view, now, right, room, glimpse, columns)
        out.append(_split(corners, "┬", title, about.title, left, right))
        out += [_walls([(one, left), (two, right)], GREY) for one, two in zip(_padded(team.lines, room), _padded(about.lines, room), strict=True)]
        out.append(_floor(counted, left, "", right))
        return out, list(dict.fromkeys([*about.shown, *seen])), about.live
    out.append(_keys_in(_top(title, columns, GREY, corners)))
    out += [_walls([(line, left)], GREY) for line in _padded(team.lines, room - (under + 1 if under else 0))]
    if under:
        about = _right(view, now, left, under, glimpse, columns)
        out.append(_top(about.title, columns, GREY, "├┤"))
        out += [_walls([(line, left)], GREY) for line in _padded(about.lines, under)]
        seen, framed = [*about.shown, *seen], about.live
    out.append(_floor(counted, left, back, 0))
    return out, list(dict.fromkeys(seen)), framed


def _placed(view: View) -> str:
    place = next((place for place, row in enumerate(view.rows, 1) if row.key == view.chosen), 0)
    return f" {place} of {len(view.rows)} " if place else ""


def _asking(first: Slid, waits: list[Row], columns: int) -> list[Line]:
    alone = f"1 of {len(waits)}" if len(first.lines) == 1 < len(waits) else "longest first"
    top = [_top([(f"NEEDS YOU · {alone}", NEEDS_YOU)], columns, NEEDS_LINE)] if waits else []
    return top + [_walls([(line, columns - 2)], NEEDS_LINE) for line in first.lines]


def _main(view: View, now: float, columns: int, height: int, past: Past | None) -> tuple[list[Line], list[str]]:
    width = columns - 2
    waits = [row for row in view.rows if row.waits]
    rest = [row for row in view.rows if not row.waits]
    chosen = view.selected()
    usage = past.usage(width, now) if past else []
    total = max(height - (3 if waits else 2), 0)
    most = max(total - LEAST_RIGHT, 0)
    asked = 1 + len(_right(view, now, width, most - 1, None, columns).lines) if chosen and chosen.waits and chosen.prompts and most > 3 else 0
    detail = min(asked, max(total // 2, 1 + LEAST_DETAIL), most)
    meters = 1 + len(usage) if view.usage and usage and detail + 1 + len(usage) <= most else 0
    free = total - detail - meters
    block = min(len(waits), max(free // 3, min(FEWEST_WAITS, free - FEWEST_OTHERS), free - len(rest)))
    room = free - block
    wide = columns >= TWO_COLUMNS and len(rest) > room
    ended = _ended_lanes(view, past, now)
    listed = view.ended and bool(ended)
    tail: list[Line] = []
    if listed and len(rest) > room:
        tail = _ended_rows(ended, max(room - (len(rest) + 1) // 2 if wide else 0, room // 4), Sizes(), None, width)
        room -= len(tail)
    spare = max(room - ((len(rest) + 1) // 2 if wide else len(rest) if rest or listed else 1), 0)
    kept = min(len(ended), spare, max(room // 3, 1)) if listed and not tail else 0
    spare -= kept
    if detail or spare > LEAST_DETAIL:
        more = min(max(asked, 1 + LEAST_DETAIL) - detail, spare)
        detail, spare = detail + more, spare - more
    if usage and not meters and spare > len(usage):
        meters, spare = 1 + len(usage), spare - 1 - len(usage)
    first = _slide(view, waits, block, lambda row: _asks(view, row, width, now, width), width, NEEDS_LINE)
    projects = len({row.project for row in rest})
    if past and waits and len(first.seen) == len(waits) and spare > len(waits) + projects + len(rest):
        sizes = _sizes(width, True)
        strips = past.strips(sizes.strip - 1, now, view.ended) if sizes.strip else None
        first = replace(first, lines=[line for row, asks in zip(waits, first.lines, strict=True) for line in (asks, _fact_row(view, row, sizes, strips, width, now, True))])
        spare -= len(waits)
    axis, start = "", 0
    if len(rest) > room > 0 and not wide:
        sizes = _sizes(width, False)
        strips = past.strips(sizes.strip - 1, now, False) if past and sizes.strip else None
        team = _slide(view, rest, room, lambda row: _fact_row(view, row, sizes, strips, width, now), width)
        axis, start = (strips.axis, sizes.start) if strips else ("", 0)
    elif wide or room < 1 or not (rest or listed):
        team = _team(view, rest, min((len(rest) + 1) // 2, room) if wide else room, width, now, wide)
    else:
        table = _table(view, rest, ended, kept, spare, width, now, past)
        team, spare, axis, start = Slid(table.lines, rest), table.spare, table.axis, table.start
    _pages(view, waits, first, team)
    out = [*_asking(first, waits, columns), _keys_in(_top(_title(view, _ended_count(view, ended), width), columns, GREY, "├┤" if waits else "┌┐"))]
    out += [_walls([(line, width)], GREY) for line in [*team.lines[: max(room, 0)], *tail]]
    seen = _seen(first.seen, columns)
    if detail:
        about = _right(view, now, width, detail - 1 + max(spare, 0), None, columns)
        out.append(_rule("├┤", about.title, columns, axis, start))
        out += [_walls([(line, width)], GREY) for line in _padded(about.lines, detail - 1 + max(spare, 0))]
        seen, axis, spare = [*about.shown, *seen], "", 0
    if meters:
        out.append(_rule("├┤", [("USAGE", TITLE)], columns, axis, start))
        out += [_walls([(line, width)], GREY) for line in usage]
        axis = ""
    out += [_walls([(Line(""), width)], GREY)] * max(height - 1 - len(out), 0)
    out.append(_rule("└┘", [(_placed(view).strip(), GREY)], columns, axis, start) if axis else _floor(_placed(view), width, "", 0))
    return out, list(dict.fromkeys(seen))


def _rule(corners: str, title: list[Part], columns: int, axis: str, start: int) -> Line:
    if not axis:
        return _top(title, columns, GREY, corners)
    text, marks = _titled(f"{corners[0]}{THIN} " if title else corners[0], title, start + 1)
    return Line(f"{(text + axis).ljust(columns - 1, THIN)}{corners[1]}", GREY, marks)


@dataclass(frozen=True)
class Table:
    lines: list[Line]
    spare: int
    axis: str
    start: int


@dataclass(frozen=True)
class Sizes:
    tool: int = 0
    kind: int = 0
    record: int = 0
    doing: int = 0
    strip: int = 0
    turns: int = 0

    @property
    def start(self) -> int:
        return TEXT_AT + NAME + 1 + self.tool + self.record + SINCE + 2 + self.kind + self.doing


def _sizes(width: int, two_lines: bool) -> Sizes:
    left = width - Sizes().start
    least = 0 if two_lines else LEAST_DOING
    found = {}
    for name, size in COLUMNS:
        if left - size < least:
            break
        found[name] = size
        left -= size
    if "strip" not in found:
        return Sizes(**found, doing=max(left, 0))
    doing = 0 if two_lines else least + (left - least) // 2
    found["strip"] += left - doing
    return Sizes(**found, doing=doing)


def _ended_lanes(view: View, past: Past | None, now: float) -> list[tuple[str, str, Key]]:
    present = {row.key for row in view.rows}
    return [one for one in past.strips(LEAST_DOING, now, True).ended if one[2] not in present] if past else []


def _ended_count(view: View, lanes: list[tuple[str, str, Key]]) -> int:
    present = set() if view.ended else {row.key for row in view.rows}
    return len({key for _, _, key in lanes} | (view.stopped - present))


def _ended_rows(lanes: list[tuple[str, str, Key]], room: int, sizes: Sizes, strips: Strips | None, width: int) -> list[Line]:
    if room < 1:
        return []
    kept = lanes if len(lanes) <= room else lanes[: room - 1]
    more = [Line(fit(f"  ↓ {len(lanes) - len(kept)} more ended", width), GREY)] if len(kept) < len(lanes) else []
    return [*(_ended_row(one, sizes, strips, width) for one in kept), *more]


def _place(row: Row) -> str:
    return f"{row.project} · ended" if row.session.group is Group.STOPPED else row.project


def _table(view: View, rest: list[Row], ended: list[tuple[str, str, Key]], kept: int, spare: int, width: int, now: float, past: Past | None) -> Table:
    places = {_place(row) for row in rest}
    heads = spare > 0
    spare -= heads
    grouped = spare >= len(places)
    spare -= len(places) * grouped
    two_lines = spare >= len(rest) + (len(ended) - kept if view.ended else 0)
    spare -= len(rest) * two_lines
    sizes = _sizes(width, two_lines)
    strips = past.strips(sizes.strip - 1, now, view.ended) if past and sizes.strip else None
    drawn = _ended_rows(ended, kept + spare, sizes, strips, width) if view.ended else []
    spare -= max(len(drawn) - kept, 0)
    airy = two_lines and spare >= len(rest)
    spare -= len(rest) * airy
    lines = [_heads(sizes, strips, width)] if heads else []
    last = None
    for row in rest:
        if grouped and _place(row) != last:
            lines.append(_group(_place(row), width))
        last = _place(row)
        lines.append(_fact_row(view, row, sizes, strips, width, now))
        if two_lines:
            chosen = row.key == view.chosen
            said = purpose(view, row)
            lines.append(Line(fit(f"{'':{TEXT_AT}}{clip(said, width - TEXT_AT - 1)}", width), SELECTED if chosen else "" if said != UNTOLD else GREY, row=row.number))
        lines += [Line("")] * airy
    return Table([*lines, *drawn], spare, strips.axis if strips else "", sizes.start)


def _group(project: str, width: int) -> Line:
    text = f"{THIN * 2} {clip(visible(project), max(width - 6, 1))} "
    return Line(text + THIN * (width - width_of(text)), GREY, ((3, len(text) - 1, TITLE),))


def _heads(sizes: Sizes, strips: Strips | None, width: int) -> Line:
    text = f"   {'STATE':<{STATE}} {'SESSION':<{NAME}} "
    text += fit("TOOL", sizes.tool) + fit("KIND" if sizes.kind else "", sizes.kind) + fit("RECORD", sizes.record) + f"{'FOR':>{SINCE}}  " + fit("WHAT IT DOES" if sizes.doing else "", sizes.doing)
    marks: list[tuple[int, int, str]] = []
    if strips:
        for sign, style in strips.signs:
            if width_of(text) + width_of(sign) + 2 > sizes.start + sizes.strip:
                break
            marks.append((len(text), len(text) + 1, style))
            text += f"{sign}  "
        text = fit(text, sizes.start + sizes.strip) + ("TURNS, TIME AT WORK" if sizes.turns else "")
    return Line(fit(text, width), GREY, tuple(marks))


def _fact_row(view: View, row: Row, sizes: Sizes, strips: Strips | None, width: int, now: float, under: bool = False) -> Line:
    chosen = row.key == view.chosen
    symbol, state, style = ("!", "needs you", NEEDS_YOU) if row.waits else STATES[row.session.group]
    style = cockpit.SELECTED_COLOURS.get(style, style) if chosen else style
    name = middle((f"{LEAD} " if lead(row) else "") + _called(row), NAME)
    text = f"{POINTER if chosen else ' '}{symbol} {state:<{STATE}} {fit(name, NAME)} "
    marks: list[tuple[int, int, str]] = [(0, 1, SELECTED_LINE)] if chosen else []
    marks += [(1, 2, style), (3, 3 + len(state), style), (TEXT_AT, TEXT_AT + len(name), BOLD)]
    if under:
        parent = f"by {visible(row.session.parent)}" if row.session.parent else ""
        text, marks = f"{'':{TEXT_AT}}{fit(middle(parent, NAME), NAME)} ", []
    text += fit(row.session.tool, sizes.tool) + fit(KINDS[row.session.kind] if sizes.kind else "", sizes.kind)
    record = str(row.told.get("task") or "-")
    text += fit(middle(visible(record), sizes.record - 1), sizes.record) if sizes.record else ""
    text += f"{'' if under else _since(row, now):>{SINCE}}  "
    if sizes.doing:
        text += fit(clip(purpose(view, row), sizes.doing - 1), sizes.doing)
    if strips:
        strip = strips.of(row.key)
        marks += _moved(_filled(strip.marks, strip.style, 0, len(strip.text)), len(text))
        text += fit(strip.text, sizes.strip)
        if sizes.turns:
            turns = strips.turns(row.key)
            marks += [(len(text), len(text) + len(turns), GREY)] if not chosen else []
            text += turns
    return Line(fit(text, width), SELECTED if chosen else "", tuple(marks), row.number)


def _ended_row(one: tuple[str, str, Key], sizes: Sizes, strips: Strips | None, width: int) -> Line:
    name, told, key = one
    strip = strips.of(key) if strips else Line("")
    head = fit(f" × {fit('ended', STATE)} {fit(middle(name, NAME), NAME)} {told}", sizes.start)
    return Line(fit(head + strip.text, width), GREY, _moved(strip.marks, len(head)))


def _action(row: Row) -> str:
    now = row.told.get("now")
    return row.session.action or (now if isinstance(now, str) else "")


def purpose(view: View, row: Row) -> str:
    record = str(row.told.get("task") or "").partition(" ")[0]
    what = view.titles.get(record) or row.told.get("goal") or view.goals.get(row.project)
    last = _action(row)
    works = row.session.group in (Group.WORKING, Group.UNKNOWN)
    parent = f"started by {row.session.parent}" if row.session.kind is Kind.STARTED and row.session.parent else ""
    parts = [parent, row.session.fault, str(what or ""), last if works else f"last: {last}" if last and not what else ""]
    return visible(" · ".join(part for part in parts if part)) or UNTOLD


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
    words = width >= SIDE_BY_SIDE
    parts = [("TEAM", TITLE)]
    parts += [((f"× {ended} [e] hide ended" if view.ended else f"× {ended} ended: [e]") if words else f"× {ended} [e]", GREY)] if ended else [("[e] hide ended", GREY)] if view.ended else []
    parts += [(f"○ {len(view.hidden)} idle helpers: [h]" if words else f"○ {len(view.hidden)} [h]", GREY)] if view.hidden else []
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
        if len(rest) < room and 0 < leads < len(rest) and all(lead(row) for row in rest[:leads]):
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


def _asks(view: View, row: Row, width: int, now: float, left: int) -> Line:
    chosen = row.key == view.chosen
    room = NAME if left >= LEAST_LIST else max(left - 8, 1)
    name = (f"{LEAD} " if lead(row) else "") + _called(row)
    text = f"{POINTER if chosen else ' '}! {fit(middle(name, room), room)} {_since(row, now):>{SINCE}} "
    marks: Marks = ((1, 2, NEEDS_YOU), (3, 3 + len(middle(name, room)), BOLD))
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
        said = question(row) if row.waits else purpose(view, row)
        text += f" {clip(said, width - width_of(text) - 2)}"
        marks += [(at, len(text), GREY)] if not chosen else []
    return Line(fit(text, width), SELECTED if chosen else "", tuple(marks), row.number)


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
    if (way := view.way_of(row.session)) is None or not way.hosted:
        lines = [*lines, *_wrapped(_why(view, row), width, 2, GREY)]
    left = max(room - len(lines), 0)
    return [*lines, *(_screened(line, width) for line in (captured[-left:] if left else []))][:room], shown, True


def _state(row: Row) -> str:
    return "needs you" if row.waits else STATES[row.session.group][1]


def _starter(row: Row) -> list[Part]:
    if row.session.kind is not Kind.STARTED:
        return []
    return [(f"started by {middle(visible(row.session.parent), 24)}" if row.session.parent else "started by another session", OWN_TEXT)]


def _facts(view: View, row: Row, now: float) -> list[Part]:
    task = str(row.told.get("task") or "")
    tool = TOOLS.get(row.session.tool, row.session.tool)
    state = "needs you" if row.waits else f"works or waits: {tool} does not say which" if row.session.group is Group.UNKNOWN else STATES[row.session.group][1]
    since = _since(row, now)
    kind = "" if row.session.kind is Kind.STARTED else "kind unknown" if row.session.kind is Kind.UNKNOWN else f"{row.session.kind.value} session"
    last = _action(row)
    text = row.session.text
    words = "" if text in ("", "input needed", cockpit.BUSY, last) or (row.waits and visible(text) in question(row)) else text
    said = {Group.WAITING: "Reason", Group.STOPPED: "Open again"}.get(row.session.group, "Error" if row.session.fault else "Last words")
    title = view.titles.get(task.partition(" ")[0], "")
    facts = [("State", ", ".join(part for part in (state, since, kind, str(row.told.get("role") or "")) if part))]
    facts += [("Task", f"{task}  {title}".rstrip()), ("Now" if row.session.group is not Group.IDLE else "Last action", last)]
    facts += [(said, words), ("Goal", str(view.goals.get(row.project) or "")), ("Project", row.project if row.project != cockpit.OTHER else "")]
    return [(name, visible(value)) for name, value in facts if value]


def _fact(name: str, value: str, width: int) -> list[Line]:
    first, *rest = cockpit._wrapped(value, max(width - 12, 10), 3)
    return [Line(clip(f" {name:<11}{first}", width), "", ((1, 1 + len(name), GREY),)), *(Line(clip(f"{'':12}{part}", width)) for part in rest)]


def _why(view: View, row: Row) -> str:
    way = view.way_of(row.session)
    if way is None:
        return why_not(row.session)
    if way.hosted and view.opened:
        return "Its screen does not show here now. [Tab] types to it. [Enter] opens it in full."
    if way.hosted:
        return "[l] shows its screen here. [Tab] types to it. [Enter] opens it in full."
    return f"[Enter] opens it in {way.where}. Way back: {way.back}. You cannot type to it here, because it runs outside STEER-IT."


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
    return [*bar, ("l", "hide its screen" if view.opened else "its screen"), ("u", "usage"), ("s", "new session"), (ALL_KEYS, "all keys")]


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
        ("l", "show or hide the screen of the selected session"),
        ("u", "keep the usage in view, also in a small window"),
        ("b", "goals and tasks"),
        ("h", "show or hide idle helpers"),
        ("e", "show or hide ended sessions"),
        ("a", activity),
        ("t", mouse),
        ("q", "leave; the sessions keep running" if tabs else "leave"),
    ]
    return ("All keys", *(f"{key:<13} {told}" for key, told in parts if told), "")
