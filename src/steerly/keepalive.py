import sys
import time
from dataclasses import dataclass, field

from steerly import claude, delivery, facts, needs, state, status
from steerly.session import Group, Session, SourceError

TEXT = "[steerly keepalive] reply with one word: ok"
DUE_SECONDS = 40 * 60
COLD_SECONDS = 55 * 60
NOT_IN_CODEX_OR_COPILOT = "steer-it keepalive types into Claude Code panes: it does not run in a Codex or Copilot session."
NONE_NEEDED = "no running Claude Code session is marked as needed. Mark each session that has work after the reset: steer-it state set --after-reset needed --session ID"


@dataclass
class Plan:
    due: list[Session] = field(default_factory=list)
    cold: list[str] = field(default_factory=list)
    later: list[str] = field(default_factory=list)
    close: list[str] = field(default_factory=list)


def run(dry_run: bool = False) -> int:
    try:
        if facts._codex_or_copilot():
            raise SourceError(NOT_IN_CODEX_OR_COPILOT)
        found = plan(claude.read(), state.reported(), status.prompted(), time.time())
    except (SourceError, OSError) as error:
        print(f"steer-it: {error}", file=sys.stderr)
        return 1
    if dry_run:
        print(_report(found, f"due for a ping: {_names(found.due)}"))
        return 0
    sent, failed = _send(found.due)
    print(_report(found, f"pinged: {_names(sent)}"))
    for problem in failed:
        print(f"steer-it: {problem}", file=sys.stderr)
    return 1 if failed else 0


def plan(sessions: list[Session], told: dict[tuple[str, str], dict], prompts: dict[tuple[str, str], float], now: float) -> Plan:
    marked = [(session, told.get(("claude", session.id), {}).get("after_reset")) for session in sessions if session.id and session.group is not Group.STOPPED]
    found = Plan(close=[_name(session) for session, mark in marked if mark == "close"])
    needed = [session for session, mark in marked if mark == "needed"]
    if not needed:
        raise SourceError(NONE_NEEDED)
    for session in needed:
        _place(found, session, _last(session, prompts, now), now)
    return found


def _last(session: Session, prompts: dict[tuple[str, str], float], now: float) -> float | None:
    times = (prompts.get(("claude", session.id)), session.since)
    return max((moment for moment in times if moment is not None and 0 < moment <= now), default=None)


def _place(found: Plan, session: Session, last: float | None, now: float) -> None:
    name = _name(session)
    if session.group is not Group.IDLE:
        found.later.append(f"{name} ({'working' if session.group is Group.WORKING else 'waits for you'})")
    elif last is None:
        found.later.append(f"{name} (no prompt time)")
    elif now - last > COLD_SECONDS:
        found.cold.append(f"{name} (last prompt {needs.age(last, now)} ago)")
    elif now - last >= DUE_SECONDS:
        found.due.append(session)
    else:
        found.later.append(f"{name} (last prompt {needs.age(last, now)} ago)")


def _send(due: list[Session]) -> tuple[list[Session], list[str]]:
    sent, failed = [], []
    for session in due:
        try:
            delivery.deliver(session.name, TEXT, session.id)
            sent.append(session)
        except delivery.Refused as error:
            failed.append(f"no ping sent to {_name(session)}: {error}")
        except delivery.Unclear as error:
            failed.append(f"ping to {_name(session)} unclear: {error}")
    return sent, failed


def _report(found: Plan, head: str) -> str:
    groups = (("past 55 minutes, the cache is likely cold", found.cold), ("not due", found.later), ("marked to close", found.close))
    return "\n".join([head, *(f"{title}: {', '.join(names)}" for title, names in groups if names)])


def _names(sessions: list[Session]) -> str:
    return ", ".join(_name(session) for session in sessions) or "none"


def _name(session: Session) -> str:
    shown = needs.visible(session.name)
    return shown if any(letter.isprintable() and not letter.isspace() for letter in shown) else session.id
