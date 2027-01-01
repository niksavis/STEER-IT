from collections.abc import Collection
from pathlib import Path

from steer_it import engine, privacy
from steer_it.session import NAME

IN_USE = "The name {name} is in use: an open session has it. Nothing was started. A free name: {free}"


def of(folder: Path) -> str:
    place = engine.printable(folder.name).strip()
    return f"{privacy.MADE_FOR} {place}".strip()[: engine.LONGEST_NAME - 5].rstrip()


def free(name: str, taken: Collection[str]) -> str:
    if name not in taken:
        return name
    joint = "-" if NAME.fullmatch(name) else " "
    base = name[: engine.LONGEST_NAME - 5].rstrip()
    return next(one for number in range(2, len(taken) + 3) if (one := f"{base}{joint}{number}") not in taken)


def doubled(names: list[str], fixed: Collection[str] = ()) -> dict[int, str]:
    taken, seen, new = {*names, *fixed}, set(fixed), {}
    for place, name in enumerate(names):
        if name in seen:
            new[place] = name = free(name, taken)
            taken.add(name)
        seen.add(name)
    return new
