import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from steer_it import codex_usage, consent, copilot_usage, json_answer, pace, pace_rule, pace_settings, seen
from steer_it.pace_rule import Answer, Target, Window
from steer_it.session import TOOLS, OnlyPerson, SourceError, state_folder

COSTS = "pace-cost.json"
DEAREST = 10_000
LONGEST = 366 * 24 * 60
MONTH = 28 * 24 * 60
SAVE_FIRST = "save now, then finish in small steps"
ONE_STAYS = "a worker stops when its item is saved, and at least one goes on; one that works alone goes on without helpers"
AS_BEFORE = "go on as before"
STALE_WINDOW_S = pace.DAY_S


@dataclass(frozen=True)
class Usage:
    tool: str
    windows: tuple[Window, ...]
    raw: tuple[dict, ...] = ()
    week: dict | None = None
    notes: tuple[str, ...] = ()
    stop: tuple[float, str] | None = None


@dataclass(frozen=True)
class Judged:
    usage: Usage
    force: pace_settings.InForce
    answer: Answer


def show() -> int:
    try:
        print(report(pace.now()))
    except SourceError as error:
        return json_answer.tell(error)
    return 0


def report(moment: int) -> str:
    found = judged(moment)
    if all(each.answer.advice == pace_rule.UNKNOWN for each in found):
        raise SourceError(" ".join([*(f"{TOOLS[each.usage.tool]}: {_why(each, moment)}." for each in found if each.usage.windows), _no_snapshot()]), next_step=OnlyPerson.next_step)
    json_answer.also("usage", [_data(each) for each in found])
    lines = [line for each in found for line in _block(each, moment)]
    return "\n".join([*lines, f"advice: {' | '.join(_last(each, moment) for each in found)}"])


def judged(moment: int) -> list[Judged]:
    own, old = pace_settings.read(), pace.settings()
    known, found = _costs(), []
    for usage in (_claude(moment, old), _codex(moment), _copilot(moment, old)):
        if usage is None:
            continue
        guard = pace._guard(old) if usage.tool == "claude" and pace_settings.OLD_GUARD in old else None
        force = pace_settings.of(usage.tool, own, guard, str(pace.settings_path()))
        short, long = pace_rule.leading(usage.windows, True), pace_rule.leading(usage.windows, False)
        name = f"{usage.tool} {short.minutes}/{long.minutes}" if short and long else ""
        answer = pace_rule.decide(usage.windows, force.rule, moment, known.get(name), usage.stop[0] if usage.stop else None)
        if answer.target and answer.target.measured and answer.target.price:
            known[name] = round(answer.target.price, 1)
        found.append(Judged(usage, force, answer))
    _keep(known)
    return found


def claude_windows(moment: int) -> tuple[dict[str, dict], str]:
    found = pace._found(moment)
    return found if "five_hour" in found[0] else pace._found(moment, STALE_WINDOW_S)


