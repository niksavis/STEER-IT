import re
from collections.abc import Callable, Sequence
from datetime import datetime

from steer_it import cells, cockpit, goal_page, spotlight, tab_screen, team
from steer_it.cockpit import ASKED, BOLD, GREY, GUESSED, STATES, Bar, Line, Row, View, clip, state_of, width_of
from steer_it.frames import HOT, NEED, NOW, SOFT
from steer_it.keys import COCKPIT, NEXT, PREVIOUS, WAITING, now as bound_keys
from steer_it.needs import held_by, visible
from steer_it.scene import Opened, Piece, Popup, laid
from steer_it.session import Group
from steer_it.stage import READ, TYPE

READING, NOT_READ = "reading the tracker records", "The tracker of this project could not be read, so its tasks are not known."
HELP, SIGNS = "All keys", "Signs"
TITLE = "Goals and tasks"
SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
LEFT_RIGHT = ("\x1b[D", "\x1bOD", "\x1b[C", "\x1bOC")
COLUMN, KEY = 40, 11
BESIDE, LEAST_LIST, MOST_LIST = 100, 58, 72
LEAST_ROWS = 14
BORDER = "│"

type Place = tuple[str, str | None, list[dict] | None, list[dict]]


def screen_of(row: Row, hosted: bool, look: Callable[[int, int], list[str] | None], back: str = "front page") -> Opened:
    way = f"[Tab] {'answer' if row.waits else 'write to it'}" if hosted else "[Enter] go to it"
    says = "you only read here, your keys do not go to it"

    def fill(width: int, room: int) -> list[Line]:
        captured = look(width + 1, room) if room > 0 else []
        if captured is None:
            return [Line(""), *(Line(f"  {line.text.strip()}") for line in team.wrapped("STEER-IT cannot read this screen from here. [Enter] goes to the session.", width - 4, 3))]
        return [_screened(line, width) for line in captured[-room:]] if room else []

    return Opened(team.called(row), says, f"{way}  [Esc] {back}", fill, 999, mode=READ)


def docked(row: Row | None, typing: bool, back: str = "front page") -> Opened:
    name = team.called(row) if row else "session"
    if typing:
        return Opened(name, "your keys go here ", "", lambda width, room: [], 0, True, TYPE)
    return Opened(name, "its screen", f"[Tab] write to it  [Esc] {back}", lambda width, room: [], mode=READ)


def _screened(captured: str, width: int) -> Line:
    row = tab_screen.cells_of(captured)[0]
    text, marks, start, last, used = "", [], 0, "", 0
    wide = sum(cells.cell_width(character) for _, character in row) > width
    for style, character in [*row, ((), "")]:
        used += cells.cell_width(character) if character else 0
        if used > width - wide:
            style, character = (), ""
        now = ";".join(part for _, part in style)
        if now != last or not character:
            if last and len(text) > start:
                marks.append((start, len(text), last))
            start, last = len(text), now
        if not character:
            break
        text += character
    return Line(f"{text}…" if wide else text, "", tuple(marks))


def note(title: str, body: tuple[str, ...], width: int) -> Opened:
    lines = [Line(f"  {line.text.strip()}") for text in body for line in (team.wrapped(visible(text), min(width - 4, 110), 12) if text else [Line("")])]
    while lines and not lines[-1].text.strip():
        lines.pop()

    def fill(width: int, room: int) -> list[Line]:
        if room > len(lines):
            return [Line(""), *lines]
        kept = lines[len(lines) - room :]
        return [Line(clip(f"… {kept[0].text.strip()}", width)), *kept[1:]] if kept and len(kept) < len(lines) else kept

    paragraphs = tuple((visible(text), "") for text in body)
    while paragraphs and not paragraphs[-1][0].strip():
        paragraphs = paragraphs[:-1]
    return Opened(title, "", "[any key] close", fill, len(lines) + 2, popup=Popup("", paragraphs, [("any key", "close")], click=True))


def room(name: str, question: str, keys: Bar) -> Opened:
    return Opened("Room for messages", "", "", lambda width, room: [], popup=Popup(visible(name), ((question, BOLD),), keys))


