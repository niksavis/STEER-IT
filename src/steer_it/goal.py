import json
import re
import subprocess
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from steer_it import brief, order, report
from steer_it.session import SourceError, ledger_write
from steer_it.start_steps import RECORD_PREFIX

DAILY = 3
DEFERRED_SECONDS = 10
ACTIVE = ("open", "in_progress")
UNCLOSED = ("open", "in_progress", "blocked", "deferred")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
RECORD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
SET_GOAL = "steer goal set --repo {repo} --goal TEXT --proof COMMAND"
NO_GOAL = (
    "{command} refuses {repo}: it has no goal of today. The owner confirms a goal first: "
    + SET_GOAL
    + ". Only the repair of a red CI run or a stop order passes without one: add "
    "--purpose repair|stop --purpose-record ID, at most {daily} times a day"
)
NO_REPO = "{command} refuses: name the project with --repo NAME; it must have a goal of today (" + SET_GOAL.format(repo="NAME") + ")"


class Ledger:
    def __init__(self, root: Path) -> None:
        self.root = root

    def active(self) -> list[dict]:
        return self._listed(ACTIVE)

    def unclosed(self) -> list[dict]:
        return self._listed(UNCLOSED)

    def _listed(self, states: Sequence[str]) -> list[dict]:
        argv = ["basicly", "tracker", "list", "--summary"]
        for state in states:
            argv += ["--status", state]
        found = _json(self._run(argv)).get("records", [])
        return [entry for entry in found if isinstance(entry, dict)] if isinstance(found, list) else []

    def deferred(self) -> list[dict]:
        found = _json(self._run(["basicly", "tracker", "list", "--status", "deferred"], DEFERRED_SECONDS)).get("records", [])
        return [entry for entry in found if isinstance(entry, dict)] if isinstance(found, list) else []

    def held(self) -> list[dict]:
        found = _json(self._run(["basicly", "tracker", "list", "--json", "--all-projects"])).get("records", [])
        return [entry for entry in found if isinstance(entry, dict)] if isinstance(found, list) else []

    def show(self, name: str) -> dict:
        return order._show(self.root, name)

    def comment(self, name: str, text: str) -> None:
        ledger_write(self.root)
        self._run(["basicly", "tracker", "write", "--", "comments", "add", name, text])

    def _run(self, argv: list[str], seconds: float = 60) -> str:
        try:
            done = subprocess.run(argv, capture_output=True, text=True, cwd=self.root, stdin=subprocess.DEVNULL, timeout=seconds)
        except (FileNotFoundError, subprocess.TimeoutExpired) as error:
            raise SourceError(f"the tracker gave no answer: {error}") from None
        if done.returncode != 0:
            said = (done.stderr or done.stdout).strip().splitlines()
            raise SourceError(f"the tracker refused: {said[-1] if said else f'exit {done.returncode}'}")
        return done.stdout


type Open = Callable[[Path], Ledger]
type Scan = Callable[[str], str | None]


def check(workspace: Path, repo: str, purpose: str | None, purpose_record: str, ledger: Open = Ledger, scan: Scan | None = None, day: str | None = None) -> str:
    return _gate(workspace, repo, purpose, purpose_record, None, ledger, scan, day)


def spend(workspace: Path, repo: str, purpose: str | None, purpose_record: str, refusal: str, ledger: Open = Ledger, scan: Scan | None = None, day: str | None = None) -> str:
    return _gate(workspace, repo, purpose, purpose_record, refusal, ledger, scan, day)


def orchestration_records(tracker: Ledger) -> list[str]:
    return [str(entry.get("record")) for entry in tracker.active() if _title(entry).startswith(RECORD_PREFIX)]


def find(tracker: Ledger) -> str:
    matches = orchestration_records(tracker)
    if len(matches) != 1:
        listed = f": {', '.join(matches)}" if matches else ""
        raise SourceError(f"found {len(matches)} active records whose title starts with {RECORD_PREFIX!r}{listed}; exactly one must match")
    return matches[0]


def goal_repos(notes: Sequence[dict], day: str) -> set[str]:
    return {head["repo"] for head in (_head(note, brief.GOAL) for note in notes) if head is not None and head["day"] == day}


