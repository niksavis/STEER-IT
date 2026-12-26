import contextlib
import json
import os
import stat
import tempfile
from pathlib import Path

from steer_it.session import state_folder

FILE = "last-projects.json"
LARGEST = 1_000_000


def first(root: Path, projects: list[str], row: int) -> int:
    used = of(root)
    if used in projects:
        return projects.index(used)
    try:
        place = around(root, projects, Path.cwd())
    except OSError:
        return row
    return place if place >= 0 else row


def around(root: Path, projects: list[str], folder: Path) -> int:
    here = folder.resolve()
    places = [(root / project).resolve() for project in projects]
    found = [place for place, project in enumerate(places) if here.is_relative_to(project)]
    return max(found, key=lambda place: len(places[place].parts), default=-1)


def of(root: Path) -> str:
    return _read().get(str(root), "")


def keep(root: Path, projects: list[str], folder: Path) -> None:
    with contextlib.suppress(OSError, ValueError):
        place = around(root, projects, folder)
        if place >= 0 and folder.is_dir():
            save(root, projects[place])


def save(root: Path, project: str) -> None:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, part = tempfile.mkstemp(dir=folder, prefix=".last-project-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump({**_read(), str(root): project}, file, indent=1)
        os.replace(part, folder / FILE)
    finally:
        Path(part).unlink(missing_ok=True)


def _read() -> dict[str, str]:
    try:
        with open(os.open(state_folder() / FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), encoding="utf-8") as file:
            held = json.loads(file.read(LARGEST)) if stat.S_ISREG(os.fstat(file.fileno()).st_mode) else {}
    except (OSError, ValueError, RecursionError):
        return {}
    return {place: used for place, used in held.items() if isinstance(used, str)} if isinstance(held, dict) else {}
