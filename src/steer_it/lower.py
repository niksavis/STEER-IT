import time
from dataclasses import replace

from steer_it import front_task, guess, guess_page, keys, live, team
from steer_it.attention import NEXT, acted, enters
from steer_it.cells import width_of
from steer_it.cockpit import GOALS, PRESSED, STOP, TOOL_COLOURS, Bar, Row, asked, clicked, clip, kept_keys, middle
from steer_it.frames import DIM, NAME, NEED, NOW, PICK, RULE, SOFT, TEXT, USED, WARM, WHITE, Canvas, strong
from steer_it.lanes import Event
from steer_it.live import Meter
from steer_it.needs import visible
from steer_it.phrases import folded
from steer_it.session import Group, Kind
from steer_it.stage import LIST, READ, TYPE, Stage, number, span

LABEL = 12
FACTS, MOST, LISTED, OWN, BAR = 4, 14, 7, 5, 34
HIGH_FROM, SPENT_FROM = 85, 95
RESETS, USED_WORD, WARNING, HIGH, NO_WORD = range(5)
OLD_AFTER = 600
WIDE_METER = 70
HERE_ONLY = "this machine"
OFF = "off, show it with: steer activity on"
NO_TASK = "no task known"
READ_ALL = "read it all"
FIRST = ("Asks", "Asked", "Error", "Goal", "Task")

Fact = tuple[str, str]


