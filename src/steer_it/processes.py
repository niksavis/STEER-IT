import os
from dataclasses import dataclass
from pathlib import Path

PROCESSES = Path("/proc")
STOPPED = frozenset({"T", "t"})
SHELLS = ("sh", "bash", "zsh", "dash", "fish")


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


def in_front(pid: int, top: int, known: dict[int, Process]) -> bool:
    at, below = known.get(pid), None
    while at:
        if (below is None or at.terminal != below.terminal) and at.group != at.front:
            return False
        if at.pid == top:
            return True
        at, below = known.get(at.parent), at
    return False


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
