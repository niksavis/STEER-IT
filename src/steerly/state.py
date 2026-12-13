import json
import os
import re
import sys
import time
from pathlib import Path

from steerly import facts
from steerly.session import SourceError, private, state_folder

STATES = ("working", "needs-you", "idle")
LONGEST = 200
OWN = (
    ("CODEX_THREAD_ID", "codex", facts.FROM_CODEX),
    ("COPILOT_AGENT_SESSION_ID", "copilot", facts.FROM_COPILOT),
    ("CLAUDE_CODE_SESSION_ID", "claude", ""),
)
IDENTITY = re.compile(r"[A-Za-z0-9._-]{1,80}")
STORES = {"": "claude", facts.FROM_CODEX: "codex", facts.FROM_COPILOT: "copilot"}


def folder(store: str) -> Path:
    return state_folder() / store / "states" if store else state_folder() / "states"


def save(state: str, item: str, now: str, next: str, waiting: str, session: str | None) -> int:
    try:
        print(_save(state, {"item": item, "now": now, "next": next, "waiting": waiting}, session, int(time.time())))
    except (SourceError, OSError) as error:
        print(f"steerly: {error}", file=sys.stderr)
        return 1
    return 0


def _save(state: str, texts: dict[str, str], session: str | None, moment: int) -> str:
    variable, tool, store = next(((v, t, s) for v, t, s in OWN if os.environ.get(v)), ("", "claude", ""))
    identity = session or os.environ.get(variable, "")
    if not identity:
        raise SourceError("no session id: run this inside a Claude Code, Codex or Copilot session, or give --session ID")
    if not IDENTITY.fullmatch(identity):
        raise SourceError(f"the session id {identity!r} needs 1 to 80 letters, digits, dots, dashes or underscores")
    if state not in STATES:
        raise SourceError(f"the state {state!r} is not one of {', '.join(STATES)}")
    for field, text in texts.items():
        if len(text) > LONGEST or "\n" in text or "\r" in text:
            raise SourceError(f"--{field} needs one line of at most {LONGEST} characters")
    record = {"tool": tool, "id": identity, "state": state, **texts, "at": moment}
    place = folder(store)
    place.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = place / f"{tool}-{identity}.json"
    partial = target.with_suffix(".part")
    with open(partial, "w", encoding="utf-8", opener=private) as file:
        json.dump(record, file)
    os.replace(partial, target)
    return f"Saved: {tool} {identity} {state}"


def reported() -> dict[tuple[str, str], dict]:
    found = {}
    for store, tool in STORES.items():
        for path in sorted(folder(store).glob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(record, dict) and record.get("tool") == tool and record.get("state") in STATES and isinstance(record.get("id"), str):
                found[(tool, record["id"])] = record
    return found