def stop(row: Row | None, question: str, whole: str = "", keys: Bar | None = None, name: str = "") -> Opened:
    facts = team.facts_line(row) if row else ""
    lines = [Line(""), Line(f"  {question}", f"1;{ASKED}"), *([Line(f"  {facts}", GREY)] if facts else [])]
    return Opened("Stop a session", "", "[n] no, let it run", lambda width, room: [Line(clip(line.text, width), line.style) for line in lines[room < len(lines) :][:room]], len(lines) + 1, popup=Popup(name, ((whole or question, f"1;{ASKED}"), *([(facts, GREY)] if facts else [])), keys or []))


def _bound(action: str, does: str) -> tuple[str, str]:
    bound = bound_keys()
    others = bound.others(action)
    while len(told := f"{does}; {' '.join(others)}" if others else does) > COLUMN - KEY - 2 and others:
        others = (*others[:-2], others[-1]) if len(others) > 1 else ()
    return bound.short(action), told


def groups(view: View, activity: str, mouse: str, width: int) -> list[tuple[str, list[tuple[str, str]]]]:
    tabs = view.tabs
    space = "the board, or the same as l" if width >= spotlight.LEAST_COLUMNS and not (view.lists or view.changes) else "the same as l"
    return [
        ("Move", [("1 to 99", "choose by its number"), ("↑ ↓ k j", "session before, next"), ("PgUp PgDn", "a page up, down"), _bound(WAITING, "next waiting") if tabs else ("F6", "next one waiting")]),
        ("Open and write", [("f" if tabs else "f F8", "answer here: the questions"), *([("F8", "the same as f, from a tab"), ("Alt+1-4", "answer above a tab")] if tabs else []), ("l", "look at its screen, below"), *([("Tab", "write to it"), _bound(COCKPIT, "to the lanes")] if tabs else []), ("Enter", "full screen, or its window"), *([_bound(PREVIOUS, "tab before"), _bound(NEXT, "tab after"), ("F7", "scroll back in a tab")] if tabs else [])]),
        ("Sessions", [("s", "start a new one"), ("x Del", "stop it, asks first"), ("e", "show or hide ended ones"), ("h", "show or hide idle helpers"), ("r", "room for more messages")]),
        ("View", [("Space", space), ("b", cockpit.GOALS), ("z", "show or hide the usage"), ("d", "details of each session"), ("i", "show or fold idle sessions"), ("t", "last changes, in words"), ("a", f"last commands: {activity}"), ("m", mouse)]),
        (SIGNS, [("!", "it asks you, it waits"), ("?", "it may ask, a guess"), ("●", "it works"), ("○", "it is idle"), ("▲", "it stopped with an error"), (team.LEAD, "it leads the others"), ("+4", "holds 4 more tasks")]),
        ("Leave", [("Esc", "close, then the front page"), ("q", "quit; sessions run on" if tabs else "quit")]),
    ]


