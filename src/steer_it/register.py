import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from steer_it import claude, order, state as saved_state
from steer_it.session import SourceError, private, state_folder

REGISTER = "orders.jsonl"
LIMIT = 3
RECORD_ID = re.compile(r"[a-z][a-z0-9]*-[a-z0-9]+(?:\.\d+)*")

type Status = Callable[[Path, str], str]


def path() -> Path:
    return state_folder() / REGISTER


def tracker_status(repo: Path, record: str) -> str:
    try:
        found = order._show(repo, record).get("status")
    except SourceError as error:
        raise ValueError(str(error)) from None
    if not isinstance(found, str) or not found:
        raise ValueError("the tracker printed no status")
    return found


def current(to: str) -> str:
    named = sorted((entry for entry in claude._entries() if entry.get("name") == to and entry.get("sessionId")), key=lambda entry: entry.get("startedAt") or 0)
    if not named:
        return ""
    item = saved_state.as_saved().get(("claude", str(named[-1]["sessionId"])), {}).get("item", "")
    found = RECORD_ID.match(item) if isinstance(item, str) else None
    return found[0] if found else ""


def count(workspace: Path, to: str, record: str, state: Status | None = None, now_item: str | None = None) -> tuple[list[str], list[str]]:
    state = state or tracker_status
    held = _ordered(to)
    item = current(to) if now_item is None else now_item
    if item and item not in held:
        held.append(item)
    known = order.ledgers(workspace)
    open_items: list[str] = []
    warnings: list[str] = []
    for each in held:
        if each == record:
            continue
        repo = known.get(each.rsplit("-", 1)[0])
        try:
            if repo is None:
                raise ValueError("no ledger in the workspace has its prefix")
            if state(repo, each) != order.CLOSED:
                open_items.append(each)
            else:
                _append({"to": to, "record": each, "closed": True})
        except (OSError, ValueError) as error:
            warnings.append(f"{order.COMMAND} could not count {each} for {to}: {error}; the order is sent without it")
    return open_items, warnings


def check(workspace: Path, to: str, record: str, state: Status | None = None, now_item: str | None = None) -> list[str]:
    open_items, warnings = count(workspace, to, record, state, now_item)
    if len(open_items) >= LIMIT:
        raise SourceError(
            f"{order.COMMAND} refuses: {to} holds {len(open_items)} open items ({', '.join(open_items)}), "
            f"at its limit of {LIMIT} (2 in progress and 1 waiting); help one of them land first"
        )
    return warnings


def note(to: str, record: str, moment: datetime | None = None) -> None:
    _append({"to": to, "record": record, "at": (moment or datetime.now(UTC)).isoformat(timespec="seconds")})


def refused(to: str, record: str, reason: str, moment: datetime | None = None) -> None:
    _append({"to": to, "record": record, "at": (moment or datetime.now(UTC)).isoformat(timespec="seconds"), "refused": reason})


def unclear(to: str, record: str, reason: str, moment: datetime | None = None) -> None:
    _append({"to": to, "record": record, "at": (moment or datetime.now(UTC)).isoformat(timespec="seconds"), "unclear": reason})


def _ordered(to: str) -> list[str]:
    if not path().is_file():
        return []
    found: list[str] = []
    closed: set[str] = set()
    for line in path().read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("to") != to or not isinstance(entry.get("record"), str):
            continue
        record = entry["record"]
        if entry.get("closed") is True:
            closed.add(record)
            continue
        closed.discard(record)
        if record not in found:
            found.append(record)
    return [record for record in found if record not in closed]


def _append(entry: dict) -> None:
    state_folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(path(), "a", encoding="utf-8", opener=private) as out:
        out.write(json.dumps(entry) + "\n")
