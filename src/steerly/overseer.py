import sys
import time
from datetime import UTC, datetime

from steerly import facts, needs, privacy, seat
from steerly.session import Group, SourceError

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
    except (SourceError, OSError) as error:
        print(f"steerly: {error}", file=sys.stderr)
        return 1
    shown, _ = privacy.hide(sessions)
    text, found = report(stale, list(zip(sessions, shown)), limit, time.time())
    if stopped:
        print(stopped)
    print(text)
    for problem in problems:
        print(f"steerly: {problem}", file=sys.stderr)
    return 1 if found or stopped else 0


def report(stale: int, pairs: list, limit: int, now: float) -> tuple[str, bool]:
    waiting = sorted(
        ((session, shown) for session, shown in pairs if session.group is Group.WAITING and session.since is not None and now - session.since >= limit * 60),
        key=lambda pair: pair[0].since,
    )
    lines = [seat.line(), f"stale facts: {stale}" + ("; run: steerly facts stale" if stale else "")]
    lines.append(f"sessions waiting {needs.age(now - limit * 60, now)} or longer: {len(waiting)}")
    for session, shown in waiting:
        since = datetime.fromtimestamp(session.since, UTC).isoformat(timespec="seconds")
        lines.append(f"waits {needs.age(session.since, now)}: {shown.tool} {needs.visible(shown.name) or '?'} (vendor needs-you since {since})")
    return "\n".join(lines), bool(stale or waiting)
