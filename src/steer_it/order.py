import re
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path

from steer_it import bundle, resolver
from steer_it.session import SourceError, WrongUse

COMMAND = "steer send --order"
PLACEHOLDER = re.compile(r"<[A-Za-z][A-Za-z0-9_ -]*>|\b(?:TODO|TBD|FIXME|XXX)\b")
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
        raise WrongUse(f"{COMMAND} refuses an incomplete message; give {', '.join(f'--{name}' for name in missing)}")


def no_placeholder(fields: Mapping[str, str | None]) -> None:
    for name, value in fields.items():
        if hit := PLACEHOLDER.search(value or ""):
            raise WrongUse(f"{COMMAND} refuses --{name}: it holds the placeholder {hit.group(0)!r}; send only a complete, checked text")


def ledgers(root: Path) -> dict[str, Path]:
    repos = [root, *(root / path for path in resolver.projects(root))]
    found: dict[str, Path] = {}
    for repo in sorted(repos, key=lambda each: not (each / PREFIX_FILE).exists()):
        for prefix in _prefixes(repo):
            found.setdefault(prefix, repo)
    return found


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


def _prefixes(repo: Path) -> list[str]:
    try:
        found = tomllib.loads((repo / PREFIX_FILE).read_text(encoding="utf-8")).get("prefix")
    except FileNotFoundError:
        return _used(repo)
    except (OSError, tomllib.TOMLDecodeError):
        return []
    return [found] if isinstance(found, str) and found else []


def _used(repo: Path) -> list[str]:
    if not (repo / bundle.LEDGER).is_dir():
        return []
    try:
        held = bundle.answer(repo, "list", "--summary").get("records")
    except SourceError:
        return []
    names = [entry.get("record") for entry in held if isinstance(entry, dict)] if isinstance(held, list) else []
    return list(dict.fromkeys(name.rsplit("-", 1)[0] for name in names if isinstance(name, str) and "-" in name))


def _show(repo: Path, name: str) -> dict:
    return bundle.answer(repo, "show", name)
