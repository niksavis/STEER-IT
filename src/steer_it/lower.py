import time
from dataclasses import replace

from steer_it import live, team
from steer_it.attention import NEXT, acted, enters, folded, place_of
from steer_it.cells import width_of
from steer_it.cockpit import PRESSED, Row, clip, middle
from steer_it.frames import DIM, FRAME, HOT, NEED, PICK, RULE, SOFT, TEXT, WARM, WHITE, Canvas, strong
from steer_it.live import Meter
from steer_it.needs import visible
from steer_it.session import Group
from steer_it.stage import LIST, READ, TYPE, Stage, number, span

LABEL = 12
KEY_ROWS = 4
USAGE_ROWS = 6
SPARE = 2
WARM_FROM, HOT_FROM = 70, 90
OLD_AFTER = 600
OFF = "off, show it with: steer activity on"
NO_TASK = "no task known"

Fact = tuple[str, str]


def height(stage: Stage, room: int) -> int:
    if stage.small or stage.low:
        wanted = 5 + any(row.waits for row in stage.view.rows) + bool(stage.view.usage)
        return max(min(wanted, room), 0)
    least = KEY_ROWS + 2 + (USAGE_ROWS - 1 if stage.view.usage else 0)
    width = _divider(stage.columns) - 3
    rows = [row for row in stage.view.rows if not row.prompts]
    largest = max((sum(len(_folds(fact, width)) for fact in _facts(stage, row)) + 2 for row in rows), default=0)
    return max(min(max(least, min(largest, least + SPARE)), room), 0)


def draw(canvas: Canvas, top: int, height: int, stage: Stage) -> list[str]:
    if height < 3 or canvas.columns < 12:
        return []
    if stage.small or stage.low:
        usage = bool(stage.view.usage) and height > 3
        if usage:
            _usage_line(canvas, top + height - 1, stage)
        return _small(canvas, top, height - usage, stage)
    middle_line, right, bottom = _divider(canvas.columns), canvas.columns - 1, top + height - 1
    canvas.box(0, top, right, bottom, FRAME)
    canvas.down(middle_line, top, bottom, FRAME)
    has_usage = bool(stage.view.usage) and height >= USAGE_ROWS + 3
    split = bottom - USAGE_ROWS + 1 if has_usage else bottom
    shown = _chosen(canvas, top, bottom, middle_line, stage)
    chosen = stage.chosen
    canvas.title(top, middle_line, right, [(f"YOUR KEYS FOR {number(chosen)}" if chosen else "YOUR KEYS", strong(PICK))])
    _keys(canvas, top + 1, middle_line + 2, right - middle_line - 3, split - top - 1, stage)
    if has_usage:
        canvas.across(split, middle_line, right, FRAME)
        _usage(canvas, split, middle_line, right, stage)
    return shown


def _divider(columns: int) -> int:
    return columns - (73 if columns >= 150 else 62)


def _facts(stage: Stage, row: Row) -> list[Fact]:
    lasted = stage.lasted(row)
    facts = team.facts(stage.view, row, f"for {span(lasted)}" if lasted is not None else "")
    last = visible(row.session.action)
    facts = [(name, f"{value}{acted(row, stage)}" if last and value == last else value) for name, value in facts]
    if (still := stage.still(row)) is not None:
        facts.append(("Quiet", f"no action and no output for {span(still)}"))
    lane = stage.feed.lanes.lanes.get(row.key)
    if lane and lane.changes:
        turns, worked = lane.turns(stage.now)
        since = time.strftime("%H:%M", time.localtime(lane.changes[0][0]))
        facts.append(("Worked", f"{span(worked)} since {since}, {turns} turn{'' if turns == 1 else 's'}"))
    if not any(name == "Task" for name, _ in facts):
        facts.insert(1, ("Task", NO_TASK))
    order = {"Asks": 0, "Error": 1, "Task": 2, "State": 3, "Quiet": 4}
    return sorted(facts, key=lambda fact: order.get(fact[0], 5))


def _folds(fact: Fact, width: int) -> list[str]:
    return folded(fact[1], max(width - LABEL, 8))


