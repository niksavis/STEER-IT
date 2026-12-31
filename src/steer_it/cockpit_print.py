import re
import time
from pathlib import Path

from steer_it import board, claude, cockpit, cockpit_press, cockpit_state, cockpit_tab, cockpit_turn, cockpit_words as words, codex, copilot, engine, kept, lanes, live, needs, openings, privacy, role_holder, scene, spotlight, team, up_tab, watch
from steer_it.session import SourceError

LEAST = {
    cockpit_turn.CARDS: (spotlight.LEAST_COLUMNS, spotlight.LEAST_ROWS),
    cockpit_turn.BOARD: (board.LEAST_COLUMNS, board.LEAST_ROWS),
    cockpit_turn.GOALS: (team.SIDE_BY_SIDE, scene.LEAST_ROWS),
}
MOST = (500, 300)
SIZE = re.compile(r"([1-9][0-9]{0,3})x([1-9][0-9]{0,3})", re.ASCII)
WITHIN = 20.0
TAKES = f"the pages and their smallest sizes are {', '.join(f'{page} {least[0]}x{least[1]}' for page, least in LEAST.items())}, and the largest size is {MOST[0]}x{MOST[1]}"
EXAMPLE = "steer cockpit read --page board --size 200x50"


def size_of(page: str | None, given: str | None) -> tuple[int, int] | None:
    found = SIZE.fullmatch(given or "")
    if found is None or page not in LEAST:
        return None
    columns, rows = int(found[1]), int(found[2])
    return (columns, rows) if LEAST[page][0] <= columns <= MOST[0] and LEAST[page][1] <= rows <= MOST[1] else None


def drawn(page: str, columns: int, rows: int) -> dict:
    try:
        cockpit_tab.allowed(role_holder.holds)
        return _drawn(page, columns, rows)
    except cockpit_tab.Refused as refusal:
        return {"code": refusal.code}
    except (SourceError, engine.Crashed, *up_tab.FAILED):
        return {"code": words.NO_LIST}


def _drawn(page: str, columns: int, rows: int) -> dict:
    now, root = time.time(), needs.workspace_of(Path.cwd())
    sessions, problems = needs.collect((claude, codex, copilot), every=True)
    listed, notes = privacy.hide(sessions)
    known = watch.Known(only_reads=True)
    found = known.whole(listed, WITHIN)
    view = cockpit.View()
    view.known, view.tints = kept.titles(), kept.tints()
    view.remember(kept.numbers(), time.monotonic())
    view.usage, view.board = live.usage_shown(), page == cockpit_turn.BOARD
    view.roomy, view.failed = spotlight.fits(columns, rows), watch.unchecked(problems)
    watch.fill(view, known, found, listed, cockpit.identities(sessions), root, lambda one: needs.project_of(one, found), lambda one: [])
    if page == cockpit_turn.BOARD and not view.rows:
        return {"code": words.EMPTY}
    feed = live.Feed(now)
    feed.lanes.restore(lanes.history(), now)
    feed.update(view.rows, now, view.hidden)
    view.ended_lanes = feed.lanes.ended(now)
    feed.refresh(now)
    shown = cockpit_press.public(view)
    opened, bar = None, team.front_keys(shown)
    if page == cockpit_turn.GOALS:
        if root is None:
            return {"code": words.NO_WORKSPACE}
        opened, bar = watch.open_goals(openings.Goals(), shown, known, found, root), [("Esc", team.back(shown))]
    loud = [told for told in problems if not told.endswith("does not exist.")]
    screen = scene.draw(shown, loud, now, columns, rows, cockpit.key_lines(bar, columns, 1), feed, "", opened)
    return {"lines": cockpit_state.without_secrets([line.text for line in screen.lines]), "notes": [*problems, *notes, *found.missed]}
