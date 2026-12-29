import contextlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from steer_it import bundle, cockpit, goal_propose, goal_yes, goals, needs, team
from steer_it.cockpit import BOLD, GREY, Bar, Line, clip, width_of
from steer_it.goal_page import NOT_READ, NOT_READ_AGAIN, READING, Found, Row, day_of, moment_of
from steer_it.goals import Event, Goal, History
from steer_it.needs import visible
from steer_it.scene import Opened
from steer_it.session import SourceError, ledger_write
from steer_it.start_panel import BACK_TAB, CARET, CLEAR, ENTER, ERASE, ERROR, ESCAPE, FOCUS, FOCUSED, LEFT, PLACEHOLDER, RIGHT, TAB, pasted_text

ADD, CHANGE, END, CHOOSE, DISCARD = "add", "change", "end", "choose", "discard"
KEYS = {"a": ADD, "c": CHANGE, "x": END}
CLOSE, YES, NO = "close", "yes", "no"
BELONGS, TITLE, TEXT, NEXT, TASKS, SINCE, STATE, VERSION, REASON = "Belongs to", "Title", "Goal", "Next milestone", "Named tasks", "Runs since", "It is", "Version", "Reason"
COCKPIT = goal_propose.COCKPIT
LABEL = 17
LEAST, ASKS_LEAST = 14, 4
MOST_TASKS = 1000
DELETE = cockpit.PRESSED["Del"]
SPLIT = re.compile(r"[,\s]+")
HINTS = {
    BELONGS: "Left and Right choose the workspace, a goal that gets a new part, or a project",
    TITLE: "A short name for the list",
    TEXT: "What is true when the goal is reached",
    NEXT: "The next step that you can check. It can stay empty",
    TASKS: "Task ids with a comma between them. Their closed tasks are counted. It can stay empty",
    SINCE: "The day it started, such as 2026-01-31",
    STATE: "Left and Right choose reached or stopped",
    VERSION: "Left and Right choose the version that stays",
    REASON: "Why, in one line. It stays in the list of changes",
}
ENDS = (("reached", goals.REACHES), ("stopped, without being reached", goals.STOPS))
QUESTIONS = {ADD: "Store this goal?", CHANGE: "Store this change?", END: "End this goal?", CHOOSE: "Keep this version?", DISCARD: "Discard it? You cannot get it back."}
TOLD = {ADD: f"the goal is added; {goal_yes.NOT_YET}", CHANGE: f"the goal is changed; {goal_yes.NOT_YET}", END: f"the goal has ended; {goal_yes.NOT_YET}", CHOOSE: f"the version is chosen; {goal_yes.NOT_YET}", DISCARD: "the change is discarded"}
WARNED = "Your text is not stored. Press Esc again to close and lose it"
MORE = ". Press ↓ to read on"
READ_FIRST = "Read the proposal to its last line first. Press ↓"
AGAIN = {YES: "Press y again when you have read it", NO: "Press n again when you have read it"}
REFUSED = "the proposal is refused; no goal is changed"
GONE = "this proposal does not fit any more, because the goal was changed after it"
ONLY_A_PERSON = "only a person sets a goal, so this does not work in a cockpit inside a coding agent"

type Place = tuple[str, str]


