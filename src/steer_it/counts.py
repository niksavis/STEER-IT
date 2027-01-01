import time
from collections import Counter

from steer_it import listing, signs
from steer_it.cells import width_of
from steer_it.cockpit import ASKED, FRONT, GUESSED, NOT_READ, Row, answer_not_read, asked, in_chat, state_of, works_on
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
    day = f"{time.strftime('%a', clock)} {clock.tm_mday} {time.strftime('%b', clock)}"
    canvas.put(0, right - 5, time.strftime("%H:%M", clock), strong(WHITE))
    canvas.put(0, right - 7 - width_of(day), day, SOFT)
    end = right - 9 - width_of(day)
    runs = any(sign(row)[1] != "ENDED" for row in view.rows)
    parts = [] if runs or view.failed else [("no session yet", SOFT)]
    parts += [(view.in_another(), SOFT)] if view.elsewhere and not view.waits_elsewhere else []
    found = Counter(sign(row)[1] for row in view.rows)
    works = found["WORKS"] + sum(not row.waits and works_on(row) for row in view.rows)
    guesses = sum(bool(in_chat(row)) for row in view.rows)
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
    page = "" if view.page() == FRONT else view.page()
    at, brand = 2, "STEER-IT!"
    before = [(page, strong(WHITE))] if page else []
    mark = "! " if signs.tone(view) == HOT else ""
    ways = [[*before, (mark + said, signs.look(view)), *parts] for said in signs.leads(view, end - at - width_of(page) - 5)] or [[*before, *parts]]
    pieces = next((way for way in ways if at + _wide(way) <= end), ways[-1] if signs.calm(view) else ways[0])
    if not view.tabs and at + _wide([(brand, ""), *pieces]) <= end:
        at = canvas.put(0, at, brand, strong(PICK)) + 3
    for text, style in pieces:
        if at + width_of(text) > end:
            canvas.put(0, at - 2, "…", SOFT)
            break
        at = canvas.put(0, at, text, style) + 3


def _wide(pieces: list[tuple[str, str]]) -> int:
    return sum(width_of(text) + 3 for text, _ in pieces) - 3
