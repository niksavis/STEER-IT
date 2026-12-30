import json
import math
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from steer_it import json_answer, weekly_reset
from steer_it.session import OnlyPerson, SourceError, private, state_folder

FORMAT = "basicly.usage-snapshot"
VERSION = 1
WINDOWS = {"five_hour": "5-hour", "seven_day": "7-day"}
FRESH_S = 600
HOUR_S = 3600
FIVE_HOURS_S = 5 * HOUR_S
RECENT_S = HOUR_S
RECENT_SPAN_S = 900
SHORT_S = 1800
SHORT_SPAN_S = 600
AVERAGE_FROM_S = 1800
WORK_UNTIL = 90.0
HOLD_FROM = 90.0
CLOSE_FROM = 100.0
CLOSE_USED = 95.0
DAY_S = 24 * HOUR_S
GUARD_FROM = 50.0
HOLD_MARGIN = 2.0
SEVEN_DAYS_S = weekly_reset.WEEK_S
LENGTHS = {"five_hour": FIVE_HOURS_S, "seven_day": SEVEN_DAYS_S}
ACTIVE_SPAN_S = 3 * HOUR_S
ACTIVE_MIN_S = 15 * 60
IDLE_GAP_S = 15 * 60
MIN_RISE = 2.0
ADVICE = ("start", "hold", "close idle")
EXAMPLE = 'for example {"weekly_guard_from_pct": 50, "stops": {"2026-12-10": {"percent": 97, "source": "owner 18:00 UTC"}}}'


def now() -> int:
    return int(time.time())


def folder() -> Path:
    named = os.environ.get("BASICLY_USAGE_SNAPSHOT_DIR", "").strip()
    if named:
        return Path(named)
    state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(state) if state and Path(state).is_absolute() else Path.home() / ".local" / "state"
    return base / "basicly" / "usage-snapshots"


def windows(moment: int) -> dict[str, dict]:
    return _found(moment)[0]


def five_hour(now: float) -> tuple[float | None, bool]:
    kept = {writer: {"five_hour": windows["five_hour"]} for writer, windows in _documents(folder(), now).items() if windows.get("five_hour", {}).get("resets_at", now) > now}
    window = _chosen(kept, frozenset()).get("five_hour")
    if window is None:
        return None, False
    read_at = max(one["five_hour"]["read_at"] for one in kept.values() if _same_cycle(one["five_hour"], window))
    return float(window["used_percentage"]), now - read_at <= FRESH_S


def show() -> int:
    try:
        print(report(now()))
    except SourceError as error:
        return json_answer.tell(error)
    return 0


def report(moment: int) -> str:
    where = folder()
    found, reset = _found(moment)
    if "five_hour" not in found:
        raise SourceError(
            f"no usage snapshot in {where} has a 5-hour reading under {FRESH_S // 60} minutes old. "
            "STEER-IT does not write these snapshots: the status line of Claude Code must save them there. "
            "Without them, the cockpit shows this usage as unknown and everything else works.",
            next_step=OnlyPerson.next_step,
        )
    burn, advice = _burn(found["five_hour"], moment)
    lines, advices = [_line("5-hour", found["five_hour"]) + burn], [advice]
    if "seven_day" in found:
        seven, advice = _seven(found["seven_day"], found["five_hour"], moment, _settings())
        lines += seven
        advices.append(advice)
    if reset:
        lines.append(reset)
    lines.append(f"advice: {max(advices, key=ADVICE.index)}")
    return "\n".join(lines)


