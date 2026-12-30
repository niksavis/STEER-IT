import json
import os
import re
import sys
import tempfile
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from steer_it import consent, state
from steer_it.seat import here as host
from steer_it.seat import installed_as, started
from steer_it.session import private, state_folder

FORMAT = 1
UNSEEN = ((0x34F, 0x34F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0x13441, 0x13442), (0x16FE4, 0x16FE4), (0x1D159, 0x1D159), (0xE0000, 0xE0FFF))
FOLDER = "seen"
ORCHESTRATOR = "Orchestrator"
OVERSEER = "Overseer"
STARTS = "starts.jsonl"
CALLS = "relay-calls.jsonl"
ANCESTORS = 8
NAME_MAX = 40
SOURCE_MAX = 20
TAIL_BYTES = 262_144
UNSAFE = re.compile(r"[^A-Za-z0-9._-]")
GITDIR = re.compile(r"gitdir:\s*(?P<path>.+)")
NAME_ENTRIES = (("custom-title", "customTitle"), ("agent-name", "agentName"))
STATES = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    "PostToolUse": "working",
    "PermissionRequest": "needs-you",
    "Stop": "idle",
}
ASKING = frozenset({"permission_prompt", "elicitation_dialog"})
REQUESTS = frozenset({"UserPromptSubmit", "PostToolUse", "Stop"})

type Clock = Callable[[], datetime]


def now() -> datetime:
    return datetime.now(UTC)


def write(event: dict, clock: Clock = now) -> None:
    found, session = session_state(event), event.get("session_id")
    if found is None or not isinstance(session, str) or not session:
        return
    moment = clock()
    stamp = moment.isoformat(timespec="seconds")
    process = vendor_process(os.getppid())
    tool, store = _owner(process, session)
    if process is not None and process[2] != tool:
        process = None
    target = path(store, tool, session)
    before = read(target)
    starting = event["hook_event_name"] == "SessionStart"
    where = event.get("cwd")
    cwd = Path(where) if isinstance(where, str) and where else Path.cwd()
    changes = {"state": found, "state_at": stamp, "project": project(cwd), "cwd": str(cwd), "host": host()}
    if process is None and tool != "claude":
        changes["vendor"] = tool
    if isinstance(event.get("transcript_path"), str) and event["transcript_path"]:
        changes["transcript"] = event["transcript_path"]
    if process is not None:
        changes |= dict(zip(("pid", "pid_start", "vendor"), process))
    if event["hook_event_name"] in REQUESTS:
        changes["request_at"] = stamp
    if starting:
        source = event.get("source")
        changes |= {"started_at": before.get("started_at") or stamp, "restarted_at": stamp, "started_by": clean(source, SOURCE_MAX) if isinstance(source, str) else ""}
    if name := _new_name(event, before, store, tool, session, starting, stamp):
        changes["name"] = name
    saved = {**read(target), **changes, "v": FORMAT, "id": session, "platform": sys.platform, "updated_at": stamp}
    _replace(target, saved)
    if starting and reserved(saved.get("name"), ORCHESTRATOR):
        _append(STARTS, {"at": moment.isoformat(timespec="microseconds"), "session": session})


def session_state(event: dict) -> str | None:
    name = event.get("hook_event_name")
    if name == "Notification":
        return "needs-you" if event.get("notification_type") in ASKING else None
    return STATES.get(name) if isinstance(name, str) else None


def folder(store: str) -> Path:
    return state_folder() / store / FOLDER if store else state_folder() / FOLDER


def path(store: str, tool: str, session: str) -> Path:
    return folder(store) / f"{tool}-{UNSAFE.sub('_', session)[:80]}.json"


