import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from steer_it import claude, facts
from steer_it.session import SourceError, private, state_folder

RENEW = timedelta(minutes=15)
FILE = "seat.json"
LOCK = ".seat.lock"
NAME = "Overseer"
PARENT = "Orchestrator"
STOPS = "seat-stops.jsonl"
RESTARTS = "restarts"
RETURNS_WITHIN = 120
WAIT = timedelta(minutes=10)
START = "steer start Overseer --role overseer"
NOT_HELD = f"Overseer seat: never held; no live Overseer; start one from the workspace root with: {START}"
NOT_IN_CODEX_OR_COPILOT = "The Overseer seat is private: steer seat does not run in a Codex or Copilot session."
LOCK_TRIES = 100
LOCK_PAUSE = 0.05
LOCK_STALE = 30.0
ANCESTORS = 8
RUNS, ENDED, UNKNOWN = "runs", "ended", "unknown"
HANDOVER = re.compile(r"^[a-z][a-z0-9]*-[a-z0-9]+(?:\.\d+)*#ev-[0-9a-f]+$")


class Ended(SourceError):
    pass


class Taken(SourceError):
    pass


def claim(session: str | None) -> int:
    return _print(lambda: _claim(_session(session), _now()))


def renew(session: str | None) -> int:
    return _print(lambda: _renew(_session(session), _now()))


def release(session: str | None, handover: str = "") -> int:
    return _print(lambda: _release(_session(session), _now(), handover))


def stop(session: str | None, request: bool = False) -> int:
    if request:
        return _print(lambda: _request(_now()))
    return _print(lambda: _end(_session(session), _now(), "stopped_at"))


def parent_live(record: dict, alive: Callable[[int], bool] | None = None) -> bool:
    check = alive or (lambda pid: not gone(pid))
    return any(
        entry.get("sessionId") == record.get("parent_session") and entry.get("name") == PARENT and isinstance(entry.get("pid"), int) and check(entry["pid"])
        for entry in claude._entries()
    )


