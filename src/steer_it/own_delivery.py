import contextlib
import math
import os
import subprocess
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial

from steer_it import claude, engine, host_tab, input_rows, opening, own_find, own_left, own_prompt, own_proof, person_answer, person_box, person_give, processes, seen, up_tab
from steer_it.person_answer import OWN_CHANGED, OWN_GIVEN, OWN_LEFT, OWN_SENDS, OWN_TOLD, OWN_WORKS, Answer
from steer_it.person_box import Task
from steer_it.session import Group, Kind, Session, SourceError, visible

FAILED = (engine.EngineError, SourceError, OSError, subprocess.SubprocessError, ValueError)
LOOK_EVERY, HEAVY_EVERY = 0.2, 1.0
PIECE = 300
DRAWN_WITHIN, GONE_WITHIN, ENDS_WITHIN = 2.0, 5.0, 12.0
WORKS_WITHIN, NEXT_AFTER = 60.0, 10.0
SETTLES, SHOWS_WITHIN, STUCK_FOR, COMES_BACK_WITHIN = 5.0, 10.0, 60.0, 600.0
WHOLE, CHANGED, SENT, GONE, HIDDEN = "whole", "changed", "sent", "gone", "hidden"
TAKEN = "another answer is the one that counts"
ENDED = "this session does not run now"
WORKS = "the session works"
ASKS = "the session asks something in its own tab"
NOT_KNOWN = "STEER-IT cannot tell if the session rests"
OPENS = "the tab of the session opens"
SAME_NAME = "another session has the same name, so STEER-IT cannot tell their tabs apart"
SEVERAL = "more than one tab shows this session"
IN_FRONT = "the tab of the session is in front of you"
NOT_BY_ID = "the tab that shows this session was not opened for exactly this session"
NOT_SEEN = "STEER-IT does not see the input line of the session in its tab. The tab still opens, or it shows the list of sessions, another session or a menu"
IN_A_LIST_TAB = "another tab with claude agents can show this session"
NARROW = "its tab is too small to show the whole message"
ELSEWHERE = "another terminal shows this session too"
NO_COUNT = "STEER-IT cannot tell if you open its tab"
WITH_MORE = "the input line holds other words than this answer now, and STEER-IT never sends or clears a text of yours"
OWN_TEXT = "the input line still holds the text of an earlier answer that STEER-IT wrote there"
IN_A_LIST = "{why}, or an open list of claude agents shows it in another size"
NO_TABS = "the tabs of STEER-IT do not answer now"
FAULT = "STEER-IT met a fault of its own ({kind})"
CHANGES = "its tab changes now"
ANOTHER_FIRST = "another answer goes to this session first"
OTHER_COCKPIT = "another open cockpit of STEER-IT brings it"
STARTS_SOON = "goes out in {seconds} s"
WAITS = "waits: {why}"
IS_ON_ITS_WAY = "goes into the input line of the session now"
IS_STASHED = "a stashed draft stands above the input line"
SHOWS_ANOTHER = "its tab shows the session {other} now"
WRITTEN = "written, and STEER-IT sends it when that is safe"
WRITTEN_BUT = "written, not sent yet: {why}"
IS_SENT_NOW = "sent, the report of the session is not here yet"
NOT_PROVEN = "no proof yet that the session got it"
BY_LIST = "STEER-IT has no proof yet that the session got this answer. The session also gets it when it looks for its answers, and it counts once"
NOTHING_TO_DO = " You need to do nothing more."
CAME_BACK = "The session ended before it got your answer, and it did not come back. Your answer was: {answer}. It went nowhere. The task is open again for the time when the session runs again."
MAYBE_GOT_IT = "The session ended, and STEER-IT has no proof that it got your answer. It can have acted on it already. Your answer was: {answer}. The task is open again for the time when the session runs again."
GIVEN_AT = "given to the session at {at}"
CHANGED_AT = "the session got it with your own changes at {at}"
WORKS_SINCE = "the session works on it since {at}"
YOU_SAID = "you said at {at} that it arrived"
STUCK = (NOT_KNOWN, SAME_NAME, SEVERAL, NOT_BY_ID, NOT_SEEN, IN_A_LIST_TAB, NARROW, ELSEWHERE, NO_COUNT, NO_TABS, OWN_TEXT)
COME_BACK = (person_answer.CHOSEN, person_answer.WORDS)
TOO_LONG = "This answer and its task do not fit in the input line of the session, so they do not go there as your own message."