def _title(canvas: Canvas, row: int, left: int, right: int, stage: Stage) -> int:
    chosen = stage.chosen
    if chosen is None:
        return canvas.title(row, left, right, [("NOTHING CHOSEN", strong(PICK))])
    lead = {READ: "SCREEN OF", TYPE: "YOU TYPE INTO"}.get(stage.mode, "CHOSEN")
    at = canvas.put(row, left + 2, f" {lead} {number(chosen)} ", strong(PICK), max(right - left - 3, 0))
    room = right - 2 - at
    if room < 4:
        return at
    at = canvas.put(row, at, f"{middle(team.called(chosen), room - 1)} ", strong(NEED if chosen.waits else WHITE), room)
    where = place_of(chosen)
    if width_of(where) + 2 <= right - 2 - at:
        at = canvas.put(row, at, f" {where} ", TEXT)
    return at


def _chosen(canvas: Canvas, top: int, bottom: int, right: int, stage: Stage) -> list[str]:
    row, width, room = stage.chosen, right - 3, bottom - top - 1
    if row is None:
        _title(canvas, top, 0, right, stage)
        canvas.put(top + 1, 2, team.nobody(stage.view).strip() if not stage.view.rows else "Type a number to choose a session.", SOFT, width)
        return []
    at, shown = top + 1, []
    facts = _facts(stage, row)
    if row.prompts and room > 0:
        lines, shown = team.call_lines(row, width, room)
        for line in lines[:room]:
            canvas.put(at, 1, replace(line, style=strong(WHITE)), room=width)
            at += 1
        facts = [fact for fact in facts if fact[0] != "Asks"]
    left_out = 0
    for name, value in facts:
        lines = folded(value, max(width - LABEL, 8))
        if at + len(lines) > bottom:
            left_out += 1
            continue
        hot = name in ("Asks", "Error")
        canvas.put(at, 2, name, strong(NEED) if hot else SOFT, LABEL - 1)
        for line in lines:
            canvas.put(at, 2 + LABEL, line, strong(WHITE) if hot or (name == "Task" and value != NO_TASK) else TEXT, width - LABEL)
            at += 1
    _title(canvas, top, 0, right, stage)
    if left_out:
        canvas.title(bottom, 0, right, [(f"{left_out} more fact{'' if left_out == 1 else 's'} do{'es' if left_out == 1 else ''} not fit", SOFT)])
    return shown


def _own_keys(stage: Stage) -> list[tuple[str, str]]:
    view, row = stage.view, stage.chosen
    if stage.mode == TYPE:
        return [("F12", "back to the list"), ("", f"All other keys go to {number(row) if row else 'it'}.")]
    works = {key for key, _ in team.keys(view, stage.mode == READ)}
    found: list[tuple[str, str]] = []
    way = view.way_of(row.session) if row else None
    if row and way and "Enter" in works:
        found.append(("Enter", enters(view, row)))
        found.append(("", "then F12 comes back" if way.hosted else f"way back: {way.back}"))
    if "Esc" in works:
        found.append(("Esc", "close, back to the list"))
    if "y" in works:
        found.append(("y", "approval page"))
    if "Tab" in works and row:
        found.append(("Tab", f"{'answer' if row.waits else 'write'} below the list"))
    if "Space" in works:
        asking = view.asking()
        is_other = asking is not None and (row is None or asking.key != row.key)
        found.append(("Space", f"look at {number(asking)}" if is_other and asking else "look only"))
    if following := view.next_wait():
        found.append((NEXT, f"next that needs you: {number(following)}" if stage.columns >= 150 else f"next: {number(following)}"))
    if row and row.told.get("role") != "orchestrator":
        found.append(("o", _lead(stage)))
    if row and not way:
        found.append(("", team.why(view, row)))
    return found


def _lead(stage: Stage) -> str:
    lead = next((row for row in stage.view.rows if row.told.get("role") == "orchestrator"), None)
    return f"the Orchestrator: {number(lead)}" if lead else "start an Orchestrator"


