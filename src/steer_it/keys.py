import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache

from steer_it import consent

TABLE = "keys"
COCKPIT, PREVIOUS, NEXT, WAITING = "cockpit", "previous_tab", "next_tab", "waiting"
ALWAYS = {COCKPIT: "F12", PREVIOUS: "F9", NEXT: "F10", WAITING: "F6"}
DEFAULTS = {COCKPIT: ("Alt+Home", "Alt+H"), PREVIOUS: ("Alt+PgUp", "Alt+K"), NEXT: ("Alt+PgDn", "Alt+J"), WAITING: ("Alt+End", "Alt+I")}
HOLDS = {"alt": "Alt", "ctrl": "Ctrl", "shift": "Shift"}
NAMED = {"home": "Home", "end": "End", "pgup": "PgUp", "pgdn": "PgDn"}
IN_TMUX = {"Alt": "M-", "Ctrl": "C-", "Shift": "S-", "PgUp": "PPage", "PgDn": "NPage"}
KEY = re.compile(r"alt\+([a-z])|(alt|ctrl|shift)\+(home|end|pgup|pgdn)|(f(?:[1-5]|11))", re.IGNORECASE | re.ASCII)
BOUND = re.compile(r"M-[a-z]|[MCS]-(?:Home|End|PPage|NPage)|F(?:[1-5]|11)")
MOST, SHOWN = 4, 60
FORMS = "Write Alt+ and a letter, Alt+, Ctrl+ or Shift+ and one of Home, End, PgUp, PgDn, or one of F1 to F5 and F11"


@dataclass(frozen=True)
class Keys:
    own: Mapping[str, tuple[str, ...]] = field(default_factory=lambda: DEFAULTS)
    wrong: tuple[str, ...] = ()

    def short(self, action: str) -> str:
        return min(self.own[action], key=len, default=ALWAYS[action])

    def others(self, action: str) -> tuple[str, ...]:
        return tuple(key for key in (*self.own[action], ALWAYS[action]) if key != self.short(action))

    def either(self, action: str) -> str:
        return " or ".join(dict.fromkeys((self.short(action), ALWAYS[action])))

    def told(self) -> str:
        return "\n".join(self.wrong)


def now() -> Keys:
    path = consent.config_path()
    try:
        found = path.stat()
    except OSError:
        return _read(str(path), ())
    return _read(str(path), (found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns))


def in_tmux(key: str) -> str:
    return "".join(IN_TMUX.get(part, part if len(part) > 1 else part.lower()) for part in key.split("+"))


@lru_cache(maxsize=1)
def _read(path: str, stamp: tuple[int, ...]) -> Keys:
    if not stamp:
        return Keys()
    try:
        found = consent.found(TABLE)
    except (OSError, ValueError, RecursionError) as error:
        return Keys(wrong=(f"cannot read {path}: {error}. The keys stay as they are without it",))
    return Keys() if found is None else _checked(path, found)


def _checked(path: str, found: object) -> Keys:
    if not isinstance(found, dict):
        return Keys(wrong=(f'{path}: {TABLE} is {_shown(found)}. It must be a table, such as [{TABLE}] and below it {COCKPIT} = ["Alt+H"]. The keys stay as they are without it',))
    own, wrong = dict(DEFAULTS), []
    for name, value in found.items():
        if name not in DEFAULTS:
            wrong.append(f"{path}: [{TABLE}] has no setting {_shown(name)}. It has {', '.join(DEFAULTS)}")
        elif (keys := _keys(value)) is None:
            wrong.append(f"{path}: {name} in [{TABLE}] is {_shown(value)}. {FORMS}, in a list of at most {MOST}, or [] for none. {_stays(name)}")
        else:
            own[name] = keys
    while twice := next(((one, other, key) for one in own for other in own for key in own[one] if one != other and key in own[other] and own[one] != DEFAULTS[one]), None):
        one, other, key = twice
        own[one] = DEFAULTS[one]
        wrong.append(f"{path}: {key} in [{TABLE}] is for {one} and for {other}. A key can do one thing. {_stays(one)}")
    return Keys(own, tuple(wrong))


def _keys(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list) or len(value) > MOST or not all(isinstance(key, str) and KEY.fullmatch(key) for key in value):
        return None
    return tuple(dict.fromkeys("+".join(HOLDS.get(part.lower()) or NAMED.get(part.lower()) or part.upper() for part in key.split("+")) for key in value))


def _stays(name: str) -> str:
    return f"{name} stays on {' and '.join(DEFAULTS[name])}"


def _shown(value: object) -> str:
    try:
        text = repr(value)
    except ValueError:
        return "a number with too many digits"
    return text if len(text) <= SHOWN else f"{text[:SHOWN]}..."
