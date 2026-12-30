import os
import sys
from pathlib import Path

from steer_it import facts, mail_inside, person_box, wall
from steer_it.session import SourceError


def opened(command: list[str], tool: str, conversation: str = "") -> tuple[list[str], Path | None]:
    try:
        place = person_box.begin(tool, conversation).resolve()
        return wall.with_box(command, place, person_box.PARTS), place
    except (SourceError, OSError) as error:
        why = error if isinstance(error, SourceError) else error.strerror or type(error).__name__
        print(f"steer: the wall opens no task box, so steer ask does not work in this session: {why}", file=sys.stderr, flush=True)
        return command, None


def inside() -> str:
    root = Path(os.path.realpath(person_box.root()))
    places = {Path(place).relative_to(root): is_open for place, is_open in mail_inside._mounted() if Path(place).is_relative_to(root)}
    parts = {place.parts: is_open for place, is_open in places.items() if place.name not in wall.OWN_FOLDERS}
    names = {each[0] for each in parts if each}
    if len(names) != 1:
        return ""
    name = names.pop()
    if parts != {(name, part): is_open for part, is_open in person_box.PARTS.items()} or not person_box.KEY.fullmatch(name):
        return ""
    own = facts._codex_or_copilot()
    return name if not own or own[1].strip() == name.partition("-")[0] else ""
