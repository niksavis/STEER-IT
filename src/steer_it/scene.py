import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace

from steer_it import attention, away, board, cockpit, frames, listing, live, lower, packing, signs, spotlight, stage, team
from steer_it.cockpit import ASKED, BOLD, GREY, GUESSED, SELECTED_LINE, STATES, Bar, Line, Screen, View, asked, clip, width_of
from steer_it.frames import HOT, Piece, laid
from steer_it.guess import MAY_ASK
from steer_it.mouse import letter_at
from steer_it.needs import visible
from steer_it.session import Group

CALL, CALL_EDGE, FAINT, STRONG = "1;38;5;209", "38;5;209", "38;5;238", "1;39"
LEAST, LOWEST, BOXES = 4, 8, 6
LEAST_WORDS = 30
LEAST_ROWS = 18
ASIDE, ABOVE, INSIDE, WIDEST = 8, 4, 5, 84


@dataclass(frozen=True)
class Choice:
    key: str
    label: str
    about: str = ""
    advice: str = ""


@dataclass(frozen=True)
class Popup:
    about: str
    body: tuple[tuple[str, str], ...]
    keys: Bar
    click: bool = False
    choices: tuple[Choice, ...] = ()
    after: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Opened:
    title: str
    said: str
    way_out: str
    fill: Callable[[int, int], list[Line]]
    wants: int = 0
    typing: bool = False
    mode: str = stage.LIST
    least: int = 0
    needs: Callable[[int], int] = lambda width: 0
    popup: Popup | None = None


