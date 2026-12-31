from dataclasses import dataclass

from steer_it import cockpit
from steer_it.cells import width_of
from steer_it.cockpit import Given, Row, View
from steer_it.frames import TEXT, WHITE, strong
from steer_it.needs import visible
from steer_it.person_box import Task
from steer_it.phrases import folded
from steer_it.session import Group

KEY, HERE, GOOD = "f", "answer here", "recommended"
INDENT = 3

type Pieces = list[tuple[str, str]]


@dataclass(frozen=True)
class Focus:
    given: Given
    row: Row | None
    place: int
    count: int

    @property
    def task(self) -> Task:
        return self.given.task

    @property
    def one_of(self) -> str:
        return f"{'question' if self.task.asks else 'task'} {self.place} of {self.count}" if self.count > 1 else ""


def asks_itself(row: Row) -> bool:
    return bool(row.prompts) or (row.session.group is Group.WAITING and (cockpit.tells_itself(row) or bool(row.session.question)))


def focus(view: View) -> Focus | None:
    waiting = sorted((row for row in view.rows if row.waits), key=cockpit.waited_longest)
    if view.chosen is not None and view.chosen in view.boxes:
        return None
    if waiting:
        rows = sorted((row for row in waiting if not asks_itself(row)), key=lambda row: row.key != view.chosen)
        found = next(((given, row) for row in rows for given in view.tasks if given.task.asks and given.key == row.key), None)
    elif view.asks or not view.tasks:
        return None
    else:
        given = min(view.tasks, key=lambda given: given.key is None or given.key != view.chosen)
        found = given, next((row for row in view.rows if row.key == given.key), None)
    if found is None:
        return None
    given, row = found
    same = [one for one in view.tasks if one.task.asks == given.task.asks]
    return Focus(given, row, same.index(given) + 1, len(same))


def boxed(view: View) -> Row | None:
    row = view.asking()
    hidden = bool(view.tasks) if view.over else focus(view) is not None
    return row if row is not None and row.key in view.boxes and not hidden else None


def meant(view: View) -> Task | None:
    if view.over:
        return None
    if found := focus(view):
        return found.task
    return next((given.task for given in view.tasks if given.key is not None and given.key == view.chosen), None)


def answers_here(view: View) -> bool:
    return not view.over and focus(view) is not None


def key(view: View) -> tuple[str, str]:
    return (KEY, HERE) if answers_here(view) or boxed(view) else cockpit.for_you(view)


def parts_of(command: str, room: int) -> list[str]:
    parts, words = [], visible(command)
    while words:
        part = words[:room]
        while width_of(part) > room and len(part) > 1:
            part = part[:-1]
        parts.append(part)
        words = words[len(part) :]
    return parts


def _option(number: int, option: str, good: bool, width: int) -> list[Pieces]:
    said = folded(visible(option), width - INDENT)
    lines: list[Pieces] = [[(f"{number if place == 0 else '':<{INDENT}}", strong(WHITE)), (text, TEXT)] for place, text in enumerate(said)]
    if good and INDENT + width_of(said[-1]) + 3 + width_of(GOOD) <= width:
        lines[-1].append((f"   {GOOD}", strong(WHITE)))
    elif good:
        lines.append([(" " * INDENT, ""), (GOOD, strong(WHITE))])
    return lines


def _parts(task: Task, width: int) -> tuple[list[Pieces], list[Pieces], list[Pieces]]:
    asks: list[Pieces] = [[(text, strong(WHITE))] for text in folded(visible(task.text), width)]
    told = [(name, words) for name, words in (("Why:", task.why), ("Still open:", task.kept), ("Record", task.record)) if words]
    why: list[Pieces] = [[(text, TEXT)] for name, words in told for text in folded(f"{name} {visible(words)}", width)]
    below = [line for number, option in enumerate(task.options, 1) for line in _option(number, option, number == task.recommended, width)]
    for command in task.commands:
        below += [[("$ " if place == 0 else "  ", TEXT), (part, strong(WHITE))] for place, part in enumerate(parts_of(command, max(width - 2, 1)))]
    return asks, why, below


def wants(task: Task, width: int) -> int:
    return sum(map(len, _parts(task, width)))


def _more(count: int, of: str = "") -> Pieces:
    return [(f"{count} more line{'' if count == 1 else 's'}{of}", strong(TEXT))]


def content(task: Task, width: int, most: int) -> list[Pieces]:
    asks, why, below = _parts(task, width)
    if len(asks) + len(why) + len(below) <= most:
        return [*asks, *why, *below]
    if most < 1:
        return []
    short = [*asks, *below]
    if len(short) < most:
        return [*short, _more(len(why), "" if task.kept or task.record else " of the reason")]
    return [*short[: most - 1], _more(len(short) - most + 1 + len(why))]

