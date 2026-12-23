import json
import os
import tempfile
from contextlib import suppress
from pathlib import Path

from steer_it.cockpit import COLOURS, Key, Place
from steer_it.privacy import CODEX_OR_COPILOT_TOOLS
from steer_it.session import state_folder

TITLES, NUMBERS, TINTS = "cockpit-titles.json", "cockpit-numbers.json", "cockpit-colours.json"
MOST, LONGEST, LARGEST = 400, 300, 1_000_000
FAULTS = (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError)


def titles() -> dict[Key, str]:
    try:
        return {_key(key): str(title)[:LONGEST] for key, title in _read(TITLES)}
    except FAULTS:
        return {}


def keep_titles(found: dict[Key, str]) -> None:
    _keep(TITLES, [[list(key), title[:LONGEST]] for key, title in list(found.items())[:MOST] if key[0] not in CODEX_OR_COPILOT_TOOLS])


def numbers() -> dict[Key, Place]:
    try:
        found = {_key(key): Place(int(number), str(name)[:LONGEST], None if gone is None else float(gone)) for key, number, name, gone in _read(NUMBERS)}
    except FAULTS:
        return {}
    return {key: place for key, place in found.items() if 0 < place.number <= MOST}


def keep_numbers(places: dict[Key, Place]) -> None:
    recent = sorted(places.items(), key=lambda one: -(one[1].gone if one[1].gone is not None else float("inf")))
    _keep(NUMBERS, [[list(key), place.number, "" if key[0] in CODEX_OR_COPILOT_TOOLS else place.name[:LONGEST], place.gone] for key, place in recent[:MOST] if _keeps(key)])


def tints() -> dict[str, int]:
    try:
        return {str(project): int(place) % COLOURS for project, place in _read(TINTS)}
    except FAULTS:
        return {}


def keep_tints(found: dict[str, int]) -> None:
    _keep(TINTS, [[project[:LONGEST], place] for project, place in list(found.items())[-MOST:]])


def _keeps(key: Key) -> bool:
    return key[0] not in CODEX_OR_COPILOT_TOOLS or key[2] == ""


def _key(found: list) -> Key:
    tool, one, name, place = found
    return str(tool), str(one), str(name), int(place)


def _read(name: str) -> list:
    with (state_folder() / name).open(encoding="utf-8") as file:
        return json.loads(file.read(LARGEST))[:MOST]


def _keep(name: str, rows: list) -> None:
    place = state_folder() / name
    with suppress(OSError):
        place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle, part = tempfile.mkstemp(dir=place.parent, prefix=".cockpit-", suffix=".part")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(json.dumps(rows))
            os.replace(part, place)
        finally:
            Path(part).unlink(missing_ok=True)
