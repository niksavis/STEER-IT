import time
from collections import Counter

from steer_it import listing
from steer_it.cells import width_of
from steer_it.cockpit import ASKED, NOT_KNOWN, Row, asked, works_on
from steer_it.frames import HOT, NOW, PICK, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.session import Group
from steer_it.stage import Stage

DONE_TODAY = "38;5;153"


def sign(row: Row) -> tuple[str, str, str]:
    if row.waits:
        return "!", "NEEDS YOU", HOT
    if asked(row):
        return "?", "ASKED", ASKED
    if row.session.fault:
        return "▲", "ERROR", ASKED
    return {Group.WORKING: ("●", "WORKS", NOW), Group.IDLE: ("○", "IDLE", SOFT), Group.STOPPED: ("×", "ENDED", SOFT)}.get(row.session.group, ("·", "NO SIGNAL", SOFT))


def head(canvas: Canvas, stage: Stage, today: int) -> None:
    view, right = stage.view, canvas.columns - 2
    clock = time.localtime(stage.now)
    day = f"{time.strftime('%A', clock)} {clock.tm_mday} {time.strftime('%B', clock)}"
    canvas.put(0, right - 5, time.strftime("%H:%M", clock), strong(WHITE))
    canvas.put(0, right - 7 - width_of(day), day, SOFT)
    end = right - 9 - width_of(day)
    present = [row for row in view.rows if sign(row)[1] != "ENDED"]
    count, projects = len(present), len({row.project for row in present})
    parts = [(f"{count} session{'' if count == 1 else 's'} in {projects} project{'' if projects == 1 else 's'}" if count else "sessions not read" if view.failed else "no session yet", SOFT)]
    parts += [(view.in_another(), strong(ASKED) if view.waits_elsewhere else SOFT)] if view.elsewhere else []
    signs = Counter(sign(row)[1] for row in view.rows)
    works = signs["WORKS"] + sum(works_on(row) and not row.waits for row in view.rows)
    waits, gone = signs["NEEDS YOU"], signs["ENDED"] + listing.ended(stage)
    parts = [(f"! {waits} {'session needs' if waits == 1 else 'sessions need'} you", strong(HOT)), *parts] if waits else [("! STEER-IT needs you", strong(HOT)), *parts] if view.asks else parts
    parts += [(NOT_KNOWN, TEXT)] if view.unseen() and not waits and not view.asks and (view.rows or not view.failed) else []
    parts += [(f"● {works} work", strong(NOW))] if works else []
    parts += [(f"○ {signs['IDLE']} idle", strong(SOFT))] if signs["IDLE"] else []
    parts += [(f"? {signs['ASKED']} session{'' if signs['ASKED'] == 1 else 's'} asked you", strong(ASKED))] if signs["ASKED"] else []
    parts += [(f"▲ {signs['ERROR']} with an error", strong(ASKED))] if signs["ERROR"] else []
    parts += [(f"· {signs['NO SIGNAL']} no signal", SOFT)] if signs["NO SIGNAL"] else []
    parts += [(f"× {gone} ended", SOFT)] if gone else []
    parts += [(f"✓ {today} done today" if not view.progress.failed else f"✓ {today} done today, {view.progress.empty('')}" if today else f"done today {view.progress.empty('')}", DONE_TODAY)] if view.progress.is_read and view.tracked else []
    parts += [(f"[h] {len(view.hidden)} idle helper{'' if len(view.hidden) == 1 else 's'}", SOFT)] if view.hidden else []
    parts += [(f"{view.runs} helper run{'' if view.runs == 1 else 's'}", SOFT)] if view.runs else []
    parts += [(stage.note, SOFT)] if stage.note else []
    at, brand = 2, "STEER-IT!"
    if not view.tabs and at + sum(width_of(text) + 3 for text in (brand, view.page(), *(text for text, _ in parts))) - 3 <= end:
        at = canvas.put(0, at, brand, strong(PICK)) + 3
    at = canvas.put(0, at, view.page(), strong(WHITE)) + 3
    for text, style in parts:
        if at + width_of(text) > end:
            break
        at = canvas.put(0, at, text, style) + 3