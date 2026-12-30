import os
import tempfile
from pathlib import Path

from steer_it import repository, resolver
from steer_it.session import SourceError, state_folder

NOW_SHOWS = "the cockpit now shows the workspace {root}"


def save(root: Path) -> None:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=folder, prefix=".workspace-", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as part:
            part.write(os.fsencode(root) + b"\n")
        os.replace(name, folder / resolver.SAVED)
    finally:
        Path(name).unlink(missing_ok=True)


def mark() -> tuple[int, ...]:
    try:
        found = (state_folder() / resolver.SAVED).stat()
    except OSError:
        return ()
    return found.st_ino, found.st_mtime_ns


def of(place: Path) -> Path | None:
    try:
        return resolver.workspace(place.resolve(strict=True))
    except (SourceError, OSError, ValueError):
        return None


def follow(seen: tuple[int, ...], shows: Path | None) -> Path | None:
    if mark() == seen:
        return None
    try:
        root = of(resolver.saved())
        if root is None or root == shows:
            return None
        os.chdir(root)
    except OSError:
        return None
    return root


def told(root: Path | None) -> str:
    return NOW_SHOWS.format(root=repository.printable(str(root))) if root else ""