@dataclass
class Field:
    name: str
    text: str = ""
    longest: int = 0
    choices: tuple[tuple[str, object], ...] = ()
    chosen: int = 0
    at: int = field(init=False)

    def __post_init__(self) -> None:
        self.at = len(self.text)

    @property
    def value(self) -> object:
        return self.choices[self.chosen][1]

    @property
    def shown(self) -> str:
        return self.choices[self.chosen][0] if self.choices else self.text

    def put(self, text: str) -> str:
        if (over := len(self.text) + len(text) - self.longest) > 0:
            return f"{self.name}: at most {self.longest} characters fit, so {over} are too many. Nothing was added"
        self.text, self.at = self.text[: self.at] + text + self.text[self.at :], self.at + len(text)
        return ""

    def press(self, key: str) -> str:
        if self.choices:
            step = 1 if key in RIGHT else -1 if key in LEFT else 0
            self.chosen = (self.chosen + step) % len(self.choices)
        elif key in ERASE and self.at:
            self.text, self.at = self.text[: self.at - 1] + self.text[self.at :], self.at - 1
        elif key == DELETE:
            self.text = self.text[: self.at] + self.text[self.at + 1 :]
        elif key == CLEAR:
            self.text, self.at = "", 0
        elif key in LEFT + RIGHT:
            self.at = min(max(self.at + (1 if key in RIGHT else -1), 0), len(self.text))
        elif key in (*cockpit.HOME, *cockpit.END):
            self.at = 0 if key in cockpit.HOME else len(self.text)
        elif len(key) == 1 and key.isprintable():
            return self.put(key)
        return ""

    def rows(self, width: int) -> list[tuple[int, int]]:
        found, start = [], 0
        for part in self.shown.split("\n"):
            at, end = start, start + len(part)
            while (cut := _cut(self.shown, at, end, width)) < end:
                space = self.shown.rfind(" ", at, cut) + 1
                found.append((at, max(space, 0) if space > at else cut))
                at = found[-1][1]
            found.append((at, end))
            start = end + 1
        return found

    def row(self, width: int) -> int:
        return max(number for number, (start, _) in enumerate(self.rows(width)) if start <= self.at)

    def climb(self, step: int, width: int) -> bool:
        rows = self.rows(width)
        here = self.row(width)
        if self.choices or not 0 <= here + step < len(rows):
            return False
        start, end = rows[here + step]
        self.at = min(start + self.at - rows[here][0], end)
        return True


def _cut(text: str, at: int, end: int, width: int) -> int:
    used, cut = 0, at
    while cut < end and (used := used + width_of(text[cut])) <= width:
        cut += 1
    return max(cut, min(at + 1, end))


def keys(row: Row | None) -> Bar:
    adds = [("a", "add")]
    if row is None or row.goal is None:
        return adds
    if any(version.waits for version in row.goal.versions):
        return [*adds, ("x", "discard")]
    if row.goal.is_split:
        return [*adds, ("c", "choose a version")]
    return [*adds, ("c", "change"), *([("x", "end")] if row.goal.state == goals.RUNNING else [])]


def opened(key: str, found: Found, rows: Sequence[Row], row: Row | None, workspace: Path | None) -> "Form":
    if goal_yes.in_agent():
        raise SourceError(ONLY_A_PERSON)
    if workspace is None or (root := needs.tracked(workspace, below=False)) is None:
        raise SourceError("the task store of the workspace was not found, so no goal can be stored")
    kind, goal = KEYS[key], row.goal if row else None
    if kind == END and goal and any(version.waits for version in goal.versions):
        return _discards(root, goal)
    if found.why:
        raise SourceError(NOT_READ_AGAIN)
    if found.history is None:
        raise SourceError(f"{READING}. Try again in a moment")
    if kind == ADD:
        return _adds(root, workspace.name, found.history, rows, row)
    if goal is None:
        raise SourceError("no goal is set here. Press a to add one")
    if any(version.waits for version in goal.versions):
        raise SourceError("this goal is not stored yet. Wait for it, or press x to discard it")
    if goal.is_split:
        versions = tuple((f"{_when(version)}, {goals.STATES[version.action]}, {visible(version.title)}", version) for version in goal.versions)
        return Form(CHOOSE, root, found.history, [Field(VERSION, choices=versions), _reason()], goal)
    if kind == CHANGE:
        now = goal.now
        return Form(CHANGE, root, found.history, [*_written(now.title, now.text, now.next, ", ".join(now.records), now.since), _reason()], goal)
    if goal.state != goals.RUNNING:
        raise SourceError(f"this goal is {goal.state} already. Press c to change it, and it runs again")
    return Form(END, root, found.history, [Field(STATE, choices=ENDS), _reason()], goal)


def proposed(proposal: goal_propose.Proposal, history: History | None, workspace: Path | None, names: dict[str, str], scan: Callable[[], Callable[[str], str | None]] = bundle.secret_scan) -> "Form":
    if goal_yes.in_agent():
        raise SourceError(ONLY_A_PERSON)
    if history is None:
        raise SourceError(f"{READING}. Try again in a moment")
    if not goal_propose.stands(proposal, history):
        raise SourceError(GONE)
    asked = proposal.event
    kind = {goals.STARTS: ADD, goals.CHANGES: CHANGE}.get(asked.action, END)
    parent = history.find(asked.parent) if asked.parent else None
    where = f"the project {visible(asked.project)}" if asked.project else f"a part of {visible(parent.now.title)}" if parent else f"the workspace {visible(workspace.name) if workspace else ''}"
    form = Form(kind, Path(proposal.root), history, [Field(BELONGS, choices=((where, (asked.project, asked.parent)),))], history.find(asked.goal), scan=scan, proposal=proposal)
    ledger_write(form.root)
    looks = form.scan()
    for asker in proposal.askers(names.get(proposal.session, "")):
        form.event = proposal.stored(asker)
        try:
            goal_yes.fits([form.event], looks)
        except SourceError as error:
            form.said = form.blocked = f"This proposal cannot be stored. Press n to refuse it. The reason: {error}"
            continue
        form.said = form.blocked = ""
        break
    form.asks = True
    return form


