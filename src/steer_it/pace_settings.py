from dataclasses import dataclass, fields, replace

from steer_it import consent, pace, pace_rule
from steer_it.session import TOOLS, SourceError

TABLE = "pace"
OLD_GUARD = "weekly_guard_from_pct"
WORDS = {"leads": (pace_rule.SHORT, pace_rule.LONG, pace_rule.BOTH), "share": (pace_rule.SLIDE, pace_rule.EVEN, pace_rule.FULL)}
NUMBERS = {"long_from": (0, 100), "target": (1, 100), "hours_per_day": (1, 24)}
SHOWN = 60
NAMES = tuple(field.name for field in fields(pace_rule.Rule))


@dataclass(frozen=True)
class InForce:
    rule: pace_rule.Rule
    sources: dict[str, str]


def read() -> dict:
    path = consent.config_path()
    try:
        own = consent.found(TABLE)
    except (OSError, ValueError) as error:
        raise SourceError(f"cannot read {path}: {error}") from None
    if own is None:
        return {}
    if not isinstance(own, dict):
        raise SourceError(f"{path}: {TABLE} is {_shown(own)}. It must be a table, such as [{TABLE}] and below it target = 100")
    _check(TABLE, {name: value for name, value in own.items() if name not in TOOLS})
    for tool in TOOLS:
        if tool in own:
            if not isinstance(own[tool], dict):
                raise SourceError(f"{path}: {tool} in [{TABLE}] is {_shown(own[tool])}. It must be a table, such as [{TABLE}.{tool}] and below it target = 100")
            _check(f"{TABLE}.{tool}", own[tool])
    return own


def of(tool: str, own: dict, guard: float | None, guard_place: str) -> InForce:
    rule, sources = pace_rule.Rule(), {}
    if guard is not None:
        rule, sources["long_from"] = replace(rule, long_from=guard), f"{OLD_GUARD} in {guard_place}"
    for table, found in ((TABLE, own), (f"{TABLE}.{tool}", own.get(tool, {}))):
        for name in NAMES:
            if name in found:
                value = found[name]
                rule = replace(rule, **{name: value if name in WORDS else float(value)})
                sources[name] = f"[{table}] in {consent.config_path()}"
    return InForce(rule, sources)


def _shown(value: object) -> str:
    try:
        text = repr(value)
    except ValueError:
        return "a number with too many digits"
    return text if len(text) <= SHOWN else f"{text[:SHOWN]}..."


def _check(table: str, found: dict) -> None:
    path = consent.config_path()
    for name, value in found.items():
        if name in WORDS:
            if value not in WORDS[name]:
                raise SourceError(f"{path}: {name} in [{table}] is {_shown(value)}. Write one of these: {', '.join(f'{name} = "{word}"' for word in WORDS[name])}")
        elif name in NUMBERS:
            low, high = NUMBERS[name]
            if not pace._number(value) or not low <= value <= high:
                raise SourceError(f"{path}: {name} in [{table}] is {_shown(value)}. Write a number from {low} to {high}, for example {name} = {getattr(pace_rule.Rule(), name):g}")
        else:
            raise SourceError(f"{path}: [{table}] has no setting {name!r}. It has {', '.join(NAMES)}" + (f", and a table for each tool: {', '.join(f'[{TABLE}.{tool}]' for tool in TOOLS)}" if table == TABLE else ""))
