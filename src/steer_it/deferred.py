import re
from datetime import UTC, date, datetime
from pathlib import Path

from steer_it import facts, goal, needs, resolver
from steer_it.session import SourceError

OPEN = "basicly-tracker update .basicly/ledger {record} --status open"
MARKER = re.compile(r"^\[(reopen|standing)(?:\s([^\]]*))?\]\s*(.*)", re.DOTALL)
REASON_MAX = 80


def lines(start: Path | None = None, today: date | None = None) -> list[str]:
    if facts._codex_or_copilot():
        return []
    try:
        root = resolver.workspace(start or Path.cwd())
    except (resolver.NoWorkspace, FileNotFoundError):
        return []
    except (SourceError, OSError) as error:
        return [f"deferred records: cannot read the workspace ({_short(str(error))})"]
    try:
        return [line(record, today or datetime.now(UTC).date()) for record in goal.Ledger(root).deferred()]
    except (SourceError, OSError, ValueError) as error:
        return [f"deferred records: cannot read the tracker ({_short(str(error))})"]


def line(record: dict, today: date) -> str:
    name = needs.visible(str(record.get("record") or ""))
    comments = record.get("comments")
    found = _marked(comments if isinstance(comments, list) else [])
    if found is None:
        return f"deferred {name}: no reopen trigger"
    kind, head, reason = found[1], _flat(found[2] or ""), _short(found[3])
    if kind == "standing":
        return f"deferred {name}: standing ({reason})"
    if head.startswith("on "):
        return f"deferred {name}: reopen {head}"
    try:
        day = date.fromisoformat(head)
    except ValueError:
        return f"deferred {name}: no reopen trigger (unreadable: [reopen {head}])"
    why = f" ({reason})" if reason else ""
    if day <= today:
        return f"deferred {name}: DUE, reopen {head} has come{why}; run: {OPEN.format(record=name)}"
    return f"deferred {name}: reopen {head}{why}"


def _marked(comments: list) -> re.Match[str] | None:
    return next((found for text in reversed(comments) if isinstance(text, str) and (found := MARKER.match(text.strip()))), None)


def _flat(text: str) -> str:
    return " ".join(needs.visible(text).split())


def _short(text: str) -> str:
    flat = _flat(text)
    return flat if len(flat) <= REASON_MAX else flat[: REASON_MAX - 3].rstrip() + "..."
