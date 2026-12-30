import sys
import time
from datetime import datetime
from pathlib import Path

from steer_it import deferred, entries, facts, goal_request, needs, overload, privacy, question, role_holder, seat, seen, start_values, state, tracker, visibility
from steer_it.session import EVENTS, Group, Session, state_folder
from steer_it.transcript import newest_records

MEANS = {Group.WAITING: "needs-you", Group.WORKING: "working", Group.IDLE: "idle", Group.STOPPED: "stopped"}
EITHER = "working or needs-you"
TEXTS = ("item", "now", "next", "waiting")
NUDGE_AFTER = 60 * 60
CLOSED_FOR = 24 * 60 * 60
STILL = (Group.WAITING, Group.STOPPED)


def run() -> int:
    text, problems = lines()
    print(text)
    for problem in problems:
        print(f"steer: {problem}", file=sys.stderr)
    return 1 if len(problems) == len(needs.TOOLS) else 0


def lines() -> tuple[str, list[str]]:
    sessions, problems = needs.collect(needs.TOOLS, every=True)
    shown, notes = privacy.hide(sessions)
    pairs = sorted(zip(sessions, shown), key=lambda pair: pair[0].since or 0, reverse=True)
    return "".join([*(f"{line}\n" for line in (*_stopped(), *question.lines(), *goal_request.lines(f"{seen.now():%Y-%m-%d}"))), report(pairs, reported(), time.time(), prompted()), *_unknown(pairs), *_closed(time.time()), *(f"\n\n{note}" for note in notes), *(f"\n\n{wrong}" for wrong in entries.every()[1]), f"\n{seat.line()}", *(f"\n{line}" for line in (*deferred.lines(), overload.line(Path("."))) if line)]), problems


def _stopped() -> list[str]:
    return [] if facts._codex_or_copilot() else visibility.lines(tracker.vaults())


def _closed(now: float) -> list[str]:
    if facts._codex_or_copilot():
        return []
    found = [one for one in newest_records(state_folder() / EVENTS) if one.get("event") == "stop" and one.get("by_session") and isinstance(one.get("time"), int | float) and 0 <= now - one["time"] < CLOSED_FOR]
    rows = [f"\n{needs.visible(str(one.get('tool')))} {needs.visible(str(one.get('name')))}: {needs.age(one['time'], now)} ago by {needs.visible(str(one.get('by')))}, because: {needs.visible(str(one.get('reason')))}" for one in found]
    return ["\n\nClosed by an agent in the last 24 hours:", *rows] if rows else []


def reported() -> dict[tuple[str, str], dict]:
    return state.reported()


def prompted() -> dict[tuple[str, str], float]:
    found = {}
    for store, tool in state.STORES.items():
        for identity, record in seen.sessions(store, tool).items():
            try:
                moment = datetime.fromisoformat(record["request_at"])
            except (KeyError, TypeError, ValueError):
                continue
            if moment.tzinfo is not None:
                found[(tool, identity)] = moment.timestamp()
    return found


def report(pairs: list[tuple[Session, Session]], states: dict[tuple[str, str], dict], now: float, prompts: dict[tuple[str, str], float] | None = None) -> str:
    lines, listed = [], set()
    for session, shown in pairs:
        key = (session.tool, session.id)
        listed.add(key)
        vendor = EITHER if session.group is Group.UNKNOWN else MEANS[session.group]
        head = f"{shown.tool} {needs.visible(shown.name) or '?'}: vendor {vendor}" + _stopped_half_way(shown)
        record = states.get(key)
        quiet = (f"; last prompt {needs.age(prompts[key], now)} ago" if prompts and key in prompts else "") + _quiet(session, record, now) + _came_back(session) + _role(session, shown)
        if record is None:
            lines.append(f"{head}; reported nothing{quiet}")
            continue
        told = _told(record, now, texts=not (session.id and not shown.id))
        differs = record["state"] and record["state"] not in vendor.split(" or ")
        lines.append(f"{head}; {told}" + ("; differs, the vendor state wins" if differs else "") + quiet)
    alone = [record for key, record in states.items() if key not in listed]
    if alone:
        lines += ["", "Reported by sessions that STEER-IT does not see running:"]
        lines += [f"{record['tool']} {record['id']}: {_told(record, now, texts=record['tool'] == 'claude')}" for record in alone]
    return "\n".join(lines) or "No session runs and none reported a state."


def _stopped_half_way(shown: Session) -> str:
    half = shown.group is Group.WAITING and shown.resume_with
    return f"; its restart stopped half way and the conversation is saved, go on in a terminal with: {needs.visible(shown.resume_with)}" if half else ""


def _came_back(session: Session) -> str:
    if session.tool != "claude" or session.pid is None or (found := start_values.compare(session)) is None:
        return ""
    lost, unknown = found
    return (f"; started again without {', '.join(lost)}" if lost else "") + (f"; not known if it still has {', '.join(unknown)}" if unknown else "")


def _role(session: Session, shown: Session) -> str:
    why = role_holder.not_proven(session.id, session.pid) if session.pid is not None and shown.name == session.name else ""
    return f"; {why}" if why else ""


def _unknown(pairs: list[tuple[Session, Session]]) -> list[str]:
    names = [needs.visible(shown.name) or "?" for session, shown in pairs if session.tool == "claude" and session.pid is not None and not start_values.first_known(session)]
    return [f"\n\nFirst start not known, so not all that these sessions lost since then shows: {', '.join(names)}. steer hook --state keeps the values of a start."] if names else []


def _quiet(session: Session, record: dict | None, now: float) -> str:
    said = record.get("at") if record and isinstance(record.get("at"), int | float) else None
    changes = [moment for moment in (session.since, said) if moment is not None]
    vendor = f"; vendor state since {needs.age(session.since, now)}" if session.since is not None else ""
    if not changes or session.group in STILL or now - max(changes) < NUDGE_AFTER:
        return vendor
    return f"{vendor}; nudge, quiet {needs.age(max(changes), now)}"


def _told(record: dict, now: float, texts: bool) -> str:
    said = [f"{name} {needs.visible(str(record.get(name, '')))}" for name in TEXTS if texts and record.get(name)]
    if texts and record.get("refusal"):
        said.insert(0, f"refused: {needs.visible(str(record['refusal']))}")
    if texts and record.get("last"):
        said.append(f"last {'ok' if record.get('last_ok') is not False else 'failed'}: {needs.visible(str(record['last']))}")
    moment = record.get("state_at", record.get("at"))
    age = needs.age(moment if isinstance(moment, int | float) else None, now)
    return (f"reported {record['state']} {age} ago" if record["state"] else "reported no state") + (f" ({'; '.join(said)})" if said else "")
