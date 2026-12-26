import os

from steer_it import caller, claude, facts, lifecycle, seen


def add(source: str, text: str, not_private: bool, kind: str = facts.KINDS[0]) -> int:
    return facts.add(source, text, not_private, kind, writer())


def remove(identity: str) -> int:
    return facts.remove(identity, writer())


def restore(identity: str) -> int:
    return facts.restore(identity, writer())


def keep(identity: str, until: str) -> int:
    return facts.keep(identity, until, writer())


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
