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

from steer_it import bring_kept, claude, engine, host_tab, input_rows, opening, own_prompt, own_proof, person_answer, person_box, person_give, processes, seen, up_tab
from steer_it.person_answer import OWN_GIVEN, OWN_SENDS, OWN_TOLD, OWN_WORKS, Answer
from steer_it.person_box import Task
from steer_it.session import Kind, Session, SourceError, visible

FAILED = (engine.EngineError, SourceError, OSError, subprocess.SubprocessError, ValueError)
LOOK_EVERY, HEAVY_EVERY = 0.2, 1.0
PIECE = 300
DRAWN_WITHIN, GONE_WITHIN, ENDS_WITHIN = 2.0, 5.0, 12.0
WORKS_WITHIN, NEXT_AFTER = 60.0, 10.0
WHOLE, CHANGED, SENT, GONE, HIDDEN = "whole", "changed", "sent", "gone", "hidden"
TAKEN = "another answer is the one that counts"
ENDED = "this session does not run now"
WORKS = "the session works"
ASKS = "the session asks something in its own tab"
NOT_KNOWN = "STEER-IT cannot tell if the session rests"
OPENS = "the tab of the session opens"
SAME_NAME = "another session has the same name, so STEER-IT cannot tell their tabs apart. Give one of them another name"
SEVERAL = "more than one tab shows this session. Close all but one"
IN_FRONT = "the tab of the session is in front of you"
NOT_BY_ID = "the tab that shows this session was not opened for exactly this session. Close that tab, then STEER-IT opens its own"
NOT_SEEN = "STEER-IT does not see the input line of the session in its tab. The tab still opens, or it shows the list of sessions, another session or a menu. Go to that tab and look"
IN_A_LIST_TAB = "another tab with claude agents can show this session. Close that tab, then STEER-IT opens its own"
NARROW = "its tab is too small to show the whole message. Make the window larger"
ELSEWHERE = "another terminal shows this session too. Close it there"
IN_A_LIST = "{why}, or an open list of claude agents shows it in another size"
NO_TABS = "the tabs of STEER-IT do not answer now"
FAULT = "STEER-IT met a fault of its own ({kind})"
CHANGES = "its tab changes now"
ANOTHER_FIRST = "another answer goes to this session first"
OTHER_COCKPIT = "another open cockpit of STEER-IT brings it"
STARTS_SOON = "goes out in {seconds} s"
WAITS = "waits: {why}"
IS_ON_ITS_WAY = "goes into the input line of the session now"
IS_STASHED = "a stashed draft stands above the input line. Ctrl+S brings it back"
SHOWS_ANOTHER = "its tab shows the session {other} now, and the text can stand in the input line there"
NOT_SENT = "not sent yet: it stands in the input line of {name}"
SEND_IT = "Your answer stands in the input line of {name}. Enter opens it, Enter there sends it. It is not sent yet."
NOT_SEEN_NOW = "not sent yet, and STEER-IT does not see it now: {why}"
WROTE_IT = "It is not sent yet. STEER-IT wrote your answer into the input line of {name} and does not see it there now: {why}."
A_PART = "not sent yet, and only a part of it is written: {why}"
HOLDS_A_PART = "It is not sent yet. A part of your answer stands in the input line of {name}, so do not send it now. STEER-IT writes the rest when this ends: {why}."
BROKEN = "not sent yet: a part of it stands in the input line of {name}"
CLEAR_IT = "It is not sent yet. A part of your answer, or a text that is not the same any more, stands in the input line of {name}. STEER-IT writes no more of it. Clear it there, then this task opens again."
NOT_SURE = "not certain that it arrived"
LOOK_THERE = "It is not certain that the session got this answer. Look into its tab. {keys}"
KEYS = "If the text still stands in the input line, send it there or clear it. Then [x] says that the answer arrived, and [u] opens the task again. STEER-IT does not write it again by itself."
NO_REPORT = "This session does not report to STEER-IT what it gets, so it is not certain that it got this answer. Look into its tab. {keys}"
CAME_UNRESTED = "You sent this answer at {at}, and STEER-IT has no proof that the session rested then. A turn ran, or the last turn was stopped. So it is not certain that the session took it as your answer. Look into its tab. {keys}"
CAME_CHANGED = "the session got a changed text at {at}"
NOT_YOUR_TEXT = "The session got a text at {at} that is not exactly your answer, so it does not count. Look into its tab. {keys}"
ONE_MORE = " Another text for this task still stands in the input line of {name}. Clear it there, and do not send it."
REMOVED_THERE = "Your answer did not go out, because its text is not in the input line of {name} any more. The session did not get it. Answer again."
CLEAR_THERE = " A part of the text can stand in the input line of {other}. Clear it there."
RETURNED = "Your answer to this task did not go out before STEER-IT closed. Answer again."
GIVEN_AT = "given to the session at {at}"
WORKS_SINCE = "the session works on it since {at}"
YOU_SAID = "you said at {at} that it arrived"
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
    broken: bool = False
    extra: bool = False
    name: str = ""
    other: str = ""
    rested: object = None
    opened: str = ""
    entered: bool = False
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
    opens: Callable[[], object]


