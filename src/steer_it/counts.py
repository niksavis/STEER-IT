import time
from collections import Counter

from steer_it.cells import width_of
from steer_it import team
from steer_it.cockpit import ASKED, Row, asked, middle
from steer_it.frames import HOT, NOW, PICK, SOFT, WHITE, Canvas, strong
from steer_it.session import Group
from steer_it.stage import Stage, number

DONE_TODAY = "38;5;153"


def sign(row: Row) -> tuple[str, str, str]:
    if row.waits:
        return "!", "NEEDS YOU", HOT
    if asked(row):
        return "?", "ASKED", ASKED
    if row.session.fault:
        return "▲", "ERROR", ASKED
    return {Group.WORKING: ("●", "WORKS", NOW), Group.IDLE: ("○", "IDLE", SOFT), Group.STOPPED: ("×", "ENDED", SOFT)}.get(row.session.group, ("·", "NO SIGNAL", SOFT))


def _named(rows: list[Row]) -> str:
    if len(rows) == 1:
        return f"Session {number(rows[0])} {middle(team.called(rows[0]), 30)}"
    return f"{len(rows)} sessions"


def _numbers(rows: list[Row]) -> str:
    own = [str(one) for one in sorted(number(row) for row in rows)]
    return "" if len(own) == 1 else f": {', '.join(own[:-1])} and {own[-1]}" if len(own) <= 6 else f": {', '.join(own[:5])} and {len(own) - 5} more"


def lead(stage: Stage) -> tuple[str, str]:
    waits = stage.waiting
    asks = [row for row in stage.view.rows if sign(row)[1] == "ASKED"]
    faults = [row for row in stage.view.rows if sign(row)[1] == "ERROR"]
    if waits:
        return f"! {_named(waits)} need{'s' if len(waits) == 1 else ''} you{_numbers(waits)}.", strong(HOT)
    if asks:
        return f"? {_named(asks)} asked you a question{_numbers(asks)}.", strong(ASKED)
    if faults:
        return f"▲ {_named(faults)} stopped with an error{_numbers(faults)}.", strong(ASKED)
    return ("Nobody is known to need you.", strong(WHITE)) if stage.view.failed else ("Nobody needs you.", strong(NOW))


def head(canvas: Canvas, stage: Stage, today: int) -> None:
    view, right = stage.view, canvas.columns - 2
    clock = time.localtime(stage.now)
    canvas.put(0, right - 5, time.strftime("%H:%M", clock), strong(WHITE))
    end = right - 8
    at = 2 if view.tabs else canvas.put(0, 2, "STEER-IT!", strong(PICK)) + 3
    signs = Counter(sign(row)[1] for row in view.rows)
    parts = [lead(stage)] if view.rows else [("no session yet", SOFT)]
    works, idle = signs["WORKS"], signs["IDLE"]
    parts += [(f"● {works} work", strong(NOW))] if works else []
    parts += [(f"○ {idle} idle", SOFT)] if idle else []
    parts += [(f"· {signs['NO SIGNAL']} no signal", SOFT)] if signs["NO SIGNAL"] else []
    parts += [(f"✓ {today} done today", DONE_TODAY)] if today and view.progress.is_read and view.tracked else []
    parts += [(f"[h] {len(view.hidden)} idle helper{'' if len(view.hidden) == 1 else 's'}", SOFT)] if view.hidden else []
    parts += [(f"{view.runs} helper run{'' if view.runs == 1 else 's'}", SOFT)] if view.runs else []
    parts += [(stage.note, SOFT)] if stage.note else []
    for text, style in parts:
        if at + width_of(text) > end:
            break
        at = canvas.put(0, at, text, style) + 3
