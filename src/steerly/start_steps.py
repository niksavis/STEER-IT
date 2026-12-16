import os
import sys
from datetime import UTC, datetime

from steerly import claude, facts, seen
from steerly.session import SourceError, state_folder

GATED = frozenset({"decide", "void", "send", "report", "start", "up"})
RECORD_PREFIX = "orchestration-record:"
FOLDER = "briefed"
VARIABLE = "CLAUDE_CODE_SESSION_ID"
RECORD = "RECORD"
WHICH = f", where {RECORD} is the one whose title starts with {RECORD_PREFIX!r}"
REMINDER = "Start steps not done in this Orchestrator session: run steerly brief {record} before you answer the person or order anything{which}. steerly {gated} refuse until it ran."


def refusal(command: str) -> str | None:
    session = os.environ.get(VARIABLE, "")
    if command not in GATED or not session or facts._codex_or_copilot():
        return None
    record, entry = seen.read(seen.path("", "claude", session)), {}
    try:
        entry = next((found for found in claude._entries() if found.get("sessionId") == session), {})
    except (SourceError, OSError) as error:
        if not seen.reserved(record.get("name"), seen.ORCHESTRATOR):
            print(f"steerly: could not check if this is the Orchestrator session: {error}", file=sys.stderr)
    if not any(seen.reserved(found.get("name"), seen.ORCHESTRATOR) for found in (record, entry)):
        return None
    brief = _brief(session)
    began, source = _start(record, entry)
    if _ran(brief, began):
        return None
    named, which = _record(brief)
    why = f"a {source} at {began.isoformat(timespec='seconds')} came after the last brief" if _when(brief.get("at")) and began else "this Orchestrator session has not read its orchestration record"
    return f"steerly {command} refuses: {why}. Run first: steerly brief {named}{which}"


def reminder(event: dict) -> str | None:
    session = event.get("session_id")
    if event.get("hook_event_name") != "UserPromptSubmit" or not isinstance(session, str) or not session:
        return None
    record, brief = seen.read(seen.path("", "claude", session)), _brief(session)
    if not seen.reserved(record.get("name"), seen.ORCHESTRATOR) or _ran(brief, _start(record, {})[0]):
        return None
    named, which = _record(brief)
    return REMINDER.format(record=named, which=which, gated=", ".join(sorted(GATED)))


def mark(record: str, title: object, moment: datetime) -> None:
    session = os.environ.get(VARIABLE, "")
    if not session or not isinstance(title, str) or not title.startswith(RECORD_PREFIX):
        return
    try:
        seen._replace(_place(session), {"v": seen.FORMAT, "id": session, "record": record, "at": moment.isoformat()})
    except OSError as error:
        print(f"steerly: this brief is not noted, so steerly decide and steerly send still ask for it: {error}", file=sys.stderr)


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
        starts.append((said, seen.clean(source, seen.SOURCE_MAX) if isinstance(source, str) and source else "session start"))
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
