import select
import sys
import time
from collections.abc import Callable
from typing import NamedTuple

from steer_it import cockpit, cockpit_log, cockpit_state, cockpit_words as words, privacy, seen
from steer_it.cockpit_rules import KEY, QUIET_FOR, GONE, UNSURE, Asked, HandOver, Place, Refusal, Rules, Shown
from steer_it.session import Session

LEAST_ROOM = 54
NOTHING = ". Your key did nothing"
DID = {"open": "opened the tab", "close": "closed the tab", "send": "sent a text to"}


class Chosen(NamedTuple):
    key: cockpit.Key
    told: dict


class Acting:
    def __init__(self, actions: HandOver, clock: Callable[[], float] = time.monotonic) -> None:
        self.actions, self.clock = actions, clock
        self.rules = Rules(clock())
        self.chosen: Chosen | None = None
        self.was_away = False
        self.stamp, self.newest = cockpit_log.stamp(), _newest()

    def key(self, key: str) -> bool:
        return self.rules.key(key, self.clock())

    def away(self, away: bool) -> None:
        if away or self.was_away:
            self.rules.touched(self.clock())
        self.was_away = away

    def resized(self) -> None:
        self.rules.touched(self.clock())

    def text(self, room: int) -> str:
        if (shown := self.rules.shown) is None:
            return ""
        before, after = f'{shown.who} {shown.did} "', f'", {shown.at}{NOTHING if self.rules.held_back else ""}'
        return before + cockpit.clip(shown.name, max(room - cockpit.width_of(before + after), 0)) + after

    def look(self) -> None:
        if (stamp := cockpit_log.stamp()) == self.stamp:
            return
        self.stamp, before, self.newest = stamp, self.newest, _newest()
        if (newest := self.newest) and newest != before:
            self.rules.told(Shown(newest["who"], newest["name"], time.strftime("%H:%M"), DID[newest["action"]]), self.clock())

    def take(self, view: cockpit.View, place: Callable[[], Place]) -> None:
        if (asked := self.actions.take()) is not None and (refusal := self._starts(asked, view, place)) is not None:
            self.actions.done({"code": refusal.code, "wait": refusal.wait})

    def _starts(self, asked: Asked, view: cockpit.View, place: Callable[[], Place]) -> Refusal | None:
        if refusal := self.rules.busy(place(), self.clock()):
            return refusal
        row = _found(view, asked.action)
        if isinstance(row, str):
            return Refusal(row)
        if not row.waits and any(each.waits for each in view.rows):
            return Refusal(words.HELD)
        if not asked.still_waits():
            return Refusal(GONE)
        if select.select([sys.stdin], [], [], 0)[0]:
            return Refusal(KEY, int(QUIET_FOR))
        told = cockpit_state.chosen(row)
        name = f"{told['tool']} {told['number']}" if _private(row.session) else seen.clean(row.session.name or row.session.id, cockpit_log.LONGEST_NAME)
        try:
            cockpit_log.keep({"action": "choose", "who": asked.who, **({"tool": told["tool"], "number": told["number"]} if _private(row.session) else {"name": name})})
        except OSError:
            return Refusal(words.LOG)
        view.choose(row.number)
        self.rules.changed(Shown(asked.who, name, time.strftime("%H:%M")))
        self.chosen = Chosen(row.key, told)
        return None

    def drawn(self, view: cockpit.View) -> None:
        self.rules.drawn(self.clock())
        if self.chosen is None:
            return
        row, chosen, self.chosen = view.selected(), self.chosen, None
        self.actions.done({"chosen": chosen.told} if row is not None and row.key == chosen.key else {"code": UNSURE, "wait": None})


def _newest() -> dict | None:
    return next((each for each in reversed(cockpit_log.last()) if each["action"] in DID and each.get("who") == cockpit_log.LEAD and "name" in each), None)


def _found(view: cockpit.View, action: dict) -> cockpit.Row | str:
    if action.get("role"):
        return view.leads("orchestrator") or words.NO_LEAD
    if action.get("next_waiting"):
        row = view.wait_besides(view.chosen) or view.selected()
        return row if row is not None and row.waits else words.NO_WAIT
    name = action["name"]
    rows = [row for row in view.rows if _is(row.session, name)]
    hidden = [row for row in view.hidden if _is(row.session, name)]
    if len(rows) + len(hidden) > 1:
        return words.TWO
    return rows[0] if rows else words.HIDDEN if hidden or any(_is(session, name) for session in view.folded) else words.NOBODY


def _is(session: Session, name: str) -> bool:
    return name == session.tab_name if _private(session) else name in (session.name, session.id)


def _private(session: Session) -> bool:
    return session.tool in privacy.CODEX_OR_COPILOT_TOOLS