def height(stage: Stage, room: int) -> int:
    if stage.small:
        chosen = stage.chosen
        calls = len(team.call_lines(chosen, stage.columns - 4, 99)[0]) if chosen and chosen.prompts else 0
        needs = _whole(stage, stage.columns - 9) + max(_longest_question(stage, stage.columns - 10), _longest_block(stage, stage.columns - 4) if _pages(stage) else 0)
        wanted = max(5 + (stage.rows >= 30), needs + 2) + (stage.rows >= 27 and any(row.waits for row in stage.view.rows)) + bool(stage.view.usage) + max(min(calls, stage.rows // 4) - 2, 0) + (LISTED if stage.view.changes and stage.rows >= 30 else 0)
        return max(min(wanted, room), 0)
    row, width = stage.chosen, left_edge(stage) - 3
    lines = len(team.call_lines(row, width, 99)[0]) if row and row.prompts else 0
    found = limits(stage) if stage.view.usage else []
    loose = max(2 * len(found) - 1, 0)
    lines = max(lines, _whole(stage, width - LABEL) - 1)
    wanted = LISTED + max(OWN, min(lines + 3, MOST)) if stage.view.changes and stage.rows >= 40 else max(LISTED if stage.view.changes else FACTS, min(lines + 3, MOST))
    if stage.view.details and not stage.view.changes and (asks := max(_longest_question(stage, width - LABEL, 0), _longest_block(stage, width))) + 2 > wanted:
        wanted = asks + _whole(stage, width - LABEL) + 2
    tidy = next((size for size in (len(found), loose) if size >= wanted), wanted)
    return max(min(tidy + 2, room), 0)


def _whole(stage: Stage, width: int) -> int:
    room = max(width, 8)
    both = (("" if (title := team.task(stage.view, row)[1]) is None else title, visible(str(stage.view.goals.get(row.project) or ""))) for row in stage.view.rows)
    return max((sum(len(folded(words, room)) for words in texts if words) for texts in both), default=0)


def cuts_a_question(stage: Stage, high: int) -> bool:
    width = stage.columns - 10 if stage.small else left_edge(stage) - 3 - LABEL
    asks = _longest_question(stage, width, 0)
    if stage.chosen and guess_page.tells_more(stage.chosen):
        return True
    return asks > 0 and asks + 2 > high - 2


def _pages(stage: Stage) -> bool:
    return stage.view.details and not stage.view.changes


def _most(stage: Stage) -> int:
    return max(stage.rows // 2 - 2, 1)


def _longest_block(stage: Stage, width: int) -> int:
    return max((len(guess_page.block(row, width, _most(stage))[0]) for row in stage.view.rows), default=0)


def _block(canvas: Canvas, at: int, bottom: int, width: int, stage: Stage, row: Row, facts: list[Fact]) -> tuple[int, list[Fact]]:
    if not _pages(stage) or row.prompts:
        return at, facts
    key = _reads_on(stage, row)
    hint = width_of(f"  [{key}] {READ_ALL}")
    lines, free = guess_page.block(row, width, min(_most(stage), bottom - at), hint)
    for line in lines:
        canvas.put(at, 2, line, room=width)
        at += 1
    if key and free is not None:
        _cap(canvas, at - len(lines) + free, 4 + width - hint, key, READ_ALL)
    return at, [fact for fact in facts if fact[0] != "Asked"] if lines else facts


def _longest_question(stage: Stage, width: int, least: int = 1) -> int:
    asks = (asked(row) or (team.question(row) if row.waits and not row.prompts else "") for row in stage.view.rows)
    return max((len(folded(words, max(width, 8))) for words in asks if words), default=least)


def limits(stage: Stage) -> list[tuple[str, str, Meter | str]]:
    found: list[tuple[str, str, Meter | str]] = []
    for tool, *cells in stage.feed.tools(stage.columns, stage.now):
        meters = [(tool, name, cell) for name, cell in zip(_windows(tool), cells, strict=True) if isinstance(cell, Meter)]
        told = sorted((cell for cell in cells if isinstance(cell, str) and cell), key=lambda cell: not cell.startswith("unknown: reset"))
        found += meters or [(tool, "", _said(told[0] if told else "unknown"))]
    return found


def left_edge(stage: Stage) -> int:
    return stage.columns // 2 - 3 if stage.view.usage else stage.columns - 1


def draw(canvas: Canvas, top: int, height: int, stage: Stage) -> list[str]:
    if height == 1 and stage.view.usage and canvas.columns >= 12:
        _usage_line(canvas, top, stage)
    if height < 3 or canvas.columns < 12:
        return []
    if stage.small:
        usage = bool(stage.view.usage) and height > 3
        if usage:
            _usage_line(canvas, top + height - 1, stage)
        if stage.view.changes:
            own = _own(stage, height - usage)
            shown = _small(canvas, top, own, stage) if own else []
            canvas.box(0, top + own, canvas.columns - 1, top + height - usage - 1, PICK)
            return [*shown, *changes(canvas, top + own, top + height - usage - 1, canvas.columns - 1, stage)]
        return _small(canvas, top, height - usage, stage)
    edge, right, bottom = left_edge(stage), canvas.columns - 1, top + height - 1
    own = _own(stage, height) if stage.view.changes else 0
    if own:
        canvas.box(0, top, edge, top + own - 1, PICK, 2)
    canvas.box(0, top + own, edge, bottom, PICK, 2)
    if stage.view.usage:
        canvas.box(edge + 2, top, right, bottom, USED, 2)
        _usage(canvas, top, edge + 2, right, bottom, stage)
    shown = _chosen(canvas, top, top + own - 1 if own else bottom, edge, stage) if own or not stage.view.changes else []
    return [*shown, *changes(canvas, top + own, bottom, edge, stage)] if stage.view.changes else shown


def _own(stage: Stage, height: int) -> int:
    row = stage.chosen
    if row is None or height < OWN + 5:
        return 0
    calls = len(team.call_lines(row, left_edge(stage) - 3, 99)[0]) if row.prompts else 0
    return OWN + min(max(calls - 2, 0), height - OWN - 5)


def _facts(stage: Stage, row: Row) -> list[Fact]:
    lasted = stage.lasted(row)
    said = dict(team.facts(stage.view, row, f"for {span(lasted)}" if lasted is not None else ""))
    last = visible(row.session.action)
    said = {name: f"{value}{acted(row, stage)}" if last and value == last else value for name, value in said.items()}
    said.pop("Task", "")
    goal, state = said.pop("Goal", ""), said.pop("State", "")
    if (question := asked(row)) and question not in said.get("Asked", ""):
        said = {name: value for name, value in said.items() if value != question} | {"Asked": question}
    facts = [(name, said.pop(name)) for name in ("Asks", "Asked", "Error") if name in said]
    title = team.task(stage.view, row)[1]
    facts.append(("Task", NO_TASK if title is None else title or "not read yet"))
    before = said.pop("Last", "") if row.waits else ""
    if goal:
        facts.append(("Goal", goal))
    facts += said.items()
    if (still := stage.still(row)) is not None:
        facts.append(("Quiet", f"no action and no output for {span(still)}"))
    lane = stage.feed.lanes.lanes.get(row.key)
    if lane and lane.changes and row.session.group is not Group.UNKNOWN:
        turns, worked = lane.turns(stage.now)
        since = time.strftime("%H:%M", time.localtime(lane.changes[0][0]))
        facts.append(("Worked", f"{span(worked)} in {turns} turn{'' if turns == 1 else 's'} since {since}"))
    if before:
        facts.append(("Last", before))
    if row.session.group in (Group.STOPPED, Group.UNKNOWN):
        facts.insert(0, ("State", state))
    return facts


def _edges(canvas: Canvas, top: int, bottom: int, right: int, stage: Stage, row: Row, at: int) -> int:
    kind = f"{row.session.kind.value} session" if row.session.kind in (Kind.BACKGROUND, Kind.WINDOW) else starter(row)
    lasted = stage.lasted(row) if row.waits else None
    needs = f"waiting for {span(lasted)}" if lasted is not None else "waiting" if row.waits else ""
    tool, role = visible(row.session.tool), visible(str(row.told.get("role") or ""))
    parts = [part for part in (needs, tool, kind, role, f"in {visible(row.project)}") if part]
    for less in (tool, role, kind, f"in {visible(row.project)}", needs):
        if at + width_of(said := f" {', '.join(parts)} ") + 2 <= right:
            break
        parts = [part for part in parts if part != less]
    said = f" {', '.join(parts)} "
    if parts:
        canvas.put(top, right - 1 - width_of(said), said, SOFT)
    runs = f" {_runs_in(stage, row)} "
    if tool and tool not in parts and width_of(told := f" {tool}, {runs[1:].removeprefix('It ')}") + 3 <= right:
        runs = told
    return canvas.put(bottom, 2, runs, SOFT) if width_of(runs) + 3 <= right else 2


def starter(row: Row) -> str:
    return "" if row.session.kind is not Kind.STARTED else f"helper of {visible(row.session.parent)}" if row.session.parent else "helper"


def _runs_in(stage: Stage, row: Row) -> str:
    way = stage.view.way_of(row.session)
    if way is None:
        return team.why(stage.view, row)
    if way.failed:
        return "did not start"
    return "runs in this cockpit" if way.hosted else f"{'own window' if way.where == 'its window' else way.where or 'own window'}, back: {way.back}"


def _title(canvas: Canvas, row: int, left: int, right: int, stage: Stage) -> int:
    chosen = stage.chosen
    if chosen is None:
        return canvas.title(row, left, right, [("NOTHING CHOSEN", strong(PICK))])
    lead = {READ: "SCREEN OF ", TYPE: "YOU TYPE INTO "}.get(stage.mode, "")
    at = canvas.put(row, left + 2, f" {lead}{number(chosen)}  ", strong(PICK), max(right - left - 3, 0))
    room = right - 2 - at
    return canvas.put(row, at, f"{middle(team.called(chosen), room - 1)} ", strong(NEED if chosen.waits else PICK), room) if room >= 4 else at


def _chosen(canvas: Canvas, top: int, bottom: int, right: int, stage: Stage) -> list[str]:
    row, width, room = stage.chosen, right - 3, bottom - top - 1
    end = _title(canvas, top, 0, right, stage)
    if row is None:
        canvas.put(top + 1, 2, team.nobody(stage.view).strip() if not stage.view.rows else "Type a number to choose a session.", SOFT, width)
        return []
    _edges(canvas, top, bottom, right, stage, row, end)
    at, shown = top + 1, []
    facts = _facts(stage, row)
    if row.prompts and room > 0:
        lines, shown = team.call_lines(row, width, room)
        for line in lines[:room]:
            canvas.put(at, 1, replace(line, style=strong(WHITE)), room=width)
            at += 1
        facts = [fact for fact in facts if fact[0] != "Asks"]
    at, facts = _block(canvas, at, bottom, width, stage, row, facts)
    wrapped = [folded(value, max(width - LABEL, 8)) for _, value in facts]
    first = [place for place, (name, _) in enumerate(facts) if name in FIRST]
    needs = sum(len(wrapped[place]) for place in first)
    while len(facts) > len(first) and needs + len(facts) - len(first) > bottom - at:
        last = max(set(range(len(facts))) - set(first))
        facts, wrapped = [*facts[:last], *facts[last + 1 :]], [*wrapped[:last], *wrapped[last + 1 :]]
        first = [place - (place > last) for place in first]
    spare, more = max(bottom - at - len(facts), 0), dict[int, int]()
    for place in [*first, *(place for place in range(len(facts)) if place not in first)]:
        more[place] = min(len(wrapped[place]) - 1, spare)
        spare -= more[place]
    rows = [1 + more[place] for place in range(len(facts))]
    for (name, value), lines, high in zip(facts, wrapped, rows, strict=True):
        if at + high > bottom:
            break
        hot = name in ("Asks", "Error")
        canvas.put(at, 2, name, strong(NEED) if hot else SOFT, LABEL - 1)
        for place in range(high):
            key = _reads_on(stage, row) if name == "Asked" and place == high - 1 and _has_more(row, lines, high, width - LABEL) else ""
            hint = f" [{key}] {READ_ALL}" if key else ""
            text = clip(" ".join(lines[place:]), width - LABEL - width_of(hint)) if place == high - 1 else lines[place]
            if key:
                _cap(canvas, at, 3 + width - width_of(hint), key, READ_ALL)
            canvas.put(at, 2 + LABEL, text, strong(WHITE) if hot else SOFT if value == NO_TASK else TEXT, width - LABEL)
            at += 1
    return shown


def _has_more(row: Row, lines: list[str], high: int, room: int) -> bool:
    return high < len(lines) or (guess_page.tells_more(row) and width_of(lines[-1]) + width_of(f" [d] {READ_ALL}") <= room)


def _reads_on(stage: Stage, row: Row) -> str:
    if stage.mode != LIST:
        return ""
    if not stage.view.details:
        return "d"
    way = stage.view.way_of(row.session)
    return "Enter" if way and not way.failed else ""


def changes(canvas: Canvas, top: int, bottom: int, right: int, stage: Stage) -> list[str]:
    canvas.title(top, 0, right, [("CHANGES", strong(PICK)), ("newest first", SOFT)])
    numbers = {row.key: number(row) for row in stage.view.rows}
    events = stage.feed.lanes.events(stage.now)[: bottom - top - 1]
    if not events:
        canvas.put(top + 1, 2, "no change was seen yet", SOFT, right - 3)
    names = max((min(width_of(event.name), 24) for event in events), default=0)
    for line, event in enumerate(events, top + 1):
        colour = {"waits": NEED, Group.WORKING: NOW}.get(event.state, TEXT)
        pieces = [(2, time.strftime("%H:%M", time.localtime(event.at)), SOFT), (8, f"{numbers.get(event.key, ''):>3}", TEXT), (13, middle(visible(event.name), 24), strong(NAME)), (15 + names, _word(event), colour), (32 + names, _after(event), SOFT)]
        for at, text, style in pieces:
            if at < right - 1:
                canvas.put(line, at, clip(text, right - 1 - at), style)
    return []


def _word(event: Event) -> str:
    if event.state is None:
        return "session ended"
    if event.lasted is None or event.before is None:
        return "session started"
    return {"waits": "waits for you", Group.WORKING: "started work", Group.IDLE: "stopped", Group.UNKNOWN: "no signal"}.get(event.state, "")


def _after(event: Event) -> str:
    kinds = {Group.WORKING: "{} of work", "waits": "{} of waiting", Group.IDLE: "{} idle", Group.UNKNOWN: "{} without a signal"}
    return f"after {kinds[event.before].format(span(event.lasted))}" if event.lasted is not None and event.before in kinds else ""


def _cap(canvas: Canvas, row: int, at: int, key: str, words: str = "") -> int:
    return canvas.cap(row, at, key, words, SOFT, clicked(key))


def _percent(meter: Meter) -> str:
    return f"{'≥' if meter.floor else ''}{meter.used:.0f}%"


def _is_old(stage: Stage, meter: Meter) -> bool:
    return stage.now - meter.read_at > OLD_AFTER


def age_of(stage: Stage, meter: Meter) -> str:
    return span(stage.now - meter.read_at) if _is_old(stage, meter) else ""


def resets_of(stage: Stage, name: str, meter: Meter) -> str:
    return f"resets {live._day(meter.resets_at)}" if name == "month" else f"resets in {live._span(meter.resets_at - stage.now)}"


def used_of(meter: Meter, where: str = "") -> str:
    if is_spent(meter):
        return f"{'used up' if meter.used >= 100 else 'almost used up'}{where}"
    return f"used{where}{', high' if is_high(meter) else ''}"


def is_spent(meter: Meter) -> bool:
    return round(meter.used) >= SPENT_FROM


def is_high(meter: Meter) -> bool:
    return round(meter.used) >= HIGH_FROM


def reading(stage: Stage, name: str, meter: Meter, room: int) -> str:
    age, resets, used = age_of(stage, meter), resets_of(stage, name, meter), used_of(meter)
    here = used_of(meter, f" on {HERE_ONLY}") if name == "month" else used
    if age:
        tries = [f"{here}, {resets}, read {age} ago", f"{here}, read {age} ago", f"{used}, read {age} ago", f"{used}, {age} old"]
    elif name == "month":
        tries = [f"{used}, {meter.short}, {resets}", *([f"{used}, {meter.short}", meter.short] if is_spent(meter) and meter.short else []), f"{here}, {resets}", here]
    else:
        tries = [f"{used}, {resets}"]
    if is_high(meter) and not is_spent(meter):
        tries.append(f"high, {resets}")
    return next((said for said in (*tries, used, "high" if is_high(meter) else "used") if width_of(said) <= room), "")


def heat(meter: Meter, calm: str = TEXT) -> str:
    return WHITE if is_high(meter) else calm


def _windows(tool: str) -> tuple[str, str]:
    return "5 hours", "month" if tool == "copilot" else "week"


def _said(cell: str) -> str:
    return OFF if cell.startswith("off:") else cell


def _usage(canvas: Canvas, top: int, left: int, right: int, bottom: int, stage: Stage) -> None:
    canvas.title(top, left, right, [("USAGE", strong(USED))])
    found, before = limits(stage), ""
    step = 2 if bottom - top - 1 >= 2 * len(found) - 1 else 1
    for at, (tool, name, meter) in zip(range(top + 1, bottom, step), found, strict=False):
        if tool != before:
            canvas.put(at, left + 2, tool, strong(TOOL_COLOURS.get(tool, WHITE)), 8)
        before = tool
        if isinstance(meter, Meter):
            _meter(canvas, at, left + 10, right, name, meter, stage)
        else:
            canvas.put(at, left + 10, clip(meter, right - left - 11), SOFT)


def _meter(canvas: Canvas, line: int, at: int, right: int, name: str, meter: Meter, stage: Stage) -> None:
    wide = right - at >= WIDE_METER
    size = min(right - at - (62 if wide else 40), BAR)
    canvas.put(line, at, name, TEXT)
    at += 8
    if is_spent(meter) and reading(stage, name, meter, right - 8 - at - size) != reading(stage, name, meter, right - 7 - at):
        size = 0
    if size >= 5:
        full = max(round(meter.used * size / 100), 1)
        canvas.put(line, at, "▆" * full, heat(meter))
        canvas.put(line, at + full, "▁" * (size - full), RULE)
        at += size + 1
    used = _percent(meter)
    canvas.put(line, at + max(5 - width_of(used), 0), used, strong(heat(meter)))
    at += 6
    canvas.put(line, at, reading(stage, name, meter, right - 1 - at), heat(meter, SOFT))


def _usage_line(canvas: Canvas, row: int, stage: Stage) -> None:
    at, end = 1, canvas.columns - 5
    tools: list[list[tuple[str, str]]] = []
    for words in (RESETS, USED_WORD, WARNING, HIGH, NO_WORD):
        tools = [_short(stage, tool, _windows(tool), cells, words) for tool, *cells in stage.feed.tools(stage.columns, stage.now)]
        if at + sum(width_of(text) + 1 for pieces in tools for text, _ in pieces) + 2 * (len(tools) - 1) <= end + 1:
            break
    for place, pieces in enumerate(tools):
        if at + sum(width_of(text) + 1 for text, _ in pieces) + (2 if place else 0) > end + 1:
            break
        if place:
            at = canvas.put(row, at, "│", RULE) + 1
        for text, style in pieces:
            at = canvas.put(row, at, text, style) + 1
    if stage.mode == LIST:
        canvas.cap(row, canvas.columns - 4, "u", pressed="u")


def _short(stage: Stage, tool: str, names: tuple[str, str], cells: list[Meter | str], words: int) -> list[tuple[str, str]]:
    found = [(cell.used, name, cell) for name, cell in zip(names, cells, strict=True) if isinstance(cell, Meter)]
    if not found:
        off = next((cell for cell in cells if isinstance(cell, str) and cell), "").startswith("off:")
        return [(tool, strong(WHITE)), ("off" if off else "unknown", SOFT)]
    _, name, meter = max(found, key=lambda one: one[0])
    age = age_of(stage, meter)
    pieces = [(tool, DIM if age else strong(WHITE)), *([(f"{age} old", DIM)] if age else [])]
    pieces += [(name.replace("5 hours", "5h"), DIM if age else SOFT), (_percent(meter), strong(heat(meter)))]
    said = f"{used_of(meter)}, {resets_of(stage, name, meter)}" if words == RESETS else "high" if words == HIGH else used_of(meter)
    return [*pieces, (said, DIM if age else heat(meter, SOFT))] if words <= USED_WORD or (words < NO_WORD and is_high(meter)) else pieces


def _small(canvas: Canvas, top: int, height: int, stage: Stage) -> list[str]:
    right, bottom, row = canvas.columns - 1, top + height - 1, stage.chosen
    canvas.box(0, top, right, bottom, PICK)
    width, room, at, shown = right - 3, height - 2, top + 1, []
    left_out = 0
    if row is None:
        canvas.put(at, 2, team.nobody(stage.view).strip() if not stage.view.rows else "Type a number to choose a session.", SOFT, width)
    else:
        facts = _facts(stage, row)
        if row.prompts and room > 0:
            facts = [fact for fact in facts if fact[0] != "Asks" and fact[1] != NO_TASK]
            lines, shown = team.call_lines(row, width, max(min(room, len(row.prompts) + 1), room - min(len(facts), 2)))
            if len(shown) < len(row.prompts):
                lines, shown = team.call_lines(row, width, max(room - min(len(facts), 1), 1))
            for line in lines[:room]:
                canvas.put(at, 1, replace(line, style=strong(WHITE)), room=width)
                at += 1
        at, facts = _block(canvas, at, bottom, width, stage, row, facts)
        fitting = _that_fit(facts, bottom - at, right - 3)
        left_out = len(facts) - len(fitting)
        for name, value, high in fitting:
            hot = name in ("Asks", "Error")
            after = canvas.put(at, 2, f"{name} ", strong(NEED) if hot else SOFT)
            lines = folded(value, right - 1 - after)
            key = _reads_on(stage, row) if name == "Asked" and _has_more(row, lines, high, right - 1 - after) else ""
            hint = f" [{key}] {READ_ALL}" if key and width_of(f" [{key}] {READ_ALL}") * 3 < right - after else ""
            for text in [*lines[: high - 1], clip(" ".join(lines[high - 1 :]), right - 1 - after - width_of(hint))]:
                canvas.put(at, after, text, strong(WHITE) if hot else TEXT, right - 1 - after)
                at += 1
            if hint:
                _cap(canvas, at - 1, right - width_of(hint), key, READ_ALL)
    end = _title(canvas, top, 0, right, stage)
    if row is not None:
        end = _edges(canvas, top, bottom, right, stage, row, end)
        if left_out and end + width_of(said := f" {left_out} more fact{'' if left_out == 1 else 's'} ") + 2 < right:
            canvas.put(bottom, right - 1 - width_of(said), said, SOFT)
    return shown


def _that_fit(facts: list[Fact], room: int, width: int) -> list[tuple[str, str, int]]:
    ranked = sorted((fact for fact in facts if fact[0] in FIRST), key=lambda fact: FIRST.index(fact[0]))[: max(room, 0)]
    spare, high = max(room - len(ranked), 0), dict[str, int]()
    for name, value in ranked:
        high[name] = 1 + min(len(folded(value, width - width_of(name) - 1)) - 1, spare)
        spare -= high[name] - 1
    high |= dict.fromkeys([name for name, _ in facts if name not in FIRST][:spare], 1)
    return [(name, value, high[name]) for name, value in facts if name in high]


def note_room(columns: int) -> int:
    return max(columns - 17, 0)


def last_line(canvas: Canvas, row: int, stage: Stage, ends: int | None = None) -> None:
    chosen, view = stage.chosen, stage.view
    if stage.mode == TYPE:
        said, style = (stage.note, WARM) if stage.note else (f"All keys go to {number(chosen)}." if chosen else "All keys go to it.", strong(WHITE))
        at = canvas.put(row, 1, clip(said, note_room(canvas.columns)), style) + 2
        back = keys.now().short(keys.COCKPIT)
        canvas.cap(row, at, back, "back to the list" if at + 20 + len(back) <= canvas.columns else "")
        return
    if stage.typed:
        _entry(canvas, row, stage)
        return
    at = 1
    if stage.wrong:
        back = f" Back on {number(chosen)}." if chosen else ""
        at = canvas.put(row, 1, f"No session has the number {stage.wrong}.{back}", strong(WARM), canvas.columns - 2) + 2
    elif stage.note:
        at = canvas.put(row, 1, clip(stage.note, note_room(canvas.columns if ends is None else ends)), WARM, canvas.columns - 2) + 2
    works = {key for key, _ in team.keys(view, stage.mode == READ)}
    wide, following = canvas.columns >= 110, view.next_wait()
    way = view.way_of(chosen.session) if chosen else None
    found = front_task.key(view)
    answers = found[1] != front_task.HERE and chosen is not None and (chosen.waits or bool(guess.stands(chosen.session, chosen.told)))
    bar = [("y", "approval page")] if "y" in works else []
    if stage.mode == READ:
        bar += [*([("Tab", "answer" if answers else "write")] if way and "Tab" in works else []), ("Esc", team.back(view))]
    if stage.last > 1 and not stage.wrong:
        bar.append((f"1-{stage.last}" if stage.last == len(view.rows) else "number", "choose"))
    if following:
        bar.append((NEXT, f"next waiting: {number(following)}" if canvas.columns >= 150 else f"next: {number(following)}"))
    if way:
        bar.append(("Enter", "see why" if way.failed else "open" if way.hosted else "go to it"))
        bar += [("x", "close its tab")] if way.failed else []
    if stage.mode != READ:
        bar += [("Tab", "answer here" if answers else "write")] if way and "Tab" in works else []
        bar += [("Space", "board")] if view.big and view.rows and not view.board else []
        bar += [("l", "look")] if "l" in works else []
        bar += [("d", "details")] if not stage.small else []
    bar += [("b", GOALS), found, ("s", "new session" if wide else "new")]
    if chosen is None or chosen.told.get("role") != "orchestrator":
        bar.append(("o", "Orchestrator" if wide else "lead"))
    bar.append(("t", "changes"))
    ends = ends or canvas.columns + 0
    if stage.mode == LIST and view.away:
        back = "front page" if at + 18 <= ends - 15 else "back"
        at = canvas.put(row, _cap(canvas, row, at, "Esc") + 1, back, TEXT) + 2
        if at > ends - 15:
            canvas.cap(row, min(at, ends - 3), "?", pressed="?")
            return
    for key, text in _with_stop(bar, ends - 15 - at) if stage.mode != READ and team.stops(view) else kept_keys(bar, ends - 15 - at, 5):
        at = canvas.put(row, _cap(canvas, row, at, key) + 1, text, TEXT) + 2
    canvas.cap(row, min(at, ends - 15), "?", "all keys", pressed="?")


def _with_stop(keys: Bar, room: int) -> Bar:
    kept = kept_keys(keys, room, 5)
    for gone in ((), ("d",), ("d", "o"), ("d", "o", "t")):
        wanted = [one for one in kept if one[0] not in gone]
        after = next((at for at, (key, _) in enumerate(wanted) if key in ("o", "t")), len(wanted))
        wanted.insert(after, STOP)
        if len(kept_keys(wanted, room, 5)) == len(wanted):
            return wanted
    return kept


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
        canvas.cap(row, at, "Esc", "cancel", pressed=PRESSED["Esc"])
