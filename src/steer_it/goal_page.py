from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

from steer_it import goals, team
from steer_it.cockpit import BOLD, GREY, NO_GOAL, Line, clip, width_of
from steer_it.goals import Event, Goal, History
from steer_it.needs import visible
from steer_it.progress import Count, Progress
from steer_it.scene import laid

READING = "reading the goals"
NOT_READ = "the goals cannot be read"
HOW = "Press a to add one. To add several at once, write them in a file and run in a terminal: steer goal start --file FILE"
OLD_WORK = "Old and later work counts too, so this does not say how near the goal is."
MARKS = {goals.RUNNING: "●", goals.REACHED: "✓", goals.STOPPED: "■"}
DONE = {goals.STARTS: "set", goals.CHANGES: "changed", goals.REACHES: "confirmed as reached", goals.STOPS: "stopped"}
PLACES = {"terminal": ", in a terminal", "cockpit": ", in the cockpit"}
PERSON = ("", "operator")
STATE, TASKS, SINCE = 16, 14, 9
MOST_SEEN = 3
NOT_READ_AGAIN = f"{NOT_READ}. Press Enter to read again"
WHOLE = 99


@dataclass(frozen=True)
class Found:
    history: History | None = None
    why: str = ""
    waits: tuple[str, ...] = ()

    @property
    def words(self) -> str:
        return NOT_READ if self.why else READING if self.history is None else NO_GOAL

    @property
    def told(self) -> str:
        if self.why:
            return f"{NOT_READ_AGAIN}. Reason: {self.why}"
        return READING if self.history is None else f"{NO_GOAL}. Press a to add one"

    @property
    def notes(self) -> list[str]:
        history = self.history or History()
        told = [f"A stored yes waits: {why}" for why in self.waits]
        told += [f"{_many(history.unreadable, 'note')} of the goals cannot be read: changed later, or written by a newer STEER-IT"] if history.unreadable else []
        return told + ([f"{_many(len(history.ignored), 'change')} by an agent: only a person changes a goal, so it does not count"] if history.ignored else [])


@dataclass(frozen=True)
class Row:
    goal: Goal | None
    place: str
    depth: int = 0
    is_past: bool = False
    is_project: bool = False


@dataclass(frozen=True)
class Page:
    found: Found
    rows: tuple[Row, ...] = ()
    progress: Progress = field(default_factory=Progress)
    today: dict[str, str] = field(default_factory=dict)
    agreed: dict[str, str] = field(default_factory=dict)

    def tasks_of(self, goal: Goal) -> set[str]:
        return self.progress.tasks.covered(named_for(self.found.history or History(), goal))

    def count(self, goal: Goal) -> Count | None:
        named = named_for(self.found.history or History(), goal)
        return self.progress.tasks.count(named) if named else None


def rows(history: History | None, root: str, names: Iterable[str]) -> tuple[Row, ...]:
    history = history or History()
    seen: set[str] = set()

    def whole(goal: Goal, depth: int) -> list[tuple[Goal, int]]:
        if goal.id in seen or goal.now.project:
            return []
        seen.add(goal.id)
        return [(goal, depth), *(one for part in history.below(goal.id) for one in whole(part, depth + 1))]

    first = sorted((one for one in history.goals if not one.now.project), key=lambda one: history.find(one.now.parent) is not None)
    trees = [tree for one in first if (tree := whole(one, 0))]
    now = [Row(goal, root, depth) for tree in trees if any(_runs(goal) for goal, _ in tree) for goal, depth in tree]
    past = [(tree[0][0], [Row(goal, root, depth, True) for goal, depth in tree]) for tree in trees if not any(_runs(goal) for goal, _ in tree)]
    listed = [name for name in dict.fromkeys(names) if name != root]
    others = sorted({one.now.project for one in history.goals if one.now.project} - set(listed))
    projects = []
    for name in sorted([*listed, *others], key=lambda one: not any(_runs(goal) for goal in history.of(one))):
        held = history.of(name)
        running = [Row(one, name, is_project=True) for one in held if _runs(one)]
        projects += running or ([Row(None, name, is_project=True)] if name in listed else [])
        past += [(one, [Row(one, name, is_past=True, is_project=True)]) for one in held if not _runs(one)]
    past.sort(key=lambda one: one[0].now.at, reverse=True)
    return (*(now or [Row(None, root)]), *projects, *(row for _, tree in past for row in tree))


def _runs(goal: Goal) -> bool:
    return goal.is_split or goal.state == goals.RUNNING


def named_for(history: History, goal: Goal, seen: frozenset[str] = frozenset()) -> tuple[str, ...]:
    below = [one for one in history.below(goal.id) if one.id not in seen]
    if not goal.now.project and [one.id for one in history.goals if _runs(one) and not one.now.project and history.find(one.now.parent) is None] == [goal.id]:
        below += [one for one in history.goals if one.now.project and history.find(one.now.parent) is None]
    seen |= {goal.id, *(one.id for one in below)}
    return tuple(dict.fromkeys([*goal.now.records, *(record for one in below for record in named_for(history, one, seen))]))