def _cap(canvas: Canvas, row: int, at: int, key: str) -> int:
    return canvas.cap(row, at, key, pressed=PRESSED.get(key, key if len(key) == 1 else ""))


def _keys(canvas: Canvas, top: int, left: int, width: int, room: int, stage: Stage) -> None:
    keys = _own_keys(stage)
    long = [text for key, text in keys if not key and width_of(text) > width // 2 - 9]
    keys = [one for one in keys if one[1] not in long]
    split = len(keys) if len(keys) <= room - len(long) else 2 if keys[1:2] and not keys[1][0] else 1
    half = width if split == len(keys) else width // 2
    for column, part in enumerate((keys[:split], keys[split:])):
        at = left + column * half
        for place, (key, text) in enumerate(part[:room]):
            if key:
                _cap(canvas, top + place, at, key)
            first = key == "Enter"
            canvas.put(top + place, at + 8, clip(text, half - 9), strong(WHITE) if first else TEXT if key else SOFT, half - 9)
    line = top + min(max(split, len(keys) - split), room)
    for text in long:
        for part in folded(text, width):
            if line >= top + room:
                return
            canvas.put(line, left, part, SOFT, width)
            line += 1


def _percent(meter: Meter) -> str:
    return f"{'≥' if meter.floor else ''}{meter.used:.0f}%"


def _is_old(stage: Stage, meter: Meter) -> bool:
    return stage.now - meter.read_at > OLD_AFTER


def _heat(stage: Stage, meter: Meter) -> str:
    if _is_old(stage, meter):
        return DIM
    return strong(HOT if meter.used >= HOT_FROM else WARM if meter.used >= WARM_FROM else WHITE)


def _windows(tool: str) -> tuple[str, str]:
    return "5 hours", "month" if tool == "copilot" else "week"


def _closest(stage: Stage, tools: list, room: int) -> tuple[str, str]:
    found = [(cell.used, tool, name, cell) for tool, *cells in tools for name, cell in zip(_windows(tool), cells, strict=True) if isinstance(cell, Meter)]
    if not found:
        return "", ""
    _, tool, name, meter = max(found, key=lambda one: one[0])
    read = f", read {span(stage.now - meter.read_at)} ago" if _is_old(stage, meter) else ""
    style = HOT if meter.used >= HOT_FROM else SOFT
    said = f"closest to its limit: {tool}, {name}, {'at least ' if meter.floor else ''}{meter.used:.0f}%{read}"
    return said if width_of(said) <= room else f"closest: {tool}, {name}, {'at least ' if meter.floor else ''}{meter.used:.0f}%{read}", style


def _said(cell: str) -> str:
    return OFF if cell.startswith("off:") else cell


def _usage(canvas: Canvas, top: int, left: int, right: int, stage: Stage) -> None:
    tools = stage.feed.tools(stage.columns, stage.now)
    wide = right - left >= 70
    read, five, week = left + 11, left + 22, left + (45 if wide else 40)
    canvas.title(top, left, right, [("USAGE", strong(PICK))])
    for at, text in ((read, "read, ago"), (five, "5 HOURS, resets"), (week, "WEEK, resets")):
        canvas.put(top + 1, at, text, SOFT)
    for line, (tool, *cells) in enumerate(tools, top + 2):
        meters = [cell for cell in cells if isinstance(cell, Meter)]
        old = bool(meters) and all(_is_old(stage, meter) for meter in meters)
        canvas.put(line, left + 2, tool, DIM if old else strong(WHITE), 8)
        if meters:
            canvas.put(line, read, f"{span(stage.now - max(meter.read_at for meter in meters))}", DIM if old else SOFT, 9)
        else:
            canvas.put(line, read, clip(_said(next((cell for cell in cells if cell), "")), right - read - 1), SOFT, right - read - 1)
            continue
        for at, end, cell in ((five, week - 1, cells[0]), (week, right, cells[1])):
            if isinstance(cell, Meter):
                _meter(canvas, line, at, end, tool, cell, stage, wide)
            else:
                text = "counts by month" if tool == "copilot" else cell.partition(":")[0] if cell.startswith("unknown") else cell
                canvas.put(line, at, clip(text, end - at - 1), SOFT, end - at - 1)
    said, style = _closest(stage, tools, right - left - 6)
    if said:
        canvas.title(top + USAGE_ROWS - 1, left, right, [(said, style)])


def _meter(canvas: Canvas, line: int, at: int, end: int, tool: str, meter: Meter, stage: Stage, wide: bool) -> None:
    style = DIM if _is_old(stage, meter) else TEXT
    if tool == "copilot":
        at = canvas.put(line, at, "month ", SOFT)
    elif wide:
        full = max(round(meter.used * 8 / 100), 1)
        canvas.put(line, at, "━" * full, _heat(stage, meter))
        canvas.put(line, at + full, "━" * (8 - full), RULE)
        at += 9
    at = canvas.put(line, at, _percent(meter), _heat(stage, meter)) + 2
    resets = live._day(meter.resets_at) if tool == "copilot" else live._span(meter.resets_at - stage.now)
    if width_of(resets) <= end - at - 1:
        canvas.put(line, at, resets, style)


def _usage_line(canvas: Canvas, row: int, stage: Stage) -> None:
    at, end = 1, canvas.columns - 5
    tools = stage.feed.tools(stage.columns, stage.now)
    for place, (tool, *cells) in enumerate(tools):
        old = False
        found = [(cell.used, name, cell) for name, cell in zip(_windows(tool), cells, strict=True) if isinstance(cell, Meter)]
        if found:
            _, name, meter = max(found, key=lambda one: one[0])
            old = _is_old(stage, meter)
            resets = live._day(meter.resets_at) if tool == "copilot" else live._span(meter.resets_at - stage.now).replace(" ", "")
            pieces = [(tool, DIM if old else strong(WHITE)), (f"{span(stage.now - meter.read_at)} old" if old else "", DIM), (name.replace("5 hours", "5h"), DIM if old else SOFT), (_percent(meter), _heat(stage, meter)), (resets, DIM if old else TEXT)]
        else:
            said = next((cell for cell in cells if cell), "")
            pieces = [(tool, strong(WHITE)), ("off" if said.startswith("off:") else "unknown", SOFT)]
        pieces = [piece for piece in pieces if piece[0]]
        while pieces and at + sum(width_of(text) + 1 for text, _ in pieces) + (2 if place else 0) > end:
            pieces = pieces[:-1] if len(pieces) == 5 or (len(pieces) == 4 and not old) else []
        if not pieces:
            break
        if place:
            at = canvas.put(row, at, "│", RULE) + 1
        for text, style in pieces:
            at = canvas.put(row, at, text, style) + 1
    if stage.mode == LIST:
        canvas.cap(row, canvas.columns - 4, "u", pressed="u")


def _small(canvas: Canvas, top: int, height: int, stage: Stage) -> list[str]:
    right, bottom, row = canvas.columns - 1, top + height - 1, stage.chosen
    canvas.box(0, top, right, bottom, FRAME)
    width, room, at, shown = right - 3, height - 2, top + 1, []
    left_out = 0
    if row is None:
        canvas.put(at, 2, team.nobody(stage.view).strip() if not stage.view.rows else "Type a number to choose a session.", SOFT, width)
    else:
        facts = _facts(stage, row)
        if row.prompts and room > 0:
            lines, shown = team.call_lines(row, width, min(room, 2))
            for line in lines[:room]:
                canvas.put(at, 1, replace(line, style=strong(WHITE)), room=width)
                at += 1
            facts = [fact for fact in facts if fact[0] != "Asks"]
        for name, value in facts:
            if at >= bottom:
                left_out += 1
                continue
            hot = name in ("Asks", "Error")
            after = canvas.put(at, 2, f"{name} ", strong(NEED) if hot else SOFT)
            canvas.put(at, after, clip(value, right - 1 - after), strong(WHITE) if hot else TEXT, right - 1 - after)
            at += 1
    end = _title(canvas, top, 0, right, stage)
    if left_out and (said := f" {left_out} more fact{'' if left_out == 1 else 's'} ") and end + width_of(said) + 2 < right:
        canvas.put(top, right - 2 - width_of(said), said, SOFT)
    at = canvas.title(bottom, 0, right, [("YOUR KEYS", strong(PICK))])
    for key, text in _own_keys(stage):
        if not key or at + width_of(key) + width_of(text) + 5 > right:
            continue
        at = canvas.put(bottom, at + 1, " ")
        at = _cap(canvas, bottom, at, key)
        at = canvas.put(bottom, at, f" {text} ", strong(WHITE) if key == "Enter" else TEXT)
    return shown


def last_line(canvas: Canvas, row: int, stage: Stage) -> None:
    chosen, view = stage.chosen, stage.view
    end = canvas.columns - 14
    if stage.mode == TYPE:
        at = canvas.put(row, 1, f"All keys go to {number(chosen)}." if chosen else "All keys go to it.", strong(WHITE)) + 2
        canvas.cap(row, at, "F12", "back to the list")
        return
    if stage.typed:
        _entry(canvas, row, stage)
        return
    at = 1
    if stage.wrong:
        back = f" Back on {number(chosen)}." if chosen else ""
        at = canvas.put(row, 1, f"No session {stage.wrong}.{back} Numbers go from 1 to {stage.last}.", strong(WARM), canvas.columns - 2) + 2
    elif stage.note:
        at = canvas.put(row, 1, stage.note, WARM, canvas.columns - 2) + 2
    works = [key for key, _ in team.keys(view, stage.mode == READ)]
    keys = [(f"1-{stage.last} ↑↓", "choose")] if stage.last > 1 and not stage.wrong else []
    if following := view.next_wait():
        keys.append((NEXT, f"next that needs you: {number(following)}" if canvas.columns >= 110 else f"next: {number(following)}"))
    if stage.mode == READ:
        way = view.way_of(chosen.session) if chosen else None
        keys = [*([("Tab", "answer" if chosen and chosen.waits else "write")] if way and "Tab" in works else []), ("Esc", "close"), *keys]
    wide = canvas.columns >= 110
    words = {"s": "new session" if wide else "new", "b": "goals and tasks" if wide else "goals", "t": "changes", "u": "usage"}
    keys += [(key, words[key]) for key in ("s", "b", "t", "u") if key in works and not (key == "u" and (stage.small or stage.low) and view.usage)]
    if chosen is None or chosen.told.get("role") != "orchestrator":
        keys.insert(-1 if keys and keys[-1][0] == "u" else len(keys), ("o", "Orchestrator" if wide else "lead"))
    if view.folded and stage.mode != READ:
        keys.append(("e", f"{len(view.folded)} ended"))
    elif view.ended and stage.mode != READ and any(one.session.group is Group.STOPPED for one in view.rows):
        keys.append(("e", "hide ended"))
    if view.hidden and stage.mode != READ:
        keys.append(("h", f"{len(view.hidden)} idle helpers"))
    for key, text in keys:
        if at + width_of(key) + width_of(text) + 3 <= end:
            at = _cap(canvas, row, at, key)
            at = canvas.put(row, at + 1, text, TEXT) + 2
    if at <= canvas.columns - 13:
        canvas.cap(row, canvas.columns - 13, "?", "all keys", pressed="?")


def _entry(canvas: Canvas, row: int, stage: Stage) -> None:
    numbers = sorted(number(one) for one in stage.view.rows)
    longer = [one for one in numbers if str(one).startswith(stage.typed) and str(one) != stage.typed]
    meant = next((one for one in stage.view.rows if str(number(one)) == stage.typed), None)
    at = canvas.put(row, 1, f"Number: {stage.typed}_", strong(WHITE)) + 2
    if meant and (said := enters(stage.view, meant)):
        at = canvas.put(row, _cap(canvas, row, at, "Enter") + 1, said, TEXT) + 2
    if longer:
        at = canvas.put(row, canvas.cap(row, at, "0-9") + 1, f"{longer[0]} to {longer[-1]}" if len(longer) > 1 else str(longer[0]), TEXT) + 2
    if at + 12 < canvas.columns:
        canvas.cap(row, at, "Esc", "cancel")
