import copy
from collections.abc import Callable
from dataclasses import dataclass, replace

from steer_it import cockpit, cockpit_turn, cockpit_words as words, consent, controls, engine, openings, opening, privacy, up_tab
from steer_it.cockpit_rules import Refusal
from steer_it.session import Group

UNDER = {"screen": ("screen", "sessions"), "tasks": ("tasks", "task", "task-text"), "docked": ("docked",), "beside": ("beside",), "goals": ("goals",)}
STROKES = {"Enter": "\r", "Up": cockpit.UP[0], "Down": cockpit.DOWN[0], "Home": cockpit.HOME[0], "End": cockpit.END[0], "Left": openings.LEFT_RIGHT[0], "Right": openings.LEFT_RIGHT[2]}
CLOSES = ("screen-close", "screen-close-again")
OF_THE_PERSON = ("tasks", "docked", "beside")
OTHER_KEYS = ("any other key", "any key")
A_TASK = "a task for the person"

Planned = cockpit_turn.Turn | Refusal | str | None


@dataclass
class Page:
    view: cockpit.View
    goals: openings.Goals
    opener: opening.Opener
    page: str
    box: str | None
    reading: bool


def shut(hosting: engine.Engine | None) -> str:
    try:
        if hosting is None or not opening.of_an_agent(hosting):
            return words.PERSONS
        return words.SEEN if hosting.attached() else ""
    except up_tab.FAILED:
        return words.NO_TABS


def started_by_an_agent(hosting: engine.Engine | None) -> bool:
    try:
        return hosting is not None and opening.of_an_agent(hosting)
    except up_tab.FAILED:
        return False


def plan(action: dict, page: Page, others: Callable[[dict], Planned]) -> Planned:
    if action["op"] != cockpit_turn.PRESS:
        return others(action)
    if code := shut(page.opener.hosting):
        return code
    name = action["key"]
    if (row := _row(name, page)) is None:
        return words.NO_MEANING
    does = DOES.get((row.name, name))
    if row.command != controls.PRESS or does is None:
        return Refusal(words.ONLY_PERSON if row.command == controls.PERSON else words.NOT_BY_PRESS, row=row.name)
    if row.name not in CLOSES and any(each.waits for each in [*page.view.rows, *page.view.hidden]):
        return words.HELD
    return does(page, name)


def _row(name: str, page: Page) -> controls.Action | None:
    states = (page.box,) if page.box else UNDER.get(page.page, ("sessions",))
    for state in states:
        for row in controls.ACTIONS:
            if row.state == state and name in row.keys and (row.name not in TRUE or TRUE[row.name](page, name)):
                return row
    return next((row for row in controls.ACTIONS if row.state in states and row.state != "sessions" and set(row.keys) & set(OTHER_KEYS)), None)


def _on_large(page: Page, name: str) -> bool:
    return name == "Space" and page.view.big and not page.reading


def _can_show(page: Page) -> bool:
    row = page.view.selected()
    return row is None or page.view.pictured() or (page.view.tabs and page.opener.opens(row.session))


def _is_its_screen(page: Page, name: str) -> bool:
    target = page.view.asking() or page.view.selected()
    return target is not None and target.key == page.view.chosen


def _in_herdr(page: Page) -> bool:
    row = page.view.selected()
    return row is not None and page.view.outside(row.session)


TRUE: dict[str, Callable[[Page, str], bool]] = {
    "cards-or-board": _on_large,
    "look": lambda page, name: not _on_large(page, name) and _can_show(page),
    "look-in-full": lambda page, name: not _on_large(page, name) and not _can_show(page),
    "write": lambda page, _: not _in_herdr(page),
    "write-in-herdr": lambda page, _: _in_herdr(page),
    "screen-close-again": _is_its_screen,
    "choose-orchestrator": lambda page, _: page.view.leads("orchestrator") is not None,
    "start-orchestrator": lambda page, _: page.view.leads("orchestrator") is None,
    "activity-off": lambda page, _: consent.read_sessions(),
    "activity-on": lambda page, _: not consent.read_sessions(),
}


def _turn(name: str, run: Callable[[], object]) -> cockpit_turn.Turn:
    return cockpit_turn.Turn(name, f"pressed {name}", run)


def _look(page: Page, name: str) -> Planned:
    row = page.view.selected()
    if row is None:
        return words.NONE_CHOSEN
    if row.session.tool in privacy.CODEX_OR_COPILOT_TOOLS:
        return words.PRIVATE

    def run() -> None:
        if page.opener.attend(row.session) or not page.view.pictured():
            raise cockpit_turn.NotDone(words.NOT_SHOWN)
        page.reading = True

    return _turn(name, run)


def _leave(page: Page, name: str) -> Planned:
    return _turn(name, lambda: setattr(page, "reading", False))


def _in_goals(page: Page, name: str) -> Planned:
    after = copy.copy(page.goals)
    after.press(STROKES[name])
    return None if vars(after) == vars(page.goals) else _turn(name, lambda: page.goals.press(STROKES[name]))


DOES: dict[tuple[str, str], Callable[[Page, str], Planned]] = {
    ("look", "l"): _look,
    ("look", "Space"): _look,
    ("screen-close", "Esc"): _leave,
    ("screen-close-again", "l"): _leave,
    ("screen-close-again", "Space"): _leave,
    ("goals-open-one", "Enter"): _in_goals,
    ("goals-line", "Up"): _in_goals,
    ("goals-line", "Down"): _in_goals,
    ("goals-end", "Home"): _in_goals,
    ("goals-end", "End"): _in_goals,
    ("goals-project", "Left"): _in_goals,
    ("goals-project", "Right"): _in_goals,
}


def told(lines: list[cockpit.Line], screen: dict) -> list[str] | None:
    private = screen["page"] == "screen" and screen["chosen"] and screen["chosen"]["tool"] in privacy.CODEX_OR_COPILOT_TOOLS
    return None if screen["box"] or screen["page"] in OF_THE_PERSON or private or privacy.own_view() else [line.text for line in lines]


def public(view: cockpit.View) -> cockpit.View:
    shown = copy.copy(view)
    shown.scroll = copy.copy(view.scroll)
    shown.tasks = ()
    shown.rows, shown.hidden, shown.beyond = ([_public(replace(row, session=replace(row.session, question="")) if row.key in view.boxes else row) for row in rows] for rows in (view.rows, view.hidden, view.beyond))
    shown.boxes = frozenset()
    return shown


def _public(row: cockpit.Row) -> cockpit.Row:
    told = {**row.told, "question": A_TASK} if row.told.get("open") and row.told.get("question") else row.told
    session = replace(row.session, asked="", open_call="")
    if session.group is Group.WAITING:
        session = replace(session, action="", latest=None)
    held = [prompt for prompt in row.prompts if prompt.get("answer")]
    return replace(row, told=told, session=session, prompts=held)


def without_tasks(bottom: list[cockpit.Line], tasks: list[cockpit.Line], count: int) -> list[cockpit.Line]:
    places = {id(line): at for at, line in enumerate(tasks)}
    return [line if (at := places.get(id(line))) is None else cockpit.Line("" if at else f" FOR YOU {count}") for line in bottom]
