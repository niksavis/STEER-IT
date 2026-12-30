from pathlib import Path

from steer_it import bring, entries, idle, room, seen
from steer_it.session import SourceError

HOLDS = "{name} got {most} messages from {sender}, and that is the limit until the person writes to {name} or lets it go on in the cockpit. This one is stored and waits for that, so do not send it again"
TOOL = "claude"

type Owner = tuple[int, int, str]


def place(owner: Owner) -> Path:
    return idle._place(owner[0], owner[1], idle.BRING).with_suffix(".json")


def has_hook(pid: int | None) -> bool:
    try:
        return pid is not None and place((pid, seen.started(pid), TOOL)).exists()
    except (SourceError, OSError, ValueError):
        return False


def read(owner: Owner) -> bring.Kept:
    found = place(owner)
    return bring.Kept.of(seen.read(found)) if found.exists() else bring.Kept()


def holds(name: str, sender: str) -> str:
    return HOLDS.format(name=name, most=bring.MOST_FROM_ONE, sender=sender)


def full(name: str, sender: str) -> str:
    try:
        entry = entries.read(name) or {}
        process = entry.get("process") if entry.get("tool") == TOOL else None
        return holds(name, sender) if process and sender in read((process["pid"], process["began"], TOOL)).stopped() and not room.left(name, sender) else ""
    except (SourceError, OSError):
        return ""
