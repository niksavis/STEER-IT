import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from steer_it import cockpit, front_task
from steer_it.cockpit import BOLD, GREY, LEADS, NEEDS_LINE, NO_REASON, SELECTED_LINE, STATES, Bar, Line, Row, View, asked, clip, fit, in_chat, middle, question, state_of, width_of
from steer_it.guess import MAY_ASK
from steer_it.keys import ALWAYS, WAITING, now as bound_keys
from steer_it.needs import age, visible
from steer_it.opening import why_not
from steer_it.session import TOOLS, Group, Kind

LEAD, POINTER = "◆", "▶"
ALL_KEYS = "?"
SIDE_BY_SIDE = 72
WITH_STATE, WITH_DOING = 36, 57
NUMBER, NAME, STATE, SINCE = 3, 18, 9, 3
KINDS = {Kind.WINDOW: "window", Kind.BACKGROUND: "background", Kind.STARTED: "helper", Kind.RUN: "run", Kind.UNKNOWN: "-"}
NOT_READ = "reading"
MANY = re.compile(r"\d+ records")
NO_TASK = "no task"

Part = tuple[str, str]


@dataclass(frozen=True)
class Slid:
    lines: list[Line]
    seen: list[Row]
    up: int = 0
    down: int = 0


def lead(row: Row) -> bool:
    return row.told.get("role") in LEADS


def asks(row: Row) -> str:
    count = len(row.prompts)
    return f"1 of {count}: {question(row)}" if row.waits and count > 1 else question(row)


