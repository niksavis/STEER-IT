import os
import pwd
from pathlib import Path

TERMINAL = "terminal"
MARK = "STEER_IT_TERMINAL"
ENDING = "-terminal"
LAST_WAY_OUT = "/bin/sh"
SAYS_FIRST = ("sh", "-c", "printf '%s\\n' \"$1\"; shift; exec \"$@\"", "sh")


def shell() -> list[str]:
    return [next((place for place in (os.environ.get("SHELL", ""), _of_the_account()) if _runs(place)), LAST_WAY_OUT), "-l"]


def told(words: str) -> list[str]:
    return [*SAYS_FIRST, words, *shell()]


def has(key: str) -> bool:
    return key.startswith(f"{TERMINAL}:")


def _of_the_account() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_shell
    except KeyError:
        return ""


def _runs(place: str) -> bool:
    return place.startswith("/") and Path(place).is_file() and os.access(place, os.X_OK)
