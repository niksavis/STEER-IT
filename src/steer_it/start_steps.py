import os
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from steer_it import claude, facts, overload, role_holder, seat, seen
from steer_it.session import SourceError, own_program, state_folder

GATED = frozenset({"decide", "void", "send", "report", "start", "up"})
RECORD_PREFIX = "orchestration-record:"
FOLDER = "briefed"
VARIABLE = "CLAUDE_CODE_SESSION_ID"
REMINDER_SECONDS = 2
RECORD = "RECORD"
WHICH = f", where {RECORD} is the one whose title starts with {RECORD_PREFIX!r}"
FIRST = ". Run first: "
REMINDER = "Start steps not done in this Orchestrator session: run {program} brief {record} before you answer the person or order anything{which}. {program} {gated} refuse until it ran."


def refusal(command: str) -> str | None:
    session = os.environ.get(VARIABLE, "")
    if command not in GATED or not session or facts._codex_or_copilot():
        return None
    record, entry, error = _session(session)
    if not _orchestrator(session, record, entry):
        if error:
            print(f"steer: could not check if this is the Orchestrator session: {error}", file=sys.stderr)
        return None
    brief = _brief(session)
    began, source = _start(record, entry)
    if _ran(brief, began):
        return None
    named, which = _record(brief)
    why = f"a {source} at {began.isoformat(timespec='seconds')} came after the last brief" if _when(brief.get("at")) and began else "this Orchestrator session has not read its orchestration record"
    program = own_program()
    return f"{program} {command} refuses: {why}{FIRST}{program} brief {named}{which}"


def at_prompt(event: dict) -> Iterator[str]:
    session = event.get("session_id")
    if event.get("hook_event_name") != "UserPromptSubmit" or not isinstance(session, str) or not session:
        return
    if facts._codex_or_copilot():
        return
    record, entry, _ = _session(session, REMINDER_SECONDS)
    if not _orchestrator(session, record, entry):
        return
    brief = _brief(session)
    if not _ran(brief, _start(record, entry)[0]):
        named, which = _record(brief)
        yield REMINDER.format(program=own_program(), record=named, which=which, gated=", ".join(sorted(GATED)))
    where = event.get("cwd")
    if said := overload.at_prompt(session, Path(where if isinstance(where, str) and where else ".")):
        yield said


def mark(record: str, title: object, moment: datetime) -> None:
    session = os.environ.get(VARIABLE, "")
    if not session or not isinstance(title, str) or not title.startswith(RECORD_PREFIX):
        return
    try:
        seen._replace(_place(session), {"v": seen.FORMAT, "id": session, "record": record, "at": moment.isoformat()})
    except OSError as error:
        print(f"steer: this brief is not noted, so steer decide and steer send still ask for it: {error}", file=sys.stderr)


def _session(session: str, timeout: float = claude.TIMEOUT_SECONDS) -> tuple[dict, dict, Exception | None]:
    record = seen.read(seen.path("", "claude", session))
    try:
        found = [entry for entry in claude._entries(timeout) if entry.get("sessionId") == session]
    except (SourceError, OSError) as error:
        return record, {}, error
    return record, next((entry for entry in found if seen.reserved(entry.get("name"), seen.ORCHESTRATOR)), found[0] if found else {}), None


def _orchestrator(session: str, record: dict, entry: dict) -> bool:
    given = entry.get("name")
    return seen.reserved(given if isinstance(given, str) and given.strip() else record.get("name"), seen.ORCHESTRATOR) or _proven(session, entry)


def _proven(session: str, entry: dict) -> bool:
    pid = entry.get("pid")
    began = seat.started(pid) if type(pid) is int else None
    return role_holder.known() == session or (began is not None and role_holder.leads((pid, began), [entry]))


def _place(session: str):
    return state_folder() / FOLDER / seen.path("", "claude", session).name


def _brief(session: str) -> dict:
    return seen.read(_place(session))


def _record(brief: dict) -> tuple[str, str]:
    found = brief.get("record")
    return (seen.clean(found, seen.NAME_MAX), "") if isinstance(found, str) and found else (RECORD, WHICH)


def _ran(brief: dict, began: datetime | None) -> bool:
    ran = _when(brief.get("at"))
    return ran is not None and (began is None or ran >= began)


def _start(record: dict, entry: dict) -> tuple[datetime | None, str]:
    starts = []
    if said := _when(record.get("restarted_at")) or _when(record.get("started_at")):
        source = record.get("started_by")
        starts.append((said.replace(microsecond=999_999), seen.clean(source, seen.SOURCE_MAX) if isinstance(source, str) and source else "session start"))
    try:
        starts.append((datetime.fromtimestamp(entry["startedAt"] / 1000, UTC), "session start"))
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        pass
    return max(starts, key=lambda start: start[0], default=(None, ""))


def _when(value: object) -> datetime | None:
    try:
        found = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return found if found is not None and found.tzinfo is not None else None