def _claude(moment: int, settings: dict) -> Usage:
    raw, reset = claude_windows(moment)
    windows = tuple(_window(pace.LENGTHS[name] // 60, window) for name, window in raw.items())
    stop = pace._stop(settings, datetime.fromtimestamp(moment, UTC).date().isoformat())
    return Usage("claude", windows, tuple(raw.values()), raw.get("seven_day"), (reset,) if reset else (), stop)


def _codex(moment: int) -> Usage | None:
    try:
        found = codex_usage.every() or {}
    except (OSError, ValueError, RecursionError, TypeError, OverflowError, KeyError, AttributeError):
        return None
    good = {minutes: window for minutes, window in found.items() if _sound(minutes, window, moment)}
    return Usage("codex", tuple(_window(minutes, window) for minutes, window in good.items()), tuple(good.values())) if good else None


def _copilot(moment: int, settings: dict) -> Usage | None:
    try:
        month = copilot_usage.Reader().month(moment)
    except (OSError, ValueError, RecursionError, TypeError, OverflowError, KeyError, AttributeError):
        return None
    if month is None:
        return None
    limit = copilot_usage.limit(settings)
    raw = {"used_percentage": min(month.spent * 100 / limit, 100.0), "resets_at": month.resets_at, "read_at": moment}
    minutes = int(month.resets_at - month.starts) // 60
    note = f"at least {month.spent:.0f} of {limit:.0f} credits; STEER-IT sees only the Copilot sessions on this machine"
    return Usage("copilot", (_window(minutes, raw),), (raw,), notes=(note,))


def _sound(minutes: int, window: dict, moment: int) -> bool:
    values = [window["used_percentage"], window["resets_at"], window["read_at"]]
    return 0 < minutes <= LONGEST and all(pace._number(value) for value in values) and values[2] <= moment + pace.FRESH_S and values[2] < values[1] <= values[2] + minutes * 60 + pace.FRESH_S


def _window(minutes: int, raw: dict) -> Window:
    used, read_at = min(float(raw["used_percentage"]), 100.0), float(raw["read_at"])
    readings = {float(at): float(percent) for at, percent in raw.get("readings", ())}
    return Window(minutes, used, float(raw["resets_at"]), read_at, tuple(sorted(({read_at: used} | readings).items())))


def _label(minutes: int) -> str:
    if minutes >= MONTH:
        return "month"
    for size, word in ((24 * 60, "day"), (60, "hour")):
        if minutes % size == 0:
            return f"{minutes // size}-{word}"
    return f"{minutes}-minute"


def _clock(at: float) -> str:
    return f"{datetime.fromtimestamp(at, UTC):%Y-%m-%d %H:%M}Z"


def _block(found: Judged, moment: int) -> list[str]:
    usage, answer = found.usage, found.answer
    lines = [f"{TOOLS[usage.tool]}: {_rule(found.force)}"]
    five = next((held for window, held in zip(usage.windows, usage.raw, strict=True) if window.short), None)
    for window, held in zip(usage.windows, usage.raw, strict=True):
        line = pace._line(_label(window.minutes), held)
        if window is answer.by and answer.burn is not None:
            line += f"; burn {answer.burn:.{1 if answer.burn >= 1 else 2}f}%/h ({'last 30 min' if answer.recent else 'window average'}), at reset {answer.projected:.1f}%"
        elif held is usage.week and five:
            line += f"; burn {pace._weekly_burn(held, five, moment)}"
        lines.append(line)
    if usage.week:
        lines.append(_today(usage.week, moment, usage.stop))
    lines += usage.notes
    if answer.target:
        lines += _target(answer.target, pace_rule.leading(usage.windows, True), pace_rule.leading(usage.windows, False), found.force.rule)
    if not usage.windows:
        lines.append(_no_snapshot())
    return lines


def _rule(force: pace_settings.InForce) -> str:
    rule = force.rule
    text = f'rule: leads = "{rule.leads}", long_from = {rule.long_from:g}, target = {rule.target:g}, hours_per_day = {rule.hours_per_day:g}, share = "{rule.share}"'
    if not force.sources:
        return f"{text} (the defaults; to change them: [{pace_settings.TABLE}] in {consent.config_path()})"
    places: dict[str, list[str]] = {}
    for name, place in force.sources.items():
        places.setdefault(place, []).append(name)
    rest = "" if len(force.sources) == len(pace_settings.NAMES) else "; the rest: defaults"
    return f"{text} ({'; '.join(f'{", ".join(names)}: {place}' for place, names in places.items())}{rest})"


def _today(week: dict, moment: int, stop: tuple[float, str] | None) -> str:
    today = pace._today(week, moment)
    if today is None:
        return "seven_day today: unknown (the window reset and has no reading yet)"
    return f"seven_day today: used {today[0]:.1f} since {today[1]}" + (f", stop at {stop[0]:.1f}% ({stop[1]})" if stop else "")


def _target(goal: Target, short: Window | None, long: Window | None, rule: pace_rule.Rule) -> list[str]:
    shown = f"target: {goal.percent:.1f}%"
    if short is None or long is None or goal.begun is None:
        return [shown]
    label, of = _label(long.minutes), _label(short.minutes)
    if goal.renewed:
        return [f"{shown} (the {label} window reset after this {of} window began, so it does not count)"]
    known = any(at <= short.start for at, _ in long.rising)
    begun = f"the {label} window was at {goal.begun:.1f}% " + (f"when this {of} window began" if known else f"in its first reading, after this {of} window began")
    if goal.full is None or goal.even is None:
        under = goal.begun < rule.long_from
        return [f"{shown} ({begun}, " + (f"under {rule.long_from:g}%, so it does not count)" if under else f"and what a full {of} window costs is not measured yet, so it does not count yet)")]
    return [
        f"{shown} = full - (full - even) x weight, with full {goal.full:.1f}, even {goal.even:.1f}, weight {goal.weight:.2f}",
        f"target from: {begun}, {100 - goal.begun:.1f} points left; a full {of} window costs {goal.price:.1f} points ({'measured in this window' if goal.measured else 'last known'}); "
        f"{goal.fit:.1f} such windows until {_clock(long.resets_at)} at {rule.hours_per_day:g} hours a day",
    ]


def _last(found: Judged, moment: int) -> str:
    return f"{TOOLS[found.usage.tool]}: {found.answer.advice} ({_why(found, moment)})"


def _why(found: Judged, moment: int) -> str:
    answer, window = found.answer, found.answer.by
    if window is None:
        return "no reading"
    label = _label(window.minutes)
    if answer.why == pace_rule.OLD:
        again = f"the next answer in a {TOOLS[found.usage.tool]} session gives a new reading"
        if window.resets_at <= moment:
            return f"the {label} window reset at {_clock(window.resets_at)} and has no reading since then; {again}"
        limit = pace_rule.FRESH_SHORT_S if window.short else pace_rule.FRESH_LONG_S
        return f"the last {label} reading is {window.used:.1f}% from {_clock(window.read_at)}, {int(moment - window.read_at) // 60} minutes old, and the limit is {limit // 60}; {again}"
    if answer.why == pace_rule.RESET:
        return f"the {label} window reset at {_clock(window.resets_at)} and has no reading yet; {AS_BEFORE}"
    if answer.why == pace_rule.YOUNG:
        return f"the {label} window is too young for a projection; {AS_BEFORE}"
    if answer.why == pace_rule.NEAR:
        return f"{window.used:.1f}% of the {label} window is used; {SAVE_FIRST}"
    if answer.why == pace_rule.AT_STOP and found.usage.stop:
        return f"the {label} window is at {window.used:.1f}%, the stop of today is {found.usage.stop[0]:.1f}%, {found.usage.stop[1]}; {SAVE_FIRST}"
    if answer.why == pace_rule.NEAR_STOP and found.usage.stop:
        return f"at most {pace_rule.STOP_MARGIN:g} points are left to the stop of today, {found.usage.stop[0]:.1f}%, {found.usage.stop[1]}"
    if answer.why == pace_rule.SCARCE:
        return f"{window.used:.1f}% of the {label} window is used, and what a full short window costs is not measured in the running one yet, so no worker is added; {AS_BEFORE}"
    return _speed(answer)


def _speed(answer: Answer) -> str:
    goal = answer.target.percent if answer.target else 100.0
    low, high = pace_rule.LOW * goal, pace_rule.HIGH * goal
    at = f"{answer.projected:.1f}% at the reset"
    if answer.advice == pace_rule.MORE:
        return f"{at} is under {low:.1f}%, 95% of the target {goal:.1f}%"
    if answer.advice == pace_rule.FEWER:
        return f"{at} is over {high:.1f}%, 105% of the target {goal:.1f}%; {ONE_STAYS}"
    return f"{at} is from {low:.1f}% to {high:.1f}%, 95% to 105% of the target {goal:.1f}%"


def _no_snapshot() -> str:
    return (
        f"no usage snapshot in {pace.folder()} has a 5-hour reading under {pace.FRESH_S // 60} minutes old. "
        "STEER-IT does not write these snapshots: the status line of Claude Code must save them there. "
        "Without them, the cockpit shows this usage as unknown and everything else works."
    )


def _data(found: Judged) -> dict:
    answer, window = found.answer, found.answer.by
    return {
        "tool": found.usage.tool, "advice": answer.advice, "why": answer.why,
        "window_minutes": window.minutes if window else None, "resets_at": window.resets_at if window else None,
        "used": window.used if window else None, "burn": answer.burn, "projected": answer.projected,
        "target": asdict(answer.target) if answer.target else None,
        "rule": asdict(found.force.rule), "rule_from": found.force.sources,
        "windows": [{"minutes": each.minutes, "used": each.used, "resets_at": each.resets_at, "read_at": each.read_at} for each in found.usage.windows],
    }


def _costs() -> dict[str, float]:
    try:
        found = json.loads((state_folder() / COSTS).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return {name: float(price) for name, price in found.items() if pace._number(price) and 0 < price < DEAREST} if isinstance(found, dict) else {}


def _keep(costs: dict[str, float]) -> None:
    if costs != _costs():
        try:
            seen._replace(state_folder() / COSTS, costs)
        except (SourceError, OSError):
            return
