import os
import sys

from steer_it import caller, claude, facts, lifecycle, seen
from steer_it.session import SourceError


def add(source: str, text: str, not_private: bool, kind: str = facts.KINDS[0]) -> int:
    return facts.add(source, text, not_private, kind, writer())


def remove(identity: str | None, by: str | None = None) -> int:
    return facts.remove(identity, writer()) if identity is not None else facts.remove_of(by, writer(), _agrees)


def restore(identity: str | None, together: str | None = None) -> int:
    return facts.restore(identity, writer()) if identity is not None else facts.restore_together(together, writer())


def keep(identity: str, until: str) -> int:
    return facts.keep(identity, until, writer())


def _agrees(question: str) -> bool:
    if not caller.find().person:
        raise SourceError("Only a person at a terminal can remove all notes of a writer. Nothing was removed.")
    return _typed(question) in ("y", "yes")


def _typed(question: str) -> str:
    if not all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout)):
        return ""
    try:
        return input(question).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


def writer() -> dict[str, str]:
    asks = caller.find()
    if asks.person:
        return {"who": facts.PERSON}
    if asks.codex_or_copilot:
        own = facts._codex_or_copilot()
        above = (seen.vendor(pid) for pid in lifecycle.ancestors(os.getpid()))
        tool = own[1].strip() if own else next((found for found in above if found and found != facts.CLAUDE), None)
        return {"who": tool} if tool else {}
    listed = claude.of_process(*asks.process) if asks.process else {}
    return {"who": facts.CLAUDE, "session": listed["sessionId"], "name": listed.get("name", "")} if listed.get("sessionId") else {}
