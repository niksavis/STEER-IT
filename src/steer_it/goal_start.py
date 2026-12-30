import sys
import textwrap
import tomllib
from datetime import date
from pathlib import Path

from steer_it import goal, goal_request, goal_set, goal_yes, goals, json_answer, report, resolver
from steer_it.session import OnlyPerson, SourceError, ledger_write

COMMAND = "steer goal start --file FILE"
LARGEST, WIDTH = 262_144, 96
TERMINAL = "terminal"
TEXTS = ("title", "next", "reason", "proposed_by")
OF_A_PART = {"goal", "since", "records", *TEXTS}
OF_A_GOAL = OF_A_PART | {"project", "part"}


class Runs(SourceError):
    pass


def start(file: str) -> int:
    try:
        if goal_yes.in_agent():
            raise OnlyPerson(f"only a person says yes to a goal, so this does not run inside a coding agent. Run it yourself in the workspace: {COMMAND}. Open a new terminal for it, because a command with ! in the chat of an agent does not count")
        json_answer.no_question()
        if not goal_request.terminal():
            raise SourceError(f"{COMMAND} asks you, so it needs a terminal. Run it yourself, in a terminal in the workspace")
        root = resolver.workspace(Path.cwd())
        events = read(Path(file), root, date.today())
        ledger_write(root)
        goal_yes.fits(events, report._scanner())
        _new(root, events)
        print(_shown(root, events))
        said = goal_request.ask(f"Start {'this goal' if len(events) == 1 else f'these {len(events)} goals'}? yes or no: ")
    except KeyboardInterrupt:
        print("\nsteer: you stopped before an answer. No goal was started", file=sys.stderr)
        return goal_set.PENDING
    except goal_set.UNREADABLE as error:
        return json_answer.tell(error)
    if said not in goal_set.YES:
        print("No goal was started." if said in goal_set.NO else "That was not yes or no, so no goal was started.")
        return 0 if said in goal_set.NO else goal_set.PENDING
    return _kept(root, events)


def _kept(root: Path, events: list[goals.Event]) -> int:
    try:
        _new(root, events)
    except Runs as error:
        return json_answer.tell(error)
    except goal_set.UNREADABLE:
        pass
    try:
        kept = goal_yes.keep(root, events)
    except goal_set.UNREADABLE as error:
        print(f"steer: your yes could not be kept, so no goal was started: {error}", file=sys.stderr)
        return 1
    try:
        left = next((one for one in goal_yes.finish(root) if one.name == kept.name), None)
    except goal_set.UNREADABLE as error:
        left = goal_yes.Kept(kept.name, kept.at, kept.events, str(error) or type(error).__name__)
    if left:
        print(f"Your yes is kept on this computer. It is not in the task store yet: {left.why or goal_yes.NOT_YET}. The cockpit of STEER-IT tries again about every 30 seconds.")
    else:
        print("Started. Press b in the cockpit of STEER-IT to see the goals.")
    return 0


def read(file: Path, root: Path, today: date) -> list[goals.Event]:
    try:
        with file.open("rb") as opened:
            held = opened.read(LARGEST + 1)
        if len(held) > LARGEST:
            raise SourceError(f"{file.name} is too large for a file of goals")
        found = tomllib.loads(held.decode("utf-8"))
    except OSError as error:
        raise SourceError(f"{file.name} cannot be read: {error.strerror or type(error).__name__}") from None
    except ValueError as error:
        raise SourceError(f"{file.name} is no file of goals: {error}") from None
    given = found.pop("goal", None)
    if found or not isinstance(given, list) or not given:
        raise SourceError(f"{file.name} holds each goal as [[goal]] with title and goal, and nothing else")
    return [event for table in given for event in _with_parts(table, root, today)]


def _with_parts(table: object, root: Path, today: date) -> list[goals.Event]:
    first = _event(table, OF_A_GOAL, "", today)
    parts = table.get("part", []) if isinstance(table, dict) else []
    if not isinstance(parts, list):
        raise SourceError(f"write each part of the goal {first.title!r} as [[goal.part]]")
    if first.project:
        if not (goal.project_root(root, first.project) / ".git").exists():
            raise SourceError(f"the goal {first.title!r} names the project {first.project!r}, and the workspace {root.name} has no git repository with this name")
        if parts:
            raise SourceError(f"the goal {first.title!r} belongs to a project, so it has no parts. Only a goal of the workspace has parts")
    return [first, *(_event(part, OF_A_PART, first.goal, today) for part in parts)]


def _event(table: object, known: set[str], parent: str, today: date) -> goals.Event:
    if not isinstance(table, dict) or not isinstance(table.get("title"), str) or not isinstance(table.get("goal"), str):
        raise SourceError("each goal and each part needs a title and a goal, both as text")
    called = f"the goal {table['title']!r}"
    if unknown := sorted(set(table) - known):
        raise SourceError(f"{called} has {unknown[0]!r}, which STEER-IT does not know here")
    if wrong := next((name for name in (*TEXTS, "project") if not isinstance(table.get(name, ""), str)), None):
        raise SourceError(f"{called}: {wrong} is no text")
    records = table.get("records", [])
    if not isinstance(records, list) or not all(isinstance(record, str) for record in records):
        raise SourceError(f'{called}: write records as a list of task ids, such as ["shop-12"]')
    since = table.get("since", today)
    if type(since) is not date:
        raise SourceError(f"{called}: write since as a day without quotes, such as 2026-01-31")
    if since > today:
        raise SourceError(f"{called} starts on {since}, and that day has not come yet")
    texts = {name: table.get(name, "").strip() for name in (*TEXTS, "project")}
    return goals.checked(goals.Event(action=goals.STARTS, goal=goals.new_goal(), text=table["goal"].strip(), since=since.isoformat(), id=goals.new_yes(), parent=parent, records=tuple(records), by=TERMINAL, **texts))


def _new(root: Path, events: list[goals.Event]) -> None:
    waiting = [event for kept in goal_yes.waiting(root) for event in kept.shown()]
    history = goals.read(root, waiting)
    running = {(one.now.project, one.now.title) for one in history.goals if one.state == goals.RUNNING and not one.now.parent}
    seen = set()
    for event in events:
        key = event.project, event.title
        if not event.parent and key in running:
            raise Runs(f"the goal {event.title!r} runs already. No goal was started")
        if not event.parent and key in seen:
            raise SourceError(f"the file has the goal {event.title!r} twice. No goal was started")
        seen |= set() if event.parent else {key}


def _shown(root: Path, events: list[goals.Event]) -> str:
    return "\n".join(line for event in events for line in _told(root, event))


def _told(root: Path, event: goals.Event) -> list[str]:
    room = "    " if event.parent else ""
    head = "Part: " if event.parent else f"Goal of {event.project}: " if event.project else f"Goal of the workspace {root.name}: "
    facts = [("Next milestone", event.next), ("Named tasks", ", ".join(event.records)), ("Runs since", event.since), ("Reason", event.reason), ("Proposed by", event.proposed_by)]
    lines = [line for text in event.text.split("\n") for line in textwrap.wrap(text, WIDTH, break_long_words=False, break_on_hyphens=False) or [""]]
    return [f"{room}{head}{event.title}", *(f"{room}  {line}".rstrip() for line in lines), *(f"{room}  {name}: {text}" for name, text in facts if text), ""]
