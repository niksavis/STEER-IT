import json
import re
import subprocess
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path

from steerly.session import SourceError

COMMAND = "steerly send --order"
PLACEHOLDER = re.compile(r"<[A-Za-z][A-Za-z0-9_ -]*>|\b(?:TODO|TBD|FIXME|XXX)\b")
PROJECTS = Path(".scripts/projects.toml")
PREFIX_FILE = ".basicly-tracker.toml"
CLOSED = "closed"
HEAD_LINES = 6
COMMENT_CHARS = 600

type Show = Callable[[Path, str], dict]


def text(to: str, record: str, goal: str, limits: str, proof: str) -> str:
    given = {"to": to, "record": record, "goal": goal, "limits": limits, "proof": proof}
    require(given)
    no_placeholder(given)
    return "\n".join([f"Order to {to} on {record}.", f"Goal: {goal}", f"Limits: {limits}", f"Expected proof: {proof}"])


def require(fields: Mapping[str, str | None]) -> None:
    missing = [name for name, value in fields.items() if not (value or "").strip()]
    if missing:
        raise SourceError(f"{COMMAND} refuses an incomplete message; give {', '.join(f'--{name}' for name in missing)}")


def no_placeholder(fields: Mapping[str, str | None]) -> None:
    for name, value in fields.items():
        if hit := PLACEHOLDER.search(value or ""):
            raise SourceError(f"{COMMAND} refuses --{name}: it holds the placeholder {hit.group(0)!r}; send only a complete, checked text")


def workspace(start: Path) -> Path:
    for folder in (start, *start.parents):
        if (folder / PROJECTS).is_file():
            return folder
    raise SourceError(f"no workspace above {start}: no folder holds {PROJECTS}")


def ledgers(root: Path) -> dict[str, Path]:
    repos = [root, *(root / path for path in projects(root))]
    return {prefix: repo for repo in repos if (prefix := _prefix(repo))}


def projects(root: Path) -> list[str]:
    try:
        listed = tomllib.loads((root / PROJECTS).read_text(encoding="utf-8")).get("project", [])
    except (OSError, tomllib.TOMLDecodeError):
        listed = []
    found = [project.get("path") for project in (listed if isinstance(listed, list) else []) if isinstance(project, dict)]
    return [path for path in found if isinstance(path, str) and path]


def seen(root: Path, name: str, given: str, reopen: bool, show: Show | None = None) -> list[str]:
    repo = ledgers(root).get(name.rsplit("-", 1)[0])
    try:
        if repo is None:
            raise SourceError("no ledger in the workspace has its prefix")
        shown = (show or _show)(repo, name)
        if not isinstance(shown.get("max_seq"), int):
            raise ValueError("the tracker printed no newest event (max_seq)")
    except (OSError, ValueError, SourceError) as error:
        return [f"{COMMAND} could not read {name}: {error}; the order is sent without the --seen check"]
    newest = str(shown["max_seq"])
    back = read_back(name, shown)
    if shown.get("status") == CLOSED and not reopen:
        dates = shown.get("dates")
        closed = dates.get("closed") if isinstance(dates, dict) else ""
        reason = _fields(shown).get("close_reason", "")
        raise SourceError(f"{COMMAND} refuses {name}: it was closed at {closed} ({reason}). Order a closed record only with --reopen.\n{back}")
    if given.strip() != newest:
        said = f"--seen {given.strip()} is not its newest event {newest}" if given.strip() else "no --seen"
        raise SourceError(f"{COMMAND} refuses {name}: {said}. Read the record below, then run the order again with --seen {newest}.\n{back}")
    return []


def read_back(name: str, shown: dict) -> str:
    fields = _fields(shown)
    head = str(fields.get("description", "")).strip().splitlines()[:HEAD_LINES]
    return "\n".join([
        f"Record: {name} ({shown.get('status', '')}), newest event {shown.get('max_seq', '')}",
        f"Title: {fields.get('title', '')}",
        "Description head:",
        *[f"  {line}" for line in head],
        f"Newest comment: {_newest_comment(shown)}",
    ])


def _newest_comment(shown: dict) -> str:
    notes = shown.get("comment_log")
    found = [note for note in notes if isinstance(note, dict)] if isinstance(notes, list) else []
    if not found:
        return "(none)"
    words = str(found[-1].get("text", ""))
    cut = words if len(words) <= COMMENT_CHARS else words[:COMMENT_CHARS] + " ..."
    return f"{found[-1].get('id', '')} at {found[-1].get('at', '')}: {cut}"


def _fields(shown: dict) -> dict:
    fields = shown.get("fields")
    return fields if isinstance(fields, dict) else {}


def _prefix(repo: Path) -> str | None:
    try:
        found = tomllib.loads((repo / PREFIX_FILE).read_text(encoding="utf-8")).get("prefix")
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return found if isinstance(found, str) and found else None


def _show(repo: Path, name: str) -> dict:
    done = subprocess.run(["basicly", "tracker", "show", name], capture_output=True, text=True, cwd=repo, stdin=subprocess.DEVNULL, timeout=60)
    out = done.stdout
    if done.returncode != 0 or "{" not in out:
        raise SourceError(f"the tracker refused: {(done.stderr or out).strip()[-300:]}")
    found = json.loads(out[out.index("{") : out.rindex("}") + 1])
    return found if isinstance(found, dict) else {}
