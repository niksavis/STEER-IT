import subprocess
import time
from collections.abc import Callable

from steer_it import cockpit, engine, opening, person_page
from steer_it.engine import Handle
from steer_it.person_box import Task

LEAST_SESSION, LEAST_QUESTION = 8, 4
WHOLE = engine.alt(0)
NUMBERS = tuple(engine.alt(number) for number in range(1, 5))
SENT = "You answered {name}. Under F8 you can take it back until it is read"
CLOSE_FIRST = "Close the open form in the cockpit first"
SHOWS_FOR = 60
FAILED = (engine.EngineError, OSError, subprocess.SubprocessError, ValueError)


class Above:
    def __init__(self, opener: opening.Opener, tasks: person_page.Tasks, key_waits: Callable[[], bool] = lambda: False) -> None:
        self.opener, self.tasks, self.key_waits = opener, tasks, key_waits
        self.task: Task | None = None
        self.answered: tuple[Task, float] | None = None
        self.held_at: float | None = None
        self.known = False
        self.raised: Handle | None = None
        self.rested: Handle | None = None
        self.place: engine.Place | None = None
        self.share = self.room = 0

    @property
    def on(self) -> bool:
        return self.task is not None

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
            before, task = self.place, self.task
            place = hosting.place()
            self.known = True
            self._settle(hosting, place, asked, view, columns)
            self.place = hosting.place() if asked or self.raised else None
        except FAILED:
            self._stop()
            return False
        return (before or place) != (self.place or place) or place != (self.place or place) or task != self.task

    def _asked(self, view: cockpit.View) -> dict[Handle, Task]:
        found: dict[Handle, Task] = {}
        for task in self.tasks.asked:
            if task.asks and (row := self.tasks.asker(task, view).row) and (handle := self.opener.running(row.session)):
                found.setdefault(handle, task)
        return found

    def _settle(self, hosting: engine.Engine, place: engine.Place, asked: dict[Handle, Task], view: cockpit.View, columns: int) -> None:
        here = place.shown or place.docked
        self.rested = self.rested if place.shown == self.rested else None
        self.raised = self.raised if place.docked == self.raised else None
        task = asked.get(here) if here and here != self.rested else None
        tall = hosting.height() if task else 0
        stands = task is not None and tall - 1 >= LEAST_SESSION + LEAST_QUESTION
        turned_away = self.raised is not None and not place.above and place.shown != self.raised
        if turned_away or (place.shown and self.raised and not stands):
            hosting.undock()
            self.raised = None
            if place.shown is None:
                return self._stop()
        if here is None or task is None or not stands or not (place.shown or place.typing or place.above):
            if self.raised:
                hosting.lower()
                self.raised = None
            elif place.above:
                hosting.not_above()
            return self._stop()
        self.tasks.stand(task)
        share = tall - 1 - min(self.tasks.wants(view, columns), tall - 1 - LEAST_SESSION)
        if place.shown:
            if not hosting.stand_above(here, share):
                return self._stop()
            self.raised = here
        elif not place.above or not (place.typing or self.key_waits()):
            hosting.stand_above(here, share, coming=False)
        if place.shown or share != self.share or self.task is None:
            hosting.fit(share)
        self.share, self.room, self.task = share, tall - 1 - share, task
        return None

    def _stop(self) -> None:
        if self.on:
            self.tasks.leave()
            self.opener.tall = self.share = 0
        self.task = None

    def leave(self) -> Task | None:
        task = self.task
        self.opener.undock()
        self.raised = None
        self._stop()
        return task

    def back(self) -> None:
        if self.opener.hosting is None or not self.raised:
            return
        try:
            self.opener.hosting.lower()
        except FAILED:
            return
        self.raised = None
        self._stop()

    def press(self, key: str, view: cockpit.View) -> None:
        if key == WHOLE:
            self._whole()
        elif key in NUMBERS:
            self.answer(NUMBERS.index(key) + 1, view)

    def answer(self, number: int, view: cockpit.View) -> None:
        task, now = self.task, time.monotonic()
        if self.held_at is not None and now - self.held_at < person_page.HELD_FOR:
            self.held_at, self.tasks.told = now, person_page.AGAIN
            return
        asker = self.tasks.answer(number, view) if task else None
        if task is None or asker is None or self.opener.hosting is None:
            return
        self.answered, self.held_at = (task, now), time.monotonic()
        self.say(SENT.format(name=asker.name))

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

    def _whole(self) -> None:
        if self.opener.hosting is None or self.place is None:
            return
        try:
            self.opener.hosting.lower()
        except FAILED:
            return
        self.rested, self.raised = self.place.docked, None
        self._stop()

    def screen(self, view: cockpit.View, now: float, columns: int, rows: int) -> cockpit.Screen:
        return cockpit.Screen(self.tasks.above(view, now, columns, min(rows, self.room)), [], page="docked")