@dataclass
class Bringing:
    task: Task
    answer: Answer
    session: Session
    prompt: str
    mark: str
    began: int = 0
    why: str = ""
    on_its_way: bool = False
    stands: bool = False
    goes_on: bool = False
    name: str = ""
    opened: str = ""
    settled: float = 0.0
    entered: bool = False
    ended: float = 0.0
    stuck: float = 0.0
    given: float = 0.0
    looks_at: float = 0.0
    job: str = ""
    typing: Generator[str, None, str] | None = None

    @property
    def id(self) -> tuple[str, int]:
        return self.task.key, self.task.number


@dataclass(frozen=True)
class Steps:
    begins: Callable[[], object]
    not_begun: Callable[[], object]
    said: Callable[[], str]
    enters: Callable[[bool], object]
    leaves: Callable[[], object]


def of(by_agent: bool, hosting: engine.Engine | None, wake: Callable[[], None]) -> "Bringer | None":
    return None if by_agent else Bringer(hosting, wake)


class Bringer:
    def __init__(self, hosting: engine.Engine | None, wake: Callable[[], None]) -> None:
        self.hosting, self.wake, self.finds = hosting, wake, own_find.Finder(wake)
        me = processes.every().get(os.getpid())
        self.me = (me.pid, me.began) if me else None
        self.brought: list[Bringing] = []
        self.returned: dict[tuple[str, int], str] = {}
        self.words: dict[tuple[str, int], str] = {}
        self._gone: dict[tuple[str, int], float] = {}
        self._looks_back_at = 0.0
        self._guard = threading.Lock()
        self._worker: threading.Thread | None = None
        self._ends = threading.Event()

    def can(self, session: Session | None) -> bool:
        return self.hosting is not None and self.me is not None and session is not None and session.tool == "claude" and session.kind is Kind.BACKGROUND and bool(session.id and session.pid)

    def _has_room(self, prompt: str) -> bool:
        try:
            return self.hosting is not None and input_rows.fits(prompt, *self.hosting.whole())
        except (engine.EngineError, ValueError):
            return False

    def give(self, task: Task, how: str, option: int | None, text: str, session: Session) -> bool:
        mark = own_prompt.new_mark()
        prompt = own_prompt.of(task, person_give.fitting(task, how, option, text), mark)
        if not prompt or not self._has_room(prompt):
            return False
        answer = person_give.give(task, how, option, text, self.me)
        self.returned.pop((task.key, task.number), None)
        self._adds(Bringing(task, answer, session, prompt, mark))
        return True

    def _adds(self, one: Bringing) -> None:
        known = processes.every().get(one.session.pid or 0)
        one.began = known.began if known else 0
        with self._guard:
            self.brought.append(one)
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._works, daemon=True)
                self._worker.start()

    def forget(self, task: Task) -> None:
        with self._guard:
            self.brought = [one for one in self.brought if one.id != (task.key, task.number)]

    def waiting(self) -> bool:
        with self._guard:
            return any(one.on_its_way for one in self.brought)

    def looks(self, tasks: list[tuple[Task, Answer]]) -> None:
        self.finds.looks(tasks)

    def says(self, task: Task, answer: Answer) -> str:
        step, at = person_answer.step(task)
        one = self._of(task, answer)
        if step == OWN_SENDS:
            return _standing(one) if one else WAITS.format(why=OTHER_COCKPIT)
        if step == OWN_LEFT:
            return NOT_PROVEN
        if step:
            return {OWN_CHANGED: CHANGED_AT, OWN_GIVEN: GIVEN_AT, OWN_WORKS: WORKS_SINCE, OWN_TOLD: YOU_SAID}[step].format(at=f"{datetime.fromtimestamp(at):%H:%M}")
        if one is None:
            return WAITS.format(why=ENDED if answer.own and self._is_left(answer.own) else OTHER_COCKPIT)
        if not answer.is_ready():
            return STARTS_SOON.format(seconds=math.ceil(answer.ready_in()))
        return WAITS.format(why=one.why) if one.why else IS_ON_ITS_WAY

    def tells(self, task: Task, answer: Answer) -> str:
        said = BY_LIST if person_answer.step(task)[0] == OWN_LEFT else self.says(task, answer)
        return f"{said[:1].upper()}{said[1:]}.{'' if person_answer.is_confirmed(task) else NOTHING_TO_DO}"

    def keeps(self, task: Task, answer: Answer) -> None:
        if answer.how == person_answer.WORDS:
            self.words[task.key, task.number] = answer.text

    def take_in(self, tasks: list[tuple[Task, Answer]], sessions: dict[str, Session]) -> bool:
        found, looks_back = False, time.monotonic() >= self._looks_back_at
        if looks_back:
            self._looks_back_at = time.monotonic() + HEAVY_EVERY
        for task, answer in tasks:
            if self._of(task) is not None:
                continue
            with contextlib.suppress(SourceError, OSError):
                if answer.own and person_answer.step(task)[0] in ("", OWN_SENDS):
                    found = (self._is_left(answer.own) and self._takes(task, answer, sessions.get(task.key))) or found
                elif looks_back and _can_come_back(task, answer):
                    found = self._waits_for(task, answer, sessions.get(task.key)) or found
        return found

    def _waits_for(self, task: Task, answer: Answer, session: Session | None) -> bool:
        one = task.key, task.number
        if (session is not None and session.group is not Group.STOPPED) or _lives(task):
            self._gone.pop(one, None)
            return False
        if time.monotonic() - self._gone.setdefault(one, time.monotonic()) < COMES_BACK_WITHIN:
            return False
        del self._gone[one]
        return self._comes_back(task, answer)

    def _takes(self, task: Task, answer: Answer, session: Session | None) -> bool:
        written = person_answer.step(task)[0] == OWN_SENDS
        if session is not None and self.can(session):
            self._gone.pop((task.key, task.number), None)
            return self._goes_on(task, answer, session) if written else self._goes_by_list(task, answer)
        lives = session is not None or _lives(task)
        since = self._gone.setdefault((task.key, task.number), time.monotonic())
        if time.monotonic() - since < (0 if session else SHOWS_WITHIN if lives or written else COMES_BACK_WITHIN):
            return False
        del self._gone[task.key, task.number]
        if written:
            person_give.leaves(task, answer)
        elif lives:
            return self._goes_by_list(task, answer)
        else:
            return self._comes_back(task, answer)
        return True

    def _goes_on(self, task: Task, answer: Answer, session: Session) -> bool:
        sent = own_proof.sent_of(task, answer)
        prompt = own_prompt.of(task, answer, sent.mark) if sent else ""
        if sent is None or not own_proof.is_same(sent, prompt):
            person_give.leaves(task, answer)
            return True
        self._adds(Bringing(task, person_give.takes_over(task, answer, self.me), session, prompt, sent.mark, goes_on=True, entered=sent.entered))
        return True

    def _goes_by_list(self, task: Task, answer: Answer) -> bool:
        person_give.takes_over(task, answer, None)
        return True

    def _comes_back(self, task: Task, answer: Answer) -> bool:
        if answer.how not in COME_BACK:
            return self._goes_by_list(task, answer)
        one = task.key, task.number
        self.returned[one] = (MAYBE_GOT_IT if own_proof.sent_of(task, answer) else CAME_BACK).format(answer=_short(answer))
        self.keeps(task, answer)
        try:
            person_give.comes_back(task, answer)
        except (SourceError, OSError):
            self.returned.pop(one, None)
            self.words.pop(one, None)
            return False
        return True

    def end(self) -> None:
        self._ends.set()
        if self._worker and self._worker.is_alive():
            self._worker.join(ENDS_WITHIN)

    def _of(self, task: Task, answer: Answer | None = None) -> Bringing | None:
        with self._guard:
            return next((one for one in self.brought if one.id == (task.key, task.number) and answer in (None, one.answer)), None)

    def _is_left(self, own: tuple[int, int]) -> bool:
        if own == self.me:
            return True
        there = processes.every().get(own[0])
        return there is None or there.began != own[1]

    def _works(self) -> None:
        before = ""
        while not self._ends.is_set():
            with self._guard:
                self.brought = [one for one in self.brought if not self._is_over(one)]
                now = list(self.brought)
                if not now:
                    self._worker = None
                    break
            first: set[tuple[str, int]] = set()
            for one in now:
                if self._ends.is_set():
                    break
                self._look(one, first)
            shown = "\n".join(self.says(one.task, one.answer) for one in now)
            if shown != before:
                self.wake()
            before = shown
            self._ends.wait(LOOK_EVERY)
        self.wake()

    def _is_over(self, one: Bringing) -> bool:
        if one.given:
            return person_answer.step(one.task)[0] != OWN_GIVEN or time.time() - one.given > WORKS_WITHIN
        step = person_answer.step(one.task)[0]
        if not step and person_answer.is_read(one.task):
            return True
        return one.typing is None and (bool(step) and not (one.goes_on and step == OWN_SENDS) or person_answer.of(one.task) != one.answer)

    def _look(self, one: Bringing, first: set[tuple[str, int]]) -> None:
        whose = (one.task.key, one.session.pid or 0)
        if one.given:
            self._follow(one)
            if time.time() - one.given < NEXT_AFTER and person_answer.step(one.task)[0] == OWN_GIVEN:
                first.add(whose)
            return
        if whose in first:
            one.why = ANOTHER_FIRST
            return
        first.add(whose)
        if not one.answer.is_ready() or time.monotonic() < one.looks_at:
            return
        try:
            one.why = self.carry(one, self._steps(one))
        except host_tab.SeveralTabs:
            one.why = SEVERAL
        except FAILED:
            one.why = NO_TABS
        except Exception as fault:
            one.why = FAULT.format(kind=type(fault).__name__)
        finally:
            one.on_its_way = one.on_its_way and one.typing is not None
        if one.why not in (WORKS, "") and one.typing is None:
            one.looks_at = time.monotonic() + HEAVY_EVERY
        one.ended = (one.ended or time.monotonic()) if one.why == ENDED else 0.0
        if one.ended and time.monotonic() - one.ended > COMES_BACK_WITHIN and not one.goes_on:
            with contextlib.suppress(SourceError, OSError):
                self._comes_back(one.task, one.answer)
        one.stuck = (one.stuck or time.monotonic()) if one.typing is None and _is_stuck(one.why) else 0.0
        is_stuck = one.stuck and time.monotonic() - one.stuck > STUCK_FOR
        with contextlib.suppress(SourceError, OSError):
            if one.goes_on and (is_stuck or (one.ended and time.monotonic() - one.ended > SHOWS_WITHIN)):
                person_give.leaves(one.task, one.answer)
            elif is_stuck and one.answer.own and not one.goes_on:
                one.answer = person_give.takes_over(one.task, one.answer, None)

    def _follow(self, one: Bringing) -> None:
        about = self._about(one)
        at = about.get("statusUpdatedAt")
        since = at / 1000 if isinstance(at, int | float) else 0.0
        works = about.get("status") == claude.BUSY
        if since >= one.given - 1 and (works or since > one.given + 1):
            with contextlib.suppress(OSError, SourceError):
                person_give.own_step(one.task, one.answer, OWN_WORKS, max(min(since, time.time()), one.given) if works else one.given)

    def _about(self, one: Bringing) -> dict:
        known = processes.every().get(one.session.pid or 0)
        if known and known.began == one.began and (about := claude.of_process(known.pid, known.began)):
            now = about.get("sessionId")
            if now == one.session.id:
                return about
            if isinstance(now, str) and now in person_box.conversations(one.task.key):
                one.session = replace(one.session, id=now)
                return about
            return {}
        if len(found := claude.in_background_as(one.session.id)) == 1:
            pid, one.began, about = found[0]
            one.session = replace(one.session, pid=pid)
            return about
        return {}

    def _rests(self, one: Bringing) -> str:
        about = self._about(one)
        if not about:
            return ENDED
        status = about.get("status")
        if status not in claude.RESTS:
            return {claude.BUSY: WORKS, claude.OPEN_BOX: ASKS}.get(status, NOT_KNOWN)
        return SAME_NAME if claude.shares_name(one.session.id, str(about.get("name")), _drawn) else ""

    def _steps(self, one: Bringing) -> Steps:
        return Steps(partial(self._starts, one), partial(person_give.not_begun, one.task, one.mark), partial(_said, one), partial(_enters, one), partial(_leaves, one))

    def _starts(self, one: Bringing) -> None:
        if one.answer.own is None:
            one.answer = person_give.takes_over(one.task, one.answer, self.me)
        person_give.begin_own(one.task, one.answer, one.mark, one.prompt)

    def carry(self, one: Bringing, steps: Steps) -> str:
        if one.typing is None and (why := self._begins(one, steps)):
            return why
        typing, one.typing = one.typing, None
        if typing is None:
            return ""
        try:
            why = next(typing)
        except StopIteration as end:
            return str(end.value)
        one.typing = typing
        return why

    def _begins(self, one: Bringing, steps: Steps) -> str:
        about = self._about(one)
        name, attached = about.get("name"), about.get("jobId")
        if why := self._rests(one):
            return why
        if not isinstance(name, str) or not name or not isinstance(attached, str) or not attached:
            return NOT_KNOWN
        tab = host_tab.of(one.session.id, attached, name, one.session.pid or 0)
        if tab is None:
            return OPENS if up_tab.Tabs(self.hosting).show(name) else NOT_SEEN if self._opened_for(attached, name) else NO_TABS
        if tab.waits or tab.unclear:
            return OPENS if tab.waits else NOT_SEEN if tab.window in self._opened_for(attached, name) else IN_A_LIST_TAB
        if not self._is_by_id(tab, attached):
            return NOT_BY_ID
        one.job, one.name, windows = attached, visible(name), _others(tab.program)
        if one.goes_on:
            one.typing = self._watches(one, steps, tab, name)
            return ""
        if _is_elsewhere(windows, name, one):
            return ELSEWHERE
        if self._is_in_front(tab):
            return IN_FRONT
        if why := host_tab.quiet(tab, name):
            if own_left.stands(one.task.key, host_tab.read(tab, name), name):
                return OWN_TEXT
            return (IN_A_LIST if _has_list(windows) else "{why}").format(why=_first(why))
        text = self.hosting.drawn(tab.pane)[0]
        if not input_rows.fits(one.prompt, *self.hosting.measured(tab.pane)) or _name_in(text, name).endswith("…"):
            return NARROW
        if _name_in(text, name) != name:
            return NOT_SEEN
        host_tab.unlock(tab)
        one.typing = self._types(one, steps, tab, name)
        return ""

    def _types(self, one: Bringing, steps: Steps, tab: host_tab.Tab, name: str) -> Generator[str, None, str]:
        one.opened = self._opened(tab)
        if not one.opened:
            return NO_COUNT
        at = self._empty(tab, name)
        if at is None or self._is_in_front(tab):
            return CHANGES
        one.on_its_way = True
        if why := self._holds_back(one, tab, name):
            return why
        steps.begins()
        done = seen = ""
        rest = one.prompt.removeprefix(one.mark)
        for piece in (one.mark, *(rest[start : start + PIECE] for start in range(0, len(rest), PIECE))):
            if done:
                if not (found := (yield from self._stands(one, steps, tab, name, done))):
                    return steps.leaves() or ""
                text, *at = found
                seen = one.mark if one.mark in text else ""
            while not self.hosting.type_at(tab.pane, piece, *at, seen):
                if not done:
                    steps.not_begun()
                    return CHANGES
                yield CHANGES
                if not (found := (yield from self._stands(one, steps, tab, name, done))):
                    return steps.leaves() or ""
                text, *at = found
                seen = one.mark if one.mark in text else ""
            done += piece
        return (yield from self._watches(one, steps, tab, name))

    def _watches(self, one: Bringing, steps: Steps, tab: host_tab.Tab, name: str) -> Generator[str, None, str]:
        until, stood, one.on_its_way = time.monotonic() + DRAWN_WITHIN, False, False
        while not (said := steps.said()):
            about = self._about(one)
            name = str(about.get("name") or name)
            text = self.hosting.drawn(tab.pane)[0]
            place = place_of(text, name, one.mark, one.prompt) if about else ENDED
            stood = stood or place == WHOLE or (place == CHANGED and holds(text, name, one.prompt))
            one.stands = stood and place in (WHOLE, CHANGED)
            waits = place == HIDDEN or (one.stands and not one.entered)
            why = self._presses(one, steps, tab, name) if place == WHOLE and not one.entered else WITH_MORE if one.stands and place == CHANGED else ""
            if waits:
                until = time.monotonic() + GONE_WITHIN
            if time.monotonic() > until:
                steps.leaves()
                break
            one.looks_at = time.monotonic() + HEAVY_EVERY if waits and not self._is_in_front(tab) else 0.0
            yield self._hidden(about, text, name) if place == HIDDEN else why
        if said == OWN_GIVEN:
            one.given = person_answer.step(one.task)[1]
        one.stands = False
        return ""

    def _opened(self, tab: host_tab.Tab) -> str:
        try:
            return self.hosting.opened(tab.pane)
        except engine.EngineError:
            return ""

    def _presses(self, one: Bringing, steps: Steps, tab: host_tab.Tab, name: str) -> str:
        if why := self._holds_back(one, tab, name):
            return why
        now = self._opened(tab)
        if not now or now != one.opened:
            one.opened, one.settled = now, time.monotonic() + SETTLES
            return "" if now else NO_COUNT
        if time.monotonic() < one.settled or (found := self._whole(tab, name, one.prompt)) is None or steps.said():
            return ""
        steps.enters(True)
        one.entered = True
        if not self.hosting.press_enter(tab.pane, now, *found[1:], one.mark):
            one.entered = False
            steps.enters(False)
        return ""

    def _hidden(self, about: dict, text: str, name: str) -> str:
        if about.get("status") == claude.OPEN_BOX:
            return ASKS
        if other := _another(text, name):
            return SHOWS_ANOTHER.format(other=other)
        plain, top, frame, _ = host_tab._frame(text, name)
        return IS_STASHED if frame and host_tab._stashed(plain, top) else NOT_SEEN

    def _stands(self, one: Bringing, steps: Steps, tab: host_tab.Tab, name: str, done: str) -> Generator[str, None, tuple[str, int, int] | None]:
        while why := self._holds_back(one, tab, name):
            if why == ENDED or steps.said():
                return None
            one.on_its_way = False
            yield why
        one.on_its_way = True
        return None if steps.said() else self._written(tab, name, done)

    def _holds_back(self, one: Bringing, tab: host_tab.Tab, name: str) -> str:
        if why := self._rests(one):
            return why
        if why := IN_FRONT if self._is_in_front(tab) else ELSEWHERE if _is_elsewhere(_others(tab.program), name, one) else "":
            one.opened = ""
        return why

    def _is_by_id(self, tab: host_tab.Tab, job: str) -> bool:
        words = host_tab._of_claude(host_tab._words(tab.program))[1:]
        return words == ["attach", job] or (words[:1] == ["agents"] and tab.window in self._opened_for(job))

    def _opened_for(self, job: str, name: str = "") -> list[engine.Handle]:
        keys = {f"claude:{job}", opening.started_key("claude", name)} - {""}
        return [window.handle for window in self.hosting.windows() if window.key in keys and not window.ended]

    def _is_in_front(self, tab: host_tab.Tab) -> bool:
        return self.hosting.attached() and (tab.window == self.hosting.shown() or (tab.window == self.hosting.docked() and self.hosting.typing()))

    def _empty(self, tab: host_tab.Tab, name: str) -> tuple[int, int] | None:
        before = self.hosting.drawn(tab.pane)
        screen = host_tab.read(tab, name)
        if screen.typed or screen.doubt or before != self.hosting.drawn(tab.pane):
            return None
        return before[1], before[2]

    def _written(self, tab: host_tab.Tab, name: str, done: str) -> tuple[str, int, int] | None:
        return _within(DRAWN_WITHIN, partial(self._whole, tab, name, done))

    def _whole(self, tab: host_tab.Tab, name: str, done: str) -> tuple[str, int, int] | None:
        found = self.hosting.drawn(tab.pane)
        return found if is_whole(found[0], name, done) else None


