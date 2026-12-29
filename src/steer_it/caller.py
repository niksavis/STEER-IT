import os
import sys
from dataclasses import dataclass
from pathlib import Path

from steer_it import facts, lifecycle, seat, seen, tracker
from steer_it.session import NAMES

CLAUDE = "claude"
COCKPITS = ([], ["watch"], ["--host"], ["--plain"])
MODULE = "steer_it"
WITH_A_VALUE = ("-X", "-W")
TERMINALS = ("/dev/pts/", "/dev/tty")
FIRST = 1
OVER_MCP = ["mcp"]


@dataclass(frozen=True)
class Caller:
    person: bool = False
    process: tuple[int, int] | None = None
    codex_or_copilot: bool = False


def find() -> Caller:
    above = _above()
    tools = [(pid, tool) for pid in above if (tool := seen.vendor(pid))]
    if facts._codex_or_copilot() or any(tool != CLAUDE for _, tool in tools):
        return Caller(codex_or_copilot=True)
    if tools:
        pid = tools[0][0]
        began = seat.started(pid)
        return Caller(process=(pid, began)) if began is not None else Caller()
    if any(_command(_typed(pid)) == OVER_MCP for pid in above):
        return Caller()
    if any(variable in os.environ for variable in tracker.AGENTS) or not above or above[-1] > FIRST:
        return Caller()
    return Caller(person=_at_a_terminal(above) or any(is_cockpit(pid) for pid in above))


def of(pid: int) -> Caller:
    chain = [pid, *lifecycle.ancestors(pid)]
    own = _variables(pid)
    if own is None:
        return Caller()
    names = own.union(*(_variables(each) or () for each in chain[1:]))
    tools = [(each, tool) for each in chain if (tool := seen.vendor(each))]
    if names & facts.CODEX_OR_COPILOT.keys() or any(tool != CLAUDE for _, tool in tools):
        return Caller(codex_or_copilot=True)
    if tools:
        began = seat.started(tools[0][0])
        return Caller(process=(tools[0][0], began)) if began is not None else Caller()
    if names.intersection(tracker.AGENTS) or chain[-1] != FIRST:
        return Caller()
    return Caller(person=_leader_at_a_terminal(pid) in chain)


def _variables(pid: int) -> set[str] | None:
    try:
        return {os.fsdecode(each.partition(b"=")[0]) for each in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0") if each}
    except OSError:
        return None


def _leader_at_a_terminal(pid: int) -> int | None:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()
        return int(fields[3]) if int(fields[4]) else None
    except (OSError, ValueError, IndexError):
        return None


def is_cockpit(pid: int) -> bool:
    try:
        stdin = os.readlink(f"/proc/{pid}/fd/0")
    except OSError:
        return False
    return stdin.startswith(TERMINALS) and _command(_typed(pid)) in COCKPITS


def _typed(pid: int) -> list[str]:
    try:
        return [os.fsdecode(word) for word in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]]
    except OSError:
        return []


def _command(words: list[str]) -> list[str] | None:
    if words and Path(words[0]).name.startswith("python"):
        at = 1
        while at < len(words) and words[at].startswith("-") and words[at] != "-m":
            at += 2 if words[at] in WITH_A_VALUE else 1
        words = words[at:]
        if words[:2] == ["-m", MODULE]:
            return words[2:]
    return words[1:] if words and Path(words[0]).name in NAMES else None


def _at_a_terminal(above: list[int]) -> bool:
    if sys.stdin is not None and sys.stdin.isatty():
        return True
    try:
        os.close(os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY))
    except OSError:
        return False
    return os.getsid(0) in (os.getpid(), *above)


def _above() -> list[int]:
    return lifecycle.ancestors(os.getpid())
