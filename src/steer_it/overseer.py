import sys
import time
from datetime import UTC, datetime

from steer_it import facts, needs, privacy, seat, state
from steer_it.session import Group, Session, SourceError, is_trial

LIMIT_MINUTES = 60
NOT_IN_CODEX_OR_COPILOT = "The overseer check is private: it does not run in a Codex or Copilot session."


def check(limit: int = LIMIT_MINUTES) -> int:
    try:
        if facts._codex_or_copilot():
            raise SourceError(NOT_IN_CODEX_OR_COPILOT)
        if limit < 1:
            raise SourceError("--limit needs at least 1 minute")
        stopped = seat.enforce()
        stale = len(facts._facts(facts._readable(), stale=True))
        sessions, problems = needs.collect(needs.TOOLS, every=True)
        told = state.reported()
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    shown, _ = privacy.hide(sessions)
    text, found = report(stale, list(zip(sessions, shown)), limit, time.time(), told)
    if stopped:
        print(stopped)
    print(text)
    for problem in problems:
        print(f"steer: {problem}", file=sys.stderr)
    return 1 if found or stopped else 0


def report(stale: int, pairs: list, limit: int, now: float, told: dict[tuple[str, str], dict] | None = None) -> tuple[str, bool]:
    waits = [(*_wait(session, told or {}, now), shown) for session, shown in pairs if not is_trial(session)]
    waiting = sorted(((since, why, shown) for since, why, shown in waits if since is not None and now - since >= limit * 60), key=lambda wait: wait[0])
    lines = [seat.line(), f"stale facts: {stale}" + ("; run: steer facts stale" if stale else "")]
    lines.append(f"sessions waiting {needs.age(now - limit * 60, now)} or longer: {len(waiting)}")
    for since, why, shown in waiting:
        moment = datetime.fromtimestamp(since, UTC).isoformat(timespec="seconds")
        lines.append(f"waits {needs.age(since, now)}: {shown.tool} {needs.visible(shown.name) or '?'} ({why} {moment})")
    return "\n".join(lines), bool(stale or waiting)


def _wait(session: Session, told: dict[tuple[str, str], dict], now: float) -> tuple[float | None, str]:
    if session.group is Group.WAITING:
        return session.since, "vendor needs-you since"
    return needs.asked_at(session, told, now) if session.group is Group.IDLE else None, "saved a question at"
