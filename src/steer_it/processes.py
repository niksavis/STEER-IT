import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

PROCESSES = Path("/proc")
STOPPED = frozenset({"T", "t"})
GONE = frozenset({"Z", "X", "x"})
SHELLS = ("sh", "bash", "zsh", "dash", "fish")
PSEUDO = 136
ITS_TERMINAL = os.makedev(5, 0)
TERMINAL_FILE = re.compile(r"/dev/.*|.*/(?:\d+|console|tty)")


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    began: int
    name: str
    state: str
    ticks: int
    group: int
    terminal: int = 0
    front: int = 0


def every() -> dict[int, Process]:
    found = {}
    for place in PROCESSES.glob("[0-9]*/stat"):
        try:
            head, _, rest = place.read_text(encoding="utf-8", errors="replace").rpartition(")")
            fields = rest.split()
            pid = int(place.parent.name)
            found[pid] = Process(pid, int(fields[1]), int(fields[19]), head.partition("(")[2], fields[0], sum(map(int, fields[11:15])), *map(int, (fields[2], fields[4], fields[5])))
        except (OSError, ValueError, IndexError):
            continue
    return found


def tree(pid: int, known: dict[int, Process]) -> list[Process]:
    if pid not in known:
        return []
    below: dict[int, list[Process]] = {}
    for process in known.values():
        below.setdefault(process.parent, []).append(process)
    found, at = [known[pid]], 0
    while at < len(found):
        found += below.get(found[at].pid, [])
        at += 1
    return found


def holders(terminal: int, known: dict[int, Process], near: set[int]) -> tuple[set[int], set[int]]:
    holding, unread = set(), set()
    for process in known.values():
        if process.state in GONE:
            continue
        own = {terminal, ITS_TERMINAL} if process.terminal == terminal or (not process.terminal and process.pid in near) else {terminal}
        try:
            if any(_device(place) in own for place in (PROCESSES / str(process.pid) / "fd").iterdir()):
                holding.add(process.pid)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            if process.terminal == terminal or process.pid in near:
                unread.add(process.pid)
    return holding, unread


def gives(pid: int, terminal: int) -> bool:
    try:
        return os.major(terminal) == PSEUDO and any(_other_end(place) == os.minor(terminal) for place in (PROCESSES / str(pid) / "fd").iterdir())
    except OSError:
        return False


def _other_end(place: Path) -> int:
    try:
        if not os.readlink(place).endswith("/ptmx"):
            return -1
        about = (place.parent.with_name("fdinfo") / place.name).read_text()
    except OSError:
        return -1
    return next((int(line.split()[1]) for line in about.splitlines() if line.startswith("tty-index:")), -1)


def _device(place: Path) -> int:
    try:
        if not TERMINAL_FILE.fullmatch(os.readlink(place)):
            return 0
        found = place.stat()
    except (FileNotFoundError, ProcessLookupError):
        return 0
    return found.st_rdev if stat.S_ISCHR(found.st_mode) else 0


def memory(pid: int) -> int | None:
    try:
        for row in (PROCESSES / str(pid) / "smaps_rollup").read_text(encoding="utf-8").splitlines():
            if row.startswith("Pss:"):
                return int(row.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    try:
        return int((PROCESSES / str(pid) / "statm").read_text(encoding="utf-8").split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return None


def seconds(ticks: int) -> float:
    return ticks / os.sysconf("SC_CLK_TCK")
