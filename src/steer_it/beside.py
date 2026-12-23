import os
import re
from pathlib import Path

VARIABLE = "STEER_IT_BESIDE"
FOLDER = "beside"
NAME = re.compile(r"(?!steerly$)[a-z0-9][a-z0-9-]{0,19}")
WRONG = "{given!r} is no name for a second STEER-IT. Use 1 to 20 lowercase letters, digits and hyphens, and start with a letter or a digit"


def checked(given: str) -> str:
    if not NAME.fullmatch(given):
        raise ValueError(WRONG.format(given=given))
    return given


def name() -> str:
    given = os.environ.get(VARIABLE, "")
    return checked(given) if given else ""


def own(folder: Path) -> Path:
    return folder / FOLDER / found if (found := name()) else folder


def steps(folder: Path) -> list[Path]:
    return [folder.parent.parent, folder.parent, folder] if name() else [folder]
