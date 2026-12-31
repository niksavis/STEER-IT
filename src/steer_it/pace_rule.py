from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import accumulate

HOUR_S = 3600
DAY_S = 24 * HOUR_S
SHORT_UP_TO = 24 * 60
FRESH_SHORT_S = 600
FRESH_LONG_S = 6 * HOUR_S
RECENT_S = 1800
LEAST_SPAN_S = 900
YOUNG_SHORT, YOUNG_LONG = 10, 7
LOW, HIGH = 0.95, 1.05
SAVE_SHORT, SAVE_LONG = 90.0, 98.0
STOP_MARGIN = 2.0
SCARCE_LONG = 90.0
ROUNDING = 1.0
COST_SHORT, COST_LONG = 30.0, 4.0
MORE, STEADY, FEWER, FINISH, UNKNOWN = "one more", "steady", "one fewer", "finish", "unknown"
SHORT, LONG, BOTH = "short", "long", "both"
SLIDE, EVEN, FULL = "slide", "even", "full"
NO_READING, OLD, RESET, YOUNG, SPEED, NEAR, AT_STOP, NEAR_STOP, SCARCE = "no reading", "old", "reset", "young", "speed", "near", "stop", "near stop", "scarce"

Reading = tuple[float, float]


@dataclass(frozen=True)
class Window:
    minutes: int
    used: float
    resets_at: float
    read_at: float
    readings: Sequence[Reading] = ()

    @property
    def short(self) -> bool:
        return self.minutes <= SHORT_UP_TO

    @property
    def start(self) -> float:
        return self.resets_at - self.minutes * 60

    @property
    def rising(self) -> list[Reading]:
        mine = [reading for reading in self.readings if reading[0] >= self.start]
        above = [place for place, (_, used) in enumerate(mine) if used > self.used + ROUNDING]
        mine = mine[above[-1] + 1:] if above else mine
        return list(zip([at for at, _ in mine], accumulate((min(used, self.used) for _, used in mine), max), strict=True))


@dataclass(frozen=True)
class Rule:
    leads: str = BOTH
    long_from: float = 50.0
    target: float = 100.0
    hours_per_day: float = 24.0
    share: str = SLIDE


@dataclass(frozen=True)
class Target:
    percent: float
    begun: float | None = None
    price: float | None = None
    measured: bool = False
    fit: float | None = None
    full: float | None = None
    even: float | None = None
    weight: float | None = None
    renewed: bool = False


@dataclass(frozen=True)
class Answer:
    advice: str
    why: str
    by: Window | None = None
    target: Target | None = None
    burn: float | None = None
    recent: bool = False
    projected: float | None = None


def leading(windows: Iterable[Window], short: bool) -> Window | None:
    return max((window for window in windows if window.short is short), key=lambda window: window.used, default=None)


def decide(windows: Sequence[Window], rule: Rule, now: float, known: float | None = None, stop: float | None = None) -> Answer:
    short, long = leading(windows, True), leading(windows, False)
    if why := ended(long, now, stop):
        return Answer(FINISH, why, long)
    if short is None or rule.leads == LONG:
        found = _of_the_long(short, long, rule, now)
    else:
        found = _of_the_short(short, target(short, long, rule, now, known), now)
    if found.advice == MORE and long and long.resets_at > now and stop is not None and long.used >= stop - STOP_MARGIN:
        return Answer(STEADY, NEAR_STOP, found.by, found.target, found.burn, found.recent, found.projected)
    if found.advice == MORE and _scarce(long, found.target, rule, now):
        return Answer(STEADY, SCARCE, long, found.target)
    return found


def _scarce(long: Window | None, goal: Target | None, rule: Rule, now: float) -> bool:
    counts = rule.leads == BOTH and rule.share != FULL and long is not None and long.resets_at > now and long.used >= SCARCE_LONG
    return counts and goal is not None and goal.begun is not None and not goal.measured


def ended(long: Window | None, now: float, stop: float | None) -> str:
    if long is None or long.resets_at <= now:
        return ""
    if long.used >= SAVE_LONG:
        return NEAR
    return AT_STOP if stop is not None and long.used >= stop else ""


