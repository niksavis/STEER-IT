import time
from collections import Counter

from steer_it import attention, letters, live, lower, team, timeline
from steer_it.cells import width_of
from steer_it.cockpit import ASKED, BUSY, Row, _now, asked, middle
from steer_it.counts import head, sign
from steer_it.frames import HALF, HOT, SOFT, TEXT, WHITE, Canvas, strong
from steer_it.live import Meter
from steer_it.needs import visible
from steer_it.phrases import SENTENCE, folded, question, short, told, whole, wrap
from steer_it.progress import midnight
from steer_it.session import Group
from steer_it.stage import Stage, box_of, number, project_tint, tint_of

HOT_FROM, DAY = 85, 86400
CALM = "38;5;71"
FEW, SIDE, LARGE, ABOUT = 3, 44, 5, 3
USAGE, METER, TITLES, MORE = 56, 20, 2, 4
WIDE, SPLIT = 130, 150
READ, SPARE = 110, 2
FRESH = 600
VERBS = {"Edit": "edits ", "MultiEdit": "edits ", "Write": "writes ", "Read": "reads ", "Grep": "searches ", "Glob": "searches "}
NO_TRACKER = ("No task and no goal: this folder has no work tracker.", "This makes a folder that has one: steer workspace init FOLDER")

Box = tuple[str, list[Row]]
Entry = tuple[str, str, str, str]


def right(canvas: Canvas, line: int, end: int, text: str, style: str) -> None:
    canvas.put(line, end - width_of(text), text, style)


