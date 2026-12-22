import os
import threading
import time
from collections.abc import Callable
from enum import Enum

from steer_it import cockpit, move, move_tab, tracker
from steer_it.needs import visible
from steer_it.session import Group, Kind, Session, SourceError

REST = 0.4
AGAIN_AFTER = 3.0
STANDS_FOR = 60.0
LINK_READS = 5
ESCAPE, ENTER = "\x1b", ("\r", "\n")
GO, OPEN = "go to its window", "open it"
MODES = {move.MANUAL: "it asks you before each step", "auto": "it asks you less often", "plan": "it only plans", "dontAsk": "it refuses each step that is not allowed already"}
LOST = "Can get lost: text that you did not send, commands in the background that STEER-IT cannot see, a timer, a model or effort that you changed after the start."
KEEPS_ALL = "To lose nothing: type /background in its window. It then comes here by itself."
ONLY_A_PERSON = "Only a person can move a session. This cockpit runs inside an agent session."


class Step(Enum):
    LOOKS = "looks"
    OFFER = "offer"
    ALWAYS = "always"
    MOVES = "moves"
    HERE = "here"
    FAILED = "failed"


def is_outside(session: Session) -> bool:
    return session.tool == "claude" and session.kind is Kind.WINDOW and session.group is not Group.STOPPED and bool(session.id)


def _thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