def _is_stuck(why: str) -> bool:
    return why in STUCK or why.startswith(FAULT.partition("(")[0])


def _others(own: int) -> list[list[str]]:
    return [words for pid in processes.every() if pid != own and (words := host_tab._of_claude(host_tab._words(pid))) and "--json" not in words]


def _drawn(name: str) -> list[str]:
    return "".join(sign for sign in name if seen.shows(sign) or sign.isspace()).split()


def _said(one: Bringing) -> str:
    if person_answer.of(one.task) != one.answer:
        return TAKEN
    step = person_answer.step(one.task)[0]
    return OWN_GIVEN if step in (OWN_GIVEN, OWN_WORKS) else own_proof.said(one.task, one.answer)[0]


def _enters(one: Bringing, entered: bool) -> None:
    own_proof.enters(one.task, one.answer, entered)


def _leaves(one: Bringing) -> None:
    person_give.leaves(one.task, one.answer)


def _lives(task: Task) -> bool:
    pid, began = person_box.process_of(task.key)
    if pid is None and not task.key.startswith(person_answer.OWN_TOOL):
        return True
    known = processes.every().get(pid) if isinstance(pid, int) else None
    return (known is not None and known.began == began) or any(claude.in_background_as(each) for each in person_box.conversations(task.key))


