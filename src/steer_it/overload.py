import os
import shutil
from pathlib import Path

from steer_it import seen
from steer_it.session import private, state_folder

MEMORY = Path("/proc/meminfo")
MOUNTS = Path("/proc/self/mounts")
TEMPORARY = ("TMPDIR", "TEMP", "TMP")
IN_MEMORY = frozenset({"tmpfs", "ramfs"})
FREE_AT_LEAST = 0.10
FULL_AT_MOST = 0.50
LOAD_1_MINUTE = 1.0
LOAD_5_MINUTES = 0.75
FOLDER = "overload"


def line(folder: Path) -> str:
    return _text(*_found(folder))


def at_prompt(session: str, folder: Path) -> str:
    over, unknown = _found(folder)
    return _text(over, unknown if unknown and _first(session) else [])


def _text(over: list[str], unknown: list[str]) -> str:
    said = [*over, *([f"not known: {', '.join(unknown)}"] if unknown else [])]
    return f"Computer: {'; '.join(said)}" if said else ""


def _found(folder: Path) -> tuple[list[str], list[str]]:
    over, unknown = [], []
    for name, read in (("load", _load), ("memory", _memory), ("disk", lambda: _disk(folder)), ("temporary folder", _temporary)):
        try:
            said = read()
        except (OSError, ValueError, KeyError, ArithmeticError):
            unknown.append(name)
            continue
        if said:
            over.append(said)
    return over, unknown


def _load() -> str:
    cores = os.cpu_count()
    if not cores:
        raise ValueError
    one, five, _ = os.getloadavg()
    if one <= cores * LOAD_1_MINUTE or five <= cores * LOAD_5_MINUTES:
        return ""
    return f"load {one:.1f} on {cores} cores (limit {cores * LOAD_1_MINUTE:g}), {five:.1f} over 5 minutes (limit {cores * LOAD_5_MINUTES:g})"


def _memory() -> str:
    amounts = {name: int(rest.split()[0]) for name, _, rest in (row.partition(":") for row in MEMORY.read_text(encoding="utf-8").splitlines()) if name in ("MemTotal", "MemAvailable")}
    return _scarce("memory", amounts["MemAvailable"] / amounts["MemTotal"])


def _disk(folder: Path) -> str:
    size = shutil.disk_usage(folder)
    return _scarce("disk", size.free / size.total)


def _scarce(name: str, free: float) -> str:
    return f"{name} {free:.1%} free (limit {FREE_AT_LEAST:.0%})" if free < FREE_AT_LEAST else ""


def _temporary() -> str:
    named = [Path(place) for name in TEMPORARY if (place := os.environ.get(name))]
    folder = next((place for place in named if place.is_dir()), Path("/tmp")).resolve()
    if not _in_memory(folder):
        return ""
    size = shutil.disk_usage(folder)
    full = size.used / size.total
    return f"temporary folder in memory {full:.1%} full (limit {FULL_AT_MOST:.0%})" if full > FULL_AT_MOST else ""


def _in_memory(folder: Path) -> bool:
    mounts = [row.split()[1:3] for row in MOUNTS.read_text(encoding="utf-8", errors="surrogateescape").splitlines()]
    above = [(len(Path(place).parts), number, kind) for number, (place, kind) in enumerate(mounts) if folder.is_relative_to(_plain(place))]
    return max(above)[2] in IN_MEMORY


def _plain(place: str) -> str:
    for code, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
        place = place.replace(code, char)
    return place


def _first(session: str) -> bool:
    place = state_folder() / FOLDER / seen.path("", "claude", session).name
    try:
        place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(place, "x", opener=private):
            return True
    except FileExistsError:
        return not place.exists()
    except OSError:
        return True