def _of_the_long(short: Window | None, long: Window | None, rule: Rule, now: float) -> Answer:
    if long is None:
        return Answer(UNKNOWN, NO_READING)
    if short and short.used >= SAVE_SHORT and _usable(short, now):
        return Answer(FINISH, NEAR, short)
    if not _usable(long, now):
        return Answer(UNKNOWN, OLD, long)
    return _judged(long, Target(rule.target), now)


def _of_the_short(short: Window, goal: Target, now: float) -> Answer:
    if short.resets_at <= now:
        return Answer(STEADY, RESET, short, goal) if now - short.resets_at <= FRESH_SHORT_S else Answer(UNKNOWN, OLD, short)
    if not _usable(short, now):
        return Answer(UNKNOWN, OLD, short)
    if short.used >= SAVE_SHORT:
        return Answer(FINISH, NEAR, short, goal)
    return _judged(short, goal, now)


def _usable(window: Window, now: float) -> bool:
    return window.resets_at > now and now - window.read_at <= (FRESH_SHORT_S if window.short else FRESH_LONG_S)


def _judged(window: Window, goal: Target, now: float) -> Answer:
    rate, recent = burn(window, now)
    if rate is None:
        return Answer(STEADY, YOUNG, window, goal)
    projected = window.used + rate * (window.resets_at - now) / HOUR_S
    advice = MORE if projected < LOW * goal.percent else FEWER if projected > HIGH * goal.percent else STEADY
    return Answer(advice, SPEED, window, goal, rate, recent, projected)


def burn(window: Window, now: float) -> tuple[float | None, bool]:
    if window.short:
        edge, mine = now - RECENT_S, [reading for reading in window.rising if reading[0] <= now]
        late, early = [reading for reading in mine if reading[0] >= edge], [reading for reading in mine if reading[0] < edge]
        if late and early:
            (before, low), (after, high) = early[-1], late[0]
            late.insert(0, (edge, low + (high - low) * (edge - before) / (after - before)))
        if late and late[-1][0] - late[0][0] >= LEAST_SPAN_S:
            return (late[-1][1] - late[0][1]) * HOUR_S / (late[-1][0] - late[0][0]), True
    age = now - window.start
    young = max(LEAST_SPAN_S, window.minutes * 60 / (YOUNG_SHORT if window.short else YOUNG_LONG))
    return (window.used * HOUR_S / age if age >= young else None), False


def cost(short: Window, long: Window) -> float | None:
    mine = short.rising
    if not mine or not long.rising or long.start > short.start:
        return None
    begun = max(mine[0][0], long.rising[0][0])
    rise, points = short.used - _at(short, begun), long.used - _at(long, begun)
    return points * 100 / rise if rise >= COST_SHORT and points >= COST_LONG else None


def target(short: Window, long: Window | None, rule: Rule, now: float, known: float | None = None) -> Target:
    if long is None or rule.leads == SHORT:
        return Target(rule.target)
    if long.resets_at <= now or long.start > short.start:
        return Target(rule.target, 0.0, renewed=True)
    begun = _at(long, short.start)
    if begun < rule.long_from:
        return Target(rule.target, begun)
    measured = cost(short, long)
    price = measured or known
    if price is None:
        return Target(rule.target, begun)
    left = 100 - begun
    fit = max(1.0, (long.resets_at - short.start) / DAY_S * rule.hours_per_day * 60 / short.minutes)
    full, even = min(rule.target, left * 100 / price), min(rule.target, left * 100 / fit / price)
    weight = {FULL: 0.0, EVEN: 1.0}.get(rule.share, (begun - rule.long_from) / max(100 - rule.long_from, 1.0))
    return Target(full - (full - even) * weight, begun, price, measured is not None, fit, full, even, weight)


def _at(window: Window, moment: float) -> float:
    known = window.rising
    before = [used for at, used in known if at <= moment]
    return before[-1] if before else known[0][1] if known else window.used