def _can_come_back(task: Task, answer: Answer) -> bool:
    return answer.how in COME_BACK and bool(answer.own or answer.ran) and task.key != person_box.NO_SESSION and (person_answer.step(task)[0] == OWN_LEFT or not person_answer.is_read(task))


def _short(answer: Answer) -> str:
    return {person_answer.CHOSEN: f"[{answer.option}] {visible(answer.text)}", person_answer.WORDS: visible(answer.text)}.get(answer.how, "removed without an answer")


def _standing(one: Bringing) -> str:
    if one.entered:
        return IS_SENT_NOW
    if one.why:
        return WRITTEN_BUT.format(why=one.why)
    return WRITTEN if one.stands else IS_ON_ITS_WAY


def _name_in(text: str, name: str) -> str:
    _, _, frame, _ = host_tab._frame(text, name)
    return (frame["name"] or "") if frame else ""


def _another(text: str, name: str) -> str:
    drawn = host_tab._shown(text, name)
    return visible(drawn) if drawn and drawn != name else ""


def _is_elsewhere(windows: list[list[str]], name: str, one: Bringing) -> bool:
    return any((word := host_tab._attached(words)) and (word == one.job.casefold() or host_tab._can_show(words, name, one.session.id)) for words in windows)


def _has_list(windows: list[list[str]]) -> bool:
    return any(words[1:2] == ["agents"] for words in windows)


