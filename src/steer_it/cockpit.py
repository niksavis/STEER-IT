import re
import textwrap
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace

from steer_it.cells import coloured, plain, width_of
from steer_it.claude import BUSY
from steer_it.needs import age, visible
from steer_it.opening import Way, why_not
from steer_it.session import Group, Kind, Session

WIDE = 60
WITH_TOOL = 80
WITH_RECORD = 100
WITH_DETAIL = 14
PROMPT_LINES = 8
PROMPT_INDENT = 9
TEXT_LINES = 3
DETAIL_AT_LEAST = 7
GAP = 2
GOAL_LINES = 2
KEY_LINES = 6
TEXT_AT_LEAST = 8
NUMBER_WITHIN = 5.0
UP = ("\x1b[A", "\x1bOA")
DOWN = ("\x1b[B", "\x1bOB")
PAGE_UP, PAGE_DOWN = "\x1b[5~", "\x1b[6~"
FULL_TEXT = " … (full text: steer prompts --json)"
BADGE = "» STEER-IT!"
CUT_TEXT = " … (cut)"
KEY = re.compile(r"\[[^\]\s]{1,8}\]")
NEXT_WAIT = "\x1b[17~"
PRESSED = {"F6": NEXT_WAIT, "Enter": "\r", "PgUp": PAGE_UP, "PgDn": PAGE_DOWN, "Del": "\x1b[3~"}
TOKEN = re.compile(r"\x1b[\[O][0-9;?<]*[ -/]*[@-~]|\x1b|.", re.DOTALL)
BOLD, GREY = "1", "38;5;244"
SELECTED = "38;5;223;48;5;18"
NEEDS_YOU = "1;38;5;231;48;5;160"
NEEDS_LINE, SELECTED_LINE = "38;5;203", "1;38;5;221"
GREEN, IDLE_GREY = "38;5;114", "38;5;248"
TOOL_COLOURS = {"claude": "38;5;173", "copilot": "38;5;141"}
SESSION_NAME = f"{BOLD};38;5;117"
OWN_TEXT = "39"
PROJECT_NAME = f"{BOLD};{OWN_TEXT}"
SELECTED_COLOURS = {SESSION_NAME: SELECTED_LINE, GREY: "38;5;250", IDLE_GREY: "38;5;252", "38;5;30": "38;5;80"}
UNDERLINED = "4"
THIN, HEAVY = "─", "━"
TIMELINE = "LIVE"
STATE_WIDTH, TOOL_WIDTH, SINCE_WIDTH, NUMBER_WIDTH = 8, 7, 5, 2
BAR = "│"
SELECTED_BAR = "▌"
FRAME_ROWS = 4
FRAME_COLUMNS = 20
CORNERS = ("┌", "┐", "└", "┘")
OTHER = "other"
STATES = {
    Group.WAITING: ("!", "WAITS", NEEDS_YOU),
    Group.UNKNOWN: ("?", "works?", "38;5;30"),
    Group.WORKING: ("●", "works", GREEN),
    Group.IDLE: ("○", "idle", IDLE_GREY),
    Group.STOPPED: ("×", "ended", GREY),
}
BUSIEST = (Group.WORKING, Group.UNKNOWN, Group.IDLE, Group.WAITING, Group.STOPPED)
ASKS = ("!", "ASKS", NEEDS_YOU)
COUNTED = {Group.UNKNOWN: "work or wait", Group.WORKING: "work", Group.IDLE: "idle", Group.STOPPED: "ended"}

KINDS = {Kind.WINDOW: ("▣", "window"), Kind.BACKGROUND: ("◌", "background"), Kind.STARTED: ("↳", "sub"), Kind.UNKNOWN: ("┆", "unknown")}

Key = tuple[str, str, str, int]
Bar = list[tuple[str, str]]
Spans = dict[str, tuple[int, int]]


@dataclass(frozen=True)
class Line:
    text: str
    style: str = ""
    marks: tuple[tuple[int, int, str], ...] = ()
    row: int = 0
    title: str = ""
    keys: tuple[tuple[int, int, str], ...] = ()
    raw: str = ""


@dataclass(frozen=True)
class Cells:
    marker: str
    kind: str
    number: str
    state: str
    name: str
    tool: str
    record: str
    text: str
    since: str


@dataclass(frozen=True)
class Sizes:
    number: int
    name: int
    record: int
    text: int


@dataclass(frozen=True)
class Row:
    key: Key
    number: int
    session: Session
    project: str
    told: dict
    prompts: list[dict]

    @property
    def name(self) -> str:
        if not self.session.name and self.session.kind is Kind.STARTED and self.session.tool == "codex":
            return f"helper {self.number}"
        return visible(self.session.name)

    @property
    def idle_helper(self) -> bool:
        return (
            self.session.tool == "codex" and self.session.kind is Kind.STARTED
            and self.session.group is Group.IDLE and not self.waits
            and not self.session.asked and not self.prompts
        )

    @property
    def waits(self) -> bool:
        return waits(self.session, self.told)

    @property
    def since(self) -> float | None:
        return _since(self.session, self.told)

    @property
    def state(self) -> tuple[str, str, str]:
        return ASKS if self.waits and self.session.group is not Group.WAITING else STATES[self.session.group]