def keys(view: View, activity: str, mouse: str, notes: list[str], width: int) -> Opened:
    looks = {SIGNS: {"!": f"1;{HOT}", "?": GUESSED, "●": f"1;{NOW}", "○": SOFT, "▲": f"1;{ASKED}"}}
    unseen = (team.LEAD,) if width >= team.SIDE_BY_SIDE else ()
    blocks = [[(name, "", GREY), *((key, told, looks.get(name, {}).get(key, BOLD)) for key, told in entries if key not in unseen)] for name, entries in groups(view, activity, mouse, width)]
    beside = max(min(width // COLUMN, 4), 1)
    columns = _spread(blocks, beside)
    close = _spread([[entry for entry in block if entry[1] or entry[0]] for block in blocks if block[0][0] != SIGNS], beside, 0)
    bare = _spread([[entry for entry in block if entry[1]] for block in blocks if block[0][0] != SIGNS], beside, 0)
    tall = max(map(len, columns))
    said = [line.text.strip() for text in notes for line in team.wrapped(visible(text), width - 4, 2)]

    def drawn(columns: list[list[tuple[str, str, str]]], width: int) -> list[Line]:
        lines = []
        for place in range(max(map(len, columns))):
            pieces: list[Piece] = []
            for at, column in enumerate(columns):
                if place < len(column):
                    key, told, style = column[place]
                    start = 2 + at * (width - 2) // len(columns)
                    pieces += [(start, key, style), (start + (len(key) if style == GREY else KEY), told, "")]
            lines.append(laid(width, pieces))
        return lines

    def fill(width: int, room: int) -> list[Line]:
        notes = [Line(f"  {text}", GREY) for text in said]
        if room < tall + (1 + len(notes) if notes else 0):
            tight = close if len(max(close, key=len)) + len(notes) <= room else bare
            return [*drawn(tight, width), *notes][:room]
        return [*([Line("")] if room > tall + (1 + len(notes) if notes else 0) else []), *drawn(columns, width), *([Line(""), *notes] if notes else [])]

    return Opened(HELP, "a letter or an arrow also works while this is open", f"[Esc] {team.back(view)}", fill, tall + 2 + (len(said) + 1 if said else 0))


def _spread(blocks: list[list[tuple[str, str, str]]], beside: int, between: int = 1) -> list[list[tuple[str, str, str]]]:
    for most in range(max(map(len, blocks)), sum(map(len, blocks)) + len(blocks)):
        columns: list[list[tuple[str, str, str]]] = [[]]
        for block in blocks:
            if columns[-1] and len(columns[-1]) + between + len(block) > most:
                columns.append([])
            columns[-1] += [*[("", "", "")] * between, *block] if columns[-1] else block
        if len(columns) <= beside:
            return columns
    return [[entry for block in blocks for entry in block]]


class Goals:
    def __init__(self) -> None:
        self.open = False
        self.place = 0
        self.scroll = 0
        self.page = 1
        self.last = 0
        self.wanted = ""
        self.entered = False
        self.beside = True
        self.rows: tuple[goal_page.Row, ...] = ()
        self.failed = self.again = False
        self.found = goal_page.Found()

    @property
    def chosen(self) -> goal_page.Row | None:
        return self.rows[self.place] if self.place < len(self.rows) else None

    @property
    def scrolls(self) -> bool:
        return self.entered or self.beside

    def turn(self, project: str) -> None:
        self.open, self.scroll, self.wanted, self.entered = not self.open, 0, project, False

    def leave(self) -> bool:
        left, self.entered = self.entered, False
        self.scroll = 0 if left else self.scroll
        return left

    def asks_again(self) -> bool:
        asked, self.again = self.again, False
        return asked

    def press(self, key: str) -> bool:
        ways = {**dict.fromkeys(cockpit.UP, -1), **dict.fromkeys(cockpit.DOWN, 1), **dict.fromkeys(cockpit.HOME, -self.last), **dict.fromkeys(cockpit.END, self.last)}
        pages = {"k": -self.page, "j": self.page, cockpit.PAGE_UP: -self.page, cockpit.PAGE_DOWN: self.page}
        if key in LEFT_RIGHT:
            self._turn_to_place(1 if key in LEFT_RIGHT[2:] else -1)
        elif key in ("\r", "\n"):
            self.again, self.entered, self.scroll = self.failed, True, 0
        elif key in pages:
            self.move(pages[key])
        elif key in ways and self.entered:
            self.move(ways[key])
        elif key in ways:
            self._choose(self.place + ways[key] if key in (*cockpit.UP, *cockpit.DOWN) else 0 if key in cockpit.HOME else len(self.rows) - 1)
        else:
            return False
        return True

    def move(self, step: int) -> None:
        if self.scrolls:
            self.scroll = min(max(self.scroll + step, 0), self.last)
        else:
            self._choose(self.place + step)

    def _choose(self, place: int) -> None:
        self.place, self.scroll = min(max(place, 0), max(len(self.rows) - 1, 0)), 0

    def _turn_to_place(self, step: int) -> None:
        places = list(dict.fromkeys(row.place for row in self.rows))
        if places:
            wanted = places[(places.index(self.rows[self.place].place) + step) % len(places)]
            self._choose(next(at for at, row in enumerate(self.rows) if row.place == wanted))

    def opened(self, page: goal_page.Page, places: list[Place], view: View, now: float, reading: str) -> Opened:
        before = self.rows[self.place] if self.place < len(self.rows) else None
        self.rows, self.failed, self.found = page.rows, bool(page.found.why), page.found
        same = next((at for at, row in enumerate(self.rows) if before and row.goal and before.goal and row.goal.id == before.goal.id), None)
        same = next((at for at, row in enumerate(self.rows) if before and before.goal is None and row.place == before.place), None) if same is None else same
        self.place = next((at for at, row in enumerate(self.rows) if row.place == self.wanted), min(self.place, len(self.rows) - 1) if same is None else same)
        self.wanted = ""
        chosen = self.rows[self.place]
        work = next((place for place in places if place[0] == chosen.place), None)
        today = datetime.fromtimestamp(now).date()

        def detail(width: int) -> list[Line]:
            shown = work if work and not chosen.is_past and not chosen.depth else None
            taken = _taken(page, chosen, places, view, now, width, reading, shown)
            told = goal_page.detail(page, chosen, width, self.entered, today, taken)
            return [*told, *([Line(""), *_tasks(shown, view, now, width, reading)] if shown else [])]

        def fill(width: int, room: int) -> list[Line]:
            self.beside = width >= BESIDE
            listed = 0 if self.entered else min(max(width * 45 // 100, LEAST_LIST), MOST_LIST) if self.beside else width - 1
            left, seen = goal_page.listed(page, self.place, listed, room - 1, today) if listed else ([], "")
            if listed and not self.beside:
                self.page = max(room - 3, 1)
                return [laid(width, [(width - len(seen) - 1, seen, GREY)]) if seen else Line(""), *left]
            at = listed + 3 if listed else 2
            lines = detail(width - at - 2)
            self.page = max(room - 2, 1)
            self.last = max(len(lines) - room + 1, 0)
            self.scroll = min(self.scroll, self.last)
            shown = lines[self.scroll : self.scroll + room - 1]
            told = f"lines {self.scroll + 1} to {self.scroll + len(shown)} of {len(lines)}" if self.last else ""
            out = [laid(width, [*([(listed - len(seen) - 1, seen, GREY)] if seen else []), *([(at - 2, BORDER, GREY)] if listed else []), *([(width - len(told) - 1, told, GREY)] if told else [])])]
            for place in range(room - 1):
                pieces: list[Piece] = [(0, left[place], "")] if place < len(left) else []
                pieces += [(at - 2, BORDER, GREY)] if listed else []
                pieces += [(at, shown[place], "")] if place < len(shown) else []
                out.append(laid(width, pieces))
            return out

        named = f"{visible(chosen.place)}: {visible(chosen.goal.now.title)}" if chosen.goal else visible(chosen.place)
        back = "list of goals" if self.entered else team.back(view)
        return Opened(TITLE, named, f"[Esc] {back}", fill, 999, least=LEAST_ROWS)


def without_goals(told: str, back: str) -> Opened:
    return Opened(TITLE, "", f"[Esc] {back}", lambda width, room: [Line(""), Line(f"  {clip(told, width - 3)}")], 4)


def _taken(page: goal_page.Page, chosen: goal_page.Row, places: list[Place], view: View, now: float, width: int, reading: str, below: Place | None) -> list[Line]:
    if chosen.goal is None or chosen.is_past or not page.progress.is_read or not (records := page.tasks_of(chosen.goal)):
        return []
    if reading:
        return [Line(line.text.strip()) for line in team.wrapped(reading, width, 3)]
    rows = _rows_of(view)
    found = [entry for *_, held, _ in places for entry in held or () if str(entry["id"]) in records]
    kept = [entry for entry in found if view.failed or held_by(entry) in rows]
    others = [entry for entry in below[2] or () if view.failed or held_by(entry) in rows] if below else []
    count, homes = page.count(chosen.goal), {"", chosen.goal.now.project} | {record.rpartition("-")[0] for record in records}
    unread = [visible(name) for name, _, held, _ in places if held is None and (not chosen.goal.now.project or name in homes)]
    whose = f"of {', '.join(unread)}" if unread else "below this goal" if count and not count.is_read else ""
    gap = _heading(f"The tasks {whose} could not be read, so a session can be missing here.", width) if whose else []
    none = f"No task of this goal is taken by a running session. {len(others)} other {'task is' if len(others) == 1 else 'tasks are'} taken, see below" if others else "No running session has taken a task of this goal"
    if not kept:
        return gap or _heading(none, width)
    return [*_heading(f"Taken by a session, for this goal  {len(kept)}", width), *_by_session(kept, rows, _longest(kept, width), now, width), *gap]


def _rows_of(view: View) -> dict[str, Row]:
    return {key: row for row in [*view.beyond, *view.hidden, *view.rows] for key in (row.name, row.session.id) if key}


def _longest(entries: Sequence[dict], width: int) -> int:
    return min(max((width_of(str(entry["id"])) for entry in entries), default=0), max(width // 3, 12))


def _by_session(entries: Sequence[dict], rows: dict[str, Row], longest: int, now: float, width: int) -> list[Line]:
    lines: list[Line] = []
    holders: dict[tuple[bool, str, int], tuple[Row | None, list[dict]]] = {}
    for entry in entries:
        holder = held_by(entry)
        row = rows.get(holder)
        name = team.called(row) if row else holder[:8] if SESSION_ID.fullmatch(holder) else holder
        holders.setdefault((row is None, name, row.number if row else 0), (row, []))[1].append(entry)
    for (_, name, _), (row, taken) in sorted(holders.items(), key=lambda one: one[0]):
        sign, state, colour = state_of(row) if row else STATES[Group.STOPPED]
        colour = NEED if row and row.waits else colour
        lines.append(laid(width, [(0, sign, colour), (2, visible(name), BOLD), (4 + width_of(visible(name)), f"{state} {team.since(row, now)}" if row else "not known", GREY)]))
        lines += [_task(entry, longest, width) for entry in taken]
    return lines


def _tasks(place: Place, view: View, now: float, width: int, reading: str) -> list[Line]:
    name, _, held, ready = place
    rows = _rows_of(view)
    lines = [laid(width, [(0, "Tasks of ", GREY), (9, visible(name), BOLD)])]
    if reading or held is None:
        return [*lines, *(Line(line.text.strip()) for line in team.wrapped(reading or NOT_READ, width, 3))]
    longest = _longest([*held, *ready], width)
    left = [] if view.failed else [entry for entry in held if held_by(entry) not in rows]
    kept = [entry for entry in held if entry not in left]
    lines += _heading(f"Taken by a session  {len(kept)}" if kept else "No running session has taken a task of the tracker", width)
    lines += _by_session(kept, rows, longest, now, width)
    if left:
        lines += [Line(""), *_heading(f"Left behind, the session that took it has ended  {len(left)}", width), *(_task(entry, longest, width, held_by(entry)) for entry in left)]
    if ready:
        lines += [Line(""), *_heading(f"Can start, nobody has taken it  {len(ready)}", width), *(_task(entry, longest, width) for entry in ready)]
    return lines


def _heading(text: str, width: int) -> list[Line]:
    return [Line(text, GREY)] if width_of(text) <= width else [Line(line.text.strip(), GREY) for line in team.wrapped(text, width, 3)]


def _task(entry: dict, longest: int, width: int, gone: str = "") -> Line:
    title = visible(str(entry.get("title") or ""))
    left = [(6 + longest + width_of(title), f"left by {visible(gone)}", GREY)] if gone and not SESSION_ID.fullmatch(gone) else []
    return laid(width, [(2, cockpit.middle(visible(str(entry["id"])), longest), GREY), (4 + longest, title, ""), *left])