def set_stop(percent: float, source: str, day: str | None) -> int:
    try:
        day = day or datetime.fromtimestamp(now(), UTC).date().isoformat()
        if datetime.strptime(day, "%Y-%m-%d").date().isoformat() != day:
            raise ValueError
    except ValueError:
        return json_answer.tell(json_answer.WrongUse(f"--day {day!r} is not a UTC day YYYY-MM-DD. Run: steer pace stop --percent 97 --source 'owner 18:00 UTC' --day 2026-12-10"))
    if not _number(percent) or not 0 < percent <= 100 or not source.strip():
        return json_answer.tell(json_answer.WrongUse("steer pace stop needs --percent above 0 and at most 100 and a --source that names who set it. Run: steer pace stop --percent 97 --source 'owner 18:00 UTC'"))
    try:
        settings = _settings()
        stops = settings.setdefault("stops", {})
        if not isinstance(stops, dict):
            raise SourceError(f"{settings_path()}: stops must map a UTC day to a stop; {EXAMPLE}")
        stops[day] = {"percent": float(percent), "source": source.strip()}
        settings_path().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        part = settings_path().with_name(f".{settings_path().name}.{os.getpid()}.part")
        with open(part, "w", encoding="utf-8", opener=private) as out:
            out.write(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
        os.replace(part, settings_path())
    except (SourceError, OSError) as error:
        return json_answer.tell(error)
    print(f"steer pace: the stop of {day} is {float(percent):.1f}% ({source.strip()}), in {settings_path()}")
    return 0


def settings_path() -> Path:
    return state_folder() / "pace.json"


def settings() -> dict:
    return _settings()


def _settings() -> dict:
    try:
        settings = json.loads(settings_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as error:
        raise SourceError(f"cannot read {settings_path()}: {error}; {EXAMPLE}") from None
    if not isinstance(settings, dict):
        raise SourceError(f"{settings_path()} is not a JSON object; {EXAMPLE}")
    return settings


def _guard(settings: dict) -> float:
    guard = settings.get("weekly_guard_from_pct", GUARD_FROM)
    if not _number(guard) or not 0 <= guard <= 100:
        raise SourceError(f"{settings_path()}: weekly_guard_from_pct needs a number from 0 to 100; {EXAMPLE}")
    return float(guard)


def _stop(settings: dict, day: str) -> tuple[float, str] | None:
    stops = settings.get("stops", {})
    entry = stops.get(day) if isinstance(stops, dict) else None
    if not isinstance(stops, dict) or (entry is None and day in stops):
        raise SourceError(f"{settings_path()}: stops must map a UTC day to a stop; {EXAMPLE}")
    if entry is None:
        return None
    percent = entry.get("percent") if isinstance(entry, dict) else None
    source = entry.get("source") if isinstance(entry, dict) else None
    if not _number(percent) or not 0 < percent <= 100 or not isinstance(source, str) or not source.strip():
        raise SourceError(f"{settings_path()}: the stop of {day} needs a percent and a source; {EXAMPLE}")
    return float(percent), source.strip()


def _seven(window: dict, five: dict, moment: int, settings: dict) -> tuple[list[str], str]:
    used = float(window["used_percentage"])
    guard = _guard(settings)
    stored = _stop(settings, datetime.fromtimestamp(moment, UTC).date().isoformat())
    binds = used >= guard or stored is not None
    today = _today(window, moment, stored)
    advice = _weekly_advice(used, today if binds else None)
    if stored is not None and used < guard:
        rule = f"weekly guard: binds by the stop of the day (at {used:.1f}%, guard {guard:g}%)"
    elif binds:
        rule = f"weekly guard: binds from {guard:g}% 7-day used; at {used:.1f}% the stop rules"
    else:
        rule = f"weekly guard: not binding under {guard:g}% 7-day used (at {used:.1f}%); the 5-hour window rules"
    line = _line("7-day", window) + f"; burn {_weekly_burn(window, five, moment)}; advice: {advice}"
    return [line, _today_line(today), rule], advice


def _pairs(found: object) -> list[tuple[float, float]]:
    if not isinstance(found, list):
        return []
    return [(float(r[0]), float(r[1])) for r in found if isinstance(r, list | tuple) and len(r) == 2 and all(map(_number, r))]


def _rises(readings: list[tuple[float, float]], since: float) -> list[float]:
    steps = [reading for reading in readings if reading[0] >= since]
    return [later[0] for earlier, later in zip(steps, steps[1:]) if later[1] > earlier[1]]


def _weekly_burn(window: dict, five: dict, moment: int) -> str:
    since = moment - ACTIVE_SPAN_S
    rises = sorted(stamp for key in ("previous", "readings") for stamp in _rises(_pairs(five.get(key)), since))
    active = sum(later - earlier for earlier, later in zip(rises, rises[1:]) if later - earlier <= IDLE_GAP_S)
    marks = _pairs(window["readings"])
    shown = f"active work: {_span(active)} of the last 3 h"
    if active >= ACTIVE_MIN_S and marks:
        before = [mark for mark in marks if mark[0] <= since]
        rise = marks[-1][1] - (before[-1] if before else marks[0])[1]
        if rise >= MIN_RISE:
            return f"{rise * HOUR_S / active:.1f}%/h ({shown})"
        return f"too few readings ({shown}, under {MIN_RISE:.0f} points of 7-day rise)"
    elapsed = moment - (float(window["resets_at"]) - SEVEN_DAYS_S)
    average = f"{float(window['used_percentage']) * HOUR_S / elapsed:.1f}%/h" if elapsed >= DAY_S else "unknown"
    return f"{average} (window average; under 15 min of active work in the last 3 h)"


def _span(seconds: float) -> str:
    hours, minutes = divmod(max(0, int(seconds // 60)), 60)
    return f"{hours}h{minutes:02d}m"


def _today(window: dict, moment: int, stored: tuple[float, str] | None) -> dict | None:
    used, resets, readings = float(window["used_percentage"]), float(window["resets_at"]), window["readings"]
    if resets <= moment or not readings:
        return None
    midnight = moment - moment % DAY_S
    before = [reading for reading in readings if reading[0] <= midnight]
    at, start = before[-1] if before else readings[0]
    since = "00:00 UTC" if at <= midnight else f"{datetime.fromtimestamp(at, UTC):%H:%M} UTC, the first reading"
    budget = (100.0 - used) * DAY_S / (resets - moment)
    stop, source = stored or (start + budget, "budget")
    return {"start": start, "since": since, "used": used - start, "budget": budget, "computed": start + budget, "stop": stop, "source": source}


def _weekly_advice(used: float, today: dict | None) -> str:
    if used >= CLOSE_USED or (today is not None and used >= today["stop"]):
        return "close idle"
    if today is not None and used >= today["stop"] - HOLD_MARGIN:
        return "hold"
    return "start"


def _today_line(today: dict | None) -> str:
    if today is None:
        return "seven_day today: unknown (the window reset and has no reading yet)"
    if today["source"] == "budget":
        source, noun, over = "budget stop", "daily budget", today["used"] > today["budget"]
    else:
        source, noun = f"{today['source']}; budget stop {today['computed']:.1f}%", "today's stop"
        over = today["start"] + today["used"] > today["stop"]
    return (
        f"seven_day today: used {today['used']:.1f} since {today['since']}, budget {today['budget']:.1f}/day "
        f"((100 - used) / days to reset), stop at {today['stop']:.1f}% ({source}), {'over' if over else 'under'} {noun}"
    )


def _found(moment: int) -> tuple[dict[str, dict], str]:
    kept = {writer: windows for writer, windows in _documents(folder(), moment).items() if moment - windows.get("five_hour", {}).get("read_at", -FRESH_S - moment) <= FRESH_S}
    try:
        settings = _settings()
    except SourceError:
        settings = {}
    weeks = {writer: _week(windows["seven_day"]) for writer, windows in kept.items() if "seven_day" in windows}
    checked = weekly_reset.check(settings, weeks, moment, str(settings_path()))
    return _chosen(kept, checked.left_out), checked.line


def _week(window: dict) -> weekly_reset.Week:
    return weekly_reset.Week(float(window["resets_at"]), _reset(window), min(float(at) for at, _ in window["readings"]))


def _chosen(kept: dict[str, dict[str, dict]], left_out: frozenset[str]) -> dict[str, dict]:
    chosen = {}
    for name in WINDOWS:
        candidates = [windows[name] for writer, windows in kept.items() if name in windows and not (name == "seven_day" and writer in left_out)]
        if candidates:
            reset = max(_reset(window) for window in candidates)
            after = [window for window in candidates if window["read_at"] >= reset] or candidates
            latest = max(after, key=lambda window: window["resets_at"])
            best = max((window for window in after if _same_cycle(window, latest)), key=lambda window: (window["used_percentage"], window["read_at"]))
            chosen[name] = {**best, "readings": _joined(best, candidates)}
    return chosen


def _same_cycle(one: dict, other: dict) -> bool:
    return abs(one["resets_at"] - other["resets_at"]) <= weekly_reset.SAME_CYCLE_S


def _documents(where: Path, moment: float) -> dict[str, dict[str, dict]]:
    found = {}
    for path in sorted(where.glob("*.json")):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(document, dict) or document.get("format") != FORMAT or document.get("version") != VERSION:
            continue
        if document.get("writer") != path.stem or not isinstance(windows := document.get("windows"), dict):
            continue
        found[path.stem] = {name: windows[name] for name in WINDOWS if _valid(windows.get(name), moment, LENGTHS[name])}
    return found


def _number(value: object) -> bool:
    try:
        return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def _valid(window: object, moment: float, length: int) -> bool:
    if not isinstance(window, dict) or not _reading([window.get("read_at"), window.get("used_percentage")], moment):
        return False
    resets_at, reset_at, readings = window.get("resets_at"), window.get("reset_at"), window.get("readings")
    if not _number(resets_at) or not window["read_at"] < resets_at <= window["read_at"] + length + weekly_reset.SAME_CYCLE_S:
        return False
    if reset_at is not None and not _past(reset_at, moment):
        return False
    return isinstance(readings, list) and bool(readings) and all(_reading(reading, moment) for reading in readings)


def _reading(reading: object, moment: float) -> bool:
    return isinstance(reading, list) and len(reading) == 2 and _past(reading[0], moment) and _number(reading[1]) and 0 <= reading[1] <= 100


def _past(at: object, moment: float) -> bool:
    return _number(at) and 0 <= at <= moment + FRESH_S


def _reset(window: dict) -> float:
    found = window.get("reset_at")
    return float(found) if _number(found) else 0.0


def _joined(best: dict, candidates: list[dict]) -> list[tuple[float, float]]:
    since = _reset(best)
    found: dict[float, float] = {}
    for window in (best, *candidates):
        if _same_cycle(window, best):
            for at, used in window["readings"]:
                if float(at) >= since:
                    found.setdefault(float(at), float(used))
    return sorted(found.items())


def _line(label: str, window: dict) -> str:
    resets = datetime.fromtimestamp(window["resets_at"], UTC)
    return f"{label}: {float(window['used_percentage']):.1f}% used, resets {resets:%Y-%m-%d %H:%M}Z"


def _rate(readings: list[tuple[float, float]], moment: int, within: int, span: int) -> float | None:
    recent = [reading for reading in readings if moment - reading[0] <= within]
    if len(recent) < 2 or recent[-1][0] - recent[0][0] < span:
        return None
    return (recent[-1][1] - recent[0][1]) * HOUR_S / (recent[-1][0] - recent[0][0])


def _burn(window: dict, moment: int) -> tuple[str, str]:
    used, resets = float(window["used_percentage"]), float(window["resets_at"])
    if resets <= moment:
        return "; the window reset and has no reading yet; advice: start", "start"
    rate, basis = _rate(window["readings"], moment, RECENT_S, RECENT_SPAN_S), "last 60 min"
    if rate is None and (elapsed := moment - (resets - FIVE_HOURS_S)) >= AVERAGE_FROM_S:
        rate, basis = used * HOUR_S / elapsed, "window average"
    if rate is None:
        return "; burn unknown (window too young); advice: start", "start"
    shown = f"{rate:.1f}%/h ({basis})"
    if basis == "last 60 min":
        short = _rate(window["readings"], moment, SHORT_S, SHORT_SPAN_S)
        shown += f", {short:.1f}%/h (last 30 min)" if short is not None else ", unknown (last 30 min)"
    projected = used + rate * (resets - moment) / HOUR_S
    advice = _advice(used, projected)
    return f"; burn {shown}, at reset {projected:.1f}%; advice: {advice}", advice


def _advice(used: float, projected: float) -> str:
    if used < WORK_UNTIL:
        return "start"
    if projected >= CLOSE_FROM or used >= CLOSE_USED:
        return "close idle"
    return "hold" if projected >= HOLD_FROM else "start"
