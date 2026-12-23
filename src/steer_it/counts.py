import time
from collections import Counter

from steer_it.cells import width_of
from steer_it import team
from steer_it.cockpit import ASKED, Row, asked, middle
from steer_it.frames import HOT, NOW, PICK, SOFT, WHITE, Canvas, strong
from steer_it.session import Group
from steer_it.stage import Stage, number

DONE_TODAY = "38;5;153"
ROOMS = (30, 24, 18, 12, 0)


def sign(row: Row) -> tuple[str, str, str]:
    if row.waits:
        return "!", "NEEDS YOU", HOT
    if asked(row):
        return "?", "ASKED", ASKED
    if row.session.fault:
        return "▲", "ERROR", ASKED
    return {Group.WORKING: ("●", "WORKS", NOW), Group.IDLE: ("○", "IDLE", SOFT), Group.STOPPED: ("×", "ENDED", SOFT)}.get(row.session.group, ("·", "NO SIGNAL", SOFT))


def _named(rows: list[Row], room: int) -> str:
    if len(rows) == 1:
        return f"Session {number(rows[0])} {middle(team.called(rows[0]), room)}".rstrip()
    return f"{len(rows)} sessions"


def _numbers(rows: list[Row], room: int) -> str:
    own = [str(one) for one in sorted(number(row) for row in rows)]
    return "" if len(own) == 1 or not room else f": {', '.join(own[:-1])} and {own[-1]}" if len(own) <= 6 else f": {', '.join(own[:5])} and {len(own) - 5} more"


def lead(stage: Stage, room: int = 30) -> tuple[str, str]:
    waits = stage.waiting
    asks = [row for row in stage.view.rows if sign(row)[1] == "ASKED"]
    faults = [row for row in stage.view.rows if sign(row)[1] == "ERROR"]
    if waits:
        return f"! {_named(waits, room)} need{'s' if len(waits) == 1 else ''} you{_numbers(waits, room)}.", strong(HOT)
    if asks:
        return f"? {_named(asks, room)} asked you a question{_numbers(asks, room)}.", strong(ASKED)
    if faults:
        return f"▲ {_named(faults, room)} stopped with an error{_numbers(faults, room)}.", strong(ASKED)
    return ("Nobody is known to need you.", strong(WHITE)) if stage.view.failed else ("Nobody needs you.", strong(NOW))


def _least(stage: Stage) -> tuple[str, str]:
    text, style = lead(stage, 0)
    return text.replace("Session ", "").replace("sessions ", ""), style


def states(stage: Stage) -> list[tuple[str, str]]:
    signs = Counter(sign(row)[1] for row in stage.view.rows)
    signs["ENDED"] += len(stage.view.folded)
    ahead = next((name for name in ("NEEDS YOU", "ASKED", "ERROR") if signs[name]), "")
    named = (("ASKED", "? {} asked", strong(ASKED)), ("ERROR", "▲ {} with an error", strong(ASKED)), ("WORKS", "● {} work", strong(NOW)), ("IDLE", "○ {} idle", SOFT), ("NO SIGNAL", "· {} no signal", SOFT), ("ENDED", "× {} ended", SOFT))
    return [(words.format(signs[name]), style) for name, words, style in named if signs[name] and name != ahead]


def head(canvas: Canvas, stage: Stage, today: int) -> None:
    view, right = stage.view, canvas.columns - 2
    clock = time.localtime(stage.now)
    canvas.put(0, right - 5, time.strftime("%H:%M", clock), strong(WHITE))
    end = right - 8
    at = 2 if view.tabs else canvas.put(0, 2, "STEER-IT!", strong(PICK)) + 3
    counted = states(stage)
    signs = [(" ".join(text.split()[:2]), style) for text, style in counted]
    first = [lead(stage, room) for room in ROOMS]
    tries = [*((one, counted) for one in first), (_least(stage), counted), (first[-1], signs), (_least(stage), signs)]
    said, counted = next((one for one in tries if at + sum(width_of(text) + 3 for text, _ in [one[0], *one[1]]) - 3 <= end), tries[-1])
    parts = [said if view.rows else ("no session yet", SOFT), *counted]
    parts += [(f"✓ {today} done today", DONE_TODAY)] if today and view.progress.is_read and view.tracked else []
    parts += [(f"[h] {len(view.hidden)} idle helper{'' if len(view.hidden) == 1 else 's'}", SOFT)] if view.hidden else []
    parts += [(f"{view.runs} helper run{'' if view.runs == 1 else 's'}", SOFT)] if view.runs else []
    parts += [(stage.note, SOFT)] if stage.note else []
    for text, style in parts:
        if at + width_of(text) > end:
            break
        at = canvas.put(0, at, text, style) + 3
