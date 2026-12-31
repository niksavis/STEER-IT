import re
import time
from pathlib import Path

from steer_it import board, cockpit, cockpit_press, cockpit_state, cockpit_tab, cockpit_turn, cockpit_words as words, engine, held, kept, lanes, live, needs, openings, privacy, role_holder, scene, spotlight, team, up_tab, watch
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
    sessions, problems = needs.collect(needs.TOOLS, every=True, only_reads=True)
    listed, notes = privacy.hide(sessions)
    calls = held.looked()
    shown = held.joined(listed, calls or {})
    known = watch.Known(only_reads=True)
    found = known.whole(shown, WITHIN)
    view = cockpit.View()
    view.known, view.tints = kept.titles(), kept.tints()
    view.remember(kept.numbers(), time.monotonic())
    view.usage, view.details, view.board, view.unheard = live.usage_shown(), live.details_shown(), page == cockpit_turn.BOARD, calls is None
    view.roomy, view.failed = spotlight.fits(columns, rows), watch.unchecked(problems)
    watch.fill(view, known, found, shown, cockpit.identities(sessions) + cockpit.identities(shown[len(listed) :]), root, lambda one: needs.project_of(one, found), lambda one: [])
    if page == cockpit_turn.BOARD and not view.rows:
        return {"code": words.EMPTY}
    feed = live.Feed(now)
    feed.lanes.restore(lanes.history(), now)
    feed.update(view.rows, now, view.hidden)
    view.ended_lanes = feed.lanes.ended(now)
    feed.refresh(now)
    public = cockpit_press.public(view)
    opened, bar = None, team.front_keys(public)
    if page == cockpit_turn.GOALS:
        if root is None:
            return {"code": words.NO_WORKSPACE}
        opened, bar = watch.open_goals(openings.Goals(), public, known, found, root), [("Esc", team.back(public))]
    loud = [told for told in problems if not told.endswith("does not exist.")]
    screen = scene.draw(public, loud, now, columns, rows, cockpit.key_lines(bar, columns, 1), feed, "", opened)
    return {"lines": cockpit_state.without_secrets([line.text for line in screen.lines]), "notes": cockpit_state.without_secrets([*problems, *notes, *found.missed])}