class MoveOffer:
    def __init__(self, session: Session, can_go: bool, wake: Callable[[], None] = lambda: None, run: Callable[[Callable[[], None]], None] = _thread, clock: Callable[[], float] = time.monotonic) -> None:
        self.session = session
        self.name = visible(session.name or session.id[:8])
        self.can_go = can_go
        self.wake, self.run, self.clock = wake, run, clock
        self.step = Step.LOOKS
        self.offer = move.Offer(session.id, session.name)
        self.mode = move.MANUAL
        self.always_mode, self.closes = move.MANUAL, False
        self.old_tab: move_tab.OldTab | None = None
        self.tab_stays: str | None = None
        self.hand_closes = False
        self.fault = ""
        self.opens = session.id
        self.closed, self.told = False, ""
        self.kept_mode = True
        self.first = True
        self.busy = False
        self.result: Callable[[], None] | None = None
        self.looked_at = self.stands_since = clock()
        self.seen_at: float | None = None
        if any(variable in os.environ for variable in tracker.AGENTS):
            self._fail(ONLY_A_PERSON)
        else:
            self._look()

    @property
    def movable(self) -> bool:
        return self.step in (Step.OFFER, Step.ALWAYS) and not self.offer.why_not

    def seen(self) -> None:
        if self.seen_at is None:
            self.seen_at = self.clock()

    def poll(self, sessions: list[Session], links: dict[str, str]) -> None:
        if (result := self.result) is not None:
            self.result, self.busy = None, False
            result()
        now = self.clock()
        if self.step is Step.OFFER and (new := next((one for one in sessions if one.id and links.get(one.id) == self.session.id), None)):
            self.opens, self.kept_mode, self.tab_stays, self.old_tab = new.id, False, "", None
            self._turn(Step.HERE)
        elif self.step is Step.OFFER and self.offer.waits and not self.busy and now - self.looked_at >= AGAIN_AFTER:
            self._look()
        elif self.movable and now - self.stands_since >= STANDS_FOR:
            self.closed, self.told = True, f"the offer for {self.name} expired; nothing changed"

    def press(self, key: str) -> str:
        if key == ESCAPE:
            if self.step is Step.ALWAYS:
                self._turn(Step.OFFER)
            elif self.step is not Step.MOVES:
                self.closed = True
            return ""
        if self.seen_at is None or self.clock() - self.seen_at < REST or key not in self._keys():
            return ""
        turn = {**dict.fromkeys(cockpit.LEFT_RIGHT[:2], -1), **dict.fromkeys(cockpit.LEFT_RIGHT[2:], 1)}.get(key, 0)
        if key == "w":
            self.closed = True
            return GO
        if self.step is Step.HERE:
            return self._after(key)
        if self.step is Step.ALWAYS:
            self._always(key, turn)
        elif turn:
            self.mode = _next(self._modes(), self.mode, turn)
            self._changed()
        elif key == "a":
            self.always_mode, self.closes = move.always_mode(move.Offer("", "")), move.closes_tab()
            self._turn(Step.ALWAYS)
        elif key == "y":
            self._move(self.mode, False)
        return ""

    def _keys(self) -> set[str]:
        arrows = {*cockpit.LEFT_RIGHT}
        if self.step is Step.OFFER:
            return {*(("y", "a", *arrows) if self.movable else ()), *(("w",) if self.can_go else ())}
        if self.step is Step.ALWAYS:
            return {"y", "x", *arrows}
        if self.step is Step.HERE:
            return {*ENTER, *(("x",) if self._can_close() else ()), *(("a",) if move.setting() == move.ALWAYS else ())}
        return set()

    def _always(self, key: str, turn: int) -> None:
        if turn:
            self.always_mode = _next(move.CHOICES, self.always_mode, turn)
        elif key == "x":
            self.closes = not self.closes
        else:
            try:
                move.always(self.always_mode, self.closes)
            except (OSError, ValueError) as error:
                self._fail(f"The setting was not saved, and nothing moved: {error}")
                return
            self._move(move.always_mode(self.offer), self.closes)
            return
        self._changed()

    def _after(self, key: str) -> str:
        if key in ENTER:
            self.closed = True
            return OPEN
        if key == "a":
            try:
                move.save(move.ASK)
            except (OSError, ValueError) as error:
                self.fault = f"The setting was not saved: {error}"
            self._changed()
        elif self.old_tab is not None:
            self._close_tab(self.old_tab)
        return ""

    def _can_close(self) -> bool:
        return self.step is Step.HERE and self.old_tab is not None and self.tab_stays == ""

    def _modes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((self.offer.mode, *move.CHOICES)))

    def _turn(self, step: Step) -> None:
        self.step = step
        self._changed()

    def _changed(self) -> None:
        self.seen_at, self.stands_since = None, self.clock()

    def _fail(self, why: str) -> None:
        self.fault = why
        self._turn(Step.FAILED)

    def _do(self, work: Callable[[], Callable[[], None]]) -> None:
        self.busy = True

        def done() -> None:
            try:
                self.result = work()
            except (SourceError, OSError, ValueError) as error:
                why = str(error)
                self.result = lambda: self._fail(why)
            self.wake()

        self.run(done)

    def _look(self) -> None:
        self.looked_at = self.clock()

        def work() -> Callable[[], None]:
            try:
                offer = move.look(self.session.id)
            except (SourceError, OSError, ValueError):
                if self.first:
                    raise
                return lambda: None
            return lambda: self._looked(offer)

        self._do(work)

    def _looked(self, offer: move.Offer) -> None:
        if self.step not in (Step.LOOKS, Step.OFFER):
            return
        first, self.first = self.first, False
        if self.step is Step.OFFER and offer == self.offer:
            return
        self.offer, self.mode = offer, offer.mode
        self._turn(Step.OFFER)
        if first and not offer.why_not and not move.asks_first(offer):
            self._move(move.always_mode(offer), move.closes_tab())

    def _move(self, mode: str, closes: bool) -> None:
        self.mode = mode
        self._turn(Step.MOVES)
        offer = self.offer

        def work() -> Callable[[], None]:
            old = move_tab.find(offer.id)
            moved = move.here(offer, mode)
            stays = None if old is None else move_tab.close(old, offer.name) if closes else move_tab.why_stays(old)
            return lambda: self._moved(moved, old, stays)

        self._do(work)

    def _moved(self, moved: move.Moved, old: move_tab.OldTab | None, stays: str | None) -> None:
        self.old_tab, self.tab_stays, self.hand_closes = old, stays, moved.tab_stays
        self._turn(Step.HERE)

    def _close_tab(self, old: move_tab.OldTab) -> None:
        self.tab_stays = None
        self._changed()

        def work() -> Callable[[], None]:
            stays = move_tab.close(old, self.name)
            return lambda: self._tab_closed(stays)

        self._do(work)

    def _tab_closed(self, stays: str) -> None:
        self.tab_stays = stays
        self._changed()

    def title(self) -> str:
        return {Step.HERE: f"{self.name} is here now", Step.FAILED: f"{self.name} did not move", Step.ALWAYS: "Always move a session here"}.get(self.step, f"{self.name} runs in another window")

    def lines(self) -> list[str]:
        if self.step is Step.LOOKS:
            return ["STEER-IT looks at the session."]
        if self.step is Step.MOVES:
            return ["STEER-IT moves the session. This can take some seconds."]
        if self.step is Step.FAILED:
            return self.fault.splitlines()
        if self.step is Step.HERE:
            return self._here()
        if self.step is Step.ALWAYS:
            return [
                "From now on, Enter moves an idle session here without a question. STEER-IT still asks when it sees a running command.",
                LOST,
                f"It goes on in:  ‹ {self.always_mode} ›  {MODES[self.always_mode]}. A session that started in plan or dontAsk mode keeps that mode.",
                f"[x] Close its old tab too: {'yes' if self.closes else 'no'}. Only when one idle shell is left in it.",
                "To turn it back, press a after a move.",
            ]
        return self._offered()

    def _offered(self) -> list[str]:
        offer = self.offer
        by_hand = [] if self.can_go else ["To see it, go to its window yourself."]
        advice = [KEEPS_ALL if offer.advice == move.BY_BACKGROUND else f"{offer.advice}."] if offer.advice else []
        if offer.waits:
            return ["It works, waits for your answer, or runs a command in the background, so STEER-IT does not end it.", *advice, "This offer stays open and shows the move when the session is idle.", *by_hand]
        if offer.why_not:
            return [f"It cannot move here: {visible(offer.why_not)}.", *by_hand]
        started = ", as it started" if offer.mode_known and self.mode == offer.mode else ""
        move_lines = ["STEER-IT ends it there and opens the same conversation here.", f"It goes on in:  ‹ {self.mode} ›  {MODES[self.mode]}{started}"]
        return [*(["This ends: " + ", ".join(offer.lost) + ".", *advice] if offer.lost else []), *move_lines, LOST, *([] if offer.lost else advice)]

    def _here(self) -> list[str]:
        said = [f"It goes on in {self.mode} mode." if self.kept_mode else "It came by /background and kept its mode."]
        if self.old_tab is None:
            said += ["Its old window is still open. Close it by hand."] if self.hand_closes else []
        elif self.tab_stays is None:
            said.append("STEER-IT closes its old tab.")
        elif self.tab_stays == move_tab.GONE:
            said.append("Its old tab is closed.")
        else:
            said.append(f"Its old tab stays open: {visible(self.tab_stays)}." if self.tab_stays else "Its old tab is still open, with one idle shell in it.")
        return [*said, *([self.fault] if self.fault else [])]

    def keys(self) -> cockpit.Bar:
        go = [("w", GO)] if self.can_go else []
        if self.step is Step.OFFER:
            first = [("y", "move it here"), ("← →", "mode")] if self.movable else []
            return [*first, *go, *([("a", "always do this")] if self.movable else []), ("Esc", "close, nothing changes")]
        if self.step is Step.ALWAYS:
            return [("y", "save this and move it"), ("← →", "mode"), ("x", "old tab"), ("Esc", "back, nothing is saved")]
        if self.step is Step.HERE:
            return [("Enter", OPEN), *([("x", "close its old tab")] if self._can_close() else []), *([("a", "ask again from now on")] if move.setting() == move.ALWAYS else []), ("Esc", "close")]
        return [] if self.step is Step.MOVES else [("Esc", "close")]


def _next(choices: tuple[str, ...], now: str, turn: int) -> str:
    return choices[(choices.index(now) + turn) % len(choices)]


class Links:
    def __init__(self) -> None:
        self.known: dict[str, str] = {}
        self.reads: dict[str, int] = {}

    def of(self, sessions: list[Session]) -> dict[str, str]:
        found = {}
        for session in sessions:
            if session.tool != "claude" or not session.attach_id or session.group is Group.STOPPED:
                continue
            key = session.attach_id
            if not self.known.get(key) and self.reads.get(key, 0) < LINK_READS:
                self.reads[key] = self.reads.get(key, 0) + 1
                self.known[key] = move.came_from(key)
            if self.known.get(key):
                found[session.id] = self.known[key]
        return found
