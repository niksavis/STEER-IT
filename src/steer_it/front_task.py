from dataclasses import dataclass

from steer_it import cockpit
from steer_it.cells import width_of
from steer_it.cockpit import Given, Row, View
from steer_it.frames import TEXT, WHITE, strong
from steer_it.needs import visible
from steer_it.person_box import Task
from steer_it.phrases import folded
from steer_it.session import Group, Prompt

KEY, HERE, GOOD = "f", "answer here", "recommended"
INDENT = 3

type Pieces = list[tuple[str, str]]


@dataclass(frozen=True)
class Focus:
    given: Given | None
    row: Row | None
    place: int
    count: int
    prompt: Prompt | None = None

    @property
    def task(self) -> Task | Prompt:
        if self.given is None:
            assert self.prompt is not None
            return self.prompt
        return self.given.task

    @property
    def one_of(self) -> str:
        if isinstance(self.task, Prompt):
            return ""
        return f"{'question' if self.task.asks else 'task'} {self.place} of {self.count}" if self.count > 1 else ""


def asks_itself(row: Row) -> bool:
    return bool(row.prompts) or (row.session.group is Group.WAITING and (cockpit.tells_itself(row) or bool(row.session.question)))


def front(view: View) -> Focus | None:
    waiting = sorted((row for row in view.rows if row.waits), key=lambda row: (row.key != view.chosen, cockpit.waited_longest(row)))
    chosen = [row for row in waiting if row.key == view.chosen]
    asking = next(((row, prompt) for row in chosen or waiting if (prompt := cockpit.prompt_of(row))), None)
    return Focus(None, asking[0], 1, 1, asking[1]) if asking else _task_of(view)


def focus(view: View) -> Focus | None:
    found = front(view)
    return None if found is None or found.prompt else found


def _task_of(view: View) -> Focus | None:
    waiting = sorted((row for row in view.rows if row.waits), key=cockpit.waited_longest)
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


def meant(view: View) -> Task | None:
    if view.over:
        return None
    if (found := focus(view)) and found.given:
        return found.given.task
    return next((given.task for given in view.tasks if given.key is not None and given.key == view.chosen), None)


def answers_here(view: View) -> bool:
    return not view.over and focus(view) is not None


def key(view: View) -> tuple[str, str]:
    return (KEY, HERE) if answers_here(view) else cockpit.for_you(view)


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


def _lines(prompt: Prompt, width: int) -> tuple[list[Pieces], list[Pieces]]:
    words = [line for text in prompt.words for line in folded(visible(text), width)]
    if not prompt.certain:
        first: list[Pieces] = [[(text, strong(WHITE))] for text in folded(cockpit.NOT_CERTAIN, width)]
        return first, [[(text, TEXT)] for text in words or [cockpit.NOTHING_THERE]]
    options = []
    for number, (option, *more) in enumerate(prompt.options, 1):
        options += _option(number, option, False, width)
        options += [[(" " * INDENT, ""), (text, TEXT)] for line in more for text in folded(visible(line), width - INDENT)]
    return [[(text, strong(WHITE))] for text in words], options


def _asked(prompt: Prompt, width: int, most: int) -> list[Pieces]:
    words, below = _lines(prompt, width)
    over = len(words) + len(below) - most
    if over <= 0:
        return [*words, *below]
    if most < 1:
        return []
    if not prompt.certain and len(words) + 1 < most:
        return [*words, _more(over + 1, " above"), *below[over + 1 :]]
    if prompt.certain and len(below) + 2 <= most:
        kept = most - len(below) - 1
        return [*words[: kept - kept // 2], _more(over + 1), *words[len(words) - kept // 2 :], *below]
    return [*[*words, *below][: most - 1], _more(over + 1)]


def wants(task: Task | Prompt, width: int) -> int:
    if isinstance(task, Prompt):
        return sum(map(len, _lines(task, width)))
    return sum(map(len, _parts(task, width)))


def _more(count: int, of: str = "") -> Pieces:
    return [(f"{count} more line{'' if count == 1 else 's'}{of}", strong(TEXT))]


def content(task: Task | Prompt, width: int, most: int) -> list[Pieces]:
    if isinstance(task, Prompt):
        return _asked(task, width, most)
    asks, why, below = _parts(task, width)
    if len(asks) + len(why) + len(below) <= most:
        return [*asks, *why, *below]
    if most < 1:
        return []
    short = [*asks, *below]
    if len(short) < most:
        return [*short, _more(len(why), "" if task.kept or task.record else " of the reason")]
    return [*short[: most - 1], _more(len(short) - most + 1 + len(why))]

