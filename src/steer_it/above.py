import contextlib
import subprocess
import time
from collections.abc import Callable

from steer_it import cockpit, engine, guess_page, opening, person_answer, person_page
from steer_it.engine import Handle
from steer_it.guess_page import Guess
from steer_it.person_box import Task

LEAST_SESSION, LEAST_QUESTION = 8, 4
WHOLE = engine.alt(0)
NOT_ASKED = engine.alt(engine.NOT_ASKED)
NUMBERS = tuple(engine.alt(number) for number in range(1, 5))
SENT = "You answered {name}. Under F8 you can take it back until the session has it"
CLOSE_FIRST = "Close the open form in the cockpit first"
SHOWS_FOR = 60
LET_GO_FOR = 2.2
CLICKS_AGAIN = 1.0
NOT_SENT = "Your answer to {name} is not sent yet. F8 shows when it waits for your Enter"
LET_GO = "Read this question, then press again after 2 seconds"
FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)


class Above:
    def __init__(self, opener: opening.Opener, tasks: person_page.Tasks, key_waits: Callable[[], bool] = lambda: False) -> None:
        self.opener, self.tasks, self.key_waits = opener, tasks, key_waits
        self.task: Task | None = None
        self.guess: Guess | None = None
        self.hidden: dict[str, tuple[str, float | None, str]] = {}
        self.back_by = 0
        self.answered: tuple[Task, float] | None = None
        self.held_at: float | None = None
        self.known = False
        self.raised: Handle | None = None
        self.rested: Handle | None = None
        self.place: engine.Place | None = None
        self.share = self.room = 0

    @property
    def on(self) -> bool:
        return self.task is not None or self.guess is not None

    def moved(self) -> bool:
        if self.opener.hosting is None or self.place is None:
            return False
        try:
            return self.opener.hosting.place() != self.place
        except FAILED:
            return False

    def look(self, view: cockpit.View, columns: int) -> bool:
        hosting = self.opener.hosting
        if hosting is None:
            return False
        asked = self._asked(view)
        if not asked and self.place is None and self.known:
            return False
        try:
            before, stood = self.place, (self.task, self.guess)
            place = hosting.place()
            self.known = True
            self._settle(hosting, place, asked, view, columns)
            self.place = hosting.place() if asked or self.raised else None
        except FAILED:
            self._shows(None)
            return False
        return (before or place) != (self.place or place) or place != (self.place or place) or stood != (self.task, self.guess)

    def _asked(self, view: cockpit.View) -> dict[Handle, Task | Guess]:
        found: dict[Handle, Task | Guess] = {}
        for task in self.tasks.asked:
            if task.asks and (row := self.tasks.asker(task, view).row) and (handle := self.opener.running(row.session)):
                found.setdefault(handle, task)
        unread = {conversation for task in (*self.tasks.unsent, *self.tasks.sent) if (task in self.tasks.unsent and not person_answer.is_unproven(task)) or not person_answer.is_read(task) for conversation in self.tasks.owners.get(task.key, [])}
        for row in (*view.rows, *view.hidden, *view.beyond):
            if row.session.id not in unread and (guess := guess_page.of(row)) and (handle := self.opener.running(row.session)):
                found.setdefault(handle, guess)
        return found

    def _settle(self, hosting: engine.Engine, place: engine.Place, asked: dict[Handle, Task | Guess], view: cockpit.View, columns: int) -> None:
        here = place.shown or place.docked
        self.rested = self.rested if place.shown == self.rested else None
        self.raised = self.raised if place.docked == self.raised else None
        task = asked.get(here) if here else None
        if (isinstance(task, Guess) and self.hidden.get(task.key) == task.identity) or (isinstance(task, Task) and here == self.rested):
            task = None
        tall = hosting.height() if task else 0
        stands = task is not None and tall - 1 >= LEAST_SESSION + LEAST_QUESTION
        turned_away = self.raised is not None and not place.above and place.shown != self.raised
        if turned_away or (place.shown and self.raised and not stands):
            self._goes(hosting.undock)
            if place.shown is None:
                return
        if here is None or task is None or not stands or not (place.shown or place.typing or place.above):
            return self._goes(hosting.lower if self.raised else hosting.not_above if place.above else None)
        fits, was_away = self.share if self.on else 0, bool(place.shown) or not place.above
        guess = isinstance(task, Guess)
        comes = not guess and (was_away or task != self.task)
        self._shows(task, again=was_away)
        most = tall - 1 - LEAST_SESSION
        share = tall - 1 - min(guess_page.wants(task, columns, min(tall // 2, most), most) if isinstance(task, Guess) else self.tasks.wants(view, columns), most)
        if place.shown:
            if not hosting.stand_above(here, share, guess=guess):
                return self._shows(None)
            self.raised = here
        elif not place.above or not (place.typing or self.key_waits()):
            hosting.stand_above(here, share, coming=False, guess=guess)
        elif place.guess != guess:
            hosting.becomes(guess)
        if comes and hosting.just_pressed():
            self.held_at = time.monotonic()
        if place.shown or share != fits:
            hosting.fit(share)
        self.share, self.room = share, tall - 1 - share

    def _shows(self, found: Task | Guess | None, again: bool = False) -> None:
        task, guess = (found, None) if isinstance(found, Task) else (None, found)
        if task is not None:
            self.tasks.stand(task, again)
        elif self.task is not None:
            self.tasks.leave()
        if found is None and self.on:
            self.opener.tall = self.share = 0
        if again or guess is None or self.guess is None or guess.identity != self.guess.identity:
            self.back_by = 0
        self.task, self.guess = task, guess

    def _goes(self, way: Callable[[], None] | None) -> None:
        if way is not None:
            way()
            self.raised = None
        self._shows(None)

    def leave(self) -> Task | None:
        task = self.task
        self._goes(self.opener.undock)
        return task

    def to_the_page(self) -> Task | None:
        task = self.leave() or self.just_answered()
        if self.opener.hosting is not None:
            with contextlib.suppress(*FAILED):
                self.opener.hosting.free_keys()
        return task

    def back(self) -> None:
        if self.opener.hosting is not None and self.raised:
            with contextlib.suppress(*FAILED):
                self._goes(self.opener.hosting.lower)

    def stay(self) -> None:
        if self.opener.hosting is not None and self.place is not None and self.place.docked:
            with contextlib.suppress(*FAILED):
                self.opener.hosting.stand_above(self.place.docked, self.share, coming=False, guess=self.guess is not None)
        self.say(CLOSE_FIRST)

    def press(self, key: str, view: cockpit.View) -> None:
        if key == WHOLE:
            self._whole()
        elif key == NOT_ASKED:
            self._not_asked(view)
        elif key in NUMBERS:
            self.answer(NUMBERS.index(key) + 1, view)

    def answer(self, number: int, view: cockpit.View) -> None:
        task = self.task
        if self.guess is not None:
            return
        if self.held_at is not None and self.tasks.pressed_at() - self.held_at < LET_GO_FOR:
            self.held_at, self.tasks.told = time.monotonic(), LET_GO
            return
        asker = self.tasks.answer(number, view) if task else None
        if task is None or asker is None or self.opener.hosting is None:
            return
        self.held_at = time.monotonic()
        self.answered = task, self.held_at
        self.say((NOT_SENT if any((one.key, one.number) == (task.key, task.number) for one in self.tasks.unsent) else SENT).format(name=asker.name))

    def clicks_again(self) -> bool:
        return not self.on and self.held_at is not None and self.tasks.pressed_at() - self.held_at < CLICKS_AGAIN

    def say(self, words: str) -> None:
        if self.opener.hosting is None:
            return
        try:
            self.opener.hosting.tell(words)
        except FAILED:
            return

    def just_answered(self) -> Task | None:
        answered, self.answered = self.answered, None
        return answered[0] if answered and time.monotonic() - answered[1] < SHOWS_FOR else None

    def wheel(self, step: int) -> None:
        if self.guess is None:
            self.tasks.wheel(step)
        else:
            self.back_by += step

    def opens(self, key: str, from_its_page: bool) -> None:
        if from_its_page:
            self.hidden.pop(key, None)

    def _hide(self, guess: Guess) -> None:
        self.hidden[guess.key] = guess.identity
        if self.opener.hosting is not None:
            with contextlib.suppress(*FAILED):
                self._goes(self.opener.hosting.lower if self.raised else self.opener.hosting.not_above)

    def _not_asked(self, view: cockpit.View) -> None:
        if self.guess is None:
            return
        row = next((row for row in (*view.rows, *view.hidden, *view.beyond) if row.key == self.guess.key), None)
        if row is not None and (said := view.not_a_question(row)):
            self.held_at = time.monotonic()
            self.say(said)

    def _whole(self) -> None:
        if self.guess is not None:
            return self._hide(self.guess)
        if self.opener.hosting is not None and self.place is not None:
            with contextlib.suppress(*FAILED):
                self._goes(self.opener.hosting.lower)
                self.rested = self.place.docked

    def screen(self, view: cockpit.View, now: float, columns: int, rows: int) -> cockpit.Screen:
        if self.guess is not None:
            lines, self.back_by = guess_page.above(self.guess, now, columns, min(rows, self.room), self.back_by)
            return cockpit.Screen(lines, [], page="docked")
        return cockpit.Screen(self.tasks.above(view, now, columns, min(rows, self.room)), [], page="docked")