def waits(session: Session, told: dict) -> bool:
    return session.group is Group.WAITING or (session.group is Group.IDLE and bool(told.get("question")))


def _since(session: Session, told: dict) -> float | None:
    asked = told.get("asked_at") if session.group is Group.IDLE and waits(session, told) else None
    return asked if asked is not None else session.since


@dataclass
class Screen:
    lines: list[Line]
    shown: list[str] = field(default_factory=list)
    framed: bool = False


def tokens(text: str) -> list[str]:
    return TOKEN.findall(text)


def identities(sessions: list[Session]) -> list[Key]:
    seen: dict[tuple[str, str, str], int] = {}
    keys = []
    for session in sessions:
        name = (session.tool, session.id or session.name, "" if session.id else str(session.pid or session.place))
        seen[name] = seen.get(name, 0) + 1
        keys.append((*name, seen[name]))
    return keys


type Fill = Callable[[int, int, float], list[Line]]
type Glimpse = Callable[[Session, int, int], list[str] | None]


class View:
    def __init__(self) -> None:
        self.numbers: dict[Key, int] = {}
        self.rows: list[Row] = []
        self.folded: list[Session] = []
        self.goals: dict[str, str] = {}
        self.chosen: Key | None = None
        self.wanted: Key | None = None
        self.place = 0
        self.ended = False
        self.helpers = False
        self.history = False
        self.past = False
        self.ended_lanes = 0
        self.timeline_shown = True
        self.hidden: list[Row] = []
        self.way_of: Callable[[Session], Way | None] = lambda session: None
        self.tabs = False
        self.tab_of: Callable[[Session], int | None] = lambda session: None
        self.outside: Callable[[Session], bool] = lambda session: False
        self.typed = ""
        self.typed_at = 0.0
        self.widest_name = 0
        self.widest_record = 0
        self.widest_label = 0
        self.up = 0
        self.down = 0

    def update(
        self,
        sessions: list[Session],
        keys: list[Key],
        project_of: Callable[[Session], str],
        about: Callable[[Session], dict],
        prompts_of: Callable[[Session], list[dict]],
        goals: dict[str, str] | None = None,
        first: str = "",
    ) -> None:
        self.goals = goals or {}
        every = [(key, session, project_of(session) or OTHER, about(session)) for key, session in zip(keys, sessions, strict=True)]
        order = list(Group)

        def rank(entry: tuple[Key, Session, str, dict]) -> tuple:
            key, session, project, told = entry
            since = _since(session, told)
            newest = -(since or 0)
            if waits(session, told):
                return (0, float("inf") if since is None else since)
            if session.group is Group.STOPPED:
                return (2, newest)
            return (1, project != first, project == OTHER, project, self.numbers.get(key, len(self.numbers) + 1), order.index(session.group), newest)

        every.sort(key=rank)
        ended = [session for _, session, _, _ in every if session.group is Group.STOPPED]
        listed = [entry for entry in every if self.ended or entry[1].group is not Group.STOPPED or entry[0] == self.wanted]
        self.folded = [] if self.ended else [session for session in ended if not any(session is entry[1] for entry in listed)]
        self.rows = []
        self.hidden = []
        for key, session, project, told in listed:
            number = self.numbers.setdefault(key, len(self.numbers) + 1)
            row = Row(key, number, session, project, told, prompts_of(session))
            if row.idle_helper and not self.helpers:
                self.hidden.append(row)
            else:
                self.rows.append(row)
        self._settle()

    def _settle(self) -> None:
        places = {row.key: place for place, row in enumerate(self.rows)}
        if self.wanted in places:
            self.chosen = self.wanted
        elif self.wanted is None and self.rows:
            self.chosen = self.wanted = self.rows[0].key
        else:
            self.chosen = None
        if self.chosen:
            self.place = places[self.chosen]

    def choose(self, number: int) -> bool:
        found = next((row.key for row in self.rows if row.number == number), None)
        if found:
            self.typed, self.wanted = "", found
            self._settle()
        return bool(found)

    def selected(self) -> Row | None:
        return next((row for row in self.rows if row.key == self.chosen), None)

    def near(self) -> Row | None:
        return self.selected() or (self.rows[min(self.place, len(self.rows) - 1)] if self.rows else None)

    def next_wait(self) -> Row | None:
        return self.wait_besides(self.chosen)

    def wait_besides(self, seen: Key | None) -> Row | None:
        return next((row for row in self.rows if row.waits and row.key != seen), None)

    def longer(self, now: float) -> list[int]:
        if not self.typed or not 0 <= now - self.typed_at <= NUMBER_WITHIN:
            return []
        return [row.number for row in self.rows if str(row.number) != self.typed and str(row.number).startswith(self.typed)]

    def call(self) -> str:
        chosen = self.selected()
        return next((str(prompt["id"]) for prompt in chosen.prompts if prompt.get("answer")), "") if chosen else ""

    def bar(self, timeline: bool | None = None) -> Bar:
        chosen = self.selected()
        keys = [("y", "approval page")] if self.call() else []
        way = self.way_of(chosen.session) if chosen else None
        keys += ([("Tab", "type here"), ("Enter", "show"), ("F12", "back")] if way.hosted else [("Enter", "open session")]) if way else []
        keys += [("↑↓", "select")] if len(self.rows) > 1 else []
        long = next((str(row.number) for row in self.rows if row.number > 9), "")
        keys += [("F6", "next waiting")] if self.next_wait() else []
        if len(self.rows) > 1 and not self.tabs:
            keys += [("number", f"go to row ({long}: {', then '.join(long)})" if long else "go to row")]
        if self.hidden:
            count = len(self.hidden)
            keys.append(("h", f"show {count} idle helper{'s' if count != 1 else ''}"))
        elif self.helpers:
            keys.append(("h", "hide idle helpers"))
        if after := self._after_l(timeline):
            keys.append(("l", after[0]))
        keys += [("PgUp", "page")] if self.up else []
        keys += [("PgDn", "page")] if self.down else []
        keys += [("e", "hide ended" if self.ended else "show ended")] if self._foldable() else []
        return keys

    def bars(self) -> list[Bar]:
        return [self.bar(shown) for shown in (True, False)]

    def pictured(self) -> bool:
        chosen = self.selected()
        return self.tabs and chosen is not None and (self.tab_of(chosen.session) is not None or self.outside(chosen.session))

    def _after_l(self, timeline: bool | None = None) -> tuple[str, bool, bool] | None:
        timeline = self.timeline_shown if timeline is None else timeline
        hosted = self.pictured()
        if hosted and not self.history:
            return "timeline", True, False
        if timeline and self.ended_lanes and not self.past:
            return "ended in timeline", self.history, True
        if hosted:
            return "preview", False, False
        if timeline and self.ended_lanes:
            return "hide ended in timeline", self.history, False
        return None

    def _foldable(self) -> bool:
        return bool(self.folded) or any(row.session.group is Group.STOPPED and row.key != self.chosen for row in self.rows)

    def press(self, key: str, now: float) -> None:
        if key not in set("0123456789"):
            self.typed = ""
        if key in UP or key in DOWN:
            if self.rows:
                step = -1 if key in UP else 1 if self.chosen else 0
                self.place = min(max(self.place + step, 0), len(self.rows) - 1)
                self.chosen = self.wanted = self.rows[self.place].key
        elif key in (PAGE_UP, PAGE_DOWN):
            self.choose(self.up if key == PAGE_UP else self.down)
        elif key == "h" and (self.hidden or self.helpers):
            self.helpers = not self.helpers
        elif key == "l" and (after := self._after_l()):
            _, self.history, self.past = after
        elif key in ("w", NEXT_WAIT) and (waiting := self.next_wait()):
            self.choose(waiting.number)
        elif key == "e" and self._foldable():
            self.ended = not self.ended
        elif key in set("0123456789") and not self.tabs:
            self._type(key, now)

    def _type(self, digit: str, now: float) -> None:
        typed = self.typed + digit if now - self.typed_at <= NUMBER_WITHIN else digit
        found = {str(row.number): row.key for row in self.rows}
        self.typed = typed if any(number.startswith(typed) for number in found) else digit
        self.typed_at = now
        if self.typed in found:
            self.wanted = found[self.typed]
            self._settle()


