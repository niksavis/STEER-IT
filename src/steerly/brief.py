import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from steerly import facts, seen, start_steps, status
from steerly.session import SourceError

LIMIT = 20_000
NOTE_MAX = 1_500
HANDOVER_MAX = 8_000
HANDOVER = "[handover"
OWNER = "[owner"
EXEMPT_DAILY = 3
NO_SESSIONS = "no session has written its state yet"
GOAL = re.compile(r"\[goal (?P<day>\d{4}-\d{2}-\d{2}) (?P<repo>[A-Za-z0-9][A-Za-z0-9._-]*)(?: replaces (?P<replaces>\S+))?\]")
EXEMPT = re.compile(
    r"\[exempt (?P<day>\d{4}-\d{2}-\d{2}) (?P<repo>[A-Za-z0-9][A-Za-z0-9._-]*) "
    r"(?P<purpose>repair|stop) (?P<record>[A-Za-z0-9][A-Za-z0-9._-]*)\]"
)
RECORD = re.compile(r"[a-z][a-z0-9]*-[a-z0-9]+(?:\.[0-9]+)*")
NOT_IN_CODEX_OR_COPILOT = "A brief is private: steer-it brief does not run in a Codex or Copilot session."


def show(record: str, ledger: str | None) -> int:
    try:
        if any(variable in os.environ for variable in facts.CODEX_OR_COPILOT):
            raise SourceError(NOT_IN_CODEX_OR_COPILOT)
        if not RECORD.fullmatch(record):
            raise SourceError(f"the record id {record!r} is not PREFIX-ID. Run: steer-it brief dev-j6oqo --ledger WORKSPACE")
        moment = seen.now()
        shown = _shown(record, Path(ledger) if ledger else Path.cwd())
        notes = _notes(shown)
        sessions, problems = status.lines()
    except (SourceError, OSError) as error:
        print(f"steer-it: {error}", file=sys.stderr)
        return 1
    day = datetime.now(UTC).date().isoformat()
    print(render(record, notes, sessions.splitlines(), goals(notes, day), exempt(notes, day)))
    for problem in problems:
        print(f"steer-it: {problem}", file=sys.stderr)
    fields = shown.get("fields")
    start_steps.mark(record, fields.get("title") if isinstance(fields, dict) else None, moment)
    return 0


def _shown(record: str, ledger: Path) -> dict:
    try:
        done = subprocess.run(["basicly", "tracker", "show", record], capture_output=True, text=True, cwd=ledger, stdin=subprocess.DEVNULL, timeout=60)
    except FileNotFoundError:
        raise SourceError("basicly is not on PATH. Install basicly, then run steer-it brief again") from None
    except subprocess.TimeoutExpired:
        raise SourceError("basicly tracker show gave no answer in 60 seconds. Run it again") from None
    text = done.stdout
    if done.returncode != 0 or "{" not in text:
        said = (done.stderr or text).strip().splitlines()
        raise SourceError(f"the tracker did not show {record}: {said[-1] if said else f'exit {done.returncode}'}. Name the folder of its ledger with --ledger")
    try:
        shown = json.loads(text[text.index("{") : text.rindex("}") + 1])
    except ValueError:
        raise SourceError(f"the tracker answer for {record} is not JSON. Run: basicly tracker show {record}") from None
    return shown if isinstance(shown, dict) else {}


def _notes(shown: dict) -> list[dict]:
    found = shown.get("comment_log", [])
    return [note for note in found if isinstance(note, dict)]


def goals(notes: list[dict], day: str) -> list[str]:
    return [f"- {repo}: {fields.get('Goal', '')} | proof: {fields.get('Proof', '')} | state: set" for repo, fields in today(notes, day).items()]


def today(notes: list[dict], day: str) -> dict[str, dict[str, str]]:
    current: dict[str, dict[str, str]] = {}
    for note in notes:
        lines = str(note.get("text", "")).split("\n")
        head = GOAL.fullmatch(lines[0])
        if head is None or head["day"] != day:
            continue
        fields: dict[str, str] = {}
        for line in lines[1:]:
            key, _, value = line.partition(": ")
            fields.setdefault(key, value)
        current[head["repo"]] = fields
    return current


def exempt(notes: list[dict], day: str) -> list[str]:
    found = [(str(note.get("id", "")), EXEMPT.match(str(note.get("text", "")))) for note in notes]
    return [f"- {head['repo']}: {head['purpose']} for {head['record']} ({event})" for event, head in found if head and head["day"] == day]


def _cut(text: str, room: int) -> str:
    flat = text.strip()
    return flat if len(flat) <= room else flat[: room - 3] + "..."


def _row(note: dict) -> str:
    return f"- {str(note.get('at', ''))[:16]} {_cut(str(note.get('text', '')), NOTE_MAX)}"


def _size(lines: list[str]) -> int:
    return len("\n".join(lines).encode("utf-8"))


def render(record: str, notes: list[dict], sessions: list[str], goal_lines: list[str], exempt_lines: list[str], limit: int = LIMIT) -> str:
    marks = [number for number, note in enumerate(notes) if str(note.get("text", "")).startswith(HANDOVER)]
    start = marks[-1] if marks else None
    later = notes[start + 1 :] if start is not None else list(notes)
    owner = [note for note in later if str(note.get("text", "")).startswith(OWNER)]
    head = [
        f"record: {record}",
        "",
        "handover:",
        _cut(str(notes[start].get("text", "")), HANDOVER_MAX) if start is not None else "none found",
        "",
        f"goals of today ({len(goal_lines)}):",
        *goal_lines,
        "",
        f"exempt uses of today ({len(exempt_lines)} of {EXEMPT_DAILY}):",
        *exempt_lines,
        "",
        f"owner items ({len(owner)}):",
        *(_row(note) for note in owner),
        "",
        "sessions:",
        *(sessions or [NO_SESSIONS]),
        "",
    ]
    rows = [_row(note) for note in later if not str(note.get("text", "")).startswith(OWNER)]
    total = len(rows)
    left = f"{total} older note(s) left out; read them with: tracker show {record}"
    while rows and _size([*head, f"later notes ({len(rows)} of {total}):", *rows, left]) > limit:
        rows.pop(0)
    tail = [f"{total - len(rows)} older note(s) left out; read them with: tracker show {record}"]
    return "\n".join([*head, f"later notes ({len(rows)} of {total}):", *rows, *(tail if len(rows) < total else [])])