def _first(why: str) -> str:
    return why.partition(". ")[0]


def place_of(text: str, name: str, mark: str, prompt: str) -> str:
    plain, top, frame, _ = host_tab._frame(text, name)
    if frame is None or frame["name"] != name or host_tab._stashed(plain, top):
        return HIDDEN
    if is_whole(text, name, prompt):
        return WHOLE
    if any(mark in line for line in plain[top + 1 : -1]) or frame["mark"]:
        return CHANGED
    return SENT if any(mark in line for line in plain[:top]) else GONE


def is_whole(text: str, name: str, done: str) -> bool:
    plain, top, frame, _ = host_tab._frame(text, name)
    if frame is None or frame["name"] != name or frame["mark"] or "↓" in plain[-1]:
        return False
    first, *others = plain[top + 1 : -1]
    shown = own_prompt.shown(" ".join((first.removeprefix("❯"), *others)))
    return bool(shown) and shown == own_prompt.shown(done)


def holds(text: str, name: str, prompt: str) -> bool:
    plain, top, *_ = host_tab._frame(text, name)
    return own_prompt.shown(prompt) in own_prompt.shown(" ".join(plain[top + 1 : -1]))


def _within[Found](limit: float, look: Callable[[], Found | None]) -> Found | None:
    until = time.monotonic() + limit
    while not (found := look()):
        if time.monotonic() > until:
            return None
        time.sleep(LOOK_EVERY / 2)
    return found
