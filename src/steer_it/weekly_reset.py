from collections.abc import Mapping
from datetime import UTC, datetime
from typing import NamedTuple

KEY = "weekly_reset"
NEAR_S = 600
SAME_CYCLE_S = 600
WEEK_S = 7 * 24 * 3600
SHAPE = 'it needs at, a time with its zone, and a source, for example {"weekly_reset": {"at": "2026-12-24T14:53:46Z", "source": "owner 14:53 UTC"}}'


class Week(NamedTuple):
    resets_at: float
    reset_at: float
    oldest: float


class Check(NamedTuple):
    left_out: frozenset[str] = frozenset()
    line: str = ""


def check(settings: dict, weeks: Mapping[str, Week], moment: int, place: str) -> Check:
    if KEY not in settings:
        return Check()
    found = _entry(settings[KEY])
    if found is None:
        return _ignored(place, SHAPE)
    at, source = found
    shown = f"{datetime.fromtimestamp(at, UTC):%Y-%m-%d %H:%M} UTC"
    if at >= moment:
        return _ignored(place, f"{shown} is not in the past")
    ends = max((week.resets_at for week in weeks.values()), default=0.0)
    if ends <= moment or at < ends - WEEK_S:
        return _ignored(place, f"{shown} is outside the running weekly window")
    if not any(abs(week.resets_at - ends) <= SAME_CYCLE_S and abs(week.reset_at - at) <= NEAR_S for week in weeks.values()):
        return _ignored(place, f"{shown}: no writer recorded a reset within {NEAR_S // 60} minutes of it")
    left_out = frozenset(name for name, week in weeks.items() if week.oldest < at and week.reset_at < at - NEAR_S)
    result = f"left out of the 7-day window: {', '.join(sorted(left_out))} (it has readings from before the reset and did not record the reset)" if left_out else "no writer is left out"
    return Check(left_out, f"weekly reset: {shown} ({source}); {result}")


def _ignored(place: str, why: str) -> Check:
    return Check(line=f"weekly reset: the entry {KEY} in {place} has no effect: {why}")


def _entry(entry: object) -> tuple[float, str] | None:
    at, source = (entry.get("at"), entry.get("source")) if isinstance(entry, dict) else (None, None)
    if not isinstance(at, str) or not isinstance(source, str) or not source.strip():
        return None
    try:
        found = datetime.fromisoformat(at)
        moment = found.astimezone(UTC).timestamp()
    except (ValueError, OverflowError):
        return None
    if found.tzinfo is None:
        return None
    return moment, "".join(sign if sign.isprintable() else "?" for sign in " ".join(source.split()))