def of(by_agent: bool, hosting: engine.Engine | None, wake: Callable[[], None]) -> "Bringer | None":
    return None if by_agent else Bringer(hosting, wake)


class Bringer:
    def __init__(self, hosting: engine.Engine | None, wake: Callable[[], None]) -> None:
        self.hosting, self.wake = hosting, wake
        me = processes.every().get(os.getpid())
        self.me = (me.pid, me.began) if me else None
        self.brought: list[Bringing] = []
        self.returned: dict[tuple[str, int], str] = {}
        self.removed: set[tuple[str, int]] = set()
        self.words: dict[tuple[str, int], str] = {}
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
        known = processes.every().get(session.pid or 0)
        with self._guard:
            self.brought.append(Bringing(task, answer, session, prompt, mark, known.began if known else 0))
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._works, daemon=True)
                self._worker.start()
        return True

    def forget(self, task: Task) -> None:
        with self._guard:
            self.brought = [one for one in self.brought if one.id != (task.key, task.number)]

    def waiting(self) -> int:
        with self._guard:
            return sum(not one.given and not one.stands and not one.extra for one in self.brought)

    def warns(self, knows: bool) -> bool:
        return bool(self.waiting()) and not knows

    def says(self, task: Task, answer: Answer) -> str:
        step, at = person_answer.step(task)
        one = self._of(task, answer)
        if step == OWN_SENDS:
            if self.is_unsure(task, answer):
                return _unsure(task, answer)[0]
            return _standing(one)[0] if one else WAITS.format(why=OTHER_COCKPIT)
        if step:
            return {OWN_GIVEN: GIVEN_AT, OWN_WORKS: WORKS_SINCE, OWN_TOLD: YOU_SAID}[step].format(at=f"{datetime.fromtimestamp(at):%H:%M}")
        if one is None:
            return WAITS.format(why=OTHER_COCKPIT)
        if not answer.is_ready():
            return STARTS_SOON.format(seconds=math.ceil(answer.ready_in()))
        return WAITS.format(why=one.why) if one.why else IS_ON_ITS_WAY

    def tells(self, task: Task, answer: Answer) -> str:
        if self.is_unsure(task, answer):
            return f"{_unsure(task, answer)[1]}{self._one_more(task)}"
        if (one := self._of(task, answer)) and person_answer.step(task)[0] == OWN_SENDS:
            return _standing(one)[1]
        said = self.says(task, answer)
        return f"{said[:1].upper()}{said[1:]}.{self._one_more(task)}"

    def _one_more(self, task: Task) -> str:
        one = self._of(task)
        return ONE_MORE.format(name=one.name) if one and one.extra else ""

    def is_unsure(self, task: Task, answer: Answer) -> bool:
        if answer.own is None or person_answer.step(task)[0] != OWN_SENDS:
            return False
        if own_proof.said(task, answer)[0]:
            return True
        one = self._of(task, answer)
        return self._is_left(answer.own) if one is None else not one.on_its_way

    def still_holds(self, session: Session | None) -> str:
        known = processes.every().get((session.pid if session else 0) or 0)
        about = claude.of_process(known.pid, known.began) if known else {}
        name, job = about.get("name"), about.get("jobId")
        if session is None or not isinstance(name, str) or not name or not isinstance(job, str) or not job:
            return ""
        with contextlib.suppress(*FAILED):
            tab = host_tab.of(session.id, job, name, session.pid or 0)
            return visible(name) if tab and not tab.waits and (found := host_tab.read(tab, name)) and (found.typed or found.doubt) else ""
        return visible(name)

    def opens_again(self, task: Task, answer: Answer) -> None:
        self.keeps(task, answer)
        if second := own_proof.stopped(task, answer):
            self.keeps(task, second)
        person_give.open_again(task, answer)
        self.forget(task)

    def starts_over(self, task: Task) -> None:
        self.removed.discard((task.key, task.number))
        self.returned.pop((task.key, task.number), None)

    def arrived(self, task: Task, answer: Answer) -> None:
        person_give.only_a_person()
        person_give.own_step(task, answer, OWN_TOLD, time.time())
        self.forget(task)

    def keeps(self, task: Task, answer: Answer) -> None:
        if answer.how == person_answer.WORDS:
            self.words[task.key, task.number] = answer.text

    def take_in(self, tasks: list[tuple[Task, Answer]]) -> bool:
        found = False
        left = [(task, answer) for task, answer in tasks if answer.own and not person_answer.is_read(task) and self._of(task) is None and self._is_left(answer.own)]
        for task, answer in left:
            with contextlib.suppress(SourceError, OSError):
                person_give.take_back(task, answer)
                self.keeps(task, answer)
                self.returned[task.key, task.number] = RETURNED
                found = True
        return found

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
        return one.typing is None and (bool(person_answer.step(one.task)[0]) or person_answer.of(one.task) != one.answer)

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
            one.on_its_way = one.typing is not None
        if one.why not in (WORKS, "") and one.typing is None:
            one.looks_at = time.monotonic() + HEAVY_EVERY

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
        return Steps(partial(person_give.begin_own, one.task, one.answer, one.mark, one.prompt), partial(person_give.not_begun, one.task, one.mark), partial(_said, one), partial(person_give.open_again, one.task, one.answer))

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
        one.job, windows = attached, _others(tab.program)
        if _is_elsewhere(windows, name, one):
            return ELSEWHERE
        if self._is_in_front(tab):
            return IN_FRONT
        if why := host_tab.quiet(tab, name):
            return (IN_A_LIST if _has_list(windows) else "{why}").format(why=_first(why))
        text = self.hosting.drawn(tab.pane)[0]
        if not input_rows.fits(one.prompt, *self.hosting.measured(tab.pane)) or _name_in(text, name).endswith("…"):
            return NARROW
        if _name_in(text, name) != name:
            return NOT_SEEN
        host_tab.unlock(tab)
        one.name, one.rested = visible(name), about.get("statusUpdatedAt")
        one.typing = self._types(one, steps, tab, name)
        return ""

    def _types(self, one: Bringing, steps: Steps, tab: host_tab.Tab, name: str) -> Generator[str, None, str]:
        one.opened = self._opened(tab)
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
                    return (yield from self._watches(one, steps, tab, name, False))
                text, *at = found
                seen = one.mark if one.mark in text else ""
            while not self.hosting.type_at(tab.pane, piece, *at, seen):
                if not done:
                    steps.not_begun()
                    return CHANGES
                yield CHANGES
                if not (found := (yield from self._stands(one, steps, tab, name, done))):
                    return (yield from self._watches(one, steps, tab, name, False))
                text, *at = found
                seen = one.mark if one.mark in text else ""
            done += piece
        return (yield from self._watches(one, steps, tab, name, True))

    def _watches(self, one: Bringing, steps: Steps, tab: host_tab.Tab, name: str, is_all: bool) -> Generator[str, None, str]:
        until, one.broken = time.monotonic() + DRAWN_WITHIN, not is_all
        while True:
            about = self._about(one)
            name = str(about.get("name") or name)
            text = self.hosting.drawn(tab.pane)[0]
            place = place_of(text, name, one.mark, one.prompt) if about else ENDED
            if place == GONE and host_tab.read(tab, name).typed:
                place = CHANGED
            if said := steps.said():
                one.given = person_answer.step(one.task)[1] if said == OWN_GIVEN else 0.0
                one.extra = said == TAKEN and place in (WHOLE, CHANGED, HIDDEN)
                if one.extra:
                    yield ""
                    continue
                break
            rests, late = about.get("status") in claude.RESTS, time.monotonic() > until
            one.broken = one.broken or (place == CHANGED and not one.stands and late)
            if place == SENT:
                one.stands = False
                if late or one.broken:
                    break
            elif place == WHOLE or (place == CHANGED and (one.stands or one.broken)):
                one.stands = place == WHOLE or holds(text, name, one.prompt)
                one.broken = not one.stands
                one.rested = about.get("statusUpdatedAt") if rests else one.rested
                until = time.monotonic() + GONE_WITHIN
                if one.opened and one.stands:
                    self._presses(one, steps, tab, name)
            elif place == HIDDEN:
                until = time.monotonic() + GONE_WITHIN
            elif late:
                if place != GONE or not self._is_removed(one, about):
                    break
                with contextlib.suppress(SourceError):
                    self._opens(one, steps)
                    return ""
            one.looks_at = 0.0 if self._is_in_front(tab) or not (one.stands or one.broken) else time.monotonic() + HEAVY_EVERY
            yield self._hidden(one, about, text, name) if place == HIDDEN else ""
        one.stands = one.broken = one.extra = False
        return ""

    def _opened(self, tab: host_tab.Tab) -> str:
        try:
            return self.hosting.opened(tab.pane)
        except engine.EngineError:
            return ""

    def _presses(self, one: Bringing, steps: Steps, tab: host_tab.Tab, name: str) -> None:
        if self._opened(tab) != one.opened:
            one.opened = ""
            return
        if self._holds_back(one, tab, name) or (found := self._whole(tab, name, one.prompt)) is None or steps.said():
            return
        opened, one.opened, one.entered = one.opened, "", True
        one.entered = self.hosting.press_enter(tab.pane, opened, *found[1:], one.mark)

    def _is_removed(self, one: Bringing, about: dict) -> bool:
        return not one.entered and about.get("status") in claude.RESTS and one.rested is not None and about.get("statusUpdatedAt") == one.rested

    def _opens(self, one: Bringing, steps: Steps) -> None:
        self.keeps(one.task, one.answer)
        self.returned[one.id] = REMOVED_THERE.format(name=one.name) + (CLEAR_THERE.format(other=one.other) if one.other else "")
        self.removed.add(one.id)
        steps.opens()
        one.stands = one.broken = False

    def _hidden(self, one: Bringing, about: dict, text: str, name: str) -> str:
        if about.get("status") == claude.OPEN_BOX:
            return ASKS
        if other := _another(text, name):
            one.other = other
            return SHOWS_ANOTHER.format(other=other)
        plain, top, frame, _ = host_tab._frame(text, name)
        return IS_STASHED if frame and host_tab._stashed(plain, top) else NOT_SEEN

    def _stands(self, one: Bringing, steps: Steps, tab: host_tab.Tab, name: str, done: str) -> Generator[str, None, tuple[str, int, int] | None]:
        while why := self._holds_back(one, tab, name):
            if why == ENDED or steps.said():
                return None
            yield why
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


