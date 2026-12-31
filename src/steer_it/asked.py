import fcntl
import json
import os
import stat
from pathlib import Path

from steer_it import beside, migration

MOUNTS = Path("/proc/mounts")


def folder() -> Path:
    base = Path(os.environ["XDG_RUNTIME_DIR"])
    if not base.is_absolute() or base.resolve().is_relative_to(Path.home().resolve()) or not _in_memory(base.resolve()):
        raise PermissionError
    current, previous = base / "steer-it", base / migration.LEGACY
    private = previous if previous.is_dir() and not os.path.lexists(current) else current
    private = beside.own(private)
    for place in beside.steps(private):
        place.mkdir(mode=0o700, exist_ok=True)
        about = place.lstat()
        if not stat.S_ISDIR(about.st_mode) or about.st_uid != os.getuid() or about.st_mode & 0o077:
            raise PermissionError
    return private


def _in_memory(path: Path) -> bool:
    mounts = [line.split()[1:3] for line in MOUNTS.read_text().splitlines()]
    return max((place, kind) for place, kind in mounts if path.is_relative_to(place))[1] == "tmpfs"


def read(only_reads: bool = False) -> dict[str, str]:
    asked = {}
    try:
        records = sorted(folder().glob("*.json"), key=lambda path: path.stat().st_mtime)
    except (OSError, KeyError, ValueError):
        return {}
    for path in records:
        try:
            with path.open() as record:
                if os.fstat(record.fileno()).st_size and _abandoned(record):
                    if not only_reads:
                        path.unlink()
                    continue
                saved = json.load(record)
                text = f"{saved['tool']}: {saved['text']}"
                asked[saved["session"]] = " | ".join(filter(None, (asked.get(saved["session"]), text)))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return asked


def open_ids() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    try:
        records = sorted(folder().glob("*.json"))
    except (OSError, KeyError, ValueError):
        return {}
    for path in records:
        try:
            with path.open() as record:
                if not os.fstat(record.fileno()).st_size or _abandoned(record):
                    continue
                found.setdefault(str(json.load(record)["session"]), []).append(path.stem)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def _abandoned(record) -> bool:
    try:
        fcntl.flock(record, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True
