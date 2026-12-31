import os
from pathlib import Path

from steer_it import team
from steer_it.cockpit import ASKED, GREY, Line, Row, View, middle
from steer_it.needs import visible
from steer_it.opening import ATTACH_ID
from steer_it.phrases import wrap
from steer_it.session import not_opened

NAME_ROOM, FOLDER_ROOM = 24, 40
NAMED = 3
TWO_LINES, ONE_LINE = 18, 14


def lines(view: View, columns: int, rows: int) -> list[Line]:
    most = 2 if rows >= TWO_LINES else 1 if rows >= ONE_LINE else 0
    if not most or columns < 3:
        return []
    said = [(_waits(view.waiting_away()), ASKED, most), (_tried(view.waiting_away(trials=True)) if rows >= TWO_LINES else "", GREY, 1)]
    return [Line(f" {text}", style) for told, style, room in said if told for text in wrap(told, columns - 2, room)]


def short(view: View) -> str:
    rows = view.waiting_away()
    if not rows:
        return f"{view.in_another()}." if view.waits_elsewhere else ""
    more = f" and {len(rows) - 1} more wait" if rows[1:] else " waits"
    return f"{_name(rows[0])}{more} there. The last lines say how to open it."


def _waits(rows: list[Row]) -> str:
    if not rows:
        return ""
    folder = _folder(rows[0])
    where = f" Folder: {folder}." if folder else ""
    more = f" Also there: {_names(rows[1:])}." if rows[1:] else ""
    return f"{_name(rows[0])} waits in another STEER-IT. {_way(rows[0])}{where}{more}"


def _tried(rows: list[Row]) -> str:
    return f"{len(rows)} trial session{' waits' if len(rows) == 1 else 's wait'}: {_names(rows)}." if rows else ""


def _names(rows: list[Row]) -> str:
    more = f" and {len(rows) - NAMED} more" if len(rows) > NAMED else ""
    return ", ".join(map(_name, rows[:NAMED])) + more


def _name(row: Row) -> str:
    return middle(visible(team.called(row)), NAME_ROOM)


def _folder(row: Row) -> str:
    home, place = str(Path.home()), row.session.place
    short = f"~{place[len(home) :]}" if place == home or place.startswith(home + os.sep) else place
    return middle(visible(short), FOLDER_ROOM)


def _way(row: Row) -> str:
    session = row.session
    known = session.tool == "claude" and ATTACH_ID.fullmatch(session.attach_id)
    return f"Open it: claude attach {session.attach_id}." if known else not_opened(session)
