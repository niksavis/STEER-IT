import os
import re
from dataclasses import dataclass
from pathlib import Path

from steer_it import facts, memory_door, resolver
from steer_it.session import SourceError, state_folder

FOLDER, WAITING = "memory", "memory-waiting"


class NotThere(SourceError):
    pass


@dataclass(frozen=True)
class Project:
    top: Path
    name: str
    key: str

    @property
    def entries(self) -> str:
        return f"{FOLDER}/{self.key}"

    @property
    def waiting(self) -> str:
        return f"{WAITING}/{self.key}"


def of(folder: Path) -> Project:
    if not os.access(folder, os.R_OK | os.X_OK):
        raise SourceError("STEER-IT cannot open this folder")
    try:
        top = Path("".join(memory_door.git(folder, "rev-parse", "--show-toplevel")))
        first = memory_door.git(top, "rev-list", "--first-parent", "--max-parents=0", "HEAD")[-1]
    except (SourceError, IndexError):
        raise NotThere("the project memory needs a Git repository with a commit, and this folder is in none") from None
    name = re.sub(r"[^\w.-]", "_", resolver.checkout(top).name)
    return Project(top, name, f"{name}-{first[:8]}")


def opened() -> Path | None:
    try:
        place = facts.path(of(Path.cwd()).entries).parent
    except SourceError:
        return None
    for folder in (state_folder() / FOLDER, place):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return place