def aims(today: dict[str, str], history: History | None, root: str) -> dict[str, str]:
    titles: dict[str, list[str]] = {}
    for goal in (history or History()).goals:
        if _runs(goal) and (goal.now.project or not goal.now.parent):
            titles.setdefault(goal.now.project or root, []).append(goal.now.title)
    standing = {name: "; ".join(held) for name, held in titles.items()}
    return today | {name: f"{held}. Today: {today[name]}" if today.get(name) else held for name, held in standing.items()}


def listed(page: Page, chosen: int, width: int, room: int, today: date) -> tuple[list[Line], str]:
    named = max(width - 2 - STATE - TASKS - SINCE, 8)
    at = (2, 2 + named, 2 + named + STATE, 2 + named + STATE + TASKS)
    failed = _failed(page, width - 4, "  ")
    lines, places = [laid(width, [(start, words, GREY) for start, words in zip(at, ("Goal", "State", "Closed tasks", "Since"), strict=True)])], {}
    is_project = is_past = False
    for number, row in enumerate(page.rows):
        if row.is_past and not is_past:
            lines += [Line(""), Line("  Reached and stopped", GREY)]
        elif row.is_project and not is_project and not row.is_past:
            lines += [Line(""), Line("  Projects", GREY)]
        is_project, is_past = is_project or row.is_project, row.is_past
        places[number] = len(lines)
        lines.append(_row(page, row, number == chosen, width, at, today))
        if row.goal and row.goal.now.next and not row.depth and not row.is_project and not row.is_past:
            lines.append(Line(f"  {clip('Next: ' + visible(row.goal.now.next), width - 3)}", GREY))
    if notes := page.found.notes:
        lines += [Line(""), *(Line(f"  {line.text.strip()}", GREY) for text in notes for line in team.wrapped(visible(text), width - 4, 3))]
    left = max(room - len(failed), 0)
    at_end, place = max(len(lines) - left, 0), places.get(chosen, 0)
    first = min(max(place - 1, 0) if chosen == len(page.rows) - 1 else max(place - max(left, 3) + 2, 0), at_end)
    seen = [number + 1 for number, at_line in places.items() if first < at_line < first + left]
    told = f"goals {seen[0]} to {seen[-1]} of {len(places)}" if seen and len(seen) < len(places) else ""
    return [*failed[:room], *lines[:min(left, 1)], *lines[first + 1 : first + left]], told


def _failed(page: Page, width: int, indent: str = "", most: int = 2) -> list[Line]:
    if not page.found.why:
        return []
    return [Line(f"{indent}{line.text.strip()}", BOLD) for text, most in ((NOT_READ_AGAIN, 2), (f"Reason: {page.found.why}", most)) for line in team.wrapped(visible(text), width, most)]


def _row(page: Page, row: Row, is_chosen: bool, width: int, at: tuple[int, ...], today: date) -> Line:
    style = BOLD if is_chosen else ""
    front = [(0, "►" if is_chosen else " ", BOLD)]
    name = f"{visible(row.place)}: " if row.is_project else ""
    if row.goal is None:
        return laid(width, [*front, (at[0], clip(f"{visible(row.place)}: {page.found.words}", width - 3), style or GREY)])
    goal = row.goal
    title = clip(f"{'  ' * row.depth}{name}{visible(goal.now.title)}", at[1] - at[0] - 2)
    return laid(width, [*front, (at[0], title, style), (at[1], _state(goal, today), style), (at[2], _tasks(page, goal), style), (at[3], _day(_since(goal), today), style)])


def _state(goal: Goal, today: date) -> str:
    if goal.is_split:
        return f"{len(goal.versions)} versions"
    if goal.now.waits:
        return "not stored yet"
    changed = goal.state == goals.RUNNING and moment_of(goal.changed)
    return f"changed {_day(changed, today)}" if changed else goal.state


def _tasks(page: Page, goal: Goal) -> str:
    count = page.count(goal)
    if count is None:
        return "-"
    if not page.progress.is_read:
        return "not read yet"
    return "not read" if not count.is_read else f"{count.closed} of {count.total}" if count.total else "-"


def _since(goal: Goal) -> date | None:
    return date.fromisoformat(goal.now.since) if goal.state == goals.RUNNING else moment_of(goal.now.at)


def moment_of(at: str) -> datetime | None:
    try:
        return datetime.fromisoformat(at).astimezone() if at else None
    except (ValueError, OverflowError):
        return None


def _day(day: date | None, today: date) -> str:
    return "" if day is None else f"{day.day} {day:%b}" if day.year == today.year else f"{day:%b %Y}"


