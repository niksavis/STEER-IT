import math
import threading
from collections import deque
from collections.abc import Callable
from typing import NamedTuple

QUIET_FOR = 10.0
TAB_RESTS_FOR = 300.0
HOLD_BACK_FOR = 2.0
STAYS_FOR = 3.0
START_WITHIN = 1.0
ANSWER_WITHIN = 4.0
MOST = 5
MOST_WITHIN = 10.0
STILL_WORK = ("\x1b", "q")
KEY, BOX, DOCKED, SMALL, KEYBOARD, ANOTHER, LIMIT, LATE, GONE, UNSURE, TAB = "key", "box", "docked", "small", "keyboard", "another", "limit", "late", "gone", "unsure", "tab"


class Refusal(NamedTuple):
    code: str
    wait: int | None = None
    row: str = ""


class Place(NamedTuple):
    box: bool = False
    docked: bool = False
    small: bool = False
    keyboard_here: bool | None = True
    tab_rests: float | None = None
    reads: bool = False


class Shown(NamedTuple):
    who: str
    name: str
    at: str
    did: str = "chose"
    why: str = ""


class Rules:
    def __init__(self, now: float) -> None:
        self.key_at = now
        self.drawn_at = -math.inf
        self.shown: Shown | None = None
        self.held_back = False
        self.stays_until = -math.inf

    def key(self, key: str, now: float) -> bool:
        self.key_at = now
        if now - self.drawn_at < HOLD_BACK_FOR:
            self.held_back = self.held_back or key not in STILL_WORK
            return key in STILL_WORK
        if now >= self.stays_until:
            self.shown, self.held_back = None, False
        return True

    def touched(self, now: float) -> None:
        self.key_at = now

    def changed(self, shown: Shown) -> None:
        self.shown, self.held_back, self.drawn_at, self.stays_until = shown, False, math.inf, -math.inf

    def told(self, shown: Shown, now: float) -> None:
        self.shown, self.held_back, self.stays_until = shown, False, now + STAYS_FOR

    def drawn(self, now: float) -> None:
        if self.drawn_at == math.inf:
            self.drawn_at = now

    def busy(self, place: Place, now: float, behind_a_tab: bool = False) -> Refusal | None:
        in_a_tab = behind_a_tab and not place.docked and place.tab_rests is not None
        if place.keyboard_here is None:
            return Refusal(KEYBOARD)
        if not in_a_tab and (place.docked or not place.keyboard_here):
            return Refusal(DOCKED)
        if place.box:
            return Refusal(BOX)
        if place.small:
            return Refusal(SMALL)
        if in_a_tab and place.tab_rests is not None:
            return Refusal(TAB, _seconds(left)) if (left := TAB_RESTS_FOR - max(place.tab_rests, 0)) > 0 else None
        return Refusal(KEY, _seconds(left)) if (left := self.key_at + QUIET_FOR - now) > 0 else None


class Limits:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.asked: dict[object, deque[float]] = {}

    def refuses(self, who: object, now: float) -> Refusal | None:
        with self.lock:
            self.asked = {each: times for each, times in self.asked.items() if now - times[-1] < MOST_WITHIN}
            times = self.asked.setdefault(who, deque(maxlen=MOST))
            left = times[0] + MOST_WITHIN - now if len(times) == MOST else 0
            if left > 0:
                return Refusal(LIMIT, _seconds(left))
            times.append(now)
            return None


class Asked(NamedTuple):
    action: dict
    who: str
    still_waits: Callable[[], bool]


class Handed(NamedTuple):
    asked: Asked
    answers: list[dict]


class HandOver:
    def __init__(self, wake: Callable[[], object]) -> None:
        self.wake = wake
        self.lock = threading.Condition()
        self.waiting: Handed | None = None
        self.running: Handed | None = None

    def ask(self, asked: Asked) -> dict | Refusal:
        handed = Handed(asked, [])
        with self.lock:
            if self.waiting is not None or self.running is not None:
                return Refusal(ANOTHER)
            self.waiting = handed
        self.wake()
        with self.lock:
            if not self.lock.wait_for(lambda: self.waiting is not handed, START_WITHIN):
                self.waiting = None
                return Refusal(LATE)
            if not self.lock.wait_for(lambda: handed.answers, ANSWER_WITHIN):
                return Refusal(UNSURE)
            return handed.answers[0]

    def take(self) -> Asked | None:
        with self.lock:
            if self.waiting is None:
                return None
            self.running, self.waiting = self.waiting, None
            self.lock.notify_all()
            return self.running.asked

    def done(self, answer: dict) -> None:
        with self.lock:
            if self.running is not None:
                self.running.answers.append(answer)
            self.running = None
            self.lock.notify_all()


def _seconds(left: float) -> int:
    return max(math.ceil(left), 1)