def parent_returns(record: dict, now: datetime) -> bool:
    for place in (state_folder() / RESTARTS).glob("*.json"):
        try:
            note = json.loads(place.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(note, dict) and note.get("id") == record.get("parent_session") and note.get("name") == PARENT and isinstance(at := note.get("at"), int | float) and abs(now.timestamp() - at) <= RETURNS_WITHIN:
            return True
    return False


def enforce(now: datetime | None = None, alive: Callable[[int], bool] | None = None) -> str:
    moment = now or _now()
    stamp = moment.isoformat(timespec="seconds")
    with _locked():
        current = read()
        if not live(current, moment):
            return ""
        who, parent = _short(current.get("session")), _short(current.get("parent_session"))
        asked = _when(current.get("stop_request"))
        if not (parent_returns(current, moment) or parent_live(current, alive) or parent_returns(current, moment)):
            reason, extra = "parent Orchestrator not live", {}
            text = f"Overseer {who} stopped: its parent Orchestrator {parent} is not live"
        elif asked is not None and moment - asked >= WAIT:
            reason, extra = "stop_request unread", {"stop_request": current.get("stop_request")}
            text = f"Overseer {who} stopped: its stop_request of {current['stop_request']} stayed unread for {WAIT}"
        else:
            return ""
        _put({**current, "lease_until": "", "stopped_at": stamp})
        entry = {"at": stamp, "kind": "stop_the_line", "reason": reason, "session": current.get("session"), "parent_session": current.get("parent_session"), **extra}
        with open(state_folder() / STOPS, "a", encoding="utf-8", opener=private) as out:
            out.write(json.dumps(entry, sort_keys=True) + "\n")
    return f"{text}; stop_the_line written to {STOPS}; start a new one with: {START}"


def line(now: datetime | None = None) -> str:
    moment = now or _now()
    current = read()
    if live(current, moment):
        return f"Overseer seat: held by {_short(current.get('session'))}, lease until {current.get('lease_until')}"
    ended_at = current.get("released_at") or current.get("stopped_at")
    until = _when(current.get("lease_until"))
    if ended_at:
        held = f"since {ended_at}"
    elif until is not None and until <= moment:
        held = f"since {current.get('lease_until')}"
    elif current.get("session"):
        held = "since its process ended"
    else:
        return NOT_HELD
    return f"Overseer seat: EMPTY, {held}; no live Overseer; start one from the workspace root with: {START}"


def read() -> dict:
    try:
        found = json.loads((state_folder() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def live(record: dict, now: datetime) -> bool:
    return holder(record, now) != ENDED


def holder(record: dict, now: datetime) -> str:
    until = _when(record.get("lease_until"))
    if until is None or until <= now:
        return ENDED
    pid, began = record.get("pid"), record.get("pid_start")
    if record.get("host") != here() or not isinstance(pid, int) or not isinstance(began, int):
        return UNKNOWN
    return runs(pid, began)


def here() -> str:
    try:
        return Path("/etc/machine-id").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def runs(pid: int, began: object) -> str:
    now = started(pid)
    if now is None:
        return ENDED if gone(pid) else UNKNOWN
    if type(began) is not int:
        return UNKNOWN
    return RUNS if now == began else ENDED


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return True
    except OSError:
        return False
    try:
        return _over(_stat(pid))
    except (OSError, ValueError, IndexError):
        return False


def started(pid: int) -> int | None:
    try:
        fields = _stat(pid)
        return None if _over(fields) else int(fields[19])
    except (OSError, ValueError, IndexError):
        return None


def _stat(pid: int) -> list[bytes]:
    return Path(f"/proc/{pid}/stat").read_bytes().rpartition(b")")[2].split()


def _over(fields: list[bytes]) -> bool:
    return fields[0] == b"Z" and int(fields[17]) <= 1


def claude_process(start: int) -> dict:
    pid = start
    for _ in range(ANCESTORS):
        try:
            text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            name = text[text.index("(") + 1 : text.rindex(")")]
            fields = text.rsplit(")", 1)[1].split()
            parent, began = int(fields[1]), int(fields[19])
        except (OSError, ValueError, IndexError):
            return {}
        if name.startswith("claude") or installed_as(pid) == "claude":
            return {"pid": pid, "pid_start": began}
        if parent <= 1:
            return {}
        pid = parent
    return {}


def installed_as(pid: int) -> str:
    try:
        program = Path(os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)"))
    except OSError:
        return ""
    return program.parent.parent.name if program.parent.name == "versions" else program.name


def _claim(session: str, now: datetime, found: dict | None = None) -> str:
    with _locked():
        current = read()
        mine = current.get("session") == session
        if mine and _ended(current):
            when_ended = current.get("released_at") or current.get("stopped_at") or "?"
            raise Ended(f"session {_short(session)} was stopped or released at {when_ended}; a stopped Overseer does not restart")
        if not mine and live(current, now):
            raise Taken(f"Overseer {_short(current.get('session'))} on host {current.get('host')} holds the seat until {current.get('lease_until')}; one Overseer at a time")
        machine = here()
        if not machine:
            raise SourceError("this machine has no machine id to bind the seat to")
        entries = claude._entries()
        until = _when(current.get("lease_until"))
        if not mine and until is not None and until > now and _listed(str(current.get("session")), entries):
            raise Taken(f"Overseer {_short(current.get('session'))} runs under another process and holds the seat until {current.get('lease_until')}; one Overseer at a time")
        parents = [str(entry.get("sessionId")) for entry in entries if entry.get("name") == "Orchestrator" and entry.get("pid")]
        if len(parents) != 1:
            raise SourceError(f"{len(parents)} live Orchestrator session(s); an Overseer starts only under exactly one")
        process = found or _listed(session, entries)
        stamp = now.isoformat(timespec="seconds")
        _put({
            "session": session,
            "name": NAME,
            "host": machine,
            "parent_session": parents[0],
            "admitted_at": current.get("admitted_at") if mine else stamp,
            "lease_until": (now + RENEW).isoformat(timespec="seconds"),
            **process,
        })
    return line(now)


def _request(now: datetime) -> str:
    with _locked():
        current = read()
        if not live(current, now):
            return "no Overseer is live; nothing to stop"
        _put({**current, "stop_request": now.isoformat(timespec="seconds")})
    return f"stop_request written for Overseer {_short(current.get('session'))}; tell it to release its seat; steer overseer check stops the seat after {WAIT}"


def _listed(session: str, entries: list[dict]) -> dict:
    pids = [entry["pid"] for entry in entries if entry.get("sessionId") == session and isinstance(entry.get("pid"), int)]
    return next(({"pid": pid, "pid_start": began} for pid in pids if (began := started(pid)) is not None), {})


def _renew(session: str, now: datetime, span: timedelta = RENEW, found: dict | None = None) -> str:
    process = found
    if process is None:
        try:
            process = _listed(session, claude._entries())
        except (SourceError, OSError, ValueError):
            process = {}
    with _locked():
        current = read()
        until = _when(current.get("lease_until"))
        if current.get("session") != session or until is None:
            raise Ended(f"session {_short(session)} holds no Overseer seat; it was stopped or never admitted")
        moved = {**process, "host": here() or current.get("host")} if process else {}
        _put({**current, **moved, "lease_until": max(until, now + span).isoformat(timespec="seconds")})
    return line(now)


def _end(session: str, now: datetime, field: str, extra: dict | None = None) -> str:
    with _locked():
        current = read()
        if current.get("session") != session or _ended(current):
            raise SourceError(f"session {_short(session)} holds no Overseer seat")
        _put({**current, "lease_until": "", field: now.isoformat(timespec="seconds"), **(extra or {})})
    return line(now)


def _release(session: str, now: datetime, handover: str) -> str:
    if not HANDOVER.match(handover):
        raise SourceError(
            f"steer-it seat release needs --handover RECORD#ev-ID, the event id of the handover comment on your own record, not {handover!r}; write the handover and send your done message to the Orchestrator first, because the seat hook refuses every call after the release"
        )
    _end(session, now, "released_at", {"handover": handover})
    return f"Overseer seat released; handover {handover}. End the session now."


def _session(session: str | None) -> str:
    if any(variable in os.environ for variable in facts.CODEX_OR_COPILOT):
        raise SourceError(NOT_IN_CODEX_OR_COPILOT)
    found = session or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not found:
        raise SourceError("no session id: run this inside a Claude Code session, or give --session ID")
    return found


def _ended(record: dict) -> bool:
    return bool(record.get("released_at") or record.get("stopped_at") or not record.get("lease_until"))


def _short(session: object) -> str:
    return str(session or "?")[:8]


def _when(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _now() -> datetime:
    return datetime.now(UTC)


def _put(record: dict) -> None:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    part = folder / f".{FILE}.part"
    with open(part, "w", encoding="utf-8", opener=private) as file:
        json.dump(record, file)
    os.replace(part, folder / FILE)


@contextmanager
def _locked() -> Iterator[None]:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / LOCK
    for _ in range(LOCK_TRIES):
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > LOCK_STALE:
                    path.unlink()
            except OSError:
                pass
            time.sleep(LOCK_PAUSE)
            continue
        try:
            yield
        finally:
            path.unlink(missing_ok=True)
        return
    raise SourceError(f"the Overseer seat is locked by another call; remove {path} if stale")


def _print(action) -> int:
    try:
        print(action())
    except (SourceError, OSError) as error:
        print(f"steer: Overseer refused: {error}", file=sys.stderr)
        return 1
    return 0