def _written(title: str = "", text: str = "", following: str = "", tasks: str = "", since: str = "") -> list[Field]:
    longest = goals.LONGEST
    return [Field(TITLE, title, longest["title"]), Field(TEXT, text, longest["text"]), Field(NEXT, following, longest["next"]), Field(TASKS, tasks, MOST_TASKS), Field(SINCE, since or date.today().isoformat(), 10)]


def _reason() -> Field:
    return Field(REASON, "", goals.LONGEST["reason"])


def _adds(root: Path, name: str, history: History, rows: Sequence[Row], row: Row | None) -> "Form":
    whole = [one.goal for one in rows if one.goal and not one.depth and not one.is_project and not one.is_past]
    projects = dict.fromkeys(one.place for one in rows if one.is_project)
    places: list[tuple[str, object]] = [(f"the workspace {visible(name)}", ("", ""))]
    places += [(f"a part of {visible(goal.now.title)}", ("", goal.id)) for goal in whole]
    places += [(f"the project {visible(project)}", (project, "")) for project in projects]
    chosen = row.goal if row and row.goal and not row.is_project and not row.is_past else None
    near = (row.place, "") if row and row.is_project else ("", (chosen.now.parent or chosen.id) if chosen else "")
    at = next((number for number, (_, place) in enumerate(places) if place == near), 0)
    form = Form(ADD, root, history, [Field(BELONGS, choices=tuple(places), chosen=at), *_written()])
    form.focus = 1
    return form


def _discards(root: Path, goal: Goal) -> "Form":
    waits = {version.key for version in goal.versions if version.waits}
    kept = next((one for one in goal_yes.waiting(root) if any(event.key in waits for event in one.events)), None)
    if kept is None:
        raise SourceError("this change is stored by now, so it cannot be discarded")
    form = Form(DISCARD, root, History(), [], goal, kept)
    form.asks = True
    return form


