import fcntl
import json
import os
import sys
import time
from pathlib import Path
from typing import TextIO

from steer_it import needs, privacy, seen, state
from steer_it.session import Group, Session, private, state_folder

LIMIT_MINUTES = 15
EVERY_SECONDS = 60
WAKES = 2
FOLDER = "idle"
SAID = "said.json"
LEADS = (needs.ORCHESTRATOR, "overseer")

type Key = tuple[str, str]


def watch() -> int:
    try:
        event = json.load(sys.stdin)
        folder = Path(event["cwd"])
        owner = seen.vendor_process(os.getppid())
        lock = _only(owner)
        if owner is None or lock is None:
            return 0
        with lock:
            return _watch(folder, owner)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"steer: the watch for idle workers ended: {type(error).__name__}", file=sys.stderr)
        return 0


def _watch(folder: Path, owner: tuple[int, int, str]) -> int:
    first: dict[Key, float] = {}
    free: set[tuple[Key, float]] = set()
    while seen.started(owner[0]) == owner[1]:
        try:
            lines = look(folder, time.time(), first, free)
        except Exception:
            lines = []
        if lines:
            print("\n".join(lines), file=sys.stderr)
            return WAKES
        time.sleep(EVERY_SECONDS)
    return 0


def look(folder: Path, now: float, first: dict[Key, float], free: set[tuple[Key, float]]) -> list[str]:
    sessions, problems = needs.collect(needs.TOOLS, every=True)
    told = state.reported()
    resting = {_key(session): session for session in sessions if _rests(session, told, now)}
    for key in [key for key in first if key not in resting]:
        del first[key]
    since = {key: session.since if session.since is not None else first.setdefault(key, now) for key, session in resting.items()}
    before = _said()
    said = {name: moment for name, moment in before.items() if problems or name in map(_name, resting)}
    late = [key for key in resting if now - since[key] >= LIMIT_MINUTES * 60 and said.get(_name(key)) != _mark(resting[key]) and (key, since[key]) not in free]
    lines = []
    if late:
        held, unread = needs.claims_here(folder)
        known = needs.Context(told, {}, None, [], held)
        for key in late:
            if task := needs.about(resting[key], known)["task"]:
                lines.append(_line(resting[key], task, since[key], now))
                said[_name(key)] = _mark(resting[key])
            elif not unread:
                free.add((key, since[key]))
    if said != before:
        seen._replace(state_folder() / FOLDER / SAID, said)
    return lines


def _rests(session: Session, told: dict[Key, dict], now: float) -> bool:
    return session.group is Group.IDLE and bool(session.id) and needs.role_of(session.name) not in LEADS and needs.asked_at(session, told, now) is None


def _line(session: Session, task: str, since: float, now: float) -> str:
    named = task if privacy.seen(session).id else "a task"
    return f"Idle: {needs.visible(privacy.name_of(session))} holds {named} and is idle for {needs.age(since, now)} (limit {LIMIT_MINUTES}m)"


def _key(session: Session) -> Key:
    return session.tool, session.id


def _name(key: Key) -> str:
    return "-".join(key)


def _mark(session: Session) -> float:
    return session.since or 0


def _said() -> dict[str, float]:
    return seen.read(state_folder() / FOLDER / SAID)


def _only(owner: tuple[int, int, str] | None) -> TextIO | None:
    if owner is None:
        return None
    place = state_folder() / FOLDER / f"{owner[0]}-{owner[1]}.lock"
    place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    for old in place.parent.glob("*.lock"):
        pid, _, began = old.stem.partition("-")
        if pid.isdigit() and str(seen.started(int(pid))) != began:
            old.unlink(missing_ok=True)
    lock = open(place, "w", encoding="utf-8", opener=private)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock
