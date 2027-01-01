import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from steer_it import bring_kept, cockpit, front_task, own_delivery, own_proof, person_answer, person_box, person_give, team
from steer_it.cockpit import BOLD, GREY, NEEDS_YOU, RUNS, SELECTED_LINE, Bar, Line, Row, View, clip, width_of
from steer_it.goal_form import Field
from steer_it.needs import age, visible
from steer_it.person_answer import CHOSEN, DONE, REMOVED, WORDS, Answer
from steer_it.person_box import ANSWER, DECIDE, DO, NO_SESSION, Task
from steer_it.scene import Opened, Piece, laid
from steer_it.session import TOOLS, Group, Session, SourceError
from steer_it.start_panel import CARET, ENTER, ESCAPE, PASTED, pasted_text

KEY = "f"
TITLE, SENT = "For you", "SENT"
CHOICES = ("1", "2", "3", "4")
PICK = "pick "
NOWHERE, LIST, PAGE, ABOVE = "nowhere", "list", "page", "above"
SEEN_FOR, HELD_FOR = 0.5, 1.0
NARROWEST = 21
MOST_SENT, SENT_FOR = 5, 24 * 60 * 60
BESIDE, LEAST_LIST, MOST_LIST = 100, 58, 72
MOST_NAME, KIND = 20, 8
LEAST_FRAME = (120, 40)
MOST_ROWS = 5
MOST_LINES = 200
LONGEST = 400
BOTTOM = 1 << 20
BORDER = "│"
QUOTE = f"{BORDER} "
HEADS = {DO: "asks you to do", ANSWER: "asks you", DECIDE: "asks you: decide"}
READ_FIRST = "Read the task to its end first. Press ↓"
AGAIN = "Press it again when you have read the task"
READ_AGAIN = "Read the task again first, with PgUp and PgDn"
TOO_NARROW = "Make the window wider, then answer"
CHANGED = "The session changed this task. Read it again, then answer"
NOT_HERE = "The keyboard is not in this window now. Click into it, then answer"
IS_SENT = "You answered this task already. [u] takes the answer back until it is with the session"
NOT_SENT = "This task has no answer that you can take back"
OPEN_AGAIN = "The task is open again. Its first answer does not count any more, unless the session still reports it"
STANDS_THERE = "A text stands in the input line of {name}. Clear it there first, or the session can get two answers. Press [u] once more to answer again all the same"
NOT_THERE_YET = "A text stands in the input line of {name}, so your answer may not be sent yet. Send it there or clear it first. Press [x] once more to say all the same that it arrived"
NOT_OUT = "Your second answer did not go out, because the session got the first one after all. It was: {answer}"
NOT_PROVEN = "The session read your answer at {at}. STEER-IT does not see if it works with it. Look into its tab. [x] says that the answer arrived, and [u] opens the task again."
YOUR_ANSWER, WAITS = "send", "waits"
IS_CLOSED = "The session closed this task, so it takes no answer"
NO_GOOD = "The session recommends no option. Press the number of your choice, or select it with ↑ ↓"
EXACTLY = "You decide on exactly this:"
GONE = "The session closed the task that you looked at"
NOT_YET = "Select a task first"
LOST = "This text was not sent, because its task is not open now. It goes away when you press Esc:"
NO_WORDS = "Type an answer first"
NOT_IN_LIST = "This session is not in the list now, so no tab opens"
NO_TABS = "This STEER-IT runs without tabs, so go to the session yourself"
HAS_HOOK = "The message hooks of STEER-IT run in this session and can tell it that your answer waits. Without such a notice, it reads your answer when it looks for it."
NO_HOOK = "STEER-IT does not see its message hooks in this session. Without them the session gets no notice, and reads your answer when it looks for it."
LOOKS = "This session reads your answer when it waits for it or looks for it. It gets no notice."
CLOSED_CLAUDE = "This session does not run now. When you open it again, it hears your answer by itself only with the message hooks of STEER-IT."
CLOSED = "This session does not run now. When you open it again with steer attach, its first message says that an answer waits."
UNSEEN = "STEER-IT does not see which session in its list asked this. That session reads your answer when it looks for it."
DONE_WAY = "Done closes this task for you at once, and STEER-IT types nothing into the session. Own words go to the session as your own message."
IS_DONE = "The task is closed for you, and you need to do nothing more. [u] opens it again until the session read it."
OWN_WAY = "STEER-IT sends this answer to the session as your own message, when the session rests and its input line is empty. When STEER-IT cannot prove that this is safe, the text stays in the input line, and this page tells you that you send it there."
TAKEN_BACK = "Your answer is taken back. The task is open again"
NO_TAB = "STEER-IT cannot prove which tab it is, so it opens none. Copy the text above into the session"
NO_TAB_TO_SEND = "STEER-IT cannot prove which tab it is, so it opens none. Go to the tab of the session yourself"
TO_COPY = "If your answer stays unread, copy this text into the session:"
NOBODY = "STEER-IT does not know which session asked this, so no session hears your answer by itself."

type Id = tuple[str, int]


@dataclass(frozen=True)
class Asker:
    name: str
    tool: str
    row: Row | None
    unseen: bool = False

    @property
    def has_ended(self) -> bool:
        return self.row.session.group is Group.STOPPED if self.row else not self.unseen


class Tasks:
    def __init__(self, refused: Callable[[], bool] = lambda: False, on_screen: Callable[[], bool] = lambda: True, has_tab: Callable[[Session], bool] = lambda session: False) -> None:
        self.open = self.entered = self.typing = self.beside = False
        self.lost: list[Field] = []
        self.changed = self.away = False
        self.follows = True
        self.told = ""
        self.scroll = self.last = 0
        self.page = 1
        self.chosen: Id | None = None
        self.asked: tuple[Task, ...] = ()
        self.unsent: tuple[Task, ...] = ()
        self.sent: tuple[Task, ...] = ()
        self.answers: dict[Id, Answer] = {}
        self.owners: dict[str, list[str]] = {}
        self.drafts: dict[Id, Field] = {}
        self._meant: dict[Id, str] = {}
        self._over: Id | None = None
        self.pressed_at: Callable[[], float] = time.monotonic
        self._refused, self._on_screen, self._has_tab = refused, on_screen, has_tab
        self._stamp: object = None
        self._shows = ""
        self._wide = NARROWEST
        self._enter_at = float("-inf")
        self._read_to: tuple[str, int, int] = ("", 0, 0)
        self._read_at: tuple[str, float] = ("", 0.0)
        self._marked: tuple[str, int] = ("", 0)
        self._warned: tuple[Id | None, float] = (None, 0.0)
        self.behind = False
        self.brings: own_delivery.Bringer | None = None
        self._sessions: dict[str, Session] = {}
        self._own: list[tuple[Task, Answer]] = []

    def refresh(self) -> None:
        if self.brings and self._own and self.brings.take_in(self._own):
            self._stamp = None
        if (stamp := person_box.stamp()) == self._stamp:
            return
        self._stamp = stamp
        found = person_box.every()
        self.owners = {name: person_box.conversations(name) for name in {task.key for task in found}}
        self.asked = tuple(sorted((task for task in found if task.is_open), key=lambda task: (not task.asks, task.at() or 0.0, task.key, task.number)))
        answered = [(task, answer) for task in found if not task.is_open and (answer := person_answer.of(task))]
        unsent = {_id(task) for task, answer in answered if _is_unsent(task, answer)}
        recent = sorted((one for one in answered if _id(one[0]) in unsent or not person_answer.is_read(one[0]) or person_answer.now() - one[1].at < SENT_FOR), key=lambda one: -one[1].at)
        self.answers = {_id(task): answer for task, answer in recent}
        self.unsent = tuple(task for task, _ in reversed(recent) if _id(task) in unsent)
        self.sent = tuple(task for task, _ in recent if _id(task) not in unsent)
        self._own = [(task, answer) for task, answer in recent if answer.own and not person_answer.is_read(task)]
        self._keep_drafts()
        self._keep_words()
        self._keep_chosen()

    @property
    def for_you(self) -> tuple[Task, ...]:
        return (*self.asked, *self.unsent)

    @property
    def rows(self) -> tuple[Task, ...]:
        kept = self.sent[:MOST_SENT]
        return (*self.for_you, *kept, *(task for task in self.sent[MOST_SENT:] if _id(task) == self.chosen))

    @property
    def task(self) -> Task | None:
        return next((task for task in self.rows if _id(task) == self.chosen), None)

    @property
    def _stands(self) -> str:
        return (PAGE if self.entered else LIST) if self.open else ABOVE if self.entered else NOWHERE

    @property
    def rescued(self) -> Field | None:
        return self.lost[0] if self.lost and not (self.entered or self.typing) else None

    @property
    def shows_task(self) -> bool:
        return self.entered or self.beside

    def marked(self, task: Task) -> int:
        digest, number = self._marked
        return number if digest == _digest(task) else task.recommended or 0

    @property
    def _can_mark(self) -> bool:
        task = self.task
        return self.entered and task is not None and task.is_open and bool(task.options) and self.last == 0

    def _mark(self, step: int) -> None:
        if task := self.task:
            self._marked, self.told = (_digest(task), min(max(self.marked(task) + step, 1), len(task.options))), ""

    def asker(self, task: Task, view: View) -> Asker:
        tool = task.key.partition("-")[0]
        same = [row for row in [*view.beyond, *view.hidden, *view.rows] if row.session.tool == tool]
        rows = {row.session.id: row for row in same if row.session.id}
        row = next((rows[one] for one in self.owners.get(task.key, []) if one in rows), None)
        unseen = row is None and (view.failed or not all(one.session.id for one in same))
        name = "earlier question" if task.key == NO_SESSION else team.called(row) if row else f"{TOOLS.get(tool, tool)}{'' if unseen else ' (closed)'}"
        return Asker(visible(name), tool, row, unseen)

    def given(self, view: View) -> tuple[cockpit.Given, ...]:
        askers = [(task, self.asker(task, view)) for task in self.asked]
        rows = {task.key: self.asker(task, view).row for task in self.unsent} | {task.key: asker.row for task, asker in askers}
        self._sessions = {key: row.session for key, row in rows.items() if row}
        return tuple(cockpit.Given(task, asker.row.key if asker.row else None, asker.name) for task, asker in askers)

    def typed(self) -> dict[str, object]:
        drafts = [[*one, field.text, field.at, self._meant.get(one, "")] for one, field in self.drafts.items()]
        return {"chosen": self.chosen, "drafts": drafts, "lost": [[field.text, field.at] for field in self.lost]}

    def put_back(self, typed: dict) -> None:
        self.chosen = _known(*typed["chosen"]) if typed["chosen"] else None
        for key, number, text, at, meant in typed["drafts"]:
            self.drafts[_known(key, number)] = _draft(text, at)
            if meant:
                self._meant[key, number] = str(meant)
        self.lost = [_draft(text, at) for text, at in typed["lost"]]

    def turn(self, view: View, task: Task | None = None) -> None:
        self.leave()
        self.refresh()
        current = view.selected()
        mine = next((task for task in self.asked if current and (row := self.asker(task, view).row) and row.key == current.key), None)
        first = task or mine or next(iter(self.rows), None)
        wanted = _id(first) if first else None
        self._show(PAGE if task and wanted in map(_id, self.rows) else LIST, wanted)

    def stand(self, task: Task, again: bool = False) -> None:
        self._show(ABOVE, _id(task), again=again)

    def covered(self) -> None:
        self._read_at = "", 0.0

    def wants(self, view: View, width: int) -> int:
        return len(self._question(view, width)) + 2

    def answer(self, number: int, view: View) -> Asker | None:
        task = self.task
        self._option(number)
        self._over = None
        return self.asker(task, view) if task and _id(task) in self.answers else None

    def _question(self, view: View, width: int) -> list[Line]:
        if (task := self.task) is None:
            return []
        lines, end = self._detail(task, self.asker(task, view), width - 3, 0.0, pointed=False)
        return lines[:end]

    def above(self, view: View, now: float, width: int, room: int) -> list[Line]:
        if (task := self.task) is None or room < 1:
            return []
        asker, lines = self.asker(task, view), self._question(view, width)
        body = max(room - 2, 0)
        self.last = max(len(lines) - body, 0)
        self.scroll = min(self.scroll, self.last)
        shown = lines[self.scroll : self.scroll + body]
        self._shown(task, width, self.scroll, self.scroll + len(shown), len(lines))
        since = self._from(asker, task, now)
        head = Line(clip(f" {self.told}", width), BOLD) if self.told else laid(width, [(1, clip(f"{asker.name} {HEADS[task.kind]}", width - width_of(since) - 4), NEEDS_YOU), (width - width_of(since) - 1, since, GREY)])
        moved = [replace(laid(width, [(1, line, "")]), keys=tuple((first + 1, last + 1, key) for first, last, key in line.keys)) for line in shown]
        return [head, *moved, *cockpit.key_lines(self._above_bar(task, width), width, 1)][:room]

    def _above_bar(self, task: Task, width: int) -> Bar:
        read = self._read_at[0] == _digest(task)
        if task.options and not read:
            return [("wheel", "read to the end, then answer"), ("F8", "open it on a page"), ("Alt+0", "hide it")]
        rest = [("F8", "own words" if task.options else "write the answer"), ("Alt+0", "hide it")]
        bars = [[(f"Alt+1-{len(task.options)}", words), *rest] for words in ("or click: answer", "answer")] if task.options else [rest]
        return next((bar for bar in bars if sum(len(f" [{key}] {word} ") for key, word in bar) <= width), bars[-1])

    def leave(self) -> None:
        self._show(NOWHERE, self.chosen)
        self.told = ""

    def back(self) -> None:
        if self.rescued:
            self.lost.pop(0)
            self._to_the_list()
        elif self.typing:
            self.typing = False
        elif self.entered:
            self._show(LIST, self.chosen)
        else:
            self.leave()

    def wheel(self, step: int) -> None:
        self._move(step) if self.shows_task or self.rescued else self._step(step)

    def press(self, key: str, clicked: bool = False) -> bool:
        if key == cockpit.FOR_YOU:
            self._show(LIST, self.chosen)
            return True
        if self.typing:
            return self._type(key, clicked)
        if self.rescued and key != ESCAPE:
            self._go(key)
            return True
        if key == ESCAPE:
            self.back()
        elif key == KEY:
            self.leave()
        elif key.startswith(PICK):
            self._pick(key)
        elif key in ENTER:
            self._enter()
        elif key in CHOICES:
            self._option(int(key))
        elif key == "c":
            self._write()
        elif key == "x":
            self._arrived() if self._is_unsure(self.task) else self._send(REMOVED)
        elif key == "u":
            self._take_back()
        else:
            return self._go(key)
        return True

    def _go(self, key: str) -> bool:
        ways = {**dict.fromkeys(cockpit.UP, -1), **dict.fromkeys(cockpit.DOWN, 1)}
        pages = {cockpit.PAGE_UP: -self.page, cockpit.PAGE_DOWN: self.page, **dict.fromkeys(cockpit.HOME, -self.last), **dict.fromkeys(cockpit.END, self.last)}
        if key in ways and not self.entered and not self.rescued:
            self._step(ways[key])
        elif key in ways and self._can_mark:
            self._mark(ways[key])
        elif key in {**ways, **pages}:
            self._move({**ways, **pages}[key])
        else:
            return False
        return True

    def _type(self, key: str, clicked: bool) -> bool:
        field, task = self.drafts[self.chosen] if self.chosen else None, self.task
        if field is None or task is None:
            self.typing = False
        elif key == ESCAPE:
            self.typing = False
        elif key in ENTER:
            self._send(WORDS, text=field.text)
        elif clicked:
            return True
        elif key.startswith(PASTED):
            self.told, self.follows = field.put(pasted_text(key.removeprefix(PASTED))), True
        elif key in (cockpit.PAGE_UP, cockpit.PAGE_DOWN):
            self._move(self.page if key == cockpit.PAGE_DOWN else -self.page)
        else:
            self.told, self.follows = field.press(key), True
        return True

    def _enter(self) -> None:
        task, before, self._enter_at = self.task, self._enter_at, time.monotonic()
        if task is None:
            self._step(1)
        elif self.entered and self.pressed_at() - before < HELD_FOR:
            self.told = AGAIN
        elif not self.entered:
            self._show(PAGE, self.chosen)
            self.scroll, self.told, self.changed = 0 if task.is_open else BOTTOM, "", False
        elif not task.is_open:
            self._to_the_session(task)
        elif task.kind == ANSWER:
            self._write()
        elif task.kind == DO:
            self._send(DONE)
        elif number := self.marked(task):
            self._send(CHOSEN, number)
        else:
            self.told = NO_GOOD

    def _option(self, number: int) -> None:
        if (task := self.task) and self.shows_task and number <= len(task.options):
            self._send(CHOSEN, number)

    def _write(self) -> None:
        if (task := self.task) and self.shows_task and self._takes_answer(task):
            self.drafts.setdefault(_id(task), _draft())
            self.changed = self._meant.setdefault(_id(task), _digest(task)) != _digest(task)
            self._show(PAGE, self.chosen, stays=True)
            self.typing = self.follows = True
            self.told = ""

    def _send(self, how: str, option: int | None = None, text: str = "") -> None:
        task = self.task
        if task is None:
            self.told = NOT_YET if self.asked else self.told
            return
        if not self.shows_task or not self._takes_answer(task):
            return
        if how == WORDS and not text.strip():
            self.told = NO_WORDS
            return
        try:
            told = self._gives(task, how, option, text)
        except (SourceError, OSError) as error:
            self.told = _said(error)
            return
        self._show(ABOVE if self._stands == ABOVE else PAGE, self.chosen, stays=True)
        self.told, self.scroll = told, BOTTOM
        self._drop(_id(task))
        self._again()

    def _gives(self, task: Task, how: str, option: int | None, text: str) -> str:
        session = self._sessions.get(task.key)
        can = how != DONE and self.brings is not None and session is not None and self.brings.can(session) and _id(task) not in self.brings.removed
        if can and self.brings.give(task, how, option, text, session):
            return ""
        person_give.give(task, how, option, text)
        if self.brings:
            self.brings.starts_over(task)
        return own_delivery.TOO_LONG if can else ""

    def _to_the_session(self, task: Task) -> None:
        if _id(task) in self.answers and (not person_answer.is_read(task) or _looks_there(task)):
            self.told, self._over = "", _id(task)
        else:
            self.told = IS_SENT if _id(task) in self.answers else IS_CLOSED

    @property
    def goes_on(self) -> bool:
        return self._over is not None

    def goes_to(self, view: View) -> Session | None:
        wanted, self._over = self._over, None
        task = self.task
        if task is None or _id(task) != wanted:
            return None
        row = self.asker(task, view).row
        if row and self._has_tab(row.session):
            return row.session
        self.told, self.scroll = NO_TAB_TO_SEND if _looks_there(task) else NO_TAB, BOTTOM
        return None

    def _drop(self, one: Id) -> Field | None:
        self._meant.pop(one, None)
        return self.drafts.pop(one, None)

    def _takes_answer(self, task: Task) -> bool:
        seen, at = self._read_at
        if self._refused():
            self.told = _said(SourceError(person_give.ONLY_A_PERSON))
        elif not task.is_open:
            self.told = IS_SENT if _id(task) in self.answers else IS_CLOSED
        elif self._wide < NARROWEST:
            self.told = TOO_NARROW
        elif seen != _digest(task):
            self.told = NOT_HERE if self.away else READ_AGAIN if self.typing else READ_FIRST
        elif self.changed:
            self.told, self.changed, self._read_at = CHANGED, False, (seen, time.monotonic())
            if _id(task) in self._meant:
                self._meant[_id(task)] = seen
        elif self.pressed_at() - at < SEEN_FOR:
            self.told, self._read_at = AGAIN, (seen, time.monotonic())
        else:
            return True
        return False

    def _take_back(self) -> None:
        task = self.task
        if task is None or not self.shows_task:
            return
        if task.is_open or _id(task) not in self.answers:
            self.told = NOT_SENT
            return
        if self._refused():
            self.told = _said(SourceError(person_give.ONLY_A_PERSON))
            return
        try:
            if person_answer.is_unproven(task):
                person_give.asks_again(task)
                self.told, self.scroll = OPEN_AGAIN, 0
                self._again()
                return
            if self.brings and self._is_unsure(task):
                if self._warns(task, STANDS_THERE):
                    return
                self.brings.opens_again(task, self.answers[_id(task)])
                self.told, self.scroll = OPEN_AGAIN, 0
                self._again()
                return
            person_give.take_back(task, self.answers[_id(task)])
            if self.brings:
                self.brings.forget(task)
                self.brings.keeps(task, self.answers[_id(task)])
            self.told = TAKEN_BACK
        except (SourceError, OSError) as error:
            self.told = _said(error)
        self._again()

    def _warns(self, task: Task, words: str) -> bool:
        name = self.brings.still_holds(self._sessions.get(task.key)) if self.brings else ""
        before, at = self._warned
        warns = words.format(name=name)
        if not name or (before == _id(task) and self.told == warns and self.pressed_at() - at >= HELD_FOR):
            self._warned = (None, 0.0)
            return False
        self._warned = (_id(task), time.monotonic())
        self.told, self.scroll = warns, BOTTOM
        return True

    def _is_unsure(self, task: Task | None) -> bool:
        answer = self.answers.get(_id(task)) if task and not task.is_open else None
        return bool(task and answer and (person_answer.is_unproven(task) or (self.brings and self.brings.is_unsure(task, answer))))

    def _arrived(self) -> None:
        task = self.task
        if task is None or not self.shows_task:
            return
        try:
            if person_answer.is_unproven(task):
                person_give.has_arrived(task)
            elif self.brings:
                if self._warns(task, NOT_THERE_YET):
                    return
                self.brings.arrived(task, self.answers[_id(task)])
        except (SourceError, OSError) as error:
            self.told = _said(error)
        self._again()

    def _again(self) -> None:
        self._stamp = None
        self.refresh()

    def _keep_chosen(self) -> None:
        if self.chosen is None:
            return
        if task := self.task:
            if self.shows_task and task.is_open and self._shows not in ("", _digest(task)):
                self.told, self.changed = CHANGED, True
            self._shows = _digest(task)
            return
        self._show(LIST if self.open else self._stands, None)
        if self.open:
            self.told = GONE

    def _keep_drafts(self) -> None:
        for one in self.drafts.keys() - {_id(task) for task in self.asked}:
            if (field := self._drop(one)) and field.text.strip():
                self.lost.append(field)
            if one == self.chosen:
                self._show(LIST if self.open else self._stands, self.chosen, again=True)

    def _keep_words(self) -> None:
        for task in self.asked if self.brings else ():
            if _id(task) not in self.drafts and (text := self.brings.words.pop(_id(task), "")):
                self.drafts[_id(task)], self._meant[_id(task)] = _draft(text, len(text)), _digest(task)

    def _to_the_list(self) -> None:
        self.told, self.scroll = "", 0
        if self.task is None:
            self._step(1)

    def _pick(self, key: str) -> None:
        wanted = key.removeprefix(PICK)
        self._show(self._stands, next((_id(task) for task in self.rows if _named(task) == wanted), self.chosen))

    def _step(self, step: int) -> None:
        rows = self.rows
        if rows:
            at = next((place for place, task in enumerate(rows) if _id(task) == self.chosen), None)
            if at is None:
                at, step = 0, 0
            self._show(self._stands, _id(rows[min(max(at + step, 0), len(rows) - 1)]))

    def _show(self, place: str, wanted: Id | None, again: bool = False, stays: bool = False) -> None:
        self.typing = False
        if (place, wanted) == (self._stands, self.chosen) and not again:
            return
        self.open, self.entered = place in (LIST, PAGE), place in (PAGE, ABOVE)
        if wanted != self.chosen:
            self.chosen, self.told, self.changed = wanted, "", False
            self._shows = _digest(task) if (task := self.task) else ""
        if not stays:
            self.scroll = 0
            self._forget_reading()

    def _move(self, step: int) -> None:
        self.follows = False
        known, _, read = self._read_to
        skipped = step > 0 and self.scroll > read and self.task and self.task.is_open and known == _digest(self.task) != self._read_at[0]
        self.scroll = read if skipped and not self.rescued else min(max(self.scroll + step, 0), self.last)

    def _forget_reading(self) -> None:
        self._read_to, self._read_at, self._marked = ("", 0, 0), ("", 0.0), ("", 0)

    def _shown(self, task: Task, width: int, first: int, last: int, end: int) -> None:
        if self.behind:
            return
        digest, self._wide, self.away = _digest(task), width, False
        if self._read_at[0] == digest or width < NARROWEST:
            return
        known, wide, read = self._read_to
        read = read if known == digest and wide == width else 0
        read = max(read, last) if first <= read else read
        self._read_to = digest, width, read
        if read >= end:
            self.away = not self._on_screen()
            self._read_at = self._read_at if self.away else (digest, time.monotonic())

    def bar(self, view: View) -> Bar:
        task = self.task
        if self.rescued:
            return [*([("↑↓", "scroll")] if self.last else []), ("Esc", "list")]
        if self.typing:
            return [("Enter", "send"), ("Esc", "stop writing, the text stays here")]
        out = ("Esc", "list" if self.entered else team.back(view))
        if task is None:
            return [("↑↓", "choose"), out] if self.rows else [out]
        if not self.shows_task:
            return [("↑↓", "choose"), ("Enter", "open"), out]
        if not task.is_open:
            goes = [("Enter", "go to the session")] if self._goes_on(task, view) else []
            goes += [("↑↓", "scroll")] if self.last and self.entered else []
            if self._is_unsure(task):
                return [*goes, ("u", "answer again"), ("x", "it arrived"), out]
            return [*goes, ("u", "take it back"), out] if not person_answer.is_read(task) else [*goes, out] if _is_typed(task) else [out]
        if self._read_at[0] != _digest(task) and self.away:
            return [out]
        if self._read_at[0] != _digest(task):
            return [("↓", "read to the end, then answer"), out] if self.entered else [("Enter", "open"), out]
        marked = self.marked(task)
        ways = {DO: "done", ANSWER: "write", DECIDE: f"send [{marked}]"}
        enter = [("Enter", ways[task.kind])] if self.entered and (task.kind != DECIDE or marked) else [] if self.entered else [("Enter", "open")]
        number = [*([("↑↓", "select")] if self._can_mark else []), *([(f"1-{len(task.options)}", "answer")] if task.options else [])]
        words = [("c", "own words")] if task.kind != ANSWER or not self.entered else []
        return [*number, *enter, *words, ("x", "remove"), ("Tab", "session"), out]

    def _goes_on(self, task: Task, view: View) -> bool:
        row = self.asker(task, view).row if self.entered and _id(task) in self.answers else None
        return row is not None and self._has_tab(row.session)

    def opened(self, view: View, now: float) -> Opened:
        task = self.task
        asker = self.asker(task, view) if task else None
        entered = task is not None and self.entered

        def fill(width: int, room: int) -> list[Line]:
            if self._stands == LIST and self.beside != (width >= BESIDE):
                self._show(LIST, self.chosen, again=True)
            self.beside = width >= BESIDE
            told = self._told(width)
            return [*self._filled(task, asker, view, now, width, room - len(told)), *told][:room]

        def needs(width: int) -> int:
            return len(self._detail(task, asker, width - 4, now)[0]) + len(self._told(width)) if task and asker else 0

        if entered and task and asker:
            return Opened(f"{asker.name} {HEADS[task.kind]}", self._from(asker, task, now), "[Esc] stop writing" if self.typing else "[Esc] list", fill, 999, self.typing, needs=needs)
        return Opened(f"{TITLE}: {len(self.for_you)}", "", f"[Esc] {team.back(view)}", fill, 999)

    def _told(self, width: int) -> list[Line]:
        told = self.told or (CHANGED if self.changed and self.shows_task else "")
        return [Line(f" {line.text}", BOLD) for line in team.wrapped(told, width - 2, 2)] if told else []

    def _filled(self, task: Task | None, asker: Asker | None, view: View, now: float, width: int, room: int) -> list[Line]:
        if room < 1:
            return []
        if field := self.rescued:
            said = [Line(""), *(Line(f"  {line.text}") for line in team.wrapped(LOST, max(width - 4, 1), 3)), Line("")]
            said += [Line(f"  {visible(field.text[start:end])}") for start, end in field.rows(max(width - 4, 1))]
            self.last, self.page = max(len(said) - room, 0), max(room - 1, 1)
            self.scroll = min(self.scroll, self.last)
            return _out(said[self.scroll :], room)
        if (task is None or asker is None) and not self.rows:
            return _out([Line(""), Line("  No session has a task for you.")], room)
        listed = 0 if self.entered else min(max(width * 45 // 100, LEAST_LIST), MOST_LIST) if self.beside else width - 1
        left = self._listed(view, now, listed, room) if listed else []
        if listed and (task is None or asker is None or not self.beside):
            self.page = max(room - 1, 1)
            return _out(left, room)
        at = listed + 3 if listed else 2
        head = [] if self.entered else [Line(clip(f"{asker.name} {HEADS[task.kind]}", width - at - 2), BOLD), Line(self._from(asker, task, now), GREY)]
        told, end = self._detail(task, asker, width - at - 2, now)
        lines, end = [*head, *told], len(head) + end
        self.last = max(len(lines) - room, 0)
        self.page = max(room - 1, 1)
        self.scroll = self.last if self.typing and self.follows else min(self.scroll, self.last)
        shown = lines[self.scroll : self.scroll + room]
        self._shown(task, width, self.scroll, self.scroll + len(shown), end)
        out = []
        for place in range(room):
            pieces: list[Piece] = [(0, left[place], "")] if place < len(left) else []
            pieces += [(listed + 1, BORDER, GREY)] if listed else []
            pieces += [(at, shown[place], "")] if place < len(shown) else []
            line = laid(width, pieces)
            keys = [(left[place], 0)] if place < len(left) else []
            keys += [(shown[place], at)] if place < len(shown) else []
            out.append(replace(line, keys=tuple((shift + first, shift + last, key) for part, shift in keys for first, last, key in part.keys)))
        return out

    def _listed(self, view: View, now: float, width: int, room: int) -> list[Line]:
        rows = self.rows
        askers = {_id(task): self.asker(task, view) for task in rows}
        name = min(max((width_of(asker.name) for asker in askers.values()), default=0), MOST_NAME)
        lines, chosen = [], 0
        for place, task in enumerate(rows):
            if place == len(self.for_you):
                lines += [*([Line("")] if lines else []), Line(f"   {SENT}", GREY)]
            chosen = len(lines) if _id(task) == self.chosen else chosen
            lines.append(self._row(task, askers[_id(task)].name, name, width, now))
        first = min(max(chosen - room + 1 + (chosen < len(lines) - 1), 0), max(len(lines) - room, 0))
        return lines[first : first + room]

    def _row(self, task: Task, called: str, name: int, width: int, now: float) -> Line:
        chosen, answer = _id(task) == self.chosen, self.answers.get(_id(task)) if not task.is_open else None
        since = answer.at if answer else task.at()
        text = f"{task.text}  {_in_short(answer)}  {self._heard(task)}" if answer else task.text
        text = text if not answer or width_of(text) <= width - 18 - name else f"{_in_short(answer)}  {self._heard(task)}  {task.text}"
        waits = task in self.unsent
        colour = SELECTED_LINE if chosen else GREY if answer and not waits else ""
        pieces: list[Piece] = [(1, ">" if chosen else " ", colour), (3, _word(task) if waits else task.kind, colour or (NEEDS_YOU if task.asks or waits else "")), (3 + KIND, clip(called, name), colour), (4 + KIND + name, f"{age(since, now):>4}", GREY), (10 + KIND + name, visible(text), colour)]
        return replace(laid(width, pieces), keys=((0, width, f"{PICK}{_named(task)}"),))

    def _from(self, asker: Asker, task: Task, now: float) -> str:
        return ", ".join(part for part in (TOOLS.get(asker.tool, ""), f"{age(task.at(), now)} ago" if task.at() else "") if part)

    def _own_state(self, task: Task) -> str:
        answer = self.answers.get(_id(task))
        if answer is None or not answer.own:
            return ""
        return self.brings.says(task, answer) if self.brings else own_delivery.WAITS.format(why=own_delivery.OTHER_COCKPIT)

    def _heard(self, task: Task) -> str:
        if own := self._own_state(task):
            return own
        found = person_box.read(person_box.root() / task.key / person_box.READ / task.file) if person_answer.is_read(task) else {}
        at = person_box.moment_of(str(found.get("at", "")))
        return f"read {at.astimezone():%H:%M}{', not certain' if person_answer.is_unproven(task) else ''}" if at else "read" if found else "not read yet"

    def _detail(self, task: Task, asker: Asker, width: int, now: float, pointed: bool = True) -> tuple[list[Line], int]:
        lines = _quoted(task.text, width, BOLD)
        lines += _quoted(f"Why: {task.why}", width) if task.why else []
        lines += _quoted(f"Still open: {task.kept}", width) if task.kept else []
        lines += _quoted(f"Record {task.record}", width, GREY) if task.record else []
        lines += [Line(""), *([Line(f" {EXACTLY}")] if task.kind == DECIDE else []), *(line for command in task.commands for line in _command(command, width))] if task.commands else []
        marked = self.marked(task) if pointed and self.entered and task.is_open and not self.typing else 0
        lines += [Line(""), *(line for number, option in enumerate(task.options, 1) for line in _choice(number, option, number == task.recommended, number == marked, width))] if task.options else []
        end = len(lines)
        if answer := self.answers.get(_id(task)) if not task.is_open else None:
            return [*lines, Line(""), *self._answered(task, answer, asker, width)], end
        if self.brings and (why := self.brings.returned.get(_id(task))):
            lines += [Line(""), *team.wrapped(why, width, 6, NEEDS_YOU)]
        if self.typing or _id(task) in self.drafts:
            return [*lines, Line(""), *self._written(self.drafts[_id(task)], width)], end
        way = (DONE_WAY if task.kind == DO else OWN_WAY) if self.brings and asker.row and self.brings.can(asker.row.session) and _id(task) not in self.brings.removed else _way(asker)
        return [*lines, Line(""), *team.wrapped(way, width, 4, GREY)], end

    def _answered(self, task: Task, answer: Answer, asker: Asker, width: int) -> list[Line]:
        rows = team.wrapped(f"SENT {datetime.fromtimestamp(answer.at):%H:%M}: {_in_short(answer)}", max(width - len(QUOTE), 1), MOST_LINES)
        said = [Line(f"{QUOTE if place else ''}{row.text}", RUNS) for place, row in enumerate(rows)]
        if own := self._own_state(task):
            sure = self.brings.tells(task, answer) if self.brings else f"{own[:1].upper()}{own[1:]}."
            more = [] if person_answer.is_read(task) else [*team.wrapped("[u] takes it back. It is not sent yet.", width, 2), *team.wrapped(OWN_WAY, width, 5, GREY)]
            second = own_proof.stopped(task, answer)
            also = team.wrapped(NOT_OUT.format(answer=_in_short(second)), width, MOST_LINES, NEEDS_YOU) if second else []
            return [*said, *team.wrapped(sure, width, 8, NEEDS_YOU if task in self.unsent else ""), *also, *more]
        if person_answer.is_unproven(task):
            at = person_box.moment_of(str(person_box.read(person_box.root() / task.key / person_box.READ / task.file).get("at", "")))
            return [*said, *team.wrapped(NOT_PROVEN.format(at=f"{at.astimezone():%H:%M}" if at else "a time that it did not note"), width, 6, NEEDS_YOU)]
        if person_answer.is_read(task):
            return [*said, *team.wrapped(f"The session has {self._heard(task).replace('read', 'read it at', 1)}.", width, 2)]
        way = _way(asker)
        stands = team.wrapped(IS_DONE, width, 4) if answer.how == DONE else team.wrapped("Not read yet. [u] takes it back.", width, 2)
        said += [*stands, *team.wrapped(way, width, 3, GREY)]
        if answer.how == DONE and way == HAS_HOOK:
            return said
        return [*said, Line(""), *team.wrapped(TO_COPY, width, 2), *team.wrapped(_to_copy(task, answer), width, MOST_LINES, BOLD)]

    def _written(self, field: Field, width: int) -> list[Line]:
        lines = [Line(f"{field.name}:" if self.typing else f"{field.name}, not sent. [c] goes on", BOLD)]
        here = field.row(width - 1)
        for number, (start, end) in enumerate(field.rows(width - 1)):
            typed = self.typing and number == here
            lines.append(Line(visible(field.text[start : field.at]) + CARET + visible(field.text[field.at : end]) if typed else visible(field.text[start:end]), SELECTED_LINE if self.typing else ""))
        return lines

    def above_the_keys(self, view: View, now: float, columns: int, rows: int) -> list[Line]:
        if not self.for_you:
            return []
        way, count = f"[{KEY}] {front_task.HERE if front_task.answers_here(view) else 'open'}", f" FOR YOU {len(self.for_you)}"
        if columns < LEAST_FRAME[0] or rows < LEAST_FRAME[1]:
            first = front_task.meant(view) or self.for_you[0]
            words = f"{self.asker(first, view).name} {_verb(first)}: {visible(first.text)}" if first.is_open else f"{self.asker(first, view).name}: your answer {self._heard(first)}"
            return [_clickable(laid(columns, [(0, count, NEEDS_YOU), (len(count) + 3, clip(words, columns - len(count) - len(way) - 6), ""), (columns - len(way) - 1, way, BOLD)]), way)]
        shown = self.for_you[:MOST_ROWS]
        rest = len(self.for_you) - len(shown)
        more = f"  {rest} more in the list" if rest else ""
        head = laid(columns, [(0, count, NEEDS_YOU), (len(count), more, GREY), (columns - len(way) - 1, way, BOLD)])
        askers = [self.asker(task, view) for task in shown]
        name = min(max(width_of(asker.name) for asker in askers), MOST_NAME)
        lines = [laid(columns, [(1, task.kind if task.is_open else _word(task), NEEDS_YOU if task.asks or not task.is_open else ""), (1 + KIND, clip(asker.name, name), ""), (3 + KIND + name, TOOLS.get(asker.tool, ""), GREY), (16 + KIND + name, f"{age(task.at(), now):>4}", GREY), (22 + KIND + name, visible(task.text) if task.is_open else f"your answer {self._heard(task)}", "")]) for task, asker in zip(shown, askers, strict=True)]
        return [_clickable(head, way), *lines]


def _clickable(line: Line, way: str) -> Line:
    at = line.text.rfind(way)
    return replace(line, keys=((at, at + len(way), KEY),)) if at >= 0 else line


def _verb(task: Task) -> str:
    return "asks" if task.asks else "has a task for you"


def _known(key: object, number: object) -> Id:
    if not isinstance(key, str) or type(number) is not int:
        raise ValueError
    return key, number


def _draft(text: str = "", at: int = 0) -> Field:
    if not isinstance(text, str) or type(at) is not int or not 0 <= at <= len(text):
        raise ValueError
    field = Field("Your answer", text, person_give.LONGEST_WORDS)
    field.at = at
    return field


def _id(task: Task) -> Id:
    return task.key, task.number


def _is_typed(task: Task) -> bool:
    return person_answer.step(task)[0] == person_answer.OWN_SENDS


def _looks_there(task: Task) -> bool:
    return _is_typed(task) or person_answer.is_unproven(task)


def _is_unsent(task: Task, answer: Answer) -> bool:
    return person_answer.is_unproven(task) or (answer.own is not None and person_answer.step(task)[0] in ("", person_answer.OWN_SENDS))


def _word(task: Task) -> str:
    return YOUR_ANSWER if person_answer.is_read(task) else WAITS


def _named(task: Task) -> str:
    return f"{task.key}/{task.number}"


def _digest(task: Task) -> str:
    return f"{task.key}/{task.file}"


def _said(error: Exception) -> str:
    told = str(error) if isinstance(error, SourceError) else "the answer could not be saved"
    return f"{told[:1].upper()}{told[1:]}"


def _way(asker: Asker) -> str:
    if asker.tool == NO_SESSION:
        return NOBODY
    if asker.has_ended:
        return CLOSED_CLAUDE if asker.tool == bring_kept.TOOL else CLOSED
    if asker.row is None:
        return UNSEEN
    if asker.tool != bring_kept.TOOL:
        return LOOKS
    return HAS_HOOK if bring_kept.has_hook(asker.row.session.pid) else NO_HOOK


def _to_copy(task: Task, answer: Answer) -> str:
    said = f"option {answer.option}" if answer.how == CHOSEN else _in_short(answer)
    said = said if len(said) <= LONGEST else f"{said[:LONGEST].rstrip()} ... (cut here, the command shows all of it)"
    return f"Answer to task {task.number}: {said} | To take it over, run: steer ask --wait"


def _in_short(answer: Answer) -> str:
    return {CHOSEN: f"[{answer.option}] {visible(answer.text)}", WORDS: visible(answer.text), DONE: "done", REMOVED: "removed without an answer"}[answer.how]


def _quoted(text: str, width: int, style: str = "") -> list[Line]:
    return [Line(f"{QUOTE}{line.text}", "", ((0, len(QUOTE), GREY), (len(QUOTE), len(QUOTE) + len(line.text), style)) if style else ((0, len(QUOTE), GREY),)) for line in team.wrapped(text, max(width - len(QUOTE), 1), MOST_LINES)]


def _command(command: str, width: int) -> list[Line]:
    return [Line(f"  {'$' if number == 0 else ' '} {part}", BOLD) for number, part in enumerate(front_task.parts_of(command, max(width - 4, 1)))]


def _choice(number: int, option: str, good: bool, marked: bool, width: int) -> list[Line]:
    said = [line.text for line in team.wrapped(option, max(width - 6, 8), MOST_LINES)] or [""]
    key, extra = f"[{number}]", "   recommended" if good else ""
    if extra and width_of(said[-1]) + len(extra) > width - 6:
        said.append("")
        extra = extra.strip()
    lines = []
    for place, text in enumerate(said):
        start = f"{'>' if marked else ' '} {key} " if place == 0 else f"{QUOTE if text else '':>6}"
        mark = extra if place == len(said) - 1 else ""
        whole = f"{start}{text}{mark}"
        marks = ((0, len(whole), SELECTED_LINE),) if marked else (*(((2, 2 + len(key), BOLD),) if place == 0 else ()), *(((len(start), len(whole), RUNS),) if good else ()))
        lines.append(Line(whole, "", marks, keys=((2, width_of(whole), str(number)),)))
    return lines


def _out(lines: Sequence[Line], room: int) -> list[Line]:
    return list(lines[:room])