def draw(view: View, notes: list[str], now: float, columns: int, rows: int, bottom: list[Line], fill: Fill | None = None, glimpse: Glimpse | None = None) -> Screen:
    title = _title(view, now, columns)
    bottom = bottom[: max(rows - 2, 0)]
    with_detail = rows >= WITH_DETAIL
    near = view.near()
    body = _body(view, notes, now, columns, with_detail, False)
    if not with_detail:
        view.timeline_shown = False
        listed, (view.up, view.down) = _window(body, rows - 1 - len(bottom), near, columns)
        return _screen([title, *listed, *bottom], rows, _shown_rows(view, listed, columns, False))
    rule = Line(THIN * columns, GREY)
    room = rows - 3 - (len(bottom) + 1 if bottom else 0)
    selected = view.selected()
    hosted = view.pictured()
    reserve = 0
    if hosted and selected and not selected.prompts and room >= 12 and columns >= FRAME_COLUMNS:
        if view.history and fill:
            reserve = min(room - 8, max(10, room // 2))
        elif glimpse:
            reserve = min(room - 8, max(FRAME_ROWS, rows // 3))
    room -= reserve
    waiting = sum(row.waits for row in view.rows) + 2
    least = min(len(body), max(4, rows * 2 // 5, min(waiting, room - DETAIL_AT_LEAST)))
    if reserve:
        least = min(least, room - 3)
    typing = _typing(view, now, columns)
    below, shown = _below(view, now, columns, room - least, typing)
    cards = _body(view, notes, now, columns, True, True)
    carded = len(cards) + max(len(below), DETAIL_AT_LEAST) <= room
    if carded:
        body = cards
        below, shown = _below(view, now, columns, room - len(cards), typing)
    listed, (view.up, view.down) = _window(body, room - len(below), near, columns)
    spare = room - len(listed) - len(below)
    gap = [rule, Line("")] if below and spare >= GAP else []
    if gap and spare > GAP:
        below = [below[0], Line(""), *below[1:]]
    alert = rule
    if (first := view.next_wait()) and not any(line.row == first.number for line in listed):
        name = middle(first.name or first.session.tool, max(8, columns // 4))
        text = clip(f" [F6] {name}  {_doing(first) or 'needs you'}", columns)
        alert = Line(text, NEEDS_LINE, ((1, 5, BOLD),), keys=((1, 5, NEXT_WAIT),)) if columns >= 6 else rule
    above = [title, alert, _heads(view, columns, carded), *listed, *gap, *below]
    end = [rule, *bottom] if bottom else []
    free = max(rows - len(above) - len(end), 0)
    space = min(5, max(0, free - FRAME_ROWS)) if hosted and not view.history else free
    filled = fill(space, columns, now)[:space] if fill else []
    view.timeline_shown = any(line.title == TIMELINE for line in filled)
    room = free - len(filled)
    framed = _framed(view.selected(), glimpse, columns, room) if glimpse and not view.history else []
    above += framed + [Line("")] * (room - len(framed)) + filled
    return replace(_screen([*above, *end], rows, shown + _shown_rows(view, listed, columns, carded)), framed=bool(framed))


def _framed(row: Row | None, glimpse: Glimpse, columns: int, room: int) -> list[Line]:
    if row is None or room < FRAME_ROWS or columns < FRAME_COLUMNS:
        return []
    captured = glimpse(row.session, columns - 2, room - 2)
    if captured is None:
        return []
    symbol, state, colour = row.state
    title = clip(f" {row.name or row.session.tool} · {symbol} {state} ", columns - 4)
    top = Line(f"{CORNERS[0]}{THIN}{title}{THIN * (columns - 3 - width_of(title))}{CORNERS[1]}", GREY, ((2, 2 + len(title), colour),))
    inside = [Line(f"{BAR}{fit(plain(line), columns - 2)}{BAR}", GREY, raw=line) for line in captured[: room - 2]]
    inside += [Line(f"{BAR}{' ' * (columns - 2)}{BAR}", GREY)] * (room - 2 - len(inside))
    return [top, *inside, Line(f"{CORNERS[2]}{THIN * (columns - 2)}{CORNERS[3]}", GREY)]


def _below(view: View, now: float, columns: int, room: int, typing: list[Line]) -> tuple[list[Line], list[str]]:
    chosen = view.selected()
    if chosen:
        return _detail(chosen, _label(view, chosen), view.way_of(chosen.session), view.goals, now, columns, room, typing)
    return _none(view, columns, typing)[: max(room, 0)], []


def _screen(lines: list[Line], rows: int, shown: list[str]) -> Screen:
    return Screen(lines[:rows], list(dict.fromkeys(shown)))


def _title(view: View, now: float, columns: int) -> Line:
    waiting = sum(row.waits for row in view.rows)
    sessions = [row.session for row in view.rows if not row.waits] + view.folded
    wait = f"{waiting} {'WAITS' if waiting == 1 else 'WAIT'} FOR YOU"
    text = f" ! {wait}" if waiting else f" {wait}"
    marks = [(0, len(text), STATES[Group.WAITING][2] if waiting else BOLD)]
    clock = time.strftime("%H:%M", time.localtime(now))
    plain, branded = f"{clock} ", f"{BADGE}  {clock} "
    for group, word in COUNTED.items():
        if count := sum(session.group is group for session in sessions):
            part = f"{STATES[group][0]} {count} {word}"
            if len(text) + 3 + len(part) + 1 + len(plain) <= columns:
                marks.append((len(text) + 3, len(text) + 3 + len(part), STATES[group][2]))
                text += f"   {part}"
    right = branded if columns >= WIDE and len(text) + 1 + len(branded) <= columns else plain
    if len(text) + 1 + len(right) <= columns:
        text = text.ljust(columns - len(right)) + right
        if right == branded:
            marks.append((columns - len(right), columns - len(right) + len(BADGE), SELECTED_LINE))
    return Line(clip(text, columns), "", tuple(marks))


def _sizes(view: View, columns: int) -> Sizes:
    view.widest_name = max([view.widest_name, *(len(row.name) for row in view.rows)])
    view.widest_record = max([view.widest_record, *(len(_record(row)) for row in view.rows)])
    view.widest_label = max([view.widest_label, *(len(_label(view, row)) for row in view.rows)])
    number = max(view.widest_label, NUMBER_WIDTH)
    name = max(min(view.widest_name, columns // 4 if columns >= WITH_TOOL else columns // 2 - 4), 1)
    record = min(max(view.widest_record, 1), 16) if columns >= WITH_RECORD else 0
    before_name = 3 + number + 1 + STATE_WIDTH + 2
    text = columns - before_name - name - (TOOL_WIDTH + 2 if columns >= WITH_TOOL else 0) - (max(record, 6) + 2 if record else 0) - 9
    return Sizes(number, max(name, 7), max(record, 6) if record else 0, text - max(7 - name, 0))


def _cells(view: View, columns: int, cells: Cells) -> tuple[str, Spans]:
    sizes = _sizes(view, columns)
    parts = [("marker", fit(cells.marker, 1)), ("kind", fit(cells.kind, 1)), ("", " "), ("number", fit(cells.number, sizes.number)), ("", " ")]
    parts += [("state", fit(cells.state, STATE_WIDTH)), ("", "  "), ("name", fit(middle(cells.name, sizes.name), sizes.name)), ("", "  ")]
    parts += [("tool", fit(cells.tool, TOOL_WIDTH)), ("", "  ")] if columns >= WITH_TOOL else []
    parts += [("record", fit(middle(cells.record, sizes.record), sizes.record)), ("", "  ")] if sizes.record else []
    parts += [("text", fit(cells.text if sizes.text >= TEXT_AT_LEAST else "", max(sizes.text, 0))), ("", " "), ("since", fit(cells.since, SINCE_WIDTH))]
    text, spans = "", {}
    for column, part in parts:
        if column:
            spans[column] = (len(text), len(text) + len(part))
        text += part
    return text, spans


def _head_cells(cards: bool) -> Cells:
    return Cells("", "", "#", "STATE", "SESSION", "TOOL", "RECORD", "KIND" if cards else "DOING NOW", "FOR")


def _heads(view: View, columns: int, cards: bool) -> Line:
    return Line(clip(_cells(view, columns, _head_cells(cards))[0], columns), GREY)


def _record(row: Row) -> str:
    return visible(str(row.told.get("task") or "-"))


def _doing(row: Row) -> str:
    if row.session.group is Group.WAITING and row.prompts:
        return visible(f"{row.prompts[0].get('tool')}: {row.prompts[0].get('command')}")
    reason = row.session.text if row.session.group is Group.WAITING else ""
    question = "; ".join(part for part in (reason, _question(row)) if part) if _question(row) else ""
    return visible(_now(row) or row.session.asked or question or row.session.text)


def _question(row: Row) -> str:
    question = row.told.get("question") if row.session.group in (Group.WAITING, Group.IDLE) else None
    return f"asks: {question}" if isinstance(question, str) and question else ""


def _now(row: Row) -> str:
    unknown = row.session.group in (Group.WORKING, Group.UNKNOWN) and row.session.text in ("", BUSY)
    now = row.told.get("now") if unknown else None
    return now if isinstance(now, str) else ""


def _row(view: View, row: Row, now: float, columns: int, cards: bool) -> Line:
    symbol, state, color = row.state
    chosen = row.key == view.chosen
    session = row.session
    shown = Cells("▶" if chosen else "", KINDS[session.kind][0], _label(view, row), f"{symbol} {state}", row.name or "-", session.tool, _record(row), _kind_word(row) if cards else _started_doing(row), age(row.since, now))
    text, spans = _cells(view, columns, shown)
    marks = [(spans["state"][0], spans["state"][0] + 2 + len(state), color), (*spans["name"], SESSION_NAME)]
    if "tool" in spans and (tool_colour := TOOL_COLOURS.get(session.tool)):
        marks.append((spans["tool"][0], spans["tool"][0] + len(session.tool), tool_colour))
    if "record" in spans:
        marks.append((*spans["record"], GREY))
    if chosen:
        marks = [(0, 1, SELECTED_LINE), *((start, end, SELECTED_COLOURS.get(style, style)) for start, end, style in marks)]
    return Line(clip(text, columns), SELECTED if chosen else "" if cards else UNDERLINED, tuple(marks), row.number)


def _kind_word(row: Row) -> str:
    word = KINDS[row.session.kind][1]
    return f"{word} of {visible(row.session.parent)}" if row.session.kind is Kind.STARTED and row.session.parent else word


def _started_doing(row: Row) -> str:
    doing = _doing(row)
    if row.session.kind is not Kind.STARTED or not row.session.parent:
        return doing
    told = f"started by {visible(row.session.parent)}"
    return f"{told}: {doing}" if doing else told


def _kind_told(session: Session) -> str:
    if session.kind is Kind.STARTED:
        return f"started by {visible(session.parent)}" if session.parent else "started by another session"
    return "kind unknown" if session.kind is Kind.UNKNOWN else f"{session.kind.value} session"


def _card_start(view: View, columns: int) -> tuple[str, int]:
    spans = _cells(view, columns, _head_cells(True))[1]
    state, name = spans["state"][0], spans["name"][0]
    return " " * state + BAR + " " * (name - state - 1 if columns >= WITH_TOOL else 1), state


def _label(view: View, row: Row) -> str:
    if not view.tabs:
        return str(row.number)
    tab = view.tab_of(row.session)
    return str(tab) if tab is not None else ""


def _card(view: View, row: Row, columns: int) -> Line:
    color = row.state[2]
    bar = NEEDS_LINE if color == NEEDS_YOU else color
    start, state = _card_start(view, columns)
    if row.key == view.chosen:
        marks = ((0, 1, SELECTED_LINE), (state, state + 1, SELECTED_COLOURS.get(bar, bar)))
        return Line(clip(SELECTED_BAR + start[1:] + _started_doing(row), columns), SELECTED, marks, row.number)
    return Line(clip(start + _started_doing(row), columns), "", ((state, state + 1, bar),), row.number)


def _body(view: View, notes: list[str], now: float, columns: int, headings: bool, cards: bool) -> list[Line]:
    lines: list[Line] = []
    last = None
    busiest: dict[Group | str, Group] = {}
    for row in view.rows:
        busiest[_part(row)] = min(busiest.get(_part(row), row.session.group), row.session.group, key=BUSIEST.index)
    for row in view.rows:
        group = _part(row)
        if headings and group != last:
            lines.append(_heading(group, columns, STATES[busiest[group]][2]))
        last = group
        lines.append(_row(view, row, now, columns, cards))
        if cards and (not view.tabs or _started_doing(row)):
            lines.append(_card(view, row, columns))
    if not view.rows:
        lines.append(Line(" Only idle helpers remain. Press h to show them." if view.hidden else " No session runs now."))
    if view.folded:
        names = ", ".join(visible(session.name) or "-" for session in view.folded)
        lines.append(_keyed(clip(f" × {len(view.folded)} ended  [e] show  {names}", columns), GREY))
    return lines + [Line(clip(f" {visible(note)}", columns), GREY) for note in notes]


def _part(row: Row) -> Group | str:
    return Group.WAITING if row.waits else Group.STOPPED if row.session.group is Group.STOPPED else row.project


def _heading(group: Group | str, columns: int, color: str) -> Line:
    if group is Group.WAITING:
        return heavy("! NEEDS YOU", columns, NEEDS_LINE, NEEDS_YOU)
    if group is Group.STOPPED:
        return heavy("× ENDED", columns, GREY, GREY)
    return heavy(visible(str(group)).upper(), columns, color, PROJECT_NAME)


def heavy(title: str, columns: int, line: str, style: str, more: str = "") -> Line:
    title = clip(title, max(columns - 6 - len(more), 1))
    text = f"{HEAVY * 2} {title} {more}"
    text = clip(text + HEAVY * (columns - width_of(text)), columns)
    end = 4 + len(title)
    counted = ((end, end + len(more), OWN_TEXT),) if more else ()
    return Line(text, line, ((2, end, style), *counted), 0, title)


def _typing(view: View, now: float, columns: int) -> list[Line]:
    longer = view.longer(now)
    if not longer:
        return []
    return [Line(clip(f" typed {view.typed}: type the next digit for row {longer[0]}", columns), BOLD)]


def _none(view: View, columns: int, typing: list[Line]) -> list[Line]:
    if not view.rows:
        return []
    if any(row.key == view.wanted for row in view.hidden):
        return [Line(clip(" The selected helper is idle. Press h to show it or use ↑ and ↓ to select another session.", columns), GREY)]
    told = "The session you selected is gone. Press ↑ or ↓ to select another one." if view.tabs else "The session you selected is gone. Press ↑ or ↓, or type a row number, to select another one."
    return [heavy("NO ROW SELECTED", columns, SELECTED_LINE, SELECTED_LINE), *typing, *told_lines(told, columns, 2)]


def _window(body: list[Line], room: int, chosen: Row | None, columns: int) -> tuple[list[Line], tuple[int, int]]:
    if room <= 0:
        return [], (0, 0)
    if len(body) <= room:
        return body, (0, 0)
    place = next((place for place, line in enumerate(body) if chosen and line.row == chosen.number), 0)
    if room < 3:
        return body[place : place + room], (_first_row(reversed(body[:place])), _first_row(body[place + room :]))
    top = 0 if place < room - 1 else min(place - room + 2, len(body) - room)
    shown = body[top : top + room]
    cut = top + room < len(body)
    last = top + room - 2
    up = _first_row(reversed(body[: top + 1])) if top else 0
    down = (_first_row(reversed(body[last + 1 : top + 2 * room - 4])) or _first_row(body[last + 1 :])) if cut else 0
    where = _where(body, shown[1 if top else 0 : room - 1 if cut else room])
    if top:
        title = "" if shown[1].title else next((line for line in reversed(body[: top + 1]) if line.title), "")
        hidden = body[: top + 1]
        told = "" if cut else where
        shown[0] = _continued(title, hidden, columns, told) if title else _more("↑", hidden, columns, "PgUp" if up else "", told)
    if cut:
        shown[-1] = _more("↓", body[top + room - 1 :], columns, "PgDn" if down else "", where)
    return shown, (up, down)


def _first_row(lines: Iterable[Line]) -> int:
    return next((line.row for line in lines if line.row), 0)


def _where(body: list[Line], seen: list[Line]) -> str:
    numbers = [line.row for line in body if line.row]
    shown = [line.row for line in seen if line.row]
    return f"rows {numbers.index(shown[0]) + 1}-{numbers.index(shown[-1]) + 1} of {len(numbers)}" if shown else ""


def _continued(title: Line, hidden: list[Line], columns: int, where: str) -> Line:
    return heavy(title.title, columns, title.style, title.marks[0][2], f"{_count('↑', hidden)}{'   ' + where if where else ''} ")


def _count(arrow: str, hidden: list[Line]) -> str:
    count = sum(line.row > 0 for line in hidden)
    return f"{arrow} {count} more" if count else f"{arrow} more"


def _more(arrow: str, hidden: list[Line], columns: int, key: str, where: str) -> Line:
    parts = [f"  {_count(arrow, hidden)}", f"[{key}] page" if key else "", where]
    line = _keyed(clip("   ".join(part for part in parts if part), columns), GREY)
    start = line.text.find(f"[{key}]") if key else -1
    keys = ((start, start + len(key) + 2, PRESSED[key]),) if start >= 0 and start + len(key) + 2 <= len(line.text) else ()
    return replace(line, keys=keys)


def _shown_rows(view: View, listed: list[Line], columns: int, cards: bool) -> list[str]:
    room = columns - width_of(_card_start(view, columns)[0]) if cards else _sizes(view, columns).text
    numbers = {line.row for line in listed}
    waiting = [row for row in view.rows if row.number in numbers and row.prompts and row.session.group is Group.WAITING]
    return [str(row.prompts[0].get("id")) for row in waiting if room - width_of(visible(f"{row.prompts[0].get('tool')}: ")) >= TEXT_AT_LEAST]


def _detail(row: Row, label: str, way: Way | None, goals: dict[str, str], now: float, columns: int, room: int, typing: list[Line]) -> tuple[list[Line], list[str]]:
    session = row.session
    symbol, state, color = row.state
    facts = [row.name or "no name", row.told.get("role"), session.tool, _kind_told(session), row.told.get("task"), row.project]
    head = f"SELECTED {label + '  ' if label else ''}" + " · ".join(visible(str(fact)) for fact in facts if fact)
    lines = [heavy(head, columns, SELECTED_LINE, SELECTED_LINE), *typing]
    since = age(row.since, now)
    when = f"{state}, started {since} ago" if session.group is Group.STOPPED else f"{state} for {since}"
    text = visible(_now(row) or session.text)
    if session.asked and not row.prompts:
        text = f"{text}: {visible(session.asked)}"
    elif (question := _question(row)) and not row.prompts:
        text = f"{visible(question)} ({text})" if text else visible(question)
    lines += [Line(part, color) for part in _wrapped(f"{symbol} {when}" + (f": {text}" if text else ""), columns, TEXT_LINES)]
    hint = f"[Enter] open in {way.where}; way back: {way.back}" if way else why_not(session)
    lines += told_lines(hint, columns, 2)
    shown = []
    if session.group is Group.WAITING and row.prompts:
        answer = row.prompts[0].get("answer")
        if answer:
            lines.append(Line(clip(f"   {visible(str(answer))}", columns), BOLD))
        free = max(room - len(lines), 0)
        fitting = row.prompts if len(row.prompts) * 2 <= free else row.prompts[: max(free - 1, 0) // 2]
        each = min(PROMPT_LINES, max(2, free // len(row.prompts)))
        for prompt in fitting:
            shown.append(str(prompt.get("id")))
            lines += [Line(part) for part in _prompt_lines(prompt, each, columns)]
        if len(fitting) < len(row.prompts):
            lines.append(Line(clip(f"   … {len(row.prompts) - len(fitting)} more (all: steer prompts --json)", columns), BOLD))
    if (goal := goals.get(row.project)) and (columns >= WITH_TOOL or not shown):
        lines += [Line(part) for part in _wrapped(visible(f"goal of {row.project}: {goal}"), columns, GOAL_LINES)]
    return lines[: max(room, 0)], shown


def wrap_width(text: str, columns: int) -> int:
    width = max(columns - 3, 10)
    if any(unicodedata.east_asian_width(character) in "WF" for character in text):
        width //= 2
    return width


def one_line(text: str, columns: int) -> bool:
    return len(_wrapped(text, columns, 2)) == 1


def _wrapped(text: str, columns: int, most: int) -> list[str]:
    width = wrap_width(text, columns)
    parts = textwrap.wrap(text, width) or [""]
    if len(parts) > most:
        parts = [*parts[: most - 1], clip(parts[most - 1], width - 2) + " …"]
    return [clip(f" {part}", columns) for part in parts]


def _prompt_lines(prompt: dict, each: int, columns: int) -> list[str]:
    width = max(columns - PROMPT_INDENT, 10)
    text = visible(str(prompt.get("command") or ""))
    if any(unicodedata.east_asian_width(character) in "WF" for character in text):
        width //= 2
    lines = [clip(f"   prompt {visible(str(prompt.get('id')))}  {visible(str(prompt.get('tool')))}", columns)]
    lines += [f"{'':{PROMPT_INDENT}}{part}" for part in textwrap.wrap(text, width) or [""]]
    if len(lines) > each:
        lines = lines[:each]
        told = FULL_TEXT if columns >= WITH_TOOL else CUT_TEXT
        lines[-1] = clip(lines[-1], max(columns - len(told), 1)).rstrip() + told
    return [clip(line, columns) for line in lines]


def key_lines(keys: Bar, columns: int, most: int) -> list[Line]:
    while True:
        lines, places = [""], [[]]
        for key, word in keys:
            part = f" [{key}] {word} "
            if lines[-1] and len(lines[-1]) + len(part) > columns:
                lines.append("")
                places.append([])
            if pressed := PRESSED.get(key, key if len(key) == 1 else ""):
                places[-1].append((len(lines[-1]) + 1, len(lines[-1]) + len(part) - 1, pressed))
            lines[-1] += part
        if len(lines) <= most or len(keys) < 2:
            return [replace(_keyed(clip(line.rstrip(), columns)), keys=tuple(place)) for line, place in zip(lines[:most], places)]
        keys = [*keys[:-2], keys[-1]]


def told_lines(text: str, columns: int, most: int) -> list[Line]:
    return [_keyed(line.replace("\xa0", " ")) for line in _wrapped(visible(text).replace("] ", "]\xa0"), columns, most)]


def _keyed(text: str, style: str = "") -> Line:
    return Line(text, style, tuple((found.start(), found.end(), BOLD) for found in KEY.finditer(text)))


def clip(text: str, room: int) -> str:
    text = text[: 4 * max(room, 0) + 4]
    if width_of(text) <= room:
        return text
    while text and width_of(text) > room - 1:
        text = text[:-1]
    return text + "…" if room > 0 else ""


def middle(text: str, room: int) -> str:
    if width_of(text) <= room or room < 3:
        return clip(text, room)
    tail_room = (room - 1) // 2
    head, tail = "", ""
    for character in text:
        if width_of(head + character) > room - 1 - tail_room:
            break
        head += character
    for character in reversed(text):
        if width_of(character + tail) > tail_room:
            break
        tail = character + tail
    return f"{head}…{tail}"


def fit(text: str, room: int) -> str:
    text = clip(text, room)
    return text + " " * (room - width_of(text))


def most_key_lines(rows: int) -> int:
    return max(1, min(KEY_LINES, rows // 3))


def painted(line: Line, columns: int, colour: bool = True) -> str:
    text = line.text + " " * (columns - width_of(line.text))
    if not colour:
        return text
    if line.raw:
        edge = f"\x1b[0;{line.style}m{BAR}\x1b[0m"
        return f"{edge}{line.raw}{' ' * (columns - 2 - width_of(plain(line.raw)))}{edge}"
    base = f"\x1b[0;{line.style}m" if line.style else "\x1b[0m"
    out, place = base, 0
    for start, end, style in line.marks:
        inner = f"{line.style};{style}" if line.style else style
        out += f"{text[place:start]}\x1b[0;{inner}m{text[start:end]}{base}"
        place = end
    return f"{out}{text[place:]}\x1b[0m"
