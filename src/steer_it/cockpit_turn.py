from collections.abc import Callable
from typing import NamedTuple

from steer_it import board, cockpit, cockpit_words as words, controls, openings, scene, spotlight

SHOW, SET, SCROLL, BACK, LOAD, PRESS = "show", "set", "scroll", "back", "load", "press"
CARDS, BOARD, GOALS, SESSIONS = "cards", "board", "goals", "sessions"
ACTIONS = (SHOW, SET, SCROLL, BACK, LOAD, PRESS)
INSTALLED = "installed"
PAGES = (CARDS, BOARD, GOALS)
SETTINGS = {"usage": "usage", "details": "details", "changes": "changes", "ended": "ended", "helpers": "helpers", "idle": "idles"}
FARTHEST = 1000
VALUES = {
    SHOW: PAGES,
    SET: tuple(f"{name} {state}" for name in SETTINGS for state in ("on", "off")),
    SCROLL: ("list up", "list down", "goals up", "goals down"),
    BACK: (GOALS, SESSIONS),
    LOAD: (INSTALLED,),
    PRESS: tuple(key for key in controls.KEYS if any(key in action.keys for action in controls.ACTIONS if action.command == controls.PRESS)),
}


class NotDone(Exception):
    pass


class Turn(NamedTuple):
    value: str
    says: str
    run: Callable[[], object]


class Newer(NamedTuple):
    here: bool
    starts: bool
    sure: Callable[[], bool]
    new: str
    load: Callable[[], object]
    answers: Callable[[], int] = lambda: 0


def known(found: dict) -> bool:
    match found:
        case {"op": "show", "page": str(page), **rest}:
            return page in PAGES and not rest
        case {"op": "set", "name": str(name), "on": bool(), **rest}:
            return name in SETTINGS and not rest
        case {"op": "scroll", "by": int(by), **rest}:
            return type(by) is int and 0 < abs(by) <= FARTHEST and not rest
        case {"op": "press", "key": str(name), **rest}:
            return name in controls.KEYS and not rest
        case {"op": "back" | "load", **rest}:
            return not rest
    return False


def plan(action: dict, view: cockpit.View, goals: openings.Goals, columns: int, rows: int, newer: Newer) -> Turn | str | None:
    match action["op"]:
        case "load":
            return _load(newer)
        case "show":
            return _show(action["page"], view, goals, columns, rows)
        case "set":
            return _set(action["name"], action["on"], view)
        case "scroll":
            return _scroll(action["by"], view, goals, columns, rows)
    return _back(view, goals)


def part(view: cockpit.View, goals: openings.Goals) -> dict | None:
    if goals.open:
        return {"first": goals.scroll + 1, "last": goals.scroll + goals.page + 1, "of": goals.last + goals.page + 1} if goals.scrolls and goals.last else None
    return view.scroll.part()


def _load(newer: Newer) -> Turn | str | None:
    if not newer.here:
        return words.NO_TABS_HERE
    if newer.starts:
        return words.STARTS
    if newer.answers():
        return words.ANSWER_WAITS
    if not newer.sure():
        return words.LOOKS
    return Turn(INSTALLED, f"loads STEER-IT {newer.new}", newer.load) if newer.new else None


def _show(page: str, view: cockpit.View, goals: openings.Goals, columns: int, rows: int) -> Turn | str | None:
    if page == GOALS:
        chosen = view.selected()
        return None if goals.open else Turn(GOALS, "opened the goals", lambda: goals.turn(chosen.project if chosen else ""))
    large = spotlight.fits(columns, rows)
    if not large and (page == CARDS or not board.fits(columns, rows)):
        return words.ROOM
    if view.lists or view.changes:
        return words.AWAY
    if page == BOARD and not view.rows:
        return words.EMPTY
    if not goals.open and (not large or view.boards() is (page == BOARD)):
        return None

    def turn() -> None:
        _close(goals)
        view.board = page == BOARD if large else view.board

    return Turn(page, f"opened the {page}", turn)


def _set(name: str, on: bool, view: cockpit.View) -> Turn | str | None:
    if getattr(view, SETTINGS[name]) is on:
        return None
    if on and (empty := {"ended": words.NO_ENDED, "helpers": words.NO_HELPER, "idle": words.NO_IDLE}.get(name)):
        there = {"ended": view.foldable, "helpers": lambda: bool(view.hidden), "idle": lambda: bool(view.tucked or view.folds)}[name]
        if not there():
            return empty
    state = "on" if on else "off"
    return Turn(f"{name} {state}", f"turned {name} {state}", lambda: setattr(view, SETTINGS[name], on))


def _scroll(by: int, view: cockpit.View, goals: openings.Goals, columns: int, rows: int) -> Turn | str | None:
    way = "down" if by > 0 else "up"
    if goals.open:
        if not goals.scrolls:
            return words.ROOM
        there = min(max(goals.scroll + by, 0), goals.last)
        return None if there == goals.scroll else Turn(f"goals {way}", "scrolled the goals", lambda: goals.move(by))
    if not scene.fits(columns, rows):
        return words.ROOM
    return Turn(f"list {way}", "scrolled the list", lambda: view.scroll.move(by)) if view.scroll.moves(by) else None


def _back(view: cockpit.View, goals: openings.Goals) -> Turn | None:
    if goals.open:
        return Turn(GOALS, "closed the goals", lambda: _close(goals))
    if not view.away:
        return None

    def turn() -> None:
        view.board = view.board and not view.boards()
        view.details = view.changes = view.ended = False

    return Turn(SESSIONS, "went back", turn)


def _close(goals: openings.Goals) -> None:
    if goals.open:
        goals.turn("")
