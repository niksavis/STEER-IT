import select
import sys
import time
from collections.abc import Callable
from typing import NamedTuple

from steer_it import cockpit, cockpit_log, cockpit_state, cockpit_turn, cockpit_words as words, privacy, seen
from steer_it.cockpit_rules import KEY, QUIET_FOR, GONE, UNSURE, Asked, HandOver, Place, Refusal, Rules, Shown
from steer_it.session import Session

LEAST_ROOM = 54
LEAST_REASON = 20
NOTHING, HELD_BACK = ". Your key did nothing", ". Key held back"
DID = {"open": "opened the tab", "close": "closed the tab", "send": "sent a text to"}

Planned = Callable[[dict], cockpit_turn.Turn | Refusal | str | None]


class Chosen(NamedTuple):
    key: cockpit.Key
    told: dict


class Step(NamedTuple):
    about: dict
    shown: Shown
    run: Callable[[], object]
    chosen: Chosen | None = None


class Acting:
    def __init__(self, actions: HandOver, clock: Callable[[], float] = time.monotonic) -> None:
        self.actions, self.clock = actions, clock
        self.rules = Rules(clock())
        self.chosen: Chosen | None = None
        self.turned: bool | None = None
        self.own_goals = False
        self.was_away = False
        self.stamp, self.newest = cockpit_log.stamp(), _newest()

    def key(self, key: str) -> bool:
        self.own_goals = False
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
        if not shown.name:
            told, held = f"{shown.who} {shown.did}, {shown.at}", self.rules.held_back
            return told + next((said for said in (NOTHING, HELD_BACK) if held and cockpit.width_of(told + said) <= room), "")
        before, after = f'{shown.who} {shown.did} "', f'", {shown.at}{NOTHING if self.rules.held_back else ""}'
        told = before + cockpit.clip(shown.name, max(room - cockpit.width_of(before + after), 0)) + after
        return cockpit.clip(f"{told}, because: {shown.why}", room) if shown.why and room - cockpit.width_of(told) >= LEAST_REASON else told

    def look(self) -> None:
        if self.chosen or self.turned or (stamp := cockpit_log.stamp()) == self.stamp:
            return
        self.stamp, before, self.newest = stamp, self.newest, _newest()
        if (newest := self.newest) and newest != before:
            self.rules.told(Shown(newest["who"], newest["name"], time.strftime("%H:%M"), DID[newest["action"]], newest.get("reason", "")), self.clock())

    def take(self, view: cockpit.View, place: Callable[[], Place], planned: Planned) -> None:
        if (asked := self.actions.take()) is not None and (refusal := self._starts(asked, view, place, planned)) is not None:
            self.actions.done({"code": refusal.code, "wait": refusal.wait, **({"row": refusal.row} if refusal.row else {})})

    def _starts(self, asked: Asked, view: cockpit.View, place: Callable[[], Place], planned: Planned) -> Refusal | None:
        op, here = asked.action["op"], place()
        pressed = _change(asked, view, planned) if op == cockpit_turn.PRESS else None
        if isinstance(pressed, str | Refusal):
            return Refusal(pressed) if isinstance(pressed, str) else pressed
        if refusal := self.rules.busy(here if op == cockpit_turn.PRESS else here._replace(box=here.box or here.reads), self.clock(), op == cockpit_turn.LOAD):
            return refusal
        step = pressed if op == cockpit_turn.PRESS else _choice(asked, view) if op == cockpit_state.CHOOSE else _change(asked, view, planned)
        if isinstance(step, str | Refusal):
            return Refusal(step) if isinstance(step, str) else step
        if not asked.still_waits():
            return Refusal(GONE)
        if select.select([sys.stdin], [], [], 0)[0]:
            return Refusal(KEY, int(QUIET_FOR))
        if step is None:
            self.turned = False
            return None
        self.look()
        try:
            cockpit_log.keep(step.about)
        except OSError:
            return Refusal(words.LOG)
        try:
            step.run()
        except cockpit_turn.NotDone as error:
            return Refusal(str(error))
        if op in (cockpit_turn.SHOW, cockpit_turn.BACK):
            self.own_goals = asked.action.get("page") == cockpit_turn.GOALS
        self.rules.changed(step.shown)
        self.chosen, self.turned = step.chosen, None if step.chosen else True
        return None

    def leaves(self) -> str:
        self.turned = None
        self.actions.done({"loads": True})
        return self.rules.shown.who if self.rules.shown else ""

    def drawn(self, view: cockpit.View, screen: dict) -> None:
        self.rules.drawn(self.clock())
        chosen, turned, self.chosen, self.turned = self.chosen, self.turned, None, None
        if turned is not None:
            self.actions.done({"changed": turned, "screen": screen})
        elif chosen is not None:
            row = view.selected()
            self.actions.done({"chosen": chosen.told} if row is not None and row.key == chosen.key else {"code": UNSURE, "wait": None})


def _choice(asked: Asked, view: cockpit.View) -> Step | str:
    row = _found(view, asked.action)
    if isinstance(row, str):
        return row
    if not row.waits and any(each.waits for each in view.rows):
        return words.HELD
    told, private = cockpit_state.chosen(row), _private(row.session)
    name = f"{told['tool']} {told['number']}" if private else seen.clean(row.session.name or row.session.id, cockpit_log.LONGEST_NAME)
    about = {"action": "choose", "who": asked.who, **({"tool": told["tool"], "number": told["number"]} if private else {"name": name})}
    return Step(about, Shown(asked.who, name, time.strftime("%H:%M")), lambda: view.choose(row.number), Chosen(row.key, told))


def _change(asked: Asked, view: cockpit.View, planned: Planned) -> Step | Refusal | str | None:
    if asked.action["op"] not in (cockpit_turn.BACK, cockpit_turn.PRESS) and any(row.waits for row in [*view.rows, *view.hidden]):
        return words.HELD
    turn = planned(asked.action)
    return Step({"action": asked.action["op"], "who": asked.who, "value": turn.value}, Shown(asked.who, "", time.strftime("%H:%M"), turn.says), turn.run) if isinstance(turn, cockpit_turn.Turn) else turn


def _newest() -> dict | None:
    return next((each for each in reversed(cockpit_log.last()) if each["action"] in DID and each.get("who") in (cockpit_log.LEAD, cockpit_log.AGENT) and "name" in each), None)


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
    return name == privacy.tab_name(session.tab_name) if _private(session) else name in (session.name, session.id)


def _private(session: Session) -> bool:
    return session.tool in privacy.CODEX_OR_COPILOT_TOOLS
