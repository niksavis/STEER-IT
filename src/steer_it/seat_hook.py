import json
import os
import re
import sys

from steer_it import seat
from steer_it.session import SourceError

INPUT_MAX = 1_000_000
BLOCK = 2
ROLE = "overseer"
GATED = frozenset({"SessionStart", "PreToolUse"})
MARK = re.compile(r'"agent_type"\s*:\s*"overseer"')
CHECK = "The person or the Orchestrator runs: steer overseer check"
TAKEN = "If this session was stopped or released, end it."
ENDED = "End this session. The Orchestrator starts a new Overseer."
UNREAD = f"Overseer refused: the hook input of an overseer call is too large or not JSON, so the seat check cannot run. {CHECK}"
SUBAGENT = f"Overseer refused: the overseer agent runs only as the main session. The person or the Orchestrator starts it from the workspace root with: {seat.START}. {CHECK}"
NO_SESSION = f"Overseer refused: the hook event names no session id. {CHECK}"
CRASHED = "Overseer refused: the seat check failed ({name}). " + CHECK


def run() -> int:
    raw = sys.stdin.read(INPUT_MAX + 1)
    if gated(raw):
        sys.excepthook = fail_closed
    code, text = answer(raw)
    if text:
        print(text, file=sys.stderr if code else sys.stdout)
    return code


def answer(raw: str) -> tuple[int, str]:
    if len(raw) > INPUT_MAX:
        return unread(raw)
    try:
        event = json.loads(raw)
    except ValueError:
        return unread(raw)
    if not isinstance(event, dict):
        return unread(raw)
    try:
        refused = decide(event)
    except seat.Ended as error:
        refused = f"Overseer refused: {error}. {ENDED}"
    except seat.Taken as error:
        refused = f"Overseer refused: {error}. {TAKEN} {CHECK}"
    except SourceError as error:
        refused = f"Overseer refused: {str(error).rstrip('.')}. {CHECK}"
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        refused = CRASHED.format(name=type(error).__name__) if event.get("agent_type") == ROLE else None
    if refused is None:
        return 0, ""
    if event.get("hook_event_name") == "SessionStart":
        return 0, refused
    return BLOCK, refused


def decide(event: dict) -> str | None:
    if event.get("agent_type") != ROLE or event.get("hook_event_name") not in GATED:
        return None
    if event.get("agent_id"):
        return SUBAGENT
    session = event.get("session_id")
    if not isinstance(session, str) or not session:
        return NO_SESSION
    session = seat._session(session)
    now = seat._now()
    held = seat.read()
    process = seat.claude_process(os.getppid())
    if held.get("session") == session and held.get("lease_until"):
        seat._renew(session, now, found=process)
    else:
        seat._claim(session, now, process)
    return None


def unread(raw: str) -> tuple[int, str]:
    return (BLOCK, UNREAD) if gated(raw) else (0, "")


def gated(raw: str) -> bool:
    return MARK.search(raw[:INPUT_MAX]) is not None


def fail_closed(_kind: type[BaseException], error: BaseException, _trace: object) -> None:
    print(CRASHED.format(name=type(error).__name__), file=sys.stderr, flush=True)
    os._exit(BLOCK)