def plain(view: View, height: int, columns: int, now: float, typing: bool = False) -> Slid:
    every = view.urgent()
    waits = [row for row in every if row.waits]
    rest = [row for row in every if not row.waits]
    parts = [every]
    if waits and rest and (typing or height >= 4) and len(view.rows) > height:
        parts = [waits, rest]
    top = min(len(waits), height if typing else height // 2) if len(parts) > 1 else height
    slids: list[Slid] = []
    for rows, room in zip(parts, (top, height - top), strict=False):
        slids.append(_slide(view, rows, room, lambda row: _row(view, row, columns, now), columns))
    first, last = slids[0], slids[-1]
    chosen = view.selected()
    if len(slids) > 1 and chosen and chosen.waits:
        up, down = first.up, first.down or rest[0].number
    elif len(slids) > 1:
        up, down = last.up or waits[-1].number, last.down
    else:
        up, down = first.up, first.down
    view.up, view.down = up, down
    return Slid([line for slid in slids for line in slid.lines], [row for slid in slids for row in slid.seen], up, down)


def call_lines(row: Row, width: int, room: int) -> tuple[list[Line], list[str]]:
    answer = row.prompts[0].get("answer")
    address = wrapped(str(answer), width, 2) if answer else []
    space = max(room - len(address), 1)
    several = len(row.prompts) > 1
    if space < 2 * len(row.prompts):
        lines, shown = _short_calls(row.prompts, width, space)
        return [*lines, *address], shown
    each = max(min(max(3, space // len(row.prompts) - several), space - 2 * several), 2)
    lines: list[Line] = []
    shown = []
    for place, prompt in enumerate(row.prompts):
        part = [Line(text, BOLD) for text in cockpit._prompt_lines(prompt, each, width)]
        left = len(row.prompts) - place
        if len(lines) + len(part) + (1 if left > 1 else 0) > space:
            lines.append(Line(clip(f" {left} more prompt{'s' if left > 1 else ''} wait: steer prompts", width), NEEDS_LINE))
            break
        read = "".join(line.text for line in part[1:]).partition(" …")
        shown += [str(prompt.get("id"))] if len(part) > 1 and not read[1] else []
        lines += part
    return [*lines[:space], *address], shown


def _short_calls(prompts: list[dict], width: int, space: int) -> tuple[list[Line], list[str]]:
    listed = prompts if len(prompts) <= space else prompts[: max(space - 1, 1)]
    lines, shown = [], []
    for prompt in listed:
        lead = f" {visible(str(prompt.get('tool')))}: "
        text = lead + visible(str(prompt.get("command") or ""))
        named = f" prompt {visible(str(prompt.get('id')))} {text}"
        lines.append(Line(named if len(prompts) == 1 and width_of(named) <= width else clip(text, width), BOLD))
        shown += [str(prompt.get("id"))] if width_of(text) <= width else []
    left = len(prompts) - len(listed)
    lines += [Line(clip(f" {left} more wait: steer prompts", width), NEEDS_LINE)] if left and space > len(listed) else []
    return lines, shown


def action(row: Row) -> str:
    now = row.told.get("now")
    return row.session.action or (now if isinstance(now, str) else "")


def task(view: View, row: Row) -> tuple[str, str | None]:
    record = visible(str(row.told.get("task") or ""))
    record = "" if record == NOT_READ else record
    title = visible(view.titles.get(record.partition(" ")[0], ""))
    if title:
        return record, title
    if view.unread or row.told.get("task") == NOT_READ:
        return record, visible(view.known.get(row.key, "")) or record
    return record, record or None


def purpose(view: View, row: Row) -> str:
    record = str(row.told.get("task") or "").partition(" ")[0]
    what = view.titles.get(record) or row.told.get("goal") or view.goals.get(row.project)
    last = action(row)
    works = row.session.group in (Group.WORKING, Group.UNKNOWN)
    parent = f"started by {row.session.parent}" if row.session.kind is Kind.STARTED and row.session.parent else ""
    parts = [parent, row.session.fault, str(what or ""), last if works else f"last: {last}" if last and not what else ""]
    return visible(" · ".join(part for part in parts if part))


def seen(rows: list[Row], columns: int) -> list[str]:
    room = columns - (4 + NUMBER + NAME + 1 + STATE + 1 + SINCE + 1) - 2
    asking = [row for row in rows if row.prompts and row.session.group is Group.WAITING]
    before = {row.key: visible(f"{f'1 of {len(row.prompts)}: ' if len(row.prompts) > 1 else ''}{row.prompts[0].get('tool')}: ") for row in asking}
    return [str(row.prompts[0].get("id")) for row in asking if columns >= WITH_DOING and width_of(before[row.key] + visible(str(row.prompts[0].get("command") or ""))) <= room]


def _counted(rows: list[Row]) -> dict[Group, int]:
    return {group: sum(not row.waits and not asked(row) and not row.session.fault and row.session.group is group for row in rows) for group in (Group.UNKNOWN, Group.WORKING, Group.IDLE)}


def nobody(view: View) -> str:
    there = f" {view.in_another()}." if view.elsewhere else ""
    if view.rows:
        return f"No other session runs{' here' if there else ''}.{there}"
    if view.failed:
        return f" The sessions could not be read. The last lines say why.{there}"
    if view.hidden:
        return f" Only idle helpers remain. [h] shows them.{there}"
    return f" No session runs here, {view.in_another()}. [s] starts one." if there else " No session runs now. [s] starts one."


def _slide(view: View, rows: list[Row], room: int, made: Callable[[Row], Line], width: int, style: str = GREY) -> Slid:
    if len(rows) <= room:
        return Slid([made(row) for row in rows], rows)
    if room < 1:
        return Slid([], [], down=rows[0].number if rows else 0)
    at = next((place for place, row in enumerate(rows) if row.key == view.chosen), 0)
    if room < 3:
        top = min(at, len(rows) - 1)
        size = 1
        lines = [made(rows[top])]
        if room == 2:
            lines.append(_more([*rows[:top], *rows[top + 1 :]], width, "↓" if rows[top + 1 :] else "↑", style))
        return Slid(lines, rows[top : top + 1], rows[max(top - 1, 0)].number if top else 0, rows[top + 1].number if top + 1 < len(rows) else 0)
    top = 0 if at < room - 1 else min(at - (room - 3), len(rows) - (room - 1))
    down = top + room - bool(top) < len(rows)
    size = room - bool(top) - down
    lines = [_more(rows[:top], width, "↑", style)] if top else []
    lines += [made(row) for row in rows[top : top + size]]
    lines += [_more(rows[top + size :], width, "↓", style)] if down else []
    up_to = rows[max(top - size, 0)].number if top else 0
    return Slid(lines, rows[top : top + size], up_to, rows[min(top + 2 * size - 1, len(rows) - 1)].number if down else 0)


def _more(rows: list[Row], width: int, arrow: str, style: str) -> Line:
    if style == NEEDS_LINE:
        return Line(fit(f"  {arrow} {len(rows)} more waiting", width), NEEDS_LINE)
    parts = " ".join(f"{STATES[group][0]}{count}" for group, count in _counted(rows).items() if count)
    waiting, questions = sum(row.waits for row in rows), sum(bool(in_chat(row)) for row in rows)
    faults = sum(bool(row.session.fault) and not row.waits for row in rows)
    return Line(fit(f"  {arrow} {len(rows)} more  {f'!{waiting} ' if waiting else ''}{f'?{questions} ' if questions else ''}{f'▲{faults} ' if faults else ''}{parts}", width), NEEDS_LINE if waiting else style)


def since(row: Row, now: float) -> str:
    return age(row.since, now) if row.since else ""


def called(row: Row) -> str:
    return row.name or f"{TOOLS.get(row.session.tool, row.session.tool)}, no name"


def _row(view: View, row: Row, width: int, now: float) -> Line:
    chosen = row.key == view.chosen
    symbol, state, style = state_of(row)
    with_state, with_doing = width >= WITH_STATE, width >= WITH_DOING
    room = max(width - 4 - NUMBER - 2 - SINCE - (STATE + 1 if with_state else 0), 1) if not with_doing else NAME
    name = middle((f"{LEAD} " if lead(row) else "") + called(row), room)
    text = f"{POINTER if chosen else ' '}{'█' if row.waits else ' '}{cockpit.number_of(row):>{NUMBER - 1}} {symbol} "
    start = len(text)
    marks: list[tuple[int, int, str]] = [(0, 1, SELECTED_LINE)] if chosen else []
    marks.append((1, start - 1, style))
    marks.append((start, start + len(name), style))
    text += f"{fit(name, room)} "
    if with_state:
        at = len(text)
        text += f"{state:<{STATE}} "
        marks.append((at, at + len(state), style))
    text += f"{since(row, now):>{SINCE}} "
    if with_doing:
        at = len(text) + 1
        said = asks(row) if row.waits else " · ".join(part for part in (cockpit.says_it_works(row), cockpit.not_confirmed(row), visible(in_chat(row)), purpose(view, row)) if part)
        said = f"{said} · ? {MAY_ASK}" if row.waits and not row.prompts and in_chat(row) else said
        text += f" {clip(said, width - width_of(text) - 2)}"
        marks += [(at, len(text), GREY)] if not chosen and not row.waits else []
    return Line(fit(text, width), "", tuple(marks), row.number)


def facts(view: View, row: Row, for_how_long: str) -> list[Part]:
    task = str(row.told.get("task") or "")
    tool = TOOLS.get(row.session.tool, row.session.tool)
    state = f"no signal: {tool} does not say whether it works or waits" if not row.waits and row.session.group is Group.UNKNOWN else state_of(row)[1]
    kind = "" if row.session.kind is Kind.UNKNOWN else f"{row.session.kind.value} session"
    if row.session.kind is Kind.STARTED:
        kind = f"helper of {row.session.parent}" if row.session.parent else "helper"
    last = action(row)
    asks = question(row) if row.waits and question(row) != NO_REASON else ""
    text = row.session.text
    words = "" if text in ("", "input needed", cockpit.BUSY, cockpit.UNSAID, last) or (row.waits and (cockpit.prompt_of(row) or row.session.open_call or visible(text) in question(row))) else text
    said = {Group.WAITING: "Reason", Group.STOPPED: "Open again"}.get(row.session.group, "Error" if row.session.fault else "Last words")
    title = view.titles.get(task.partition(" ")[0], "")
    goal = str(view.goals.get(row.project) or "")
    now = "Now" if row.session.group is not Group.IDLE else "Asked" if last.endswith("?") else "Did last"
    chat = [("Asked", said_in_chat)] if (said_in_chat := in_chat(row)) and (row.waits or row.session.group is Group.WORKING) else []
    chat += [("Answer", left)] if (left := cockpit.not_confirmed(row)) else []
    if not view.changes:
        project = f"in {row.project}" if row.waits and row.project != cockpit.OTHER else ""
        shown = [("State", ", ".join(part for part in (state, for_how_long, project, row.session.tool, kind, str(row.told.get("role") or "")) if part)), ("Task", f"{task}  {title}".rstrip())]
        shown += [*([("Asks", asks)] if asks else []), *chat]
        shown += [("Last" if row.waits else now, last)] if last and not (row.waits and visible(last) in question(row)) else []
        shown += [(said, words)] if words and (row.session.fault or not last or row.session.group is Group.STOPPED) else []
        return [(name, visible(value)) for name, value in [*shown, ("Goal", goal)] if value]
    facts = [("State", ", ".join(part for part in (state, for_how_long, row.session.tool, kind, str(row.told.get("role") or "")) if part))]
    facts += [("Task", f"{task}  {title}".rstrip()), ("Asks", asks), *chat, ("Last" if row.waits else now, last)]
    facts += [(said, words), ("Goal", goal), ("Project", row.project if row.project != cockpit.OTHER else "")]
    return [(name, visible(value)) for name, value in facts if value]


def why(view: View, row: Row) -> str:
    way = view.way_of(row.session)
    if way is None:
        return why_not(row.session) if row.session.group is Group.STOPPED else "It runs in another window. Go there to answer or to write."
    if way.failed:
        return "[Enter] shows its tab with the reason. [x] closes the tab."
    if way.hosted:
        return "[Tab] opens its screen below the lanes, to write. [Enter] opens it in full."
    return f"[Enter] opens it in {way.where}. Way back: {way.back}. You cannot type to it here, because it runs outside STEER-IT."


def wrapped(text: str, width: int, most: int, style: str = "") -> list[Line]:
    return [replace(line, style=style) if style else line for line in cockpit.told_lines(text, width, most)]


def front(view: View) -> Bar:
    return [("Esc", "front page")] if view.away else []


def back(view: View) -> str:
    presses = max(len(view.over), 1) + view.away
    return "front page" if presses == 1 else f"{presses} times to front page"


def stops(view: View) -> bool:
    chosen = view.selected()
    way = view.way_of(chosen.session) if chosen else None
    return chosen is not None and chosen.session.group is not Group.STOPPED and not (way and way.failed)


def front_keys(view: View) -> Bar:
    *others, last = keys(view)
    return [*front(view), *others, *([cockpit.STOP] if stops(view) else []), last]


def keys(view: View, reading: bool = False) -> Bar:
    chosen = view.selected()
    way = view.way_of(chosen.session) if chosen else None
    bar = [("y", "approval page")] if view.call() else []
    name = middle(chosen.name or "it", 20) if chosen else ""
    waiting = view.asking()
    named = reading or (waiting is not None and waiting is not chosen)
    if chosen and way and way.failed:
        bar.append(("x", "close its tab"))
    elif chosen and way and way.hosted:
        bar.append(("Tab", f"{'answer' if chosen.waits else 'write to'} {name}" if named else "write to it"))
    if chosen and in_chat(chosen):
        bar.append(cockpit.NOT_ASKED)
    opens = [("l", f"look at {middle(waiting.name or 'it', 30)}")] if waiting and waiting is not chosen else []
    bar = [("Esc", back(view)), *opens, *bar] if reading else [("l", f"look at {middle(waiting.name or 'it', 30)}" if waiting else "look"), *bar] if chosen or waiting else bar
    bar += [(bound_keys().short(WAITING) if view.tabs else ALWAYS[WAITING], "next waiting")] if view.next_wait() else []
    bar += [("↑↓", "choose")] if len(view.rows) > 1 else []
    bar += [("Enter", (f"{name} in full" if named else "full screen") if way.hosted else f"go to {name if named else 'it'}")] if way else []
    return [*bar, ("b", cockpit.GOALS), cockpit.for_you(view) if reading else front_task.key(view), ("s", "new session"), *([] if reading else [("z", "usage"), ("t", "changes")]), (ALL_KEYS, "all keys")]


def facts_line(row: Row) -> str:
    said = visible(action(row))
    return "  ·  ".join(part for part in (state_of(row)[1], visible(str(row.told.get("task") or "")), f"it said last: {said}" if said else "") if part)
