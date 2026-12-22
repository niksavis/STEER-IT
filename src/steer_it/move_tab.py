import os
from dataclasses import dataclass
from pathlib import Path

from steer_it import herdr, move
from steer_it.session import SourceError

GONE = "gone"
UNKNOWN = "Herdr did not say what is in it"
FAULTS = (SourceError, KeyError, TypeError, ValueError, AttributeError)


@dataclass(frozen=True)
class OldTab:
    id: str
    pane: str
    shell: int
    began: str


def find(session_id: str) -> OldTab | None:
    if not session_id or not herdr.inside():
        return None
    try:
        tab, pane = herdr.session_places(herdr.FOCUS_SECONDS)[session_id]
        shell = int(herdr.processes(pane)["shell_pid"])
    except FAULTS:
        return None
    began = move._began(shell)
    return OldTab(tab, pane, shell, began) if tab and pane and began else None


def why_stays(old: OldTab) -> str:
    if old.id == os.environ.get("HERDR_TAB_ID"):
        return "this cockpit runs in it"
    try:
        if old.id not in herdr.tab_labels(herdr.FOCUS_SECONDS):
            return GONE
        count, panes, agents, info = herdr.inside_of(old.id, old.pane)
        shell, front = int(info["shell_pid"]), [int(one["pid"]) for one in info["foreground_processes"]]
    except FAULTS:
        return UNKNOWN
    if count != 1 or panes != [old.pane]:
        return "it has more than one pane"
    if agents:
        return "another session runs in it"
    if shell != old.shell or move._began(shell) != old.began:
        return "its shell is not the one from before the move"
    if front != [shell] or _program(shell) not in move.SHELLS:
        return "a program runs in it"
    if move._terminal(shell) == "0" or not move._mine(shell):
        return "STEER-IT cannot see what runs in it"
    if move.bound_to(shell):
        return "a command runs in its background"
    return ""


def close(old: OldTab, name: str) -> str:
    if why := why_stays(old):
        return why
    try:
        herdr.close(herdr.Tab(old.id, name, "claude"))
    except SourceError as error:
        return f"Herdr did not close it: {error}"
    return GONE


def _program(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