def _others(own: int) -> list[list[str]]:
    return [words for pid in processes.every() if pid != own and (words := host_tab._of_claude(host_tab._words(pid))) and "--json" not in words]


def _drawn(name: str) -> list[str]:
    return "".join(sign for sign in name if seen.shows(sign) or sign.isspace()).split()


def _said(one: Bringing) -> str:
    if person_answer.of(one.task) != one.answer:
        return TAKEN
    step = person_answer.step(one.task)[0]
    return OWN_GIVEN if step in (OWN_GIVEN, OWN_WORKS) else own_proof.said(one.task, one.answer)[0]


def _unsure(task: Task, answer: Answer) -> tuple[str, str]:
    said, moment = own_proof.said(task, answer)
    at = f"{datetime.fromtimestamp(moment):%H:%M}"
    if said == own_proof.CHANGED:
        return CAME_CHANGED.format(at=at), NOT_YOUR_TEXT.format(at=at, keys=KEYS)
    if said == own_proof.IN_A_TURN:
        return NOT_SURE, CAME_UNRESTED.format(at=at, keys=KEYS)
    pid, began = person_box.process_of(task.key)
    known = processes.every().get(pid) if isinstance(pid, int) else None
    return NOT_SURE, (NO_REPORT if known and known.began == began and not bring_kept.has_hook(known.pid) else LOOK_THERE).format(keys=KEYS)


def _standing(one: Bringing) -> tuple[str, str]:
    if one.why:
        row, page = (NOT_SEEN_NOW, WROTE_IT) if one.stands or one.broken else (A_PART, HOLDS_A_PART)
    else:
        row, page = (BROKEN, CLEAR_IT) if one.broken else (NOT_SENT, SEND_IT) if one.stands else (IS_ON_ITS_WAY, f"{IS_ON_ITS_WAY[:1].upper()}{IS_ON_ITS_WAY[1:]}.")
    return row.format(name=one.name, why=one.why), page.format(name=one.name, why=one.why)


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