def read(place: Path) -> dict:
    try:
        found = json.loads(place.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def sessions(store: str, tool: str) -> dict[str, dict]:
    found = (read(each) for each in sorted(folder(store).glob(f"{tool}-*.json")))
    return {record["id"]: record for record in found if isinstance(record.get("id"), str)}


def live(record: dict) -> bool:
    pid, began = record.get("pid"), record.get("pid_start")
    if not isinstance(pid, int):
        return False
    return not isinstance(began, int) or started(pid) == began


def reserved(name: object, holder: str) -> bool:
    return isinstance(name, str) and name.strip().casefold() == holder.casefold()


def shows(text: str) -> bool:
    return text.isprintable() and not any(first <= ord(each) <= last for each in text for first, last in UNSEEN)


def clean(text: str, limit: int) -> str:
    kept = "".join(" " if unicodedata.category(char).startswith("C") else char for char in text)
    return " ".join(kept.split())[:limit]


def project(cwd: Path) -> str:
    for place in (cwd, *cwd.parents):
        marker = place / ".git"
        if marker.is_dir():
            return place.name
        if marker.is_file():
            found = GITDIR.match(marker.read_text(encoding="utf-8").strip())
            if found is None:
                return place.name
            common = Path(found["path"])
            return common.parent.parent.parent.name if common.parent.name == "worktrees" else place.name
    return cwd.name


def vendor_process(start: int) -> tuple[int, int, str] | None:
    pid = start
    for _ in range(ANCESTORS):
        try:
            text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            name = text[text.index("(") + 1 : text.rindex(")")]
            fields = text.rsplit(")", 1)[1].split()
            parent, began = int(fields[1]), int(fields[19])
        except (OSError, ValueError, IndexError):
            return None
        if vendor := _vendor(pid, name):
            return pid, began, vendor
        if parent <= 1:
            return None
        pid = parent
    return None


def vendor(pid: int) -> str | None:
    found = vendor_process(pid)
    return found[2] if found and found[0] == pid else None


def _vendor(pid: int, name: str) -> str | None:
    tools = state.STORES.values()
    if found := next((tool for tool in tools if name.startswith(tool)), None):
        return found
    program = installed_as(pid)
    return program if program in tools else None


def transcript_name(place: object) -> str | None:
    if not isinstance(place, str) or not place or not consent.read_sessions():
        return None
    try:
        with Path(place).open("rb") as file:
            file.seek(max(0, file.seek(0, os.SEEK_END) - TAIL_BYTES))
            lines = file.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        for kind, key in NAME_ENTRIES:
            if f'"{kind}"' not in line:
                continue
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                continue
            value = entry.get(key) if isinstance(entry, dict) and entry.get("type") == kind else None
            if isinstance(value, str) and value.strip():
                return clean(value, NAME_MAX)
    return None


def _owner(process: tuple[int, int, str] | None, session: str) -> tuple[str, str]:
    if own := next(((tool, store) for variable, tool, store in state.OWN if os.environ.get(variable) == session), None):
        return own
    if process is not None:
        return process[2], next(store for store, tool in state.STORES.items() if tool == process[2])
    return next(((tool, store) for variable, tool, store in state.OWN if os.environ.get(variable)), ("claude", ""))


def _new_name(event: dict, before: dict, store: str, tool: str, session: str, starting: bool, stamp: str) -> str | None:
    title, current = event.get("session_title"), before.get("name")
    if isinstance(title, str) and title.strip():
        name = clean(title, NAME_MAX)
    else:
        name = None if current else transcript_name(event.get("transcript_path"))
    if not name or reserved(current, ORCHESTRATOR) or reserved(name, OVERSEER):
        return None
    if reserved(name, ORCHESTRATOR) and not (starting and _free(store, tool, session, stamp)):
        return None
    return name


def _free(store: str, tool: str, session: str, stamp: str) -> bool:
    if tool != "claude":
        reason = "only a Claude Code session can be the Orchestrator"
    elif any(identity != session and reserved(record.get("name"), ORCHESTRATOR) and live(record) for identity, record in sessions(store, tool).items()):
        reason = "second Orchestrator refused"
    else:
        return True
    _private(folder(store))
    _append(CALLS, {"accepted": False, "at": stamp, "group": "session-start", "name": ORCHESTRATOR, "reason": reason, "session": session})
    return False


def _replace(target: Path, record: dict) -> None:
    _private(target.parent)
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=".", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(record, file, ensure_ascii=False, sort_keys=True)
        os.replace(name, target)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def _private(place: Path) -> None:
    state_folder().parent.mkdir(parents=True, exist_ok=True)
    for each in (*reversed([parent for parent in place.parents if parent.is_relative_to(state_folder())]), place):
        each.mkdir(mode=0o700, exist_ok=True)


def _append(name: str, entry: dict) -> None:
    with open(state_folder() / name, "a+b", opener=private) as file:
        torn = False
        if size := file.seek(0, os.SEEK_END):
            file.seek(size - 1)
            torn = file.read(1) != b"\n"
        file.write((("\n" if torn else "") + json.dumps(entry, sort_keys=True) + "\n").encode())
