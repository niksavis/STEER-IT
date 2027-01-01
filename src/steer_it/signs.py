from steer_it import away, front_task, letters, team
from steer_it.cells import width_of
from steer_it.cockpit import ASKED, Row, View, answer_not_read, middle
from steer_it.frames import HOT, SOFT, WHITE, strong
from steer_it.guess import ASKS_YOU
from steer_it.needs import visible
from steer_it.session import Group

NOTHING, NOTHING_SHORT = "nothing waits for you", "nothing waits"
OWN = "STEER-IT"
LEAST_NAME = 6


def waiting(view: View) -> list[Row]:
    return [row for row in view.rows if row.waits]


def beside_the_waits(view: View) -> int:
    asked_in = {given.key for given in view.tasks if given.task.asks}
    return max(view.for_you - sum(row.key in asked_in and not front_task.asks_itself(row) for row in waiting(view)), 0)


def words(view: View, room: int | None = None) -> str:
    ways = _ways(view)
    if not ways or room is None or width_of(ways[0]) <= room:
        return ways[0] if ways else ""
    return _shorter(view, room) or next((said for said in ways if width_of(said) <= room), ways[-1])


def leads(view: View, room: int) -> list[str]:
    said = words(view, room)
    if calm(view):
        return [said, NOTHING_SHORT] if said else []
    if view.unseen() and not view.failed:
        names = [visible(team.called(row)) for row in view.unchecked()]
        for count in range(len(names), 0, -1):
            named = f"{said}: {', '.join(names[:count])}{f', +{len(names) - count} more' if count < len(names) else ''}"
            if width_of(named) <= room // 2:
                return [named, said]
    return [said]


def large(view: View, room: int, most: int = 1, beside: int = 0) -> tuple[str, int, bool]:
    ways = [] if calm(view) else _ways(view)
    named = bool(one(view))
    for place, said in enumerate(ways):
        for size in range(most, 0, -1):
            if letters.folded(said.upper(), room, 1) and letters.width(said.upper(), size) + beside * (size > 1) <= room:
                return said.upper(), size, named and place == 0
    return "", 1, False


def tone(view: View) -> str:
    if view.asks or view.for_you or waiting(view):
        return HOT
    if view.waits_elsewhere:
        return ASKED
    return WHITE if view.unseen() else SOFT


def look(view: View) -> str:
    return SOFT if calm(view) else strong(tone(view))


def calm(view: View) -> bool:
    return not (known(view) or view.for_you or view.unseen())


def why(view: View) -> str:
    there = f"Press [f] to see the task{'' if view.for_you == 1 else 's'} for you. " if view.for_you else ""
    there += f"{away.short(view)} " if view.waits_elsewhere else ""
    if view.failed:
        return f"{there}The sessions could not be read. The last lines say why."
    silent, unread = [], []
    for row in view.unchecked():
        (unread if answer_not_read(row) and not view.unheard else silent).append(visible(team.called(row)))
    return (there + " ".join(f"{said}: {', '.join(names)}." for said, names in (("No signal", silent), ("Answer not read", unread)) if names)).strip()


def says_all(view: View, line: str) -> bool:
    rows = view.unchecked()
    if view.failed or view.for_you or view.waits_elsewhere or any(answer_not_read(row) and not view.unheard for row in rows):
        return False
    return all(visible(team.called(row)) in line for row in rows)


def known(view: View) -> int:
    return len(waiting(view)) + bool(view.asks) + view.waits_elsewhere


def one(view: View) -> tuple[str, str] | None:
    rows = waiting(view)
    if len(rows) + bool(view.asks) != 1 or view.unseen():
        return None
    if not rows:
        return OWN, "asks"
    return rows[0].name or f"session {rows[0].number}", ASKS_YOU


def _unread(view: View) -> list[str]:
    return ["sessions not checked"] if view.failed else [f"{len(view.unchecked())} not checked"] if view.unseen() else []


def _ways(view: View) -> list[str]:
    here = len(waiting(view)) + bool(view.asks)
    if calm(view):
        return [NOTHING, NOTHING_SHORT] if any(row.session.group is not Group.STOPPED for row in view.rows) else []
    single = one(view)
    there = [view.in_another()] if view.waits_elsewhere else []
    first = [" ".join(single)] if single else [f"{here} waiting"] if here else []
    total = [f"{known(view)} waiting"] if known(view) else []
    more = beside_the_waits(view)
    tasks = [f"{more} task{'' if more == 1 else 's'} for you"] if more else []
    ways = [[*first, *there, *tasks, *_unread(view)], [*total, *tasks, *_unread(view)]]
    ways += [[f"{known(view) + more} waiting", *_unread(view)]] if tasks else []
    return [", ".join(parts) for parts in ways]


def _shorter(view: View, room: int) -> str:
    single = one(view)
    if single is None or view.waits_elsewhere or beside_the_waits(view):
        return ""
    name, verb = single
    left = room - width_of(verb) - 1
    return f"{middle(name, left)} {verb}" if left >= LEAST_NAME else ""