def used(notes: Sequence[dict], day: str) -> list[tuple[str, re.Match[str]]]:
    found = [(str(note.get("id", "")), _head(note, brief.EXEMPT)) for note in notes]
    return [(event, head) for event, head in found if head is not None and head["day"] == day]


def project_root(workspace: Path, name: str) -> Path:
    return workspace if name == workspace.name else workspace / name


def check_repo(workspace: Path, name: str, usage: str = f"{order.COMMAND} --repo NAME") -> str:
    if not NAME.fullmatch(name):
        raise SourceError(f"--repo {name!r} is not a project name; run: {usage}")
    if not (project_root(workspace, name) / ".git").exists():
        raise SourceError(f"--repo {name}: it is not a git repository of the workspace")
    return name


def _gate(workspace: Path, repo: str, purpose: str | None, purpose_record: str, refusal: str | None, ledger: Open, scan: Scan | None, day: str | None) -> str:
    command = order.COMMAND
    if not repo:
        raise SourceError(NO_REPO.format(command=command))
    repo = check_repo(workspace, repo)
    tracker = ledger(workspace)
    target = find(tracker)
    notes = notes_of(tracker.show(target))
    day = day or datetime.now(UTC).date().isoformat()
    if refusal is None and repo in goal_repos(notes, day):
        return ""
    refused = refusal or NO_GOAL.format(command=command, repo=repo, daily=DAILY)
    named = purpose_record.strip()
    purpose = _exempt(purpose, named, refused)
    spent = used(notes, day)
    if len(spent) >= DAILY:
        events = ", ".join(event for event, _ in spent)
        raise SourceError(f"{command} refuses a fourth exempt use today: {DAILY} were used ({events}). The owner confirms a goal of today first: {SET_GOAL.format(repo=repo)}")
    if not _open([ledger(project_root(workspace, repo)), tracker], named):
        raise SourceError(f"{command} refuses --purpose-record {named}: it is no open record of {repo} or of the workspace ledger")
    text = "\n".join([f"[exempt {day} {repo} {purpose} {named}]", f"Command: {command}", f"Use: {len(spent) + 1} of {DAILY}"])
    _scan(text, scan or report._scanner(workspace))
    tracker.comment(target, text)
    return text


def _scan(text: str, scan: Scan) -> None:
    for line in text.splitlines() or [text]:
        if (rule := scan(line)) is not None:
            raise SourceError(f"the secret scanner flags this text ({rule}); reword it, then add the lesson")


def _exempt(purpose: str | None, named: str, refusal: str) -> str:
    if purpose is None:
        raise SourceError(refusal)
    if not RECORD_ID.fullmatch(named):
        raise SourceError(f"{order.COMMAND} refuses --purpose {purpose} without --purpose-record: name the open record of the red CI run or the stop order, such as --purpose-record app-12")
    return purpose


def _open(ledgers: Sequence[Ledger], name: str) -> bool:
    for each in ledgers:
        try:
            shown = each.show(name)
        except (SourceError, OSError, ValueError):
            continue
        if shown.get("status") in ACTIVE:
            return True
    return False


def _head(note: dict, pattern: re.Pattern[str]) -> re.Match[str] | None:
    text = note.get("text")
    return pattern.fullmatch(text.split("\n", 1)[0]) if isinstance(text, str) else None


def notes_of(shown: dict) -> list[dict]:
    found = shown.get("comment_log", [])
    return [note for note in found if isinstance(note, dict)] if isinstance(found, list) else []


def title_of(entry: dict) -> str:
    return _title(entry)


def _title(entry: dict) -> str:
    fields = entry.get("fields")
    title = fields.get("title") if isinstance(fields, dict) else None
    return title if isinstance(title, str) else ""


def _json(text: str) -> dict:
    if "{" not in text:
        raise SourceError("the tracker printed no JSON")
    try:
        found = json.loads(text[text.index("{") : text.rindex("}") + 1])
    except ValueError:
        raise SourceError("the tracker printed JSON that STEER-IT cannot read") from None
    return found if isinstance(found, dict) else {}
