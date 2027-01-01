import json
import os
import re
import sys
import time
from pathlib import Path

from steer_it import consent, facts
from steer_it.open_question import OpenQuestions
from steer_it.session import SourceError, private, state_folder

STATES = ("working", "needs-you", "idle")
TEXTS = ("item", "now", "next", "waiting")
AFTER_RESET = ("needed", "close")
LONGEST = 200
OWN = (
    ("CODEX_THREAD_ID", "codex", facts.FROM_CODEX),
    ("COPILOT_AGENT_SESSION_ID", "copilot", facts.FROM_COPILOT),
    ("CLAUDE_CODE_SESSION_ID", "claude", ""),
)
IDENTITY = re.compile(r"[A-Za-z0-9._-]{1,80}")
STORES = {"": "claude", facts.FROM_CODEX: "codex", facts.FROM_COPILOT: "copilot"}
CONVERSATIONS = OpenQuestions()


def folder(store: str) -> Path:
    return state_folder() / store / "states" if store else state_folder() / "states"


def save(
    state: str | None,
    item: str | None,
    now: str | None,
    next: str | None,
    waiting: str | None,
    session: str | None,
    last: str | None = None,
    failed: bool = False,
    refusal: str | None = None,
    after_reset: str | None = None,
) -> int:
    try:
        texts = {"item": item, "now": now, "next": next, "waiting": waiting, "last": last, "refusal": refusal}
        print(_save(state, texts, failed, session, int(time.time()), after_reset))
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def _save(state: str | None, texts: dict[str, str | None], failed: bool, session: str | None, moment: int, after_reset: str | None = None) -> str:
    variable, tool, store = next(((v, t, s) for v, t, s in OWN if os.environ.get(v)), ("", "claude", ""))
    identity = session or os.environ.get(variable, "")
    if not identity:
        raise SourceError("no session id: run this inside a Claude Code, Codex or Copilot session, or give --session ID")
    if not IDENTITY.fullmatch(identity):
        raise SourceError(f"the session id {identity!r} needs 1 to 80 letters, digits, dots, dashes or underscores")
    if state is not None and state not in STATES:
        raise SourceError(f"the state {state!r} is not one of {', '.join(STATES)}")
    given = {field: text for field, text in texts.items() if text is not None}
    if after_reset is not None and after_reset not in AFTER_RESET:
        raise SourceError(f"--after-reset {after_reset!r} is not one of {', '.join(AFTER_RESET)}")
    if failed and not given.get("last"):
        raise SourceError("--failed needs --last TEXT, the result that failed")
    if state is None and not given and after_reset is None:
        raise SourceError("nothing to save: give at least one of --state, --item, --now, --next, --waiting, --last, --refusal and --after-reset")
    for field, text in given.items():
        if len(text) > LONGEST or "\n" in text or "\r" in text:
            raise SourceError(f"--{field} needs one line of at most {LONGEST} characters")
    target = folder(store) / f"{tool}-{identity}.json"
    before = _before(target)
    record = {"state": "", **dict.fromkeys(TEXTS, ""), **before, "tool": tool, "id": identity, "at": moment if state is not None or given else before.get("at", moment)}
    if state is not None:
        record |= {"state": state, "state_at": moment, **dict.fromkeys(TEXTS, ""), "refusal": ""}
    if "last" in given:
        record["last_ok"] = not failed
        if not failed:
            record["refusal"] = ""
    if given.get("waiting") and (given["waiting"] != before.get("waiting") or "waiting_at" not in before or _answered(before)):
        record["waiting_at"] = moment
    if after_reset is not None:
        record["after_reset"] = after_reset
    record |= given
    folder(store).mkdir(mode=0o700, parents=True, exist_ok=True)
    _put(target, record)
    return f"Saved: {tool} {identity} {record['state'] or 'no state'}"


def _put(target: Path, record: dict) -> None:
    partial = target.with_suffix(".part")
    with open(partial, "w", encoding="utf-8", opener=private) as file:
        json.dump(record, file)
    os.replace(partial, target)


def clear_item(identity: str) -> None:
    target = folder("") / f"claude-{identity}.json"
    record = _before(target)
    if record.get("item"):
        _put(target, record | {"item": ""})


def _before(target: Path) -> dict:
    try:
        found = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(found, dict) or found.get("state") not in ("", *STATES):
        return {}
    return {"state_at": found.get("at"), **found} if found["state"] else found


def stamps() -> tuple[tuple[str, int], ...]:
    found = []
    for store in STORES:
        for path in sorted(folder(store).glob("*.json")):
            try:
                found.append((str(path), path.stat().st_mtime_ns))
            except OSError:
                continue
    return tuple(found)


def folder_stamps() -> tuple[int, ...]:
    found = []
    for store in STORES:
        try:
            found.append(folder(store).stat().st_mtime_ns)
        except OSError:
            found.append(0)
    return tuple(found)


def asked_at(record: dict) -> float | None:
    return _moment(record.get("waiting_at", record.get("state_at", record.get("at"))))


def _moment(value: object) -> float | None:
    return value if isinstance(value, int | float) and not isinstance(value, bool) and value > 0 else None


def _answered(record: dict) -> bool:
    if record.get("tool") != "claude" or not record.get("waiting"):
        return False
    moment = max(asked_at(record) or 0, _moment(record.get("state_at")) or 0)
    identity = str(record.get("id"))
    return moment > 0 and IDENTITY.fullmatch(identity) is not None and consent.read_answers() and CONVERSATIONS.typed_after(identity, moment + 1, str(record["waiting"]))


def reported() -> dict[tuple[str, str], dict]:
    return still_open(as_saved())


def still_open(told: dict[tuple[str, str], dict]) -> dict[tuple[str, str], dict]:
    return {key: record | {"state": "", "waiting": ""} if record.get("state") == "needs-you" and _answered(record) else record for key, record in told.items()}


def as_saved() -> dict[tuple[str, str], dict]:
    found = {}
    for store, tool in STORES.items():
        for path in sorted(folder(store).glob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(record, dict) and record.get("tool") == tool and record.get("state") in ("", *STATES) and isinstance(record.get("id"), str):
                found[(tool, record["id"])] = record
    return found