def draw(view: View, notes: list[str], now: float, columns: int, rows: int, bottom: list[Line], past: live.Feed | None = None, note: str = "", opened: Opened | None = None, over: Opened | None = None) -> Screen:
    if over is not None:
        return _over(draw(view, notes, now, columns, rows, bottom, past, note, opened), over, view, columns, rows)
    feed = past or live.Feed(now)
    view.scroll.drawn = False
    apart = away.lines(view, columns, rows)
    if fits(columns, rows):
        mode = stage.LIST if opened is None else opened.mode
        return _cockpit(stage.Stage(view, feed, now, columns, rows, mode, view.typed, view.wrong, note), [*apart, *_noted(notes, columns, rows, view.failed, [])], bottom, opened)
    bottom = apart + _noted(notes, columns, rows, view.failed, bottom[: max(rows - 2, 0)])
    own = [replace(line, style=f"1;{CALL_EDGE}") if place == 0 else line for place, line in enumerate(cockpit.told_lines(view.asks, columns, max(rows - 4 - len(bottom), 1)))] if view.asks else []
    room = max(rows - 1 - len(bottom) - len(own), 0)
    above = room if opened is None else min(len(view.rows), max(room - 1 - opened.wants, room // 3))
    above = 0 if opened is not None and opened.needs(columns) > room - 1 - above else above
    row = view.selected()
    asks, read = team.call_lines(row, columns - 4, max(above // 2, above - len(view.rows), 4)) if row and row.prompts and above >= 8 else ([], [])
    view.covered = opened is not None
    slid = team.plain(view, above - len(asks), columns, now, opened is not None and opened.typing)
    lines = _filled((slid.lines or [Line(clip(team.nobody(view), columns))]) + [laid(columns, [(1, "█", CALL_EDGE), (3, line.text, line.style)]) for line in asks], above)
    lines += _opening(opened, columns, room - above) if opened else []
    return Screen([_head(view, feed, now, columns, note), *own, *lines, *bottom][:rows], list(dict.fromkeys([*read, *team.seen(slid.seen, columns)])))


def fits(columns: int, rows: int) -> bool:
    return columns >= team.SIDE_BY_SIDE and rows >= LEAST_ROWS


def pops(opened: Opened, columns: int, rows: int, begins: str = "") -> bool:
    lines = _inside(opened, columns, rows) if fits(columns, rows) else None
    return lines is not None and any(begins in line.text for line in lines)


def _inside(opened: Opened, columns: int, rows: int) -> list[Line] | None:
    if (popup := opened.popup) is None:
        return None
    lines: list[Line] = []
    room = min(columns - ASIDE - INSIDE, WIDEST)
    for text, style in popup.body:
        if (told := _whole(text, room, rows, style)) is None:
            return None
        lines += told
    for choice in popup.choices:
        if (told := _choice(choice, room, rows)) is None:
            return None
        lines += [Line(""), *told]
    for text, style in popup.after:
        if (told := _whole(text, room, rows, style)) is None:
            return None
        lines += [Line(""), *told]
    head = [opened.title, *([popup.about] if popup.about else [])]
    edges = (sum(width_of(text) + 2 for text in head), sum(width_of(key) + width_of(words) + 5 for key, words in popup.keys))
    return lines if len(lines) + 2 <= rows - ABOVE and max(edges) <= columns - ASIDE - INSIDE else None


def _whole(text: str, room: int, rows: int, style: str) -> list[Line] | None:
    told = team.wrapped(text, room, rows, style) if text else [Line("")]
    return told if visible(text).split() == " ".join(line.text for line in told).split() else None


def _choice(choice: Choice, room: int, rows: int) -> list[Line] | None:
    first = f"[{choice.key}] " if choice.key else "- "
    beside, lines = len(first), []
    for text, style in ((choice.label, frames.strong(frames.WHITE)), (choice.about, frames.SOFT), (choice.advice, frames.PICK)):
        if text and (told := _whole(text, room - beside, rows, style)) is None:
            return None
        lines += [replace(line, text=" " * beside + line.text, marks=()) for line in told] if text else []
    lines[0] = replace(lines[0], text=first + lines[0].text[beside:], marks=((0, beside, frames.strong(frames.PICK)),))
    return [replace(line, keys=((0, room, choice.key),)) for line in lines] if choice.key else lines


def _over(page: Screen, over: Opened, view: View, columns: int, rows: int) -> Screen:
    popup, lines = over.popup, _inside(over, columns, rows)
    if popup is None or lines is None:
        return page
    view.covered = True
    canvas = frames.Canvas(columns, rows, frames.WARM)
    for place, line in enumerate(page.lines[:rows]):
        marks = tuple((start, end, frames.NEED_BEHIND) for start, end, style in line.marks if frames.NEED in style)
        canvas.put(place, 0, Line(line.text, frames.BEHIND, marks))
    head = [(over.title.upper(), frames.strong(frames.PICK)), *([(popup.about, frames.strong(frames.WHITE))] if popup.about else [])]
    airy = 2 * (len(lines) + 4 <= rows - ABOVE)
    edges = (sum(width_of(text) + 2 for text, _ in head), sum(width_of(key) + width_of(words) + 5 for key, words in popup.keys))
    wide, high = max(*edges, *(width_of(line.text) for line in lines)) + INSIDE, len(lines) + 2 + airy
    left, top = (columns - wide) // 2, (rows - high) // 2
    right, bottom = left + wide - 1, top + high - 1
    canvas.clear(top, bottom, left - 1, right + 1)
    canvas.box(left, top, right, bottom)
    canvas.title(top, left, right, head)
    for place, line in enumerate(lines, top + 1 + airy // 2):
        canvas.put(place, left + INSIDE // 2, line)
        for _, _, key in line.keys:
            canvas.key(place, left + 1, right, key)
    at = left + 2
    for key, words in popup.keys:
        canvas.put(bottom, at, " " * (width_of(key) + 4))
        end = canvas.cap(bottom, at + 1, key, words)
        if popup.click and not (popup.choices and " " in key):
            canvas.key(bottom, at + 1, end, key)
        at = canvas.put(bottom, end, " ")
    return Screen(canvas.lines(), [], page=page.page)


def _cockpit(stand: stage.Stage, noted: list[Line], bottom: list[Line], opened: Opened | None) -> Screen:
    columns, rows = stand.columns, stand.rows
    docked = opened is not None and stand.mode != stage.LIST and not opened.wants
    canvas = frames.Canvas(columns, rows)
    own_keys = opened is not None and stand.mode == stage.LIST
    warned = [*noted, *(bottom if own_keys else bottom[:-1])][-max(rows - 14, 1) :]
    last = rows - 2 if docked else rows - 1
    end = last + own_keys - len(warned)
    view = stand.view
    view.covered = opened is not None
    pictured = opened is None and not view.lists and not view.changes
    view.big = pictured and spotlight.fits(columns, rows)
    if pictured and (view.big or board.fits(columns, rows)):
        lit = view.big and not (view.board and view.rows)
        shown = (spotlight if lit else board).draw(canvas, end, stand)
        told = bool(stand.note) and stand.note in canvas.lines()[0].text
        ends = None if lit else board.legend(canvas, last, stand)
        if ends is not None and not told and width_of(stand.note) > lower.note_room(ends):
            canvas.put(last, ends, " " * (columns - ends))
            ends = None
        lower.last_line(canvas, last, replace(stand, note="") if told else stand, ends)
        lines = canvas.lines()
        lines[end : end + len(warned)] = warned
        return Screen(lines, list(dict.fromkeys(shown)), page="cards" if lit else "board")
    high = attention.height(stand)
    room, details = end - high, view.details
    if opened is None:
        plan, low = _under(stand, room)
        fuller = True
        if details:
            detailed, view.details = (plan, low), False
            plain = _under(stand, room)
            more, less = _facts(*detailed, 3), _facts(*plain, 2)
            if _fuller(more, less) or (more[:2] > less[:2] and more[0] >= less[0] and lower.cuts_a_question(stand, plain[1])):
                view.details = True
            else:
                tasks = isinstance(plain[0], listing.Plan) and not listing.hides(plain[0]) and listing.shows_tasks(stand, plain[0])
                boxed = None if tasks else _boxed(stand, room, plain[1])
                fuller = boxed is not None
                plan, low = boxed or plain
        if not stand.note and (view.changes and low < 3 or not fuller):
            what = "the changes" if view.changes and low < 3 else "the details" if low < 3 else "more details"
            stand = replace(stand, note=f"No room for {what}.")
    else:
        low = 0 if docked else min(opened.wants + 2, _most(stand, room))
        least = min(low, max(room // 3, LOWEST))
        wider = next((most for most in range(min(low, opened.least), least, -1) if not listing.hides(listing.plan(stand, room - most, one_line=True))), least)
        plan, low = _listed(stand, room, low, wider, one_line=True)
        low = 0 if docked else room - plan.height
        if not docked and opened.needs(columns - 2) > low - 2:
            attention.draw(canvas, 0, 1, stand)
            _box(canvas, 1, end - 1, opened, stand)
            lines = canvas.lines()
            lines[end : end + len(warned)] = warned
            return Screen(lines, [])
    drawn, view.details = view.details, details
    shown = attention.draw(canvas, 0, high, stand, listing.ended(stand) if columns >= 100 and not view.ended else 0)
    view.details = drawn
    if isinstance(plan, packing.Packed):
        packing.draw(canvas, high, plan, stand)
    else:
        listing.draw(canvas, high, plan, stand)
    if opened is not None and stand.mode != stage.LIST:
        canvas.fade(high, high + plan.height - 1)
    view.details = details
    if opened is None:
        shown += lower.draw(canvas, high + plan.height, low, stand)
    elif low:
        _box(canvas, end - low, end - 1, opened, stand)
    if not own_keys:
        lower.last_line(canvas, last, stand)
    if docked and opened:
        _edge(canvas, rows - 1, opened, stand)
    lines = canvas.lines()
    lines[end : end + len(warned)] = warned
    return Screen(lines, list(dict.fromkeys(shown)))


def _under(stand: stage.Stage, room: int) -> tuple[listing.Plan | packing.Packed, int]:
    most = max(room - 6, 0)
    wanted = min(lower.height(stand, most), most)
    for low in range(wanted, 4, -1) if stand.small else ():
        if not listing.hides(plan := listing.plan(stand, room - low)):
            return plan, low
    return _listed(stand, room, wanted, 0)


def _facts(plan: listing.Plan | packing.Packed, low: int, most: int) -> tuple[int, int, int]:
    if isinstance(plan, packing.Packed):
        rows = sum(isinstance(one, cockpit.Row) for one in plan.entries)
        return rows, low, rows
    heights = [plan.heights[one.key] for _, one in [*plan.first, *plan.seen] if isinstance(one, cockpit.Row)]
    return len(heights), low, sum(min(high, most) for high in heights)


def _fuller(detailed: tuple[int, int, int], plain: tuple[int, int, int]) -> bool:
    return detailed != plain and all(more >= less for more, less in zip(detailed, plain, strict=True))


def _boxed(stand: stage.Stage, room: int, low: int) -> tuple[packing.Packed, int] | None:
    kinds = (False, True) if attention.names_all(stand) else (False,)
    for spare in range(lower.height(stand, max(room - 6, 0)), max(low, 2 + bool(stand.view.usage)), -1):
        for folded in kinds:
            if packed := packing.plan(stand, room - spare, packing.ANY, folded):
                return packed, room - packed.height
    return None


def _listed(stand: stage.Stage, room: int, low: int, least: int, one_line: bool = False) -> tuple[listing.Plan | packing.Packed, int]:
    plan = listing.plan(stand, room - low, one_line)
    if not listing.hides(plan) and (one_line or not low or low >= 3):
        return plan, low
    usage = min(low, 1)
    box = 0 if one_line or not low else 3 if stand.view.changes or not usage else 4 if stand.small else BOXES
    boxes = dict.fromkeys((max(least, box), max(least, 3))) if box else {}
    lows = dict.fromkeys((low, max(least, usage), least))
    kinds = (False, True) if attention.names_all(stand) else (False,)
    for spare in (*boxes, least):
        whole = listing.plan(stand, room - spare, one_line=True)
        if not listing.hides(whole) and room - whole.height >= max(spare, 3):
            return whole, room - whole.height
    if not stand.view.details:
        for spare in boxes:
            if packed := packing.plan(stand, room - spare, packing.LANES, False):
                return packed, room - packed.height
        if not listing.hides(whole := listing.plan(stand, room - least, one_line=True)):
            under = min(room - whole.height, usage)
            return (whole if one_line else listing.plan(stand, room - under)), under
    forms = [(packing.LANES, False, lowest) for lowest in lows]
    forms += [(packing.WHOLE, folded, lowest) for folded in kinds for lowest in (*boxes, *lows)]
    forms += [(packing.ANY, folded, lowest) for lowest in (*boxes, *lows) for folded in kinds]
    for wanted, folded, lowest in forms:
        if packed := packing.plan(stand, room - lowest, wanted, folded):
            left = room - packed.height
            if left >= 3:
                return packed, left
            under = min(left, usage)
            return replace(packed, high=packed.high + left - under), under
    return plan, low


def _most(stand: stage.Stage, room: int) -> int:
    waiting = sum(1 for row in stand.view.rows if row.waits)
    return max(room // 2, room - LEAST - waiting) if stand.mode == stage.LIST else room // 2


def _edge(canvas: frames.Canvas, at: int, opened: Opened, stand: stage.Stage) -> None:
    row, right, typing = stand.chosen, canvas.columns - 1, stand.mode == stage.TYPE
    canvas.across(at, 0, right, frames.PICK if typing else frames.FRAME, 2 if typing else 1)
    number = stage.number(row) if row else ""
    title = f"YOU TYPE INTO {number} - F12 comes back" if typing else f"SCREEN OF {number}"
    about = [(team.called(row), frames.strong(frames.WHITE)), (attention.place_of(row), frames.TEXT)] if row else []
    canvas.title(at, 0, right, [(title, frames.strong(frames.PICK)), *about, *([(opened.way_out, frames.strong(frames.WHITE))] if opened.way_out else [])])


def _box(canvas: frames.Canvas, top: int, bottom: int, opened: Opened, stand: stage.Stage) -> None:
    right, row = canvas.columns - 1, stand.chosen
    open_sided = stand.mode == stage.READ
    if open_sided:
        canvas.across(top, 0, right)
    else:
        canvas.box(0, top, right, bottom)
    name = f"SCREEN OF {stage.number(row)}" if stand.mode == stage.READ and row else opened.title.upper()
    lead = width_of(name) + width_of(team.called(row)) + 10 if open_sided and row else 0
    said = opened.said if not open_sided or lead + width_of(opened.said) + width_of(opened.way_out) + 8 < right else opened.said.split(",")[0]
    pieces = [(name, frames.strong(frames.PICK)), *([(team.called(row), frames.strong(frames.WHITE))] if stand.mode == stage.READ and row else []), *([(said, frames.TEXT)] if said else [])]
    at = canvas.title(top, 0, right, pieces)
    if opened.way_out and at + width_of(opened.way_out) + 4 < right:
        canvas.put(top, right - 3 - width_of(opened.way_out), f" {opened.way_out} ", frames.strong(frames.WHITE))
    if stand.note and stand.mode == stage.LIST:
        canvas.title(bottom, 0, right, [(stand.note, frames.WARM)])
    left, wide, high = (0, canvas.columns, bottom - top) if open_sided else (1, canvas.columns - 2, bottom - top - 1)
    for place, line in enumerate(opened.fill(wide, high)[:high], 1):
        canvas.put(top + place, left, line, room=wide)
        for start, end, key in line.keys:
            canvas.key(top + place, left + start, left + end, key)


def tight(view: View, past: live.Feed, now: float, columns: int, rows: int) -> int:
    stand = stage.Stage(view, past, now, columns, 24 if columns >= team.SIDE_BY_SIDE else rows, stage.TYPE)
    plan, _ = _listed(stand, max(rows // 2 - 7, 4), 0, 0, one_line=True)
    return min(attention.height(stand) + plan.height + 2, rows // 2)


def _opening(opened: Opened, columns: int, room: int) -> list[Line]:
    if room < 1:
        return []
    way_out = opened.way_out if columns - width_of(opened.way_out) - 4 > width_of(opened.title) + 6 else ""
    end = columns - width_of(way_out) - 4
    name = opened.title.upper() if opened.mode == stage.LIST else opened.title
    title = clip(f" {name} " + (f" {opened.said} " if opened.said else ""), max(end - 3, 0))
    bright = len(f" {name} ")
    pieces: list[Piece] = [(0, "──", FAINT), (2, title[:bright], SELECTED_LINE if opened.typing else BOLD), (2 + width_of(title[:bright]), title[bright:], SELECTED_LINE if opened.typing else "")]
    pieces += [(2 + width_of(title), "─" * columns, FAINT), *([(end, f" {way_out} ", BOLD), (columns - 2, "──", FAINT)] if way_out else [])]
    return [laid(columns, pieces), *_filled([_in_letters(line) for line in opened.fill(columns, room - 1)], room - 1)]


def _in_letters(line: Line) -> Line:
    if line.text.isascii() or not (line.keys or line.places):
        return line
    keys = tuple((letter_at(line.text, start), letter_at(line.text, end), key) for start, end, key in line.keys)
    return replace(line, keys=keys, places=tuple((letter_at(line.text, start), letter_at(line.text, end), row) for start, end, row in line.places))


def _filled(lines: list[Line], room: int) -> list[Line]:
    return lines[:room] + [Line("")] * (room - len(lines))


def _noted(notes: list[str], columns: int, rows: int, failed: bool, bottom: list[Line]) -> list[Line]:
    if not notes or not (rows >= 20 or (failed and rows >= 6)):
        return bottom
    more = f"  (+{len(notes) - 1} more: [?])" if len(notes) > 1 else ""
    text = clip(f" {clip(visible(notes[0]), columns - len(more) - 2)}{more}", columns)
    return [Line(text, GREY, keys=((len(text) - 4, len(text) - 1, "?"),) if text.endswith("[?])") else ()), *bottom]


def _corner(view: View, now: float, columns: int) -> list[tuple[str, str]]:
    right = [(f"{len(view.rows)} session{'' if len(view.rows) == 1 else 's'}", GREY)] if view.rows and columns >= 100 else []
    right += [(_clock(now), STRONG)] if columns >= 60 else []
    return [*right, *([("STEER-IT!", GREY)] if columns >= 72 else [])]


def _words(view: View, columns: int) -> str:
    corner = sum(width_of(text) + 3 for text, _ in _corner(view, 0, columns))
    return signs.words(view, max((columns - corner) // 2, LEAST_WORDS))


def _chip(view: View, columns: int) -> str:
    return f" ! {_words(view, columns)} " if signs.tone(view) == HOT else ""


def _beside_note(view: View, columns: int) -> str:
    return "" if signs.calm(view) else _words(view, columns)


def note_room(view: View, columns: int, rows: int) -> int:
    if fits(columns, rows):
        return lower.note_room(columns)
    chip, said = _chip(view, columns), _beside_note(view, columns)
    start = width_of(chip) + 3 if chip else 1 + (width_of(said) + 3 if said else 0)
    return max(columns - sum(width_of(text) + 3 for text, _ in _corner(view, 0, columns)) - start, 0)


def _head(view: View, feed: live.Feed, now: float, columns: int, note: str) -> Line:
    chip, said = _chip(view, columns), _beside_note(view, columns) if note else _words(view, columns)
    left: list[tuple[str, str]] = [(chip, CALL)] if chip else [(said, f"1;{tone}" if (tone := signs.tone(view)) == ASKED else BOLD)] if said else []
    left += [(view.in_another(), GREY)] if view.elsewhere and not view.waits_elsewhere else []
    gone = _gone(view, feed, now)
    page = [(view.page(), BOLD)] if view.page() and not note else []
    ended = [(f"× {gone} ended", GREY)] if gone else []
    if not view.rows:
        left += [] if said else [("no session runs", BOLD)]
        left += [*ended, *page]
    else:
        left += [*page, *(ended if view.ended else [])]
        groups = Counter(row.session.group for row in view.rows if not row.waits and not row.session.fault and not asked(row))
        faults = sum(bool(row.session.fault) and not row.waits for row in view.rows)
        guesses = sum(bool(asked(row)) for row in view.rows)
        left += [(f"? {guesses} {MAY_ASK}", GUESSED)] if guesses else []
        left += [(f"▲ {faults} with an error", ASKED)] if faults else []
        left += [(f"{STATES[group][0]} {groups[group]} {STATES[group][1] if groups[group] == 1 or group is not Group.WORKING else 'work'}", STATES[group][2]) for group in (Group.WORKING, Group.IDLE, Group.UNKNOWN) if groups[group]]
        left += [] if view.ended else ended
        left += [(f"{len(view.hidden)} idle helpers", GREY)] if view.hidden else []
    if note:
        left = [*left[: bool(said)], (note, BOLD), *left[bool(said) :]]
    right = _corner(view, now, columns)
    pieces: list[Piece] = []
    at = 0 if chip else 1
    if len(right) == 3 and not note and at + sum(width_of(text) + 3 for text, _ in [*left, *right]) > columns:
        right = right[1:]
    end = columns - sum(width_of(text) + 3 for text, _ in right)
    for text, style in left:
        if pieces and at + width_of(text) > end and text != note:
            mark = min(at, end if right else columns - 1)
            pieces += [(mark, "…", GREY)] if mark >= at - 3 else []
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


def _gone(view: View, feed: live.Feed, now: float) -> int:
    present = {row.key for row in view.rows}
    return len(({key for key, _, _ in feed.lanes.gone(now)} | view.stopped) - present)