def lasts(seconds: float | None) -> str:
    if seconds is None:
        return ""
    minutes = int(seconds) // 60
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h {minutes % 60:02}m" if minutes < 48 * 60 else f"{minutes // 1440}d"


def is_idle(row: Row) -> bool:
    return row.session.group in (Group.IDLE, Group.STOPPED) and not row.waits and not asked(row) and not row.session.fault


def is_chosen(stage: Stage, row: Row) -> bool:
    return stage.chosen is not None and stage.chosen.key == row.key


def ordered(stage: Stage) -> list[Row]:
    leads = [row for row in stage.view.rows if team.lead(row) and row.session.group is not Group.STOPPED]
    others = [row for row in stage.view.rows if row not in leads]
    names = dict.fromkeys(box_of(row) for row in others)
    return [*leads, *(row for name in names for row in others if box_of(row) == name)]


def boxes(rows: list[Row]) -> list[Box]:
    found: dict[str, list[Row]] = {}
    for row in rows:
        found.setdefault(box_of(row), []).append(row)
    return list(found.items())


def task(stage: Stage, row: Row) -> str:
    title = team.task(stage.view, row)[1]
    return visible(row.session.text) if row.session.fault else "" if title is None or title == team.NO_TASK else title


def doing(stage: Stage, row: Row) -> str:
    known = row.session.text if row.session.group is Group.WORKING and row.session.text not in ("", BUSY) else ""
    said = visible(row.session.action or known) or (visible(_now(row)) if _fresh(stage, row) else "")
    tool, colon, rest = said.partition(":")
    if " " in tool:
        return said
    return VERBS.get(tool, "") + rest.strip() if colon and rest.strip() else ""


def _fresh(stage: Stage, row: Row) -> bool:
    at, began = row.told.get("now_at"), stage.feed.lanes.began(row)
    return isinstance(at, int | float) and at >= max(began or 0, stage.now - FRESH)


def today(stage: Stage) -> Counter[str]:
    return stage.view.progress.since(midnight(stage.now))


def limits(stage: Stage) -> list[tuple[str, str, Meter | str]]:
    used_by = {row.session.tool for row in stage.view.rows}
    return [limit for limit in lower.limits(stage) if isinstance(limit[2], Meter) or limit[0] in used_by]


def used(meter: Meter) -> str:
    return f"{'≥' if meter.floor else ''}{meter.used:.0f}%"


def top(canvas: Canvas, stage: Stage) -> tuple[int, list[str]]:
    head(canvas, stage, today(stage).total())
    if row := front(stage):
        return _call_out(canvas, stage, row)
    if asking := _asking(stage):
        return _questions(canvas, asking, stage), []
    canvas.put(1, 2, "━" * (canvas.columns - 4), CALM if stage.view.rows and not stage.view.failed else HALF)
    return 2, []


def _asking(stage: Stage) -> list[Row]:
    return sorted((row for row in stage.view.rows if asked(row) and not row.waits), key=lambda row: -(stage.lasted(row) or 0))


def _questions(canvas: Canvas, asking: list[Row], stage: Stage) -> int:
    line, room, shown = 2, canvas.columns - 8, asking[:FEW]
    for row in shown:
        said = canvas.put(line, 3, f"{number(row)} ", strong(ASKED)) if len(asking) > 1 else 3
        for text in question(asked(row), room - said, 2):
            canvas.put(line, said, text, strong(WHITE))
            canvas.places[line].append((1, canvas.columns - 1, row.number))
            line += 1
    if len(asking) > len(shown):
        line = canvas.put(line, 3, f"+{len(asking) - len(shown)} more", strong(ASKED)) and line + 1
    first = next((row for row in shown if is_chosen(stage, row)), shown[0])
    attention.said(canvas, line, 3, room, ["[Enter] answer"] if is_chosen(stage, first) else [f"[{number(first)}] choose"])
    canvas.box(0, 1, canvas.columns - 1, line + 1, ASKED)
    return line + 2


def front(stage: Stage) -> Row | None:
    return next((row for row in stage.waiting if is_chosen(stage, row)), stage.waiting[0] if stage.waiting else None)


def _call_out(canvas: Canvas, stage: Stage, row: Row) -> tuple[int, list[str]]:
    waiting, at = stage.waiting, 4
    others = [one for one in waiting if one is not row] or _asking(stage)
    beside_box = bool(others) and canvas.columns >= WIDE
    side = canvas.columns - SIDE if beside_box else canvas.columns - 1
    asks = team.question(row)
    beside = letters.draw(canvas, 2, at, "NEEDS YOU", HOT, 2) + 4 if stage.large else at
    room, deep = side - 5 - beside, max(stage.rows // (8 if len(waiting) == 1 else 12), 1)
    line = _named(canvas, 2, beside, side - 4, row, stage)
    lines, about = wrap(asks, room, min(deep, 3) if stage.large else deep), _about(stage, row, room)
    under = stage.large and not _is_whole(lines, asks)
    if under:
        _put(canvas, line, beside, about)
        lines, beside, room, line = wrap(asks, side - 5 - at, deep), at, side - 5 - at, 3 + LARGE
    for text in lines:
        canvas.put(line, beside, text, strong(WHITE))
        line += 1
    deeper = stage.large and not under and 2 + len(lines) + len(about) > LARGE + 2
    if deeper:
        beside, room, line = at, side - 5 - at, max(line, 2 + LARGE)
        about = _about(stage, row, room)
    line, further = _further(canvas, line, beside, room, row, max(stage.rows // (6 if len(waiting) == 1 else 12), 1))
    line = line if under else _put(canvas, line, beside, about)
    if stage.large and not deeper and len(stage.view.rows) <= FEW and row.session.latest:
        line = _said(canvas, line + 1, beside, room, [visible(text) for text in row.session.latest.said if text])
    line = max(line, 1 + LARGE) if stage.large else line
    attention.said(canvas, line, beside, room, attention.ways(row, stage))
    canvas.box(1, 1, canvas.columns - 1, line + 1, HOT, 2)
    for place in range(2, line + 1):
        canvas.places[place].append((1, side - 3, row.number))
    shown = [*(attention.held(row) if _is_whole(lines, asks) else []), *further]
    if beside_box:
        canvas.down(side - 3, 2, line, HALF)
        shown += _others(canvas, line, side, others, len(waiting) > 1, stage)
    return line + 3, shown


def _about(stage: Stage, row: Row, room: int) -> list[tuple[str, str]]:
    reason = dict(team.facts(stage.view, row, "")).get("Reason", "")
    found = [(name, wrap(text, room - 8, ABOUT)) for name, text in (("Task", task(stage, row)), ("Reason", reason)) if text]
    return [(name if place == 0 else "", text) for name, lines in found for place, text in enumerate(lines)]


def _put(canvas: Canvas, line: int, at: int, about: list[tuple[str, str]]) -> int:
    for line, (name, text) in enumerate(about, line):
        canvas.put(line, at, name, SOFT)
        canvas.put(line, at + 8, text, TEXT)
    return line + bool(about)


def _further(canvas: Canvas, line: int, at: int, room: int, row: Row, most: int) -> tuple[int, list[str]]:
    more = [(str(prompt.get("id")), visible(f"{prompt.get('tool')}: {prompt.get('command')}")) for prompt in row.prompts[1:]]
    fit = [one for one in more if width_of(one[1]) <= room]
    shown = fit if len(fit) == len(more) <= most else fit[: most - 1]
    for _, text in shown:
        canvas.put(line, at, text, TEXT)
        line += 1
    if len(shown) < len(more):
        canvas.put(line, at, f"+{len(more) - len(shown)} more", strong(HOT))
        line += 1
    return line, [name for name, _ in shown]


def _is_whole(lines: list[str], text: str) -> bool:
    return " ".join(lines) == text or "".join(lines) == text


def _named(canvas: Canvas, line: int, at: int, end: int, row: Row, stage: Stage) -> int:
    many = f"   asks 1 of {len(row.prompts)}" if len(row.prompts) > 1 else ""
    ago = lasts(stage.lasted(row))
    named = canvas.put(line, at, f"{number(row)}  ", strong(WHITE))
    named = canvas.put(line, named, middle(team.called(row), end - named - width_of(ago) - width_of(many) - 3), strong(WHITE))
    canvas.put(line, canvas.put(line, named + 3, ago, strong(HOT)), many, strong(WHITE))
    return line + 1


def _said(canvas: Canvas, line: int, at: int, room: int, said: list[str]) -> int:
    parts = [part for text in said for part in SENTENCE.split(text)]
    while parts and len(lines := folded(" ".join(parts), room)) > 5:
        parts = parts[1:]
    if not parts:
        return line - 1
    canvas.put(line, at, "ITS LAST ANSWER", strong(SOFT))
    for text in lines:
        line += 1
        canvas.put(line, at, text, TEXT)
    return line + 2


def answers(canvas: Canvas, line: int, end: int, stage: Stage, room: int = READ, most: int = 9) -> int:
    free = sorted((row for row in ordered(stage) if row.session.latest and not row.waits), key=lambda row: not is_chosen(stage, row))
    last = line
    for row in free[:most]:
        lines: list[str] = []
        for text in reversed([visible(text) for text in row.session.latest.said if text] if row.session.latest else []):
            own = folded(text, min(room, READ))
            if len(own) + len(lines) > end - line:
                break
            lines = [*own, *lines]
        if end - line < SPARE or not lines:
            continue
        canvas.put(line, 3, f"LAST ANSWER OF {number(row)}", strong(SOFT))
        for place, text in enumerate(lines, line + 1):
            canvas.put(place, 3, text, TEXT)
        last = line + len(lines)
        line = last + 2
    return last


def _others(canvas: Canvas, last: int, at: int, others: list[Row], waits: bool, stage: Stage) -> list[str]:
    end, tone = canvas.columns - 2, HOT if waits else ASKED
    canvas.put(2, at, f"{len(others)} MORE NEED{'S' if len(others) == 1 else ''} YOU" if waits else "ASKED YOU, THEN STOPPED", strong(tone))
    line, room, held = 3, last - 2, []
    shown = others if len(others) <= room else others[: room - 1]
    free = room - len(shown) - (len(shown) < len(others))
    for row in shown:
        ago = lasts(stage.lasted(row))
        canvas.put(line, at, sign(row)[0], strong(tone))
        own = strong(WHITE) if waits else strong(tint_of(stage, row)[0])
        right(canvas, line, at + 4, str(number(row)), own if waits else strong(tone))
        canvas.put(line, at + 5, middle(team.called(row), end - at - 7 - width_of(ago)), own)
        right(canvas, line, end, ago, strong(tone))
        most = min(free, 2)
        lines = whole(team.asks(row), end - at - 5, most) if row.waits else question(asked(row), end - at - 5, most) if most else []
        held += attention.held(row) if _is_whole(lines, team.question(row)) else []
        for place, text in enumerate(lines, line + 1):
            canvas.put(place, at + 5, text, SOFT)
        for place in range(line, line + 1 + len(lines)):
            canvas.places[place].append((at, end, row.number))
        line, free = line + 1 + len(lines), free - len(lines)
    if len(shown) < len(others):
        canvas.put(line, at, f"+{len(others) - len(shown)} more", strong(tone))
    return held


def finished(stage: Stage) -> list[Entry]:
    rows = {name: row for row in stage.view.rows for name in (row.session.name, row.session.id) if name}
    found = []
    for done in stage.view.progress.finished:
        if stage.now - done.at >= DAY:
            continue
        row, clock = rows.get(done.session), time.localtime(done.at)
        when = time.strftime("%H:%M" if done.at >= midnight(stage.now) else "%a", clock)
        found.append((f"{timeline.DONE} {when}", str(number(row)) if row else "", done.title, project_tint(stage, visible(done.project))[0]))
    return found


def following(stage: Stage) -> list[Entry]:
    order = dict.fromkeys(row.project for row in stage.view.rows)
    titles = stage.view.progress.following
    return [(visible(project), "", titles[project], project_tint(stage, visible(project))[0]) for project in order if titles.get(project)]


def is_narrow(stage: Stage) -> bool:
    return stage.columns < SPLIT


def wanted(stage: Stage, titles: int = TITLES, *, low: bool = False) -> int:
    meters = limits(stage) if stage.view.usage else []
    if low or is_narrow(stage):
        return 1 + max(min(len(finished(stage)), titles), min(len(following(stage)), titles)) + 2 * bool(meters)
    return max(2 * len(meters), 1 + min(len(finished(stage)), titles), 1 + min(len(following(stage)), titles))


def below(canvas: Canvas, line: int, end: int, stage: Stage, titles: int = TITLES, *, fill: bool = False, low: bool = False) -> int:
    low = low or is_narrow(stage)
    meters_here = bool(stage.view.usage and limits(stage))
    usage = USAGE if meters_here and not low else 0
    if meters_here and not usage:
        usage_line(canvas, end, stage)
        end -= 2
    most = min(max(titles, end - line - SPARE), MORE) if low else titles if end - line < 2 * MORE else MORE
    lists = [(title, found) for title, found in (("JUST FINISHED", finished(stage)), ("COMES NEXT", following(stage))) if found]
    free, last = canvas.columns - 3 - usage, line
    if not stage.view.tracked:
        lists = []
        for last, text in enumerate(NO_TRACKER, line):
            canvas.put(last, 3, text, SOFT)
    if fill and not lists and usage:
        last = max(last, answers(canvas, line, end, stage, free - 4, 1))
    rooms = [free] if len(lists) == 1 else [round(free * 0.57), free - round(free * 0.57)]
    at = 3
    for (title, found), room in zip(lists, rooms, strict=False):
        last = max(last, _listed(canvas, line, end - (not low), at, room - 4, title, found[:most]))
        at += room
    return max(last, meters(canvas, line, end, canvas.columns - usage, stage)) if usage else last


def _listed(canvas: Canvas, line: int, end: int, at: int, room: int, title: str, found: list[Entry]) -> int:
    head_at, names = line, max(width_of(name) for name, _, _, _ in found)
    beside = names + (5 if any(own for _, own, _, _ in found) else 2)
    line += 1
    for name, own, text, tint in found:
        said = short(text, room - beside, 2)
        if not said or line + len(said) - 1 > end:
            continue
        canvas.put(line, at, name, SOFT if own or name.startswith(timeline.DONE) else tint)
        right(canvas, line, at + beside - 1, own, strong(tint))
        for one in said:
            canvas.put(line, at + beside, one, TEXT)
            line += 1
    if line > head_at + 1:
        canvas.put(head_at, at, title, strong(SOFT))
    return line - 1


def meters(canvas: Canvas, line: int, end: int, at: int, stage: Stage) -> int:
    found, before = limits(stage), ""
    canvas.put(line, at, "USAGE", strong(SOFT))
    right(canvas, line, at + USAGE - 4, "resets in" if any(isinstance(one[2], Meter) for one in found) else "", SOFT)
    step = 2 if 2 * len(found) - 1 <= end - line else 1
    for place, (tool, name, meter) in zip(range(line + 1, end + 1, step), found, strict=False):
        canvas.put(place, at, tool if tool != before else "", strong(TEXT))
        before = tool
        if not isinstance(meter, Meter):
            canvas.put(place, at + 9, "not known yet", SOFT)
            continue
        tone = WHITE if meter.used >= HOT_FROM else TEXT
        canvas.put(place, at + 9, name, SOFT)
        share(canvas, place, at + 17, METER, meter.used, tone)
        right(canvas, place, at + 23 + METER, used(meter), strong(tone))
        right(canvas, place, at + USAGE - 4, live._span(meter.resets_at - stage.now), SOFT)
    return min(line + 1 + step * (len(found) - 1), end)


def share(canvas: Canvas, line: int, at: int, size: int, percent: float, style: str) -> None:
    full = min(max(round(size * percent / 100), 1 if percent else 0), size)
    canvas.put(line, at, "▄" * full, style)
    canvas.put(line, at + full, "▁" * (size - full), HALF)


def usage_line(canvas: Canvas, line: int, stage: Stage) -> None:
    if not stage.view.usage:
        return
    runs = {row.session.tool for row in stage.view.rows}
    found = [limit for limit in lower.limits(stage) if isinstance(limit[2], Meter) or limit[0] in runs]
    highest = {tool: name for tool, name, _ in sorted(found, key=lambda one: one[2].used if isinstance(one[2], Meter) else 0)}
    pieces: list[tuple[str, str]] = []
    for limits, long in ((found, 10), (found, 6), (found, 0), ([one for one in found if highest[one[0]] == one[1]], 0), ([one for one in found if highest[one[0]] == one[1]], -1)):
        pieces = _pieces(limits, long, stage)
        if 2 + sum(width_of(text) for text, _ in pieces) <= canvas.columns - 1:
            break
    at = 2
    for text, style in pieces:
        at = canvas.put(line, at, text, style, max(canvas.columns - 1 - at, 0))


def _pieces(limits: list[tuple[str, str, Meter | str]], long: int, stage: Stage) -> list[tuple[str, str]]:
    pieces, before = [], ""
    for tool, name, meter in limits:
        if tool != before:
            pieces.append((f"{tool} ", strong(TEXT)))
        before = tool
        if not isinstance(meter, Meter):
            pieces.append(("usage unknown   ", SOFT))
            continue
        style = WHITE if meter.used >= HOT_FROM else TEXT
        if long < 0:
            pieces += [(f"{name} ", SOFT), (f"{used(meter)}   ", strong(style))]
            continue
        full = min(max(round(meter.used * long / 100), 1), long)
        pieces += [(f"{name} ", SOFT), ("▄" * full, style), ("▁" * (long - full) + " " * bool(long), HALF)]
        pieces += [(f"{used(meter)} ", strong(style)), (f"{live._span(meter.resets_at - stage.now)} left   ", SOFT)]
    return pieces and [*pieces[:-1], (pieces[-1][0].rstrip(), pieces[-1][1])]
