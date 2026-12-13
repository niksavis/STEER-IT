import sys
import time

from steerly import needs, privacy, seat, state
from steerly.session import Group, Session

MEANS = {Group.WAITING: "needs-you", Group.WORKING: "working", Group.IDLE: "idle", Group.STOPPED: "stopped"}
EITHER = "working or needs-you"
TEXTS = ("item", "now", "next", "waiting")
NUDGE_AFTER = 60 * 60
STILL = (Group.WAITING, Group.STOPPED)


def run() -> int:
    text, problems = lines()
    print(text)
    for problem in problems:
        print(f"steerly: {problem}", file=sys.stderr)
    return 1 if len(problems) == len(needs.TOOLS) else 0


def lines() -> tuple[str, list[str]]:
    sessions, problems = needs.collect(needs.TOOLS, every=True)
    shown, notes = privacy.hide(sessions)
    pairs = sorted(zip(sessions, shown), key=lambda pair: pair[0].since or 0, reverse=True)
    return "".join([report(pairs, reported(), time.time()), *(f"\n\n{note}" for note in notes), f"\n{seat.line()}"]), problems


def reported() -> dict[tuple[str, str], dict]:
    return state.reported()


def report(pairs: list[tuple[Session, Session]], states: dict[tuple[str, str], dict], now: float) -> str:
    lines, seen = [], set()
    for session, shown in pairs:
        key = (session.tool, session.id)
        seen.add(key)
        vendor = EITHER if session.group is Group.UNKNOWN else MEANS[session.group]
        head = f"{shown.tool} {needs.visible(shown.name) or '?'}: vendor {vendor}"
        record = states.get(key)
        quiet = _quiet(session, record, now)
        if record is None:
            lines.append(f"{head}; reported nothing{quiet}")
            continue
        told = _told(record, now, texts=not (session.id and not shown.id))
        differs = record["state"] not in vendor.split(" or ")
        lines.append(f"{head}; {told}" + ("; differs, the vendor state wins" if differs else "") + quiet)
    alone = [record for key, record in states.items() if key not in seen]
    if alone:
        lines += ["", "Reported by sessions that steerly does not see running:"]
        lines += [f"{record['tool']} {record['id']}: {_told(record, now, texts=record['tool'] == 'claude')}" for record in alone]
    return "\n".join(lines) or "No session runs and none reported a state."


def _quiet(session: Session, record: dict | None, now: float) -> str:
    said = record.get("at") if record and isinstance(record.get("at"), int | float) else None
    changes = [moment for moment in (session.since, said) if moment is not None]
    vendor = f"; vendor state since {needs.age(session.since, now)}" if session.since is not None else ""
    if not changes or session.group in STILL or now - max(changes) < NUDGE_AFTER:
        return vendor
    return f"{vendor}; nudge, quiet {needs.age(max(changes), now)}"


def _told(record: dict, now: float, texts: bool) -> str:
    said = [f"{name} {needs.visible(str(record.get(name, '')))}" for name in TEXTS if texts and record.get(name)]
    age = needs.age(record.get("at") if isinstance(record.get("at"), int | float) else None, now)
    return f"reported {record['state']} {age} ago" + (f" ({'; '.join(said)})" if said else "")