@dataclass
class Form:
    kind: str
    root: Path
    history: History
    fields: list[Field]
    goal: Goal | None = None
    kept: goal_yes.Kept | None = None
    proposal: goal_propose.Proposal | None = None
    scan: Callable[[], Callable[[str], str | None]] = bundle.secret_scan
    focus: int = 0
    asks: bool = False
    is_shown: bool = False
    is_read: bool = False
    event: Event | None = None
    said: str = ""
    blocked: str = ""
    warned: bool = False
    width: int = 60
    page: int = 1
    scroll: int = 0
    last: int = 0
    before: list[str] = field(init=False)

    def __post_init__(self) -> None:
        self.before = [one.shown for one in self.fields]

    @property
    def has_no_form(self) -> bool:
        return self.kind == DISCARD or self.proposal is not None

    def sees(self, history: History | None) -> None:
        self.history = history if history is not None else self.history

    def back(self) -> None:
        self.asks = self.has_no_form and self.asks
        self.is_shown, self.scroll = False, 0

    def paste(self, text: str) -> None:
        if self.asks or self.fields[self.focus].choices:
            return
        self.warned = False
        now = self.fields[self.focus]
        self.said = now.put(text if now.name == TEXT else pasted_text(text))

    def press(self, key: str) -> str:
        if self.asks:
            return self._answered(key)
        if key == ESCAPE:
            if self.warned or [one.shown for one in self.fields] == self.before:
                return CLOSE
            self.warned, self.said = True, WARNED
            return ""
        self.warned, self.said = False, ""
        now = self.fields[self.focus]
        if key in ENTER:
            self._ask()
        elif key in (TAB, BACK_TAB):
            self._move(1 if key == TAB else -1)
        elif key in cockpit.UP + cockpit.DOWN:
            step = 1 if key in cockpit.DOWN else -1
            if not now.climb(step, self.width):
                self._move(step)
        else:
            self.said = now.press(key)
        return ""

    def _answered(self, key: str) -> str:
        steps = {**dict.fromkeys(cockpit.UP, -1), **dict.fromkeys(cockpit.DOWN, 1), cockpit.PAGE_UP: -self.page, cockpit.PAGE_DOWN: self.page}
        if key == "y" and self.blocked:
            self.said = self.blocked
            return ""
        if key == "y" and self.proposal is not None and not self.is_read:
            self.said = READ_FIRST
            return ""
        if key == "y":
            return YES
        if key == "n" and self.proposal is not None:
            return NO
        if key in (ESCAPE, "n"):
            if self.has_no_form:
                return CLOSE
            self.said = ""
            self.back()
        elif key in steps:
            self.scroll = min(max(self.scroll + steps[key], 0), self.last)
        return ""

    def _move(self, step: int) -> None:
        self.focus = (self.focus + step) % len(self.fields)

    def _of(self, name: str) -> Field:
        return next(one for one in self.fields if one.name == name)

    def _text(self, name: str) -> str:
        return self._of(name).text.strip()

    def _ask(self) -> None:
        missing = {TITLE: "Write a title", TEXT: "Write the goal", REASON: "Write why. The page keeps the reason"}
        for number, one in enumerate(self.fields):
            if one.name in missing and not one.text.strip():
                self.focus, self.said = number, missing[one.name]
                return
        try:
            self.event = self._made()
            self._stands(self.event)
            ledger_write(self.root)
            goal_yes.fits([self.event], self.scan())
        except (SourceError, OSError, ValueError) as error:
            self.said = f"{error}"
            return
        self.asks, self.is_shown, self.scroll = True, False, 0

    def _made(self) -> Event:
        if self.kind == CHOOSE and self.goal:
            return goals.settled(self.goal, self._version(), self._text(REASON), COCKPIT)
        if self.kind == END and self.goal:
            return goals.changed(self.goal, str(self._of(STATE).value), self._text(REASON), COCKPIT)
        said = {"title": self._text(TITLE), "text": self._text(TEXT), "next": self._text(NEXT), "records": tuple(dict.fromkeys(one for one in SPLIT.split(self._text(TASKS)) if one)), "since": self._day()}
        if self.goal:
            event = goals.changed(self.goal, goals.CHANGES, self._text(REASON), COCKPIT, **said)
            if not goals.differences(self.goal.now, event) and self.goal.state == goals.RUNNING:
                raise SourceError("Nothing is changed yet. Change the text first, or press Esc to close")
            return event
        project, parent = self._belongs()
        return goals.checked(Event(action=goals.STARTS, goal=goals.new_goal(), id=goals.new_yes(), project=project, parent=parent, by=COCKPIT, **said))

    def _version(self) -> Event:
        chosen = self._of(VERSION).value
        if not isinstance(chosen, Event):
            raise TypeError(VERSION)
        return chosen

    def _belongs(self) -> Place:
        project, parent = self._of(BELONGS).value if self.fields else ("", "")
        return str(project), str(parent)

    def _day(self) -> str:
        said = self._text(SINCE)
        try:
            day = date.fromisoformat(said)
        except ValueError:
            raise SourceError(f"{SINCE}: write a day such as 2026-01-31") from None
        if day > date.today():
            raise SourceError(f"{SINCE}: {said} has not come yet")
        return day.isoformat()

    def _stands(self, event: Event) -> None:
        if self.kind == ADD:
            goals.starts(self.history, event)
        elif self.goal:
            now = self.history.find(self.goal.id)
            known = {one.key for one in self.goal.events}
            waits = {event.key for kept in goal_yes.waiting(self.root) for event in kept.events if event.goal == self.goal.id}
            if now is None or {one.key for one in now.versions} != {one.key for one in self.goal.versions} or waits - known:
                raise SourceError("this goal was changed in the meantime. Close this form with Esc, read the new text and start again")

    def refuse(self) -> bool:
        try:
            if self.proposal is not None:
                goal_propose.refuse(self.proposal)
        except OSError as error:
            self.said = f"The proposal is not refused: {error.strerror or type(error).__name__}"
            return False
        return True

    def store(self) -> bool:
        try:
            if self.kept is not None:
                goal_yes.discard(self.root, self.kept)
            elif self.event is not None:
                self._stands(self.event)
                goal_yes.keep(self.root, [self.event])
        except (SourceError, OSError) as error:
            self.said = f"Nothing was stored: {error}" if self.kept is None else f"Nothing was discarded: {error}"
            return False
        if self.proposal is not None:
            with contextlib.suppress(OSError):
                goal_propose.drop(self.proposal)
        return True

    def bar(self) -> Bar:
        if self.proposal is not None:
            return [*([] if self.blocked else [("y", "yes, store it")]), ("n", "no, refuse it"), ("Esc", "answer later"), *([("↑↓", "read on")] if self.last else [])]
        if self.asks:
            return [("y", "yes, discard it" if self.kind == DISCARD else "yes, store it"), ("Esc", "no, keep it" if self.kind == DISCARD else "back to the form"), *([("↑↓", "read on")] if self.last else [])]
        chooses = [("←→", "choose")] if self.fields[self.focus].choices else []
        return [("Enter", "check and ask"), ("Tab", "next field"), *chooses, ("Shift+Tab", "field before"), ("Ctrl+U", "empty the field"), ("Esc", "close")]

    def opened(self) -> Opened:
        self.is_shown = False
        named = visible(self.goal.now.title) if self.goal else ""
        titles = {ADD: "New goal", CHANGE: "Change a goal", END: "End a goal", CHOOSE: "Choose a version", DISCARD: "Discard a change"}
        way_out = "[Esc] back to the form" if self.asks and self.kind != DISCARD else "[Esc] close, nothing is stored" if self.kind != DISCARD else "[Esc] close, nothing is lost"
        if self.proposal is not None:
            titles, way_out = {ADD: "Proposed goal", CHANGE: "Proposed change of a goal", END: "Proposed end of a goal"}, "[Esc] answer later"
        return Opened(titles[self.kind], named, way_out, self.fill, self._wants(), least=LEAST)

    def _wants(self) -> int:
        wide = self.width + LABEL
        return max(len(self._shown(wide)) + 5 if self.asks else sum(len(one.rows(self.width)) for one in self.fields) + 6, LEAST)

    def _shown(self, width: int) -> list[Line]:
        lines = self._told(width)
        while lines and not lines[-1].text:
            lines.pop()
        return lines

    def fill(self, width: int, room: int) -> list[Line]:
        return self._question(width, room) if self.asks else self._form(width, room)

    def _form(self, width: int, room: int) -> list[Line]:
        self.width = max(width - LABEL - 4, 8)
        now = self.fields[self.focus]
        counted = f". {len(now.text)} of {now.longest} characters" if now.longest > 10 else ""
        told = team.wrapped(self.said or f"{HINTS[now.name]}{counted}", width - 4, 3)
        said = [Line(f"  {line.text.strip()}", ERROR if self.said else PLACEHOLDER) for line in told]
        left = max(room - len(self.fields) - len(said) - 2, 0)
        tall = dict.fromkeys((one.name for one in self.fields), 1)
        for one in sorted(self.fields, key=lambda one: (one is not now, one.name != TEXT)):
            more = min(len(one.rows(self.width)) - 1, left) if one is now or one.name == TEXT else 0
            tall[one.name], left = tall[one.name] + more, left - more
        lines = [line for one in self.fields for line in self._field(one, tall[one.name])]
        lines += self._version_told(width, max(room - len(lines) - len(said) - 2, 0)) if self.kind == CHOOSE else []
        return [Line(""), *lines, Line(""), *said][:room] if room >= len(lines) + len(said) + 2 else [*lines[: max(room - len(said), 0)], *said][:room]

    def _version_told(self, width: int, room: int) -> list[Line]:
        version = self._version()
        return [Line(""), *(Line(f"  {line.text}", GREY) for line in _flowing(version.text, width - 4))][:room]

    def _field(self, one: Field, tall: int) -> list[Line]:
        is_now = one is self.fields[self.focus]
        rows, here = one.rows(self.width), one.row(self.width) if is_now and not one.choices else 0
        first = min(max(here - tall + 1, 0), max(len(rows) - tall, 0))
        lines = []
        for number, (start, end) in enumerate(rows[first : first + tall], first):
            label = f"{FOCUS if is_now else ' '} {one.name}".ljust(LABEL) if number == first else " " * LABEL
            text = visible(one.shown[start:end])
            if is_now and not one.choices and number == here:
                text = f"{visible(one.shown[start : one.at])}{CARET}{visible(one.shown[one.at : end])}"
            elif number == first + tall - 1 and number < len(rows) - 1:
                text = clip(f"{text.rstrip()} …", self.width)
            style = FOCUSED if is_now else PLACEHOLDER
            lines.append(Line(f"  {label}{text}", "", ((2, 2 + LABEL, style), *([(2 + LABEL, 2 + LABEL + len(text), BOLD)] if is_now else []))))
        return lines

    def _question(self, width: int, room: int) -> list[Line]:
        asked = [Line(f"  {line.text.strip()}", BOLD) for line in team.wrapped(QUESTIONS[self.kind], width - 4, 2)]
        said = [Line(f"  {line.text.strip()}", ERROR) for line in team.wrapped(self.said, width - 4, 3)] if self.said else []
        told = [Line(f"  {line.text}", line.style) for line in self._shown(width - 4)]
        left = max(room - len(asked) - len(said) - 2, 0)
        self.last, self.page = max(len(told) - left, 0), max(left - 1, 1)
        self.scroll = min(self.scroll, self.last)
        self.is_shown = room >= ASKS_LEAST and left > 0
        self.is_read = self.is_read or (self.is_shown and self.scroll >= self.last)
        more = f"  lines {self.scroll + 1} to {self.scroll + left} of {len(told)}{MORE if self.scroll < self.last else ""}" if self.last else ""
        return [Line(more, GREY), *told[self.scroll : self.scroll + left], Line(""), *said, *asked][:room]

    def _told(self, width: int) -> list[Line]:
        if self.kept is not None:
            many = f"{len(self.kept.events)} changes were confirmed with one yes, and all that are not in the task store yet are discarded:" if len(self.kept.events) > 1 else "This change is not in the task store yet:"
            return [*_flowing(many, width), *(line for event in self.kept.events for line in [Line(""), *_flowing(event.title, width, BOLD), *_flowing(event.text, width)])]
        event = self.event
        if event is None:
            return []
        if self.proposal is not None:
            called = _flowing(self.goal.now.title, width, BOLD) if self.kind == CHANGE and self.goal else [Line("")]
            return [*_flowing(f"{event.proposed_by[:1].upper()}{event.proposed_by[1:]} proposed this on {_when(replace(event, at=self.proposal.at))}.", width, GREY), *called, *self._told_of(event, width)]
        return self._told_of(event, width)

    def _told_of(self, event: Event, width: int) -> list[Line]:
        reason = [Line(""), *_flowing(f"{REASON}: {event.reason}", width)] if event.reason else []
        if self.kind == ADD:
            facts = [(NEXT, event.next), (TASKS, ", ".join(event.records)), (SINCE, event.since)]
            return [*_flowing(f"New goal. It belongs to: {self._of(BELONGS).shown}", width, GREY), *_flowing(event.title, width, BOLD), *_flowing(event.text, width), Line(""), *(line for name, text in facts if text for line in _flowing(f"{name}: {text}", width)), *reason]
        if self.kind == CHANGE and self.goal:
            state = [("State", self.goal.state, goals.RUNNING)] if self.goal.state != goals.RUNNING else []
            changes = [*state, *goals.differences(self.goal.now, event)]
            return [*(line for name, old, new in changes for line in [*_flowing(f"{name} before: {old or '-'}", width, GREY), *_flowing(f"{name} after: {new or '-'}", width), Line("")]), *reason[1:]]
        if self.kind == END and self.goal:
            parts = sum(one.state == goals.RUNNING for one in self.history.below(self.goal.id))
            many = "1 part of it still runs. The page goes on showing it, and you end it by itself." if parts == 1 else f"{parts} parts of it still run. The page goes on showing them, and you end each one by itself."
            stay = [Line(""), *_flowing(many, width)] if parts else []
            return [*_flowing(event.title, width, BOLD), *_flowing(f"State before: {goals.RUNNING}", width, GREY), *_flowing(f"State after: {goals.STATES[event.action]}", width), *reason, *stay, Line(""), *_flowing(event.text, width, GREY)]
        return [*_flowing("This version stays, and the other one can still be read in the list of changes:", width, GREY), *_flowing(event.title, width, BOLD), Line(f"State: {goals.STATES[event.action]}", GREY), *_flowing(event.text, width), *reason]


def _flowing(text: str, width: int, style: str = "") -> list[Line]:
    return [Line(line.text.strip(), style) for part in text.split("\n") for line in team.wrapped(visible(part), width, len(part) + 1) or [Line("")]]


def _when(event: Event) -> str:
    at = moment_of(event.at)
    return f"{day_of(at)} {at:%H:%M}" if at else NOT_READ
