import time
from collections import Counter

from steer_it import listing, signs
from steer_it.cells import width_of
from steer_it.cockpit import ASKED, GUESSED, NOT_READ, Row, answer_not_read, asked, state_of
from steer_it.frames import HOT, NOW, PICK, SOFT, WHITE, Canvas, strong
from steer_it.guess import MAY_ASK
from steer_it.session import Group
from steer_it.stage import Stage

DONE_TODAY = "38;5;153"


def sign(row: Row) -> tuple[str, str, str]:
    if row.waits:
        return "!", state_of(row)[1].upper(), HOT
    if asked(row):
        return "?", MAY_ASK.upper(), GUESSED
    if row.session.fault:
        said, word, tone = state_of(row)
        return said, word.upper(), tone
    if answer_not_read(row):
        return "○", NOT_READ.upper(), SOFT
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
    parts = [(f"{count} session{'' if count == 1 else 's'} in {projects} project{'' if projects == 1 else 's'}" if count else "sessions not checked" if view.failed else "no session yet", SOFT)]
    parts += [(view.in_another(), SOFT)] if view.elsewhere and not view.waits_elsewhere else []
    found = Counter(sign(row)[1] for row in view.rows)
    works, guesses = found["WORKS"], found[MAY_ASK.upper()]
    gone = found["ENDED"] + listing.ended(stage)
    parts += [(f"● {works} work", strong(NOW))] if works else []
    parts += [(f"? {guesses} {MAY_ASK}", GUESSED)] if guesses else []
    idle = found["IDLE"] + found[NOT_READ.upper()]
    parts += [(f"○ {idle} idle", strong(SOFT))] if idle else []
    parts += [(f"▲ {found['ERROR']} with an error", strong(ASKED))] if found["ERROR"] else []
    parts += [(f"· {found['NO SIGNAL']} no signal", SOFT)] if found["NO SIGNAL"] else []
    parts += [(f"× {gone} ended", SOFT)] if gone else []
    parts += [(f"✓ {today} done today" if not view.progress.failed else f"✓ {today} done today, {view.progress.empty('')}" if today else f"done today {view.progress.empty('')}", DONE_TODAY)] if view.progress.is_read and view.tracked else []
    parts += [(f"[h] {len(view.hidden)} idle helper{'' if len(view.hidden) == 1 else 's'}", SOFT)] if view.hidden else []
    parts += [(f"{view.runs} helper run{'' if view.runs == 1 else 's'}", SOFT)] if view.runs else []
    parts += [(stage.note, SOFT)] if stage.note else []
    said = signs.words(view, end - 2 - width_of(view.page()) - 3)
    parts = [(said, strong(signs.tone(view))), *parts[said == parts[0][0] :]] if said else parts
    at, brand = 2, "STEER-IT!"
    if not view.tabs and at + sum(width_of(text) + 3 for text in (brand, view.page(), *(text for text, _ in parts))) - 3 <= end:
        at = canvas.put(0, at, brand, strong(PICK)) + 3
    at = canvas.put(0, at, view.page(), strong(WHITE)) + 3
    for text, style in parts:
        if at + width_of(text) > end:
            break
        at = canvas.put(0, at, text, style) + 3