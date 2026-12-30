import contextlib
import fcntl
import os
import shlex
import sys
import time
from pathlib import Path
from typing import TextIO

from steer_it import bring, goal, needs, order, privacy, processes, resolver, seen, state
from steer_it.session import Group, Session, SourceError, private, state_folder

LIMIT_MINUTES = 15
EVERY_SECONDS = 60
WAKES = bring.WAKES
FOLDER = "idle"
BRING = "bring"
SAID = "said.json"
LEADS = (needs.ORCHESTRATOR, "overseer")
AWAKE = (Group.WORKING, Group.WAITING)
ONE_LOCK = "FLOCK  ADVISORY  WRITE"

type Key = tuple[str, str]


def hook(program: str, workspace: str) -> str:
    return f"{shlex.join([program, 'orchestrator', 'watch', workspace])}; [ $? -ne {WAKES} ] || exit 2"


def own(pid: int, began: str, programs: list[str], known: dict[int, processes.Process]) -> set[int]:
    found: set[int] = set()
    for process in processes.tree(pid, known)[1:]:
        shell = known.get(process.parent)
        if shell is None or shell.parent != pid:
            continue
        words, line = _words(process.pid), _words(shell.pid)
        if not words or len(line) != 3 or line[1] != "-c":
            continue
        for place, lines in ((_place(pid, began), {hook(program, words[-1]) for program in programs}), (_place(pid, began, BRING), {bring.hook(program) for program in programs})):
            if line[2] in lines and _holds(process.pid, place):
                found |= {each.pid for each in processes.tree(shell.pid, known)}
    return found


def listens(pid: int) -> bool:
    place = _place(pid, seen.started(pid), BRING)
    return any(_holds(process.pid, place) for process in processes.tree(pid, processes.every()))


def _words(pid: int) -> list[str]:
    try:
        return Path(f"/proc/{pid}/cmdline").read_text(encoding="utf-8", errors="surrogateescape").removesuffix("\0").split("\0")
    except (OSError, ValueError):
        return []


def _holds(pid: int, place: Path) -> bool:
    try:
        files = list(Path(f"/proc/{pid}/fd").iterdir())
    except OSError:
        return False
    for file in files:
        with contextlib.suppress(OSError):
            if os.readlink(file) == str(place) and ONE_LOCK in Path(f"/proc/{pid}/fdinfo/{file.name}").read_text(encoding="utf-8"):
                return True
    return False


def watch(workspace: str) -> int:
    try:
        owner = seen.vendor_process(os.getppid())
        lock = _only(owner)
        if owner is None or lock is None:
            return 0
        with lock:
            return _watch(Path(workspace), owner)
    except OSError as error:
        print(f"steer: the watch for idle workers ended: {type(error).__name__}", file=sys.stderr)
        return 0


def _watch(folder: Path, owner: tuple[int, int, str]) -> int:
    first: dict[Key, float] = {}
    free: dict[Key, float] = {}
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


def look(folder: Path, now: float, first: dict[Key, float], free: dict[Key, float]) -> list[str]:
    sessions, missed = _sessions()
    told = state.reported()
    listed = {_key(session): session for session in sessions if session.id}
    resting = {key: session for key, session in listed.items() if _rests(session, told, now)}
    for key in [key for key in first if key[0] not in missed and (key not in listed or listed[key].group in AWAKE or listed[key].since is not None)]:
        del first[key]
    since = {key: session.since if session.since is not None else first.setdefault(key, now) for key, session in resting.items()}
    before = seen.read(state_folder() / FOLDER / SAID)
    said = {name: moment for name, moment in before.items() if _keeps(name, moment, listed, missed)}
    late = [key for key in resting if now - since[key] >= LIMIT_MINUTES * 60 and not _told(said.get(_name(key)), resting[key]) and now - free.get(key, 0) >= LIMIT_MINUTES * 60]
    lines = []
    if late:
        root, held, unread = _claims(folder)
        for key in late:
            try:
                task = _task(resting[key], told, held, root)
            except (SourceError, OSError, ValueError):
                continue
            if task:
                lines.append(_line(resting[key], task, since[key], now))
                said[_name(key)] = _mark(resting[key])
            elif not unread:
                free[key] = now
    if said != before:
        seen._replace(state_folder() / FOLDER / SAID, said)
    return lines


def _sessions() -> tuple[list[Session], set[str]]:
    sessions, missed = [], set()
    for tool in needs.TOOLS:
        found, problems = needs.collect((tool,), every=True)
        sessions += found
        if problems:
            missed.add(tool.__name__.rpartition(".")[2])
    return sessions, missed


def _keeps(name: str, moment: object, listed: dict[Key, Session], missed: set[str]) -> bool:
    session = next((each for key, each in listed.items() if _name(key) == name), None)
    if session is None:
        return name.partition("-")[0] in missed
    return session.group not in AWAKE or (session.since is not None and moment == session.since)


def _claims(folder: Path) -> tuple[Path | None, dict[str, dict[str, str]], bool]:
    try:
        root = resolver.workspace(folder)
        resolver.projects(root)
    except SourceError:
        return None, {}, True
    held, notes = needs.claims_of(root)
    return root, held, bool(notes)


def _task(session: Session, told: dict[Key, dict], held: dict[str, dict[str, str]], root: Path | None) -> str | None:
    claimed = needs.about(session, needs.Context({}, {}, None, [], held))["task"]
    saved = needs.about(session, needs.Context(told, {}, None, []))["task"]
    return claimed or (saved if saved and not _closed(saved, root) else None)


def _closed(task: str, root: Path | None) -> bool:
    found = goal.RECORD_ID.match(task)
    name = found[0].rstrip(".") if found else ""
    if root is None:
        raise SourceError("the workspace cannot be read")
    ledger = order.ledgers(root).get(name.rpartition("-")[0])
    if ledger is None:
        return False
    try:
        return goal.Ledger(ledger).show(name).get("status") == "closed"
    except SourceError:
        goal.Ledger(ledger).active()
        return False


def _rests(session: Session, told: dict[Key, dict], now: float) -> bool:
    return session.group is Group.IDLE and bool(session.id) and needs.role_of(session.name) not in LEADS and needs.asked_at(session, told, now) is None


def _line(session: Session, task: str, since: float, now: float) -> str:
    named = task if privacy.seen(session).id else "a task"
    return f"Idle: {needs.visible(privacy.name_of(session))} holds {named} and is idle for {needs.age(since, now)} (limit {LIMIT_MINUTES}m)"


def _key(session: Session) -> Key:
    return session.tool, session.id


def _name(key: Key) -> str:
    return "-".join(key)


def _told(mark: object, session: Session) -> bool:
    return mark is not None and (session.since is None or mark == session.since)


def _mark(session: Session) -> float:
    return session.since or 0


def _place(pid: int, began: int | str, folder: str = FOLDER) -> Path:
    return state_folder().resolve() / folder / f"{pid}-{began}.lock"


def _only(owner: tuple[int, int, str] | None, folder: str = FOLDER) -> TextIO | None:
    if owner is None:
        return None
    place = _place(owner[0], owner[1], folder)
    place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    for old in place.parent.glob("*-*.*"):
        pid, _, began = old.stem.partition("-")
        if old.stem != place.stem and pid.isdigit() and str(seen.started(int(pid))) != began:
            old.unlink(missing_ok=True)
    lock = open(place, "w", encoding="utf-8", opener=private)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock
