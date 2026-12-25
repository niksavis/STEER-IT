import json
from pathlib import Path

from steer_it import facts
from steer_it.session import private, state_folder


def folder() -> Path:
    made = state_folder() / facts.NOTES
    made.mkdir(mode=0o700, parents=True, exist_ok=True)
    return made


def place(name: str) -> Path:
    return folder() / name


def held(name: str) -> object:
    try:
        return json.loads((state_folder() / facts.NOTES / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def address() -> str:
    settings = held("settings.json")
    given = settings.get("address") if isinstance(settings, dict) else ""
    return given if isinstance(given, str) else ""


def replace(place: Path, text: str) -> None:
    new = place.with_name(f"{place.name}.new")
    with open(new, "w", encoding="utf-8", opener=private) as target:
        target.write(text)
    new.replace(place)
