import json
import os
import tempfile
from contextlib import suppress
from pathlib import Path

from steer_it.cockpit import Key
from steer_it.session import state_folder

KEPT = "cockpit-titles.json"
MOST, LONGEST, LARGEST = 400, 300, 1_000_000


def read() -> dict[Key, str]:
    try:
        with (state_folder() / KEPT).open(encoding="utf-8") as file:
            found = json.loads(file.read(LARGEST))
        return {(str(tool), str(one), str(name), int(place)): str(title)[:LONGEST] for (tool, one, name, place), title in found[:MOST]}
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return {}


def keep(titles: dict[Key, str]) -> None:
    place = state_folder() / KEPT
    text = json.dumps([[list(key), title[:LONGEST]] for key, title in list(titles.items())[:MOST]])
    with suppress(OSError):
        place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=place.parent, prefix=".titles-", suffix=".part")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(text)
            os.replace(name, place)
        finally:
            Path(name).unlink(missing_ok=True)
