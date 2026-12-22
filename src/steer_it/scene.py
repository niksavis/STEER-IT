import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from itertools import accumulate, groupby

from steer_it import cells, cockpit, live, team
from steer_it.cockpit import ASKED, BOLD, GREY, RUNS, STATES, Line, Row, Screen, View, asked, clip, middle, state_of, width_of
from steer_it.lanes import Event, Lanes, Scale, State
from steer_it.needs import visible
from steer_it.session import Group

CALL, CALL_TEXT, CALL_EDGE = "1;38;5;16;48;5;209", "38;5;16;48;5;209", "38;5;209"
RAN, WAITED, FAINT = "38;5;29", "38;5;94", "38;5;238"
QUIET, STRONG, LINE, GRID_LINE = GREY, "1;39", "38;5;241", "38;5;237"
CALLS_IN_FULL, PANEL, LISTED, FACTS, SCORE, GAP, TOOL = 5, 6, 12, 5, 18, 2, 9
WIDEST_TEXT, WITH_SCORE, WITH_CHANGES, IN_TWO = 84, 110, 110, 120
NAME_AT, NAME, STATE_AT, SINCE_AT, USEFUL = 21, 40, 6, 16, 32
WORDS = {"waits": STATES[Group.WAITING][1], None: STATES[Group.STOPPED][1]} | {group: STATES[group][1] for group in (Group.WORKING, Group.UNKNOWN, Group.IDLE)}
TOP = {Group.WORKING: "▄", "waits": "▄"}
BASE = {Group.WORKING: "█", "waits": "█", Group.UNKNOWN: "┈", Group.IDLE: "─", "away": "·"}
ALONE = BASE | {Group.WORKING: "▆", "waits": "▆"}
GRID, CROSSED = "│", {"─": "┼"}
LEGEND = (("█", "needs you", CALL_EDGE), ("█", "works now", RUNS), ("█", "worked", RAN), ("█", "waited for you", WAITED), ("─", "idle", QUIET), ("┈", "no signal", QUIET))
WARM, HOT = live.WARM, live.HOT

Piece = tuple[int, str | Line, str]


@dataclass
class Sheet:
    view: View
    lanes: Lanes
    now: float
    columns: int
    usual: tuple[str, str]
    text: int
    scale: Scale
    lines: list[Line] = field(default_factory=list)
    shown: list[str] = field(default_factory=list)
    airy: bool = True
    offers: bool = True
    barred: bool = False
    folded: bool = False
    split: int = 0
    asks_whole: bool = False

    @property
    def score_at(self) -> int:
        return self.text + self.scale.width + GAP

    @property
    def scored(self) -> bool:
        return self.columns >= WITH_SCORE and not self.folded

    @property
    def edge(self) -> int:
        return self.text - 2


@dataclass(frozen=True)
class Opened:
    title: str
    said: str
    way_out: str
    fill: Callable[[int, int], list[Line]]
    wants: int = 0
    typing: bool = False