def day_of(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def _many(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def detail(page: Page, row: Row, width: int, is_whole: bool, today: date, taken: Sequence[Line] = ()) -> list[Line]:
    goal = row.goal
    name = visible(row.place)
    if goal is None:
        said = f"{NO_GOAL}. {HOW}" if is_whole and page.found.words == NO_GOAL else page.found.told
        return [laid(width, [(0, "Goal of ", GREY), (8, name, BOLD)]), *_flowing(said, width), *_today(page, row, width)]
    lines = [Line(clip(f"{name}: {visible(goal.now.title)}" if row.is_project else visible(goal.now.title), width), BOLD), *(_failed(page, width, most=WHOLE) if is_whole else []), *_flowing(_stands(goal, today), width)]
    if goal.is_split:
        lines += [*_flowing(f"This goal has {len(goal.versions)} versions, because two computers changed it at the same time. Each one is shown here.", width)]
    lines += _flowing(_counted(page, goal), width)
    for version in goal.versions:
        lines += [Line(""), *([Line(f"Version of {_when(version)}", GREY)] if goal.is_split else []), *_flowing(version.text, width)]
        if version.next:
            lines += [Line(""), *_flowing(f"Next: {version.next}", width)]
    if goal.now.records:
        lines += [Line(""), *_named(page, goal, width)]
    lines += [Line(""), *taken] if taken else []
    return [*lines, *_today(page, row, width), Line(""), *_changes(goal, width, is_whole)]


def _flowing(text: str, width: int, indent: str = "") -> list[Line]:
    return [Line(f"{indent}{line.text.strip()}") for part in text.splitlines() for line in team.wrapped(visible(part), width - len(indent), 60) or [Line("")]]


def _named(page: Page, goal: Goal, width: int) -> list[Line]:
    if not page.progress.is_read:
        return _flowing(f"Tasks named for this goal: {', '.join(goal.now.records)}", width)
    tasks = page.progress.tasks
    told: dict[str, list[Line]] = {"open": [], "closed": [], "dropped": [], "not found": [], "not read": []}
    for record in dict.fromkeys(goal.now.records):
        count, state = tasks.count([record]), tasks.states.get(record)
        word = ("not found" if count.is_read else "not read") if record in count.missing else "dropped" if state is None else "closed" if state else "open"
        below = f", {count.closed} of {count.total} below it closed" if word == "open" and count.total > 1 else ""
        told[word] += _flowing(f"{word}{below}: {tasks.titles[record]} ({record})" if tasks.titles.get(record) else f"{word}{below}: {record}", width, "  ")
    return [Line("Tasks named for this goal, open ones first", GREY), *(line for lines in told.values() for line in lines)]


def _stands(goal: Goal, today: date) -> str:
    if goal.now.waits:
        return f"Not stored yet: {goal.now.waits}"
    changed = sum(event.action == goals.CHANGES for event in goal.events)
    since = _since(goal)
    told = f" since {day_of(since)}" if since else ""
    if goal.state == goals.RUNNING and since:
        days = (today - since).days
        told += f", {_many(days, 'day')}" if days > 0 else ""
    return f"{MARKS[goal.state]} {goal.state}{told}{f', changed {_many(changed, "time")}' if changed else ''}"


def _counted(page: Page, goal: Goal) -> str:
    count = page.count(goal)
    if count is None:
        return f"No task is named for this goal, so its closed tasks are not counted.{' Press c to name one.' if goal.state == goals.RUNNING and not goal.is_split and not goal.now.waits else ''}"
    if not page.progress.is_read:
        return "The tasks of this goal are not read yet."
    lost = f" Not found in any task store: {', '.join(count.missing)}." if count.missing else ""
    if not count.is_read:
        return f"The tasks of this goal could not be read: {', '.join(count.missing)}."
    told = f"{count.closed} of {count.total} tasks below this goal are closed. {OLD_WORK}" if count.total else "There is no task to count below this goal."
    return told + lost


def _today(page: Page, row: Row, width: int) -> list[Line]:
    text = page.today.get(row.place) if not row.depth and not row.is_past else None
    return [Line(""), *_flowing(f"Order goal of today{f', confirmed by {agreed}' if (agreed := page.agreed.get(row.place)) else ''}: {text}", width)] if text else []


def _when(event: Event) -> str:
    at = moment_of(event.at)
    return f"{day_of(at)} {at:%H:%M}" if at else "not stored yet"


def _changes(goal: Goal, width: int, is_whole: bool) -> list[Line]:
    shown = goal.events if is_whole else goal.events[:MOST_SEEN]
    lines = [Line(f"Changes  {len(goal.events)}, newest first", GREY)]
    for event in shown:
        who = "you" if event.writer in PERSON else visible(event.writer)
        proposed = f", proposed by {visible(event.proposed_by)}" if event.proposed_by else ""
        done = "chosen from two versions" if event.settles else DONE[event.action]
        lines.append(laid(width, [(0, _when(event), ""), (width_of(_when(event)) + 2, f"{done} by {who}{PLACES.get(event.by, '')}{proposed}", "")]))
        lines += _flowing(f"Reason: {event.reason}", width, "  ") if event.reason else []
        if is_whole and (before := goal.before(event)):
            for name, old, new in goals.differences(before, event):
                lines += [*_flowing(f"{name} before: {old or '-'}", width, "  "), *_flowing(f"{name} after: {new or '-'}", width, "  ")]
    if len(shown) < len(goal.events):
        lines.append(Line(f"{len(goal.events) - len(shown)} more. Press Enter to read all.", GREY))
    return lines