def draw(view: View, notes: list[str], now: float, columns: int, rows: int, bottom: list[Line], past: live.Feed | None = None, note: str = "", opened: Opened | None = None) -> Screen:
    bottom = _noted(notes, columns, rows, view.failed, bottom[: max(rows - 2, 0)])
    sheet = _sheet(view, past.lanes if past else Lanes(now), now, columns)
    room = max(rows - 1 - len(bottom), 0)
    if columns < team.SIDE_BY_SIDE or room < 12:
        above = room if opened is None else min(len(view.rows), max(room - 1 - opened.wants, room // 3))
        row = view.selected()
        asks, read = team.call_lines(row, columns - 1, max(above // 2, 4)) if row and row.prompts and above >= 8 else ([], [])
        slid = team.plain(view, above - len(asks), columns, now, opened is not None and opened.typing)
        lines = _filled((slid.lines or [Line(clip(team.nobody(view), columns))]) + asks, above)
        lines += _opening(opened, columns, room - above) if opened else []
        return Screen([_head(sheet, note, True), *lines, *bottom][:rows], list(dict.fromkeys([*read, *team.seen(slid.seen, columns)])))
    usage = _usage(past, columns, now, room) if past and view.usage else []
    if opened and room - len(usage) - 1 - opened.wants < 1 + 3 * sum(row.waits for row in view.rows) + 5 * len(view.rows):
        usage = []
    if len(usage) > 1 and columns >= IN_TWO and _tight(sheet) > room - len(usage) and _least_calls(sum(row.waits for row in view.rows)) + _lanes_of(sheet) // 2 + 3 > room - len(usage):
        usage = _usage(past, columns, now, 0)
    room -= len(usage)
    whole = room
    if opened:
        room = max(_share(sheet, room), room - 1 - opened.wants)
    sheet.offers = opened is None
    listed = opened is not None or not view.changes
    view.sides, view.up, view.down = {}, 0, 0
    waits = [row for row in view.rows if row.waits]
    bays = _bays(view, sheet)
    count = sum(len(rows) for _, rows in bays)
    sheet.folded = columns >= IN_TWO and bool(count) and _least_calls(len(waits)) + count + len(bays) > room
    if sheet.folded:
        sheet.split = sheet.text
        width, _, text = _halves(sheet, bays)
        sheet.text, sheet.scale = width + GAP + text, _scale(sheet.lanes, width - text, now, view.ended)
    sheet.lines.append(_axis(sheet))
    sheet.airy = room >= 1 + 5 * len(waits) + 2 * count + len(bays)
    _calls(sheet, waits, room - len(sheet.lines) - _least(sheet, bays))
    if sheet.folded:
        _asks(sheet, bays, room - len(sheet.lines) - (count + len(bays) + 2) // 2 - 1)
    if count:
        _team(sheet, bays, room - len(sheet.lines), 0 if opened else LISTED if view.changes else PANEL)
    elif not waits:
        sheet.lines.append(Line(clip(team.nobody(view), columns), QUIET))
    if not sheet.barred:
        sheet.lines[0] = _axis(sheet, False) if sheet.folded else Line("")
    if opened:
        sheet.lines += [Line("")] * (1 if len(sheet.lines) < room else 0)
        sheet.lines += _opening(opened, columns, whole - len(sheet.lines))
    elif (left := room - len(sheet.lines)) >= 4:
        listed = _panels(sheet, left)
    elif left >= 1 and sheet.folded and count <= room * 2:
        _named(sheet)
    note = note or ("" if listed else "no room for the changes")
    lines = [_head(sheet, note), *_filled(sheet.lines, whole), *usage, *bottom]
    return Screen(lines[:rows], list(dict.fromkeys(sheet.shown)))


def tight(view: View, past: live.Feed, now: float, columns: int, rows: int) -> int:
    return _share(_sheet(view, past.lanes, now, columns), rows - 3) + 3


def _share(sheet: Sheet, room: int) -> int:
    whole = _tight(sheet)
    if whole <= room // 2 or sheet.columns < IN_TWO:
        return min(whole, room // 2)
    lanes = _lanes_of(sheet)
    folded = whole - lanes + lanes // 2 + 2
    return folded if folded <= room * 2 // 3 else room // 2


def _lanes_of(sheet: Sheet) -> int:
    bays = _bays(sheet.view, sheet)
    return sum(len(rows) for _, rows in bays) + len(bays)


def _tight(sheet: Sheet) -> int:
    return _least_calls(sum(row.waits for row in sheet.view.rows)) + _lanes_of(sheet)


def _least_calls(waits: int) -> int:
    return 1 + 2 * min(waits, CALLS_IN_FULL) + max(waits - CALLS_IN_FULL, 0)


def _opening(opened: Opened, columns: int, room: int) -> list[Line]:
    if room < 1:
        return []
    way_out = opened.way_out if columns - width_of(opened.way_out) - 4 > width_of(opened.title) + 6 else ""
    end = columns - width_of(way_out) - 4
    title = clip(f" {opened.title} " + (f" {opened.said} " if opened.said else ""), max(end - 3, 0))
    bright = len(f" {opened.title} ")
    pieces: list[Piece] = [(0, "──", FAINT), (2, title[:bright], "1;7" if opened.typing else BOLD), (2 + width_of(title[:bright]), title[bright:], "7" if opened.typing else "")]
    pieces += [(2 + width_of(title), "─" * columns, FAINT), *([(end, f" {way_out} ", BOLD), (columns - 2, "──", FAINT)] if way_out else [])]
    return [laid(columns, pieces), *_filled(opened.fill(columns, room - 1), room - 1)]


def _axis(sheet: Sheet, hours: bool = True) -> Line:
    pieces: list[Piece] = []
    at = 3
    long, short = [word for _, word, _ in LEGEND], ["needs you", "works", "worked", "waited", "idle", "no signal"]
    words, gap = next(((words, gap) for words, gap in ((long, 5), (long, 4), (short, 5), (short, 4)) if at + sum(map(len, words)) + gap * len(words) <= sheet.text + 1), (short, 4))
    for (glyph, _, colour), word in zip(LEGEND, words, strict=True):
        if at + 2 + len(word) > sheet.text - 2:
            break
        pieces += [(at, glyph, colour), (at + 2, word, QUIET)]
        at += len(word) + gap
    if not hours:
        return laid(sheet.columns, pieces)
    pieces.append((sheet.text, _hours(sheet), ""))
    return laid(sheet.columns, [*pieces, *([(sheet.score_at, f"since {_clock(sheet.scale.start)}", QUIET)] if sheet.scored else [])])


def _sheet(view: View, lanes: Lanes, now: float, columns: int) -> Sheet:
    usual = Counter(_kind(row) for row in view.rows).most_common(1)
    text = min(WIDEST_TEXT, columns * 11 // 20)
    strip = max(columns - text - (SCORE + GAP if columns >= WITH_SCORE else 1), 8)
    return Sheet(view, lanes, now, columns, usual[0][0] if usual else ("", ""), text, _scale(lanes, strip, now, view.ended))


def _scale(lanes: Lanes, width: int, now: float, ended: bool) -> Scale:
    scale = lanes.scale(width, now, ended)
    return replace(scale, grid={at: label for at, label in scale.grid.items() if at <= width - 7})


def _kind(row: Row) -> tuple[str, str]:
    return row.session.tool, team.KINDS[row.session.kind].strip("-")


def _folded(text: str, width: int, most: int) -> list[Line]:
    return [Line(line.text.removeprefix(" ")) for line in team.wrapped(text, width, most)]


def _filled(lines: list[Line], room: int) -> list[Line]:
    return lines[:room] + [Line("")] * (room - len(lines))


def _noted(notes: list[str], columns: int, rows: int, failed: bool, bottom: list[Line]) -> list[Line]:
    if not notes or not (rows >= 20 or (failed and rows >= 6)):
        return bottom
    more = f"  (+{len(notes) - 1} more: [?])" if len(notes) > 1 else ""
    text = clip(f" {clip(visible(notes[0]), columns - len(more) - 2)}{more}", columns)
    return [Line(text, GREY, keys=((len(text) - 4, len(text) - 1, "?"),) if text.endswith("[?])") else ()), *bottom]


def laid(columns: int, pieces: list[Piece], row: int = 0, style: str = "") -> Line:
    text, marks = "", []
    ends = list(accumulate((at for at, _, _ in reversed(pieces[1:])), min, initial=columns))[::-1]
    for (at, piece, colour), end in zip(pieces, ends, strict=False):
        room = end - at
        if room <= 0:
            continue
        words = piece if isinstance(piece, str) else piece.text
        words = words[:room] if words[:1] == cockpit.THIN and not words.strip(cockpit.THIN) else clip(words, room)
        text += " " * (at - width_of(text))
        start = len(text)
        text += words
        if isinstance(piece, Line):
            marks += [(start + first, min(start + last, len(text)), inner) for first, last, inner in piece.marks if start + first < len(text)]
        elif colour and words:
            marks.append((start, len(text), colour))
    return Line(text, style, tuple(marks), row)


def _corner(view: View, now: float, columns: int) -> list[tuple[str, str]]:
    right = [(f"{len(view.rows)} session{'' if len(view.rows) == 1 else 's'}", QUIET)] if view.rows and columns >= 100 else []
    right += [(_clock(now), STRONG)] if columns >= 60 else []
    return [*right, *([("STEER-IT!", QUIET)] if columns >= 72 else [])]


def _chip(view: View) -> str:
    waiting = sum(row.waits for row in view.rows)
    return f" ! {waiting} NEED{'S' if waiting == 1 else ''} YOU " if waiting else ""


def note_room(view: View, columns: int) -> int:
    start = width_of(chip) + 3 if (chip := _chip(view)) else 1
    return max(columns - sum(width_of(text) + 3 for text, _ in _corner(view, 0, columns)) - start, 0)


def _head(sheet: Sheet, note: str, plain: bool = False) -> Line:
    view, columns = sheet.view, sheet.columns
    chip = _chip(view)
    left: list[tuple[str, str]] = [(chip, CALL)] if chip else []
    gone = len(_gone(view, sheet)) if plain or not view.ended else 0
    if not view.rows:
        left.append(("sessions not read" if view.failed else "no session runs", BOLD))
        left += [(f"× {gone} ended", QUIET)] if gone else []
    else:
        questions = sum(asked(row) != "" for row in view.rows)
        left += [] if chip or (questions and not view.failed) else [("nobody is known to need you" if view.failed else "nobody needs you", BOLD)]
        left += [(f"? {questions} question{'' if questions == 1 else 's'} for you", ASKED if chip else f"1;{ASKED}")] if questions else []
        groups = Counter(row.session.group for row in view.rows if not row.waits and not asked(row))
        left += [(f"{STATES[group][0]} {groups[group]} {STATES[group][1] if groups[group] == 1 or group is not Group.WORKING else 'work'}", STATES[group][2]) for group in (Group.WORKING, Group.IDLE, Group.UNKNOWN) if groups[group]]
        left += [(f"× {gone} ended", QUIET)] if gone else []
        left += [(f"{len(view.hidden)} idle helpers", QUIET)] if view.hidden else []
    if note:
        left = [*left[: bool(chip)], (note, BOLD), *left[bool(chip) :]]
    right = _corner(view, sheet.now, columns)
    pieces: list[Piece] = []
    at = 0 if chip else 1
    if len(right) == 3 and not note and at + sum(width_of(text) + 3 for text, _ in [*left, *right]) > columns:
        right = right[1:]
    end = columns - sum(width_of(text) + 3 for text, _ in right)
    for text, style in left:
        if pieces and at + width_of(text) > end and text != note:
            break
        pieces.append((at, clip(text, end - at), style))
        at += width_of(text) + 3
    at = columns - 1 - sum(width_of(text) for text, _ in right) - 3 * max(len(right) - 1, 0)
    for text, style in right:
        pieces.append((at, text, style))
        at += width_of(text) + 3
    return laid(columns, pieces)


def _clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def _span(seconds: float) -> str:
    minutes = max(int(seconds), 0) // 60
    return f"{int(max(seconds, 0))}s" if seconds < 60 else f"{minutes}m" if minutes < 60 else f"{minutes // 60}h {minutes % 60:02}m"


def _since(sheet: Sheet, row: Row) -> str:
    began = sheet.lanes.began(row)
    return team.age(began, sheet.now) if began else ""


def _asks(sheet: Sheet, bays: list[Bay], spare: int) -> None:
    stopped = [row for _, rows in bays for row in rows if isinstance(row, Row) and asked(row)]
    longest = max((width_of(_called(row)) for row in stopped), default=0)
    for row in stopped[: max(min(spare, 3), 0)]:
        pieces: list[Piece] = [(0, "►" if row.key == sheet.view.chosen else " ", STRONG), (3, "?", f"1;{ASKED}"), (5, _called(row), BOLD), (7 + longest, f"{_since(sheet, row):>3}", QUIET), (12 + longest, clip(asked(row), max(sheet.edge - 12 - longest, 0)), ASKED)]
        pieces.append((sheet.text, _bar(sheet, row.key, ALONE), ""))
        sheet.barred = True
        sheet.lines.append(laid(sheet.columns, pieces, row.number))


def _work(view: View, row: Row) -> str:
    return visible(view.titles.get(_record(row).partition(" ")[0], ""))


def _record(row: Row) -> str:
    return visible(str(row.told.get("task") or ""))


def _last(row: Row) -> str:
    if row.session.fault:
        return visible(row.session.fault)
    if row.session.group is Group.IDLE:
        return asked(row)
    return visible(team.action(row))


def _odd(sheet: Sheet, row: Row) -> str:
    _, kind = _kind(row)
    parent = visible(row.session.parent)
    return (kind if kind != sheet.usual[1] else "") + (f" of {parent}" if parent else "")


def _tool(sheet: Sheet, row: Row, always: bool = True) -> str:
    tool = row.session.tool
    several = any(one.session.tool != tool for one in sheet.view.rows)
    return tool if several and (always or tool != sheet.usual[0]) and tool not in _called(row).lower() else ""


def _marked(sheet: Sheet, row: Row) -> str:
    return " ".join(part for part in (_called(row), _tool(sheet, row, False)) if part)


def _called(row: Row) -> str:
    return (f"{team.LEAD} " if team.lead(row) else "") + team.called(row)


def _bar(sheet: Sheet, key: tuple, glyphs: dict[State, str], scale: Scale | None = None) -> Line:
    scale = scale or sheet.scale
    states = sheet.lanes.states(key, scale) if glyphs else []
    if not states:
        return _coloured([(GRID if at in scale.grid else " ", GRID_LINE) for at in range(scale.width)])
    now = next((at for at in range(len(states) - 1, -1, -1) if states[at] != states[-1]), -1) + 1
    amber = any(row.key == key and asked(row) for row in sheet.view.rows)
    plain = not cells.coloured()
    drawn = []
    for at, state in enumerate(states):
        glyph = "!" if plain and state == "waits" and state in glyphs else glyphs.get(state, "")
        colour = (RUNS if at >= now else RAN) if state is Group.WORKING else (CALL_EDGE if at >= now else WAITED) if state == "waits" else ASKED if amber and at >= now else LINE
        if not glyph:
            glyph, colour = (GRID, GRID_LINE) if at in scale.grid else (" ", GRID_LINE)
        drawn.append((CROSSED.get(glyph, glyph) if at in scale.grid else glyph, colour))
    return _coloured(drawn)


def _coloured(drawn: list[tuple[str, str]]) -> Line:
    marks, place = [], 0
    for colour, group in groupby(drawn, key=lambda cell: cell[1]):
        end = place + len(list(group))
        marks.append((place, end, colour))
        place = end
    return Line("".join(glyph for glyph, _ in drawn), "", tuple(marks))


def _hours(sheet: Sheet, scale: Scale | None = None) -> Line:
    scale = scale or sheet.scale
    text = ""
    for at, label in scale.grid.items():
        start = min(at - len(label) // 2, scale.width - 4 - len(label))
        if start > len(text) or (not text and start >= 0):
            text = text.ljust(start) + label
    text = text.ljust(scale.width - 3) + "now"
    return Line(text, "", ((0, len(text) - 3, QUIET), (len(text) - 3, len(text), STRONG)))


def _score(sheet: Sheet, row: Row) -> tuple[str, str]:
    lane = sheet.lanes.lanes.get(row.key)
    if lane is None or not lane.changes:
        return "", ""
    count, worked = lane.turns(sheet.now)
    if not count:
        return ("times not known", "") if row.session.group is Group.UNKNOWN else ("", "")
    return f"worked {count} time{'' if count == 1 else 's'}", f"{_span(worked)} in all"


def _calls(sheet: Sheet, waits: list[Row], room: int) -> None:
    if not waits:
        return
    chosen = next((place for place, row in enumerate(waits) if row.key == sheet.view.chosen), None)
    told = [_body(sheet, row, place == (chosen or 0), room) for place, row in enumerate(waits)]
    bodies = [lines for lines, _ in told]
    if waits[chosen or 0].prompts:
        room = max(room, len(bodies[chosen or 0]) + 4)
    full, single = _plan([len(body) + 1 + sheet.airy for body in bodies], room)
    start = max((chosen or 0) - (full + single) + 1, 0)
    kept = range(start, min(start + full + single, len(waits)))
    for place in kept:
        row = waits[place]
        before = len(sheet.lines)
        opens = sheet.offers and (place == chosen or (chosen is None and place == 0))
        if place - start < full:
            _band(sheet, row, bodies[place], opens)
            sheet.lines += [laid(sheet.columns, [(sheet.text, _bar(sheet, (), {}), "")])] if sheet.airy else []
        else:
            sheet.lines.append(_single(sheet, row, opens))
        whole = place - start < full and place == (chosen or 0)
        if row.key == sheet.view.chosen:
            sheet.asks_whole = _bare(team.question(row)) in _bare("".join(line.text for line in bodies[place])) if whole else False
        sheet.shown += told[place][1] if whole else _readable(row, sheet.lines[before:])
    if missing := len(waits) - len(kept):
        sheet.lines.append(laid(sheet.columns, [(1, "▄▄", CALL_EDGE), (4, f"+{missing} more need you", CALL_EDGE), (26, "[PgDn] shows them   [F6] goes to the next one", QUIET)]))
        sheet.view.down = waits[min(kept.stop, len(waits) - 1)].number
        sheet.view.up = waits[max(start - 1, 0)].number if start else 0
    if (single or missing) and sheet.airy:
        sheet.lines.append(laid(sheet.columns, [(sheet.text, _bar(sheet, (), {}), "")]))


def _plan(heights: list[int], room: int) -> tuple[int, int]:
    count = len(heights)
    for full in range(min(count, CALLS_IN_FULL), 0, -1):
        used = sum(heights[:full])
        rest = count - full
        if used + (rest + 1 if rest else 0) <= room:
            return full, rest
    full = 1 if heights[0] + 3 <= room else 0
    single = max(room - (heights[0] if full else 0) - 2, 1)
    return full, min(single, count - full)


def _bare(text: str) -> str:
    return "".join(text.split())


def _readable(row: Row, lines: list[Line]) -> list[str]:
    if not row.prompts:
        return []
    start = _bare(visible(str(row.prompts[0].get("command") or "")))[: cockpit.TEXT_AT_LEAST]
    said = "".join(_bare(line.text) for line in lines)
    return [str(row.prompts[0].get("id"))] if start and start in said else []


def _body(sheet: Sheet, row: Row, chosen: bool, room: int) -> tuple[list[Line], list[str]]:
    width = sheet.text - 6
    if row.prompts and chosen:
        return team.call_lines(row, width, max(min(room - 4, 14), 4))
    return [Line(line.text, BOLD) for line in _folded(team.question(row), width, 4 if chosen else 2)], []


def _band(sheet: Sheet, row: Row, body: list[Line], opens: bool) -> None:
    head = _call_head(sheet, row, "[Space] open" if opens else "")
    block = [(5, line.text, CALL) for line in body]
    parent = visible(row.session.parent)
    about = " · ".join(part for part in (f"started by {parent}" if parent else "", _work(sheet.view, row)) if part)
    if sheet.airy and (title := about or _odd(sheet, row)):
        block.append((5, clip(title, sheet.edge - 6), CALL_TEXT))
    score = _score(sheet, row) if sheet.scored else ("", "")
    sheet.barred = True
    alone = sheet.airy or sum(one.waits for one in sheet.view.rows) == 1
    for place, words in enumerate([None, *block]):
        if words is None:
            line = head
        elif alone:
            line = _blocked(sheet, [words], row.number)
        else:
            line = laid(sheet.edge, [(0, "██", CALL_EDGE), (3, "│", QUIET), (5, words[1], BOLD)], row.number)
        pieces: list[Piece] = [(0, line, ""), (sheet.text, _bar(sheet, row.key, (TOP, BASE)[place] if place < 2 else {}), "")]
        pieces += [(sheet.score_at, score[place], QUIET)] if place < 2 and score[place] else []
        sheet.lines.append(replace(laid(sheet.columns, pieces, row.number), keys=line.keys))


def _call_head(sheet: Sheet, row: Row, key: str) -> Line:
    end = sheet.edge - width_of(key) - 1
    since, ways, tool, record = _since(sheet, row), _ways(row), _tool(sheet, row), _record(row)
    room = end - 7 - width_of(since) - 2
    if room - width_of(ways) - 1 < min(width_of(_called(row)), USEFUL // 2):
        ways = ""
    name = middle(_called(row), min(NAME, room - (width_of(ways) + 1 if ways else 0)))
    tool = tool if width_of(name) + width_of(ways) + width_of(tool) + 3 <= room else ""
    at = 7 + width_of(name)
    pieces: list[Piece] = [(1, "►" if row.key == sheet.view.chosen else " ", CALL), (3, f"! {name}", CALL)]
    for words in (tool, ways):
        pieces += [(at, words, CALL_TEXT)] if words else []
        at += width_of(words) + (2 if words is tool else 1) if words else 0
    pieces.append((at, since, CALL))
    at += width_of(since) + 2
    if record and at + width_of(record) + 3 <= end:
        pieces.append((end - width_of(record) - 2, record, CALL_TEXT))
    return _blocked(sheet, [*pieces, (end, key, CALL)], row.number, key)


def _blocked(sheet: Sheet, pieces: list[Piece], number: int, key: str = "") -> Line:
    line = laid(sheet.edge, pieces, number)
    text = line.text + " " * (sheet.edge - width_of(line.text))
    marks, at = [], 0
    for first, last, _ in (mark for mark in line.marks if mark[2] == CALL):
        marks += [(at, first, CALL_TEXT)] if first > at else []
        marks.append((first, last, CALL))
        at = last
    marks += [(at, len(text), CALL_TEXT)] if at < len(text) else []
    return Line(text, "", tuple(marks), number, ((text.index(key), text.index(key) + len(key), " "),) if key and key in text else ())


def _short(score: tuple[str, str]) -> str:
    return f"{score[1].removesuffix(' in all')}, {score[0].removeprefix('worked ')}" if score[1] else score[0]


def _ways(row: Row) -> str:
    if row.prompts:
        return "wants to run"
    return "waits" if team.question(row) == team.NO_REASON else "asks"


def _single(sheet: Sheet, row: Row, opens: bool) -> Line:
    key = "[Space] open" if opens else ""
    end = sheet.edge - len(key) - 1
    most = min(NAME, max(end - 14, 8))
    at = 7 + max(width_of(middle(_marked(sheet, one), most)) for one in sheet.view.rows if one.waits)
    pieces: list[Piece] = [(1, "►" if row.key == sheet.view.chosen else " ", CALL), (3, f"! {middle(_marked(sheet, row), most)}", CALL), (at, f"{_since(sheet, row):>3}", CALL), (at + 5, clip(team.question(row), max(end - at - 6, 0)), CALL_TEXT), (end, key, CALL)]
    sheet.barred = True
    line = _blocked(sheet, pieces, row.number, key)
    return replace(laid(sheet.columns, [(0, line, ""), (sheet.text, _bar(sheet, row.key, ALONE), "")], row.number), keys=line.keys)


def _gone(view: View, sheet: Sheet) -> list[tuple[tuple, str, float]]:
    present = {row.key for row in view.rows}
    lanes = [one for one in sheet.lanes.gone(sheet.now) if one[0] not in present]
    known = {key for key, _, _ in lanes}
    return lanes + [(key, "", 0.0) for key in view.stopped - present - known]


@dataclass(frozen=True)
class Past:
    key: tuple
    name: str
    seen: float


Bay = tuple[str, list[Row | Past]]


def _bays(view: View, sheet: Sheet) -> list[Bay]:
    bays: dict[str, list[Row | Past]] = {}
    for row in view.rows:
        if not row.waits:
            bays.setdefault("ended" if row.session.group is Group.STOPPED else row.project, []).append(row)
    if view.ended:
        for key, name, seen in _gone(view, sheet):
            bays.setdefault("ended", []).append(Past(key, name, seen))
    return list(bays.items())


def _least(sheet: Sheet, bays: list[Bay]) -> int:
    count = sum(len(rows) for _, rows in bays)
    full = count + len(bays)
    return (full + 1) // 2 + 1 if sheet.folded else full if sheet.columns >= IN_TWO else min(full, len(bays) + 2)


def _team(sheet: Sheet, bays: list[Bay], room: int, panel: int) -> None:
    count = sum(len(rows) for _, rows in bays)
    for spare in () if sheet.folded else dict.fromkeys((panel, min(panel, PANEL), 0)):
        for height in (4, 3, 2, 1):
            if (left := room - count * height - len(bays) - spare) >= 0 and (height > 1 or not spare or count * 2 + len(bays) > room):
                return _lanes(sheet, bays, height, left)
    if sheet.folded and (count + len(bays) + 2) // 2 <= room:
        return _two(sheet, bays, room)
    each = max(width_of(_marked(sheet, row)) if isinstance(row, Row) else width_of(row.name) for _, rows in bays for row in rows) + 10
    if (count + len(bays)) <= (sheet.columns // each) * (room - 1):
        return _names(sheet, bays, room - 1, each)
    return _marks(sheet, bays, room)


def _bay_head(sheet: Sheet, name: str, first: bool, width: int, scale: Scale) -> list[Piece]:
    goal = "" if name == "ended" else visible(sheet.view.goals.get(name, ""))
    text = f"── {visible(name)} "
    text = clip(text, width - 2)
    pieces: list[Piece] = [(0, "── ", FAINT), (3, text[3:], BOLD)]
    at = width_of(text)
    if goal and at + (width_of(goal) + 4 if sheet.folded else 16) < width:
        said = clip(goal, width - at - 4) + " "
        pieces.append((at, said, QUIET))
        at += width_of(said)
    pieces.append((at, "─" * max(width - at - 1, 0), FAINT))
    pieces.append((width, _hours(sheet, scale) if first else _bar(sheet, (), {}, scale), ""))
    return pieces


def _more(sheet: Sheet, row: Row | Past) -> int:
    if isinstance(row, Past):
        return 0
    width = sheet.text - NAME_AT - 2
    title, last = _work(sheet.view, row), _last(row)
    lines = len(_folded(title, width, 2)) if title else 0
    lines += len(_folded(last, width, 2 if asked(row) else 1)) if last else 0
    return max(lines - 2, 0)


def _lanes(sheet: Sheet, bays: list[Bay], height: int, spare: int = 0) -> None:
    sheet.barred = True
    for name, rows in bays:
        head = _bay_head(sheet, name, False, sheet.text, sheet.scale)
        sheet.lines.append(laid(sheet.columns, head))
        for place, row in enumerate(rows, 1):
            wanted = _more(sheet, row) if height == 4 else int(height == 2 and place < len(rows) and isinstance(row, Row) and bool(_work(sheet.view, row) or _last(row)))
            grown = min(wanted, spare)
            spare -= grown
            sheet.lines += _lane(sheet, row, height + grown)


def _lane(sheet: Sheet, row: Row | Past, height: int) -> list[Line]:
    if isinstance(row, Past):
        words: list[list[Piece]] = [[(4, "×", QUIET), (STATE_AT, "ended", QUIET), (SINCE_AT, f"{_clock(row.seen) if row.seen else '':>5}", QUIET), (NAME_AT + 1, row.name, QUIET)]]
        chosen, runs, number, score = False, False, 0, ("", "")
    else:
        chosen, runs, number, score = row.key == sheet.view.chosen, row.session.group is Group.WORKING, row.number, _score(sheet, row)
        words = _words(sheet, row, height)
    if height == 1:
        bars = [ALONE]
    else:
        bars = [TOP, BASE]
    out = []
    for place in range(height):
        pieces: list[Piece] = []
        if chosen and place < max(height - 1, 1):
            pieces.append((0, "►" if place == 0 else "│", STRONG if place == 0 else QUIET))
        if runs and place < max(height - (height > 2), 1):
            pieces.append((2, "▌", RUNS))
        pieces += words[place] if place < len(words) else []
        glyphs = bars[place] if place < len(bars) else {}
        pieces.append((sheet.text, _bar(sheet, row.key, glyphs), ""))
        said = (_short(score) if height == 1 else score[place] if place < 2 else "") if sheet.scored else ""
        pieces += [(sheet.score_at, said, QUIET)] if said else []
        out.append(laid(sheet.columns, pieces, number))
    return out


def _words(sheet: Sheet, row: Row, height: int) -> list[list[Piece]]:
    sign, state, colour = state_of(row)
    question = asked(row)
    works = row.session.group is Group.WORKING
    width = sheet.text - NAME_AT - 2
    name = middle(_called(row), min(NAME, width))
    top: list[Piece] = [(4, sign, colour), (STATE_AT, state, colour), (SINCE_AT, f"{_since(sheet, row):>3}", "" if works else QUIET), (NAME_AT, name, BOLD)]
    title, last, record, odd, tool = _work(sheet.view, row), _last(row), _record(row), _odd(sheet, row), _tool(sheet, row)
    tone = "" if works else QUIET
    if height == 1:
        at = NAME_AT + max(width_of(name) + 2, 20 if sheet.columns >= WITH_SCORE else 0)
        said = question or title or last or odd
        if tool and sheet.text - at - TOOL - 2 >= min(USEFUL, width_of(said)):
            top.append((at, tool, QUIET))
            at += TOOL
        room = sheet.text - at - 2
        return [[*top, (at, clip(said, room), ASKED if question else tone)]] if room >= min(USEFUL, width_of(said)) else [top]
    at = NAME_AT + width_of(name) + 2
    if tool and at + width_of(tool) + 2 <= sheet.text:
        top.append((at, tool, QUIET))
        at += width_of(tool) + 2
    room = sheet.text - 2 - at
    tag = record if width_of(record) <= room - (width_of(odd) + 2 if odd else 0) else ""
    if odd and room >= 6:
        top.append((at, clip(odd, max(room - (width_of(tag) + 2 if tag else 0), 0)), QUIET))
    if tag:
        top.append((sheet.text - 2 - width_of(tag), tag, QUIET))
    if height in (2, 3):
        said = question or " · ".join(part for part in (title, last) if part)
        return [top, [(NAME_AT, clip(said, width), ASKED if question else tone)]]
    room = height - 2
    lines = _folded(title, width, min(room - bool(last), 2)) if title else []
    below = [[(NAME_AT, line.text, tone)] for line in lines]
    if last and len(below) < room:
        below += [[(NAME_AT, line.text, ASKED if question else QUIET)] for line in _folded(last, width, room - len(below) if question else 1)]
    return [top, *below]


def _flow(bays: list[Bay], half: int) -> list[list[tuple[str, bool] | Row | Past]]:
    sides: list[list] = [[], []]
    side = 0
    for name, rows in bays:
        if side == 0 and len(sides[0]) + 2 > half:
            side = 1
        sides[side].append((name, not sides[side]))
        for row in rows:
            if side == 0 and len(sides[0]) >= half:
                side = 1
                sides[1].append((name, True))
            sides[side].append(row)
    return sides


def _halves(sheet: Sheet, bays: list[Bay]) -> tuple[int, int, int]:
    width = (sheet.columns - GAP) // 2
    longest = max(width_of(_marked(sheet, row)) if isinstance(row, Row) else width_of(row.name) for _, rows in bays for row in rows)
    longest = min(longest, width - 23)
    text = 4 + longest + 7
    return width, longest, text + (USEFUL + 2 if width - text - USEFUL - 2 >= 30 else 0)


def _two(sheet: Sheet, bays: list[Bay], room: int) -> None:
    count = sum(len(rows) for _, rows in bays) + len(bays)
    half = next((half for half in range((count + 1) // 2, room + 1) if len(_flow(bays, half)[1]) <= half), room)
    sides = _flow(bays, half)
    width, longest, text = _halves(sheet, bays)
    scale = sheet.scale

    def made(entry: tuple[str, bool] | Row | Past, right: bool = False) -> tuple[Line, int]:
        if isinstance(entry, tuple):
            return laid(width, _bay_head(sheet, entry[0], entry[1] and not (right and sheet.barred), text, scale)), 0
        if isinstance(entry, Past):
            return laid(width, [(2, "×", QUIET), (4, entry.name, QUIET), (text, _bar(sheet, entry.key, ALONE, scale), "")]), 0
        chosen = entry.key == sheet.view.chosen
        sign, _, colour = state_of(entry)
        question, works = asked(entry), entry.session.group is Group.WORKING
        said = question or _work(sheet.view, entry) or _last(entry) or _odd(sheet, entry)
        pieces: list[Piece] = [(0, "►" if chosen else " ", STRONG), (2, sign, colour), (4, middle(_marked(sheet, entry), longest), BOLD if works else ""), (5 + longest, f"{_since(sheet, entry):>3}", QUIET), (10 + longest, clip(said, text - 12 - longest) if text - 12 - longest >= USEFUL else "", ASKED if question else "" if works else QUIET), (text, _bar(sheet, entry.key, ALONE, scale), "")]
        return laid(width, pieces), entry.number

    for left, right in zip(sides[0] + [None] * max(len(sides[1]) - len(sides[0]), 0), sides[1] + [None] * max(len(sides[0]) - len(sides[1]), 0), strict=True):
        one, first = made(left) if left is not None else (Line(""), 0)
        two, second = made(right, True) if right is not None else (Line(""), 0)
        if first and second:
            sheet.view.sides |= {first: second, second: first}
        sheet.lines.append(_beside([(one, first), (two, second)], width + GAP))


def _beside(cells: list[tuple[Line, int]], width: int) -> Line:
    text, marks, places = "", [], []
    for place, (line, number) in enumerate(cells):
        text += " " * (place * width - width_of(text))
        start = len(text)
        marks += [(first + start, last + start, style) for first, last, style in line.marks]
        text += line.text
        if number:
            places.append((start, start + max(len(line.text), 1), number))
    return Line(text, "", tuple(marks), places[0][2] if places else 0, places=tuple(places))


def _names(sheet: Sheet, bays: list[Bay], room: int, each: int) -> None:
    entries: list[str | Row | Past] = [entry for name, rows in bays for entry in (name, *rows)]
    beside = sheet.columns // each
    deep = -(-len(entries) // beside)

    def made(entry: str | Row | Past) -> tuple[Line, int]:
        if isinstance(entry, str):
            return laid(each - 1, [(0, "─", FAINT), (2, f"{visible(entry)} ", BOLD), (3 + width_of(visible(entry)), "─" * each, FAINT)]), 0
        if isinstance(entry, Past):
            return laid(each - 1, [(1, "×", QUIET), (3, entry.name, QUIET)]), 0
        sign, _, colour = state_of(entry)
        chosen = entry.key == sheet.view.chosen
        return laid(each - 1, [(0, "►" if chosen else " ", STRONG), (1, sign, colour), (3, middle(_marked(sheet, entry), each - 9), BOLD if entry.session.group is Group.WORKING else ""), (each - 5, f"{_since(sheet, entry):>3}", QUIET)]), entry.number

    for place in range(min(deep, room)):
        found = [made(entries[at]) for at in range(place, len(entries), deep)]
        sheet.lines.append(_beside(found, each))
    _named(sheet)


def _named(sheet: Sheet) -> None:
    row = sheet.view.selected()
    if row is None or row.waits:
        return
    said = "  ·  ".join(part for part in (f"{_called(row)}  {state_of(row)[1]} {_since(sheet, row)}", _tool(sheet, row), _odd(sheet, row), _record(row), _work(sheet.view, row), _last(row)) if part)
    sheet.lines.append(laid(sheet.columns, [(0, "►", STRONG), (2, said, "")], row.number))


def _marks(sheet: Sheet, bays: list[Bay], room: int) -> None:
    head = max(min(max((width_of(visible(name)) for name, _ in bays), default=0), 16), 5)
    left = max(room - 1, 1)
    kept = bays if len(bays) <= left else bays[: left - 1]
    for name, rows in kept:
        pieces: list[Piece] = [(1, middle(visible(name), head), BOLD), (head + 2, f"{len(rows):>3}", QUIET)]
        first, places = head + 7, []
        gap = 2 if first + 2 * len(rows) + 2 < sheet.columns else 1
        fits = len(rows) if first + gap * len(rows) + 2 < sheet.columns else (sheet.columns - first - 12) // gap
        chosen = next((place for place, row in enumerate(rows) if row.key == sheet.view.chosen), 0)
        start = max(chosen - fits + 1, 0)
        for place, row in enumerate(rows[start : start + fits]):
            at = first + place * gap
            sign, _, colour = STATES[Group.STOPPED] if isinstance(row, Past) else state_of(row)
            pieces.append((at, sign, "7;1" if row.key == sheet.view.chosen else colour))
            places += [(at, at + 1, row.number)] if isinstance(row, Row) else []
        if missing := len(rows) - fits:
            pieces.append((first + fits * gap + 1, f"+{missing} more", QUIET))
        sheet.lines.append(replace(laid(sheet.columns, pieces), places=tuple(places)))
    if missing := sum(len(rows) for _, rows in bays[len(kept) :]):
        sheet.lines.append(Line(f" +{missing} more", QUIET))
    _named(sheet)


def _panels(sheet: Sheet, room: int) -> bool:
    if not sheet.view.changes or room < min(LISTED, 8):
        _details(sheet, room)
        return not sheet.view.changes
    row = sheet.view.selected()
    split = sheet.split or sheet.text
    two = sheet.columns >= WITH_CHANGES and row is not None
    width = split - 2 if two else sheet.columns
    if row is not None and not two:
        above = min(FACTS + 1, room // 2)
        _details(sheet, above)
        room -= above
    left = _chosen(sheet, row, width, room - 1) if two and row else []
    at = split if two else 0
    right = _changes(sheet, sheet.columns - at, room - 1)
    head: list[Piece] = [(at, "── ", FAINT), (at + 3, "changes ", BOLD), (at + 11, "─" * sheet.columns, FAINT)]
    sheet.lines.append(laid(sheet.columns, [*(_titled(row, width) if two and row else []), *head]))
    for place in range(room - 1):
        pieces: list[Piece] = [(0, left[place], "")] if place < len(left) else []
        pieces += [(at, right[place], "")] if place < len(right) else []
        sheet.lines.append(laid(sheet.columns, pieces))
    return True


def _titled(row: Row, width: int, said: str = "") -> list[Piece]:
    name = f"{_called(row)} "
    at = 3 + width_of(name)
    room = width - at - 5
    while said and width_of(said) > room:
        said = said[: said.rfind(". ") + 1] if ". " in said else ""
    told = f"{said} " if said else ""
    return [(0, "── ", FAINT), (3, name, BOLD), (at, told, QUIET), (at + width_of(told), "─" * max(width - at - width_of(told), 0), FAINT)]


def _details(sheet: Sheet, room: int) -> None:
    row = sheet.view.selected()
    if row is None:
        return
    way = sheet.view.way_of(row.session)
    facts = [(name, value) for name, value in team.facts(sheet.view, row, _since(sheet, row)) if name != "Asks" or not sheet.asks_whole]
    facts = facts[: min(room - 1, FACTS)]
    width = sheet.columns - 1
    spare = min(room - 1, FACTS) - len(facts)
    out: list[Line] = []
    for name, value in facts:
        texts = [line.text for line in _folded(value, max(width - 14, 10), 1 + min(spare, 1))]
        spare -= max(len(texts) - 1, 0)
        out += [laid(width, [(3, name if place == 0 else "", QUIET), (14, text, "")]) for place, text in enumerate(texts)]
    sheet.lines += [Line("")] * (room - 1 - len(out))
    sheet.lines += [laid(sheet.columns, _titled(row, sheet.columns, "" if way and way.hosted else team.why(sheet.view, row))), *out]


def _chosen(sheet: Sheet, row: Row, width: int, room: int) -> list[Line]:
    out: list[Line] = []
    for name, value in team.facts(sheet.view, row, _since(sheet, row)):
        texts = [line.text for line in _folded(value, max(width - 14, 10), 2)]
        out += [laid(width, [(3, name if place == 0 else "", QUIET), (14, text, "")]) for place, text in enumerate(texts)]
    if len(out) > room > 0:
        last = out[room - 1]
        out = [*out[: room - 1], replace(last, text=clip(last.text.ljust(width) + "  ", width) if len(last.text) + 2 > width else last.text + " …")]
    changes = [event for event in sheet.lanes.events(sheet.now) if event.key == row.key][: max(room - len(out), 0)]
    for place, event in enumerate(changes):
        out.append(laid(width, [(3, "Before" if place == 0 else "", QUIET), (14, f"{_clock(event.at)}  {_word(sheet, event)}", ""), (32, _after(event), QUIET)]))
    return out


def _changes(sheet: Sheet, width: int, room: int) -> list[Line]:
    events = sheet.lanes.events(sheet.now)[:room]
    names = [middle(event.name, 24) for event in events]
    after = 23 + max(map(width_of, names), default=0)
    return [laid(width, [(3, _clock(event.at), QUIET), (10, _word(sheet, event), CALL_EDGE if event.state == "waits" else ""), (21, name, BOLD if event.state == "waits" else ""), (after, _after(event), QUIET)]) for event, name in zip(events, names, strict=True)]


def _word(sheet: Sheet, event: Event) -> str:
    row = next((row for row in sheet.view.rows if row.key == event.key), None)
    if row and event.state is Group.IDLE and event.at == sheet.lanes.began(row):
        return state_of(row)[1]
    return "started" if event.lasted is None or (event.before is None and event.state is not None) else WORDS.get(event.state, "")


def _after(event: Event) -> str:
    if event.lasted is None or event.before is None:
        return ""
    kinds = {Group.WORKING: "{} of work", "waits": "it waited {}", Group.IDLE: "{} idle", Group.UNKNOWN: "{} without a signal"}
    return "after " + kinds[event.before].format(_span(event.lasted)) if event.before in kinds else ""


def _usage(past: live.Feed, columns: int, now: float, room: int) -> list[Line]:
    tools = past.tools(columns, now)
    if columns < WITH_SCORE or room < 34:
        pieces: list[Piece] = []
        at = 1
        for name, first, second in tools:
            meters = [(label, cell) for label, cell in (("5h", first), ("month" if name == "copilot" else "week", second)) if isinstance(cell, live.Meter)]
            if not meters:
                continue
            label, meter = max(meters, key=lambda pair: pair[1].used)
            said = f"{label} {'≥' if meter.floor else ''}{meter.used:.0f}%"
            if at + len(name) + len(said) + 1 > columns:
                break
            pieces += [(at, name, QUIET), (at + len(name) + 1, said, _tone(meter))]
            at += len(name) + len(said) + 4
        return [laid(columns, pieces)] if pieces else []
    lines = [laid(columns, [(0, "── ", FAINT), (3, "usage ", BOLD), (9, "─" * columns, FAINT)])]
    for name, first, second in tools:
        pieces = [(3, name, BOLD)]
        if isinstance(first, str) and isinstance(second, str) and (not second or first == second):
            lines.append(laid(columns, [*pieces, (14, first, QUIET)]))
            continue
        size = 20 if columns >= 150 else 10
        second_at = 14 + 7 + size + (28 if columns >= 150 else 25)
        pieces += _meter(14, "5h", first, size, second_at)
        pieces += _meter(second_at, "month" if name == "copilot" else "week", second, size, columns - 16)
        ages = [cell.read_at for cell in (first, second) if isinstance(cell, live.Meter)]
        if columns >= 150 and ages:
            said = f"read {_span(now - min(ages))} ago"
            pieces.append((columns - len(said) - 1, said, QUIET))
        lines.append(laid(columns, pieces))
    return lines


def _meter(at: int, label: str, cell: live.Cell, size: int, end: int) -> list[Piece]:
    if isinstance(cell, str):
        return [(at, f"{label}  {cell}", QUIET)] if cell else []
    filled = min(size, max(round(cell.used * size / 100), 1 if cell.used > 0 else 0))
    tone = _tone(cell)
    said = f"{'≥' if cell.floor else ''}{cell.used:.0f}%"
    tail_at = at + 8 + size + max(len(said), 4)
    tail = cell.tail if cell.short and tail_at + width_of(cell.tail) < end else cell.short or f"resets {cell.tail}"
    return [(at, label, QUIET), (at + 6, "━" * filled, tone), (at + 6 + filled, "━" * (size - filled), FAINT), (at + 7 + size, said, tone if tone != QUIET else ""), (tail_at, tail, QUIET)]


def _tone(meter: live.Meter) -> str:
    return "1;38;5;203" if meter.used >= HOT else "38;5;221" if meter.used >= WARM else QUIET
