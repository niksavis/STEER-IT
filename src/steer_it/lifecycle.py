import contextlib
import fcntl
import json
import math
import os
import shlex
import signal
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from steer_it import processes, seen
from steer_it.session import SourceError, checked_name, not_started, private, state_folder

STATES = ("pending", "starting", "active", "failed", "ending", "ended")
MOVES = {
    "pending": ("starting",),
    "starting": ("active", "failed"),
    "active": ("ending",),
    "failed": ("ending",),
    "ending": ("ended", "failed"),
}
TAKES_EFFECTS = ("pending", "starting", "active")
TOOLS = ("claude", "codex", "copilot")
GONE = (FileNotFoundError, ProcessLookupError)

Undo = Mapping[str, Callable[[str], None]]
Step = tuple[str, str, Callable[[], None]]


class LifecycleError(SourceError):
    pass


class GitNotStarted(LifecycleError):
    pass


def key(tool: str, name: str) -> str:
    if tool not in TOOLS:
        raise LifecycleError(f"{tool} is not a tool STEER-IT starts. Use one of: {', '.join(TOOLS)}")
    return f"{tool}-{checked_name(name)}"


def typed(session: str) -> str:
    return session.partition("-")[2]


def stop_command(session: str) -> str:
    tool = session.partition("-")[0]
    return f"steer stop {typed(session)}" if tool == "claude" else f"steer stop SESSION_ID --tool {tool}"


def folder() -> Path:
    return state_folder() / "sessions"


@contextlib.contextmanager
def book() -> Iterator["Book"]:
    place = folder()
    place.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(place / ".lock", "a", opener=private) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield Book(place)


class Book:
    def __init__(self, place: Path) -> None:
        self.place = place

    def read(self, session: str) -> dict[str, Any] | None:
        _checked(session)
        path = self.place / f"{session}.json"
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (ValueError, UnicodeDecodeError) as error:
            raise LifecycleError(f"{path} does not hold a session record: {error}") from None
        if not isinstance(record, dict) or record.get("session") != session or record.get("state") not in STATES:
            raise LifecycleError(f"{path} does not hold a session record of {session}")
        return record

    def create(self, session: str, parent: str | None = None, pid: int | None = None, conversation: str = "") -> dict[str, Any]:
        found = self.read(session)
        if found and found["state"] != "ended":
            raise LifecycleError(f"{typed(session)} is {found['state']}. Stop it first: {stop_command(session)}")
        record = {
            "session": session,
            "state": "pending",
            "parent": parent,
            "pid": pid,
            "conversation": conversation,
            "booked": time.time(),
            "effects": [],
            "left": [],
        }
        return self._save(record)

    def of(self, conversation: str) -> str | None:
        for path in sorted(self.place.glob("*.json")):
            with contextlib.suppress(LifecycleError):
                record = self.read(path.stem)
                if record and conversation and record.get("conversation") == conversation and record["state"] != "ended":
                    return path.stem
        return None

    def booked(self, tool: str, name: str, conversation: str) -> str:
        return (self.of(conversation) if tool == "claude" else None) or key(tool, name)

    def adopt(self, parent: str, child: str, pid: int | None = None) -> dict[str, Any]:
        self.register(parent, "child", child)
        return self.create(child, parent, pid)

    def reap(self, undo: Undo, alive: Callable[[int], bool] | None = None, now: Callable[[dict], dict | None] = lambda record: None) -> list[dict[str, Any]]:
        alive = alive or _alive
        ended = []
        for path in sorted(self.place.glob("*.json")):
            try:
                record = self.read(path.stem)
                if record and record["state"] in TAKES_EFFECTS and record.get("pid") and not alive(record["pid"]):
                    if (runs := now(record)) is None:
                        ended.append(self.end(path.stem, undo))
                    else:
                        self._save({**record, **runs})
            except SourceError as error:
                ended.append({"session": path.stem, "state": "unreadable", "left": [str(error)]})
        return ended

    def move(self, session: str, to: str) -> dict[str, Any]:
        record = self._record(session)
        if to not in MOVES.get(record["state"], ()):
            raise LifecycleError(f"{session} cannot move from {record['state']} to {to}")
        return self._save({**record, "state": to})

    def register(self, session: str, kind: str, target: str) -> dict[str, Any]:
        record = self._record(session)
        if record["state"] not in TAKES_EFFECTS:
            raise LifecycleError(f"{session} is {record['state']} and takes no new {kind}")
        effects = [*record["effects"], {"kind": kind, "target": target, "undone": False}]
        return self._save({**record, "effects": effects})

    def start(self, session: str, steps: Sequence[Step], undo: Undo) -> dict[str, Any]:
        self.move(session, "starting")
        for kind, target, make in steps:
            self.register(session, kind, target)
            try:
                make()
            except Exception as error:
                self.move(session, "failed")
                self.end(session, undo)
                raise LifecycleError(f"{session} did not start: {kind} {target}: {error}") from error
        return self.move(session, "active")

    def end(self, session: str, undo: Undo) -> dict[str, Any]:
        record = self._record(session)
        for to in _path_to_ending(record["state"]):
            record = self.move(session, to)
        if record["state"] == "ended":
            return record
        undo = {**undo, "child": lambda child: self._end_child(child, undo)}
        left = []
        children = [effect for effect in record["effects"] if effect["kind"] == "child"]
        own = [effect for effect in record["effects"] if effect["kind"] != "child"]
        for effect in [*reversed(children), *reversed(own)]:
            if effect["undone"]:
                continue
            try:
                undo[effect["kind"]](effect["target"])
            except GONE:
                pass
            except Exception as error:
                left.append(f"{effect['kind']} {effect['target']}: {error}")
                continue
            effect["undone"] = True
            record = self._save(record)
        record = self.move(session, "failed" if left else "ended")
        return self._save({**record, "left": left})

    def _end_child(self, child: str, undo: Undo) -> None:
        if self.read(child) is None:
            return
        record = self.end(child, undo)
        if record["state"] != "ended":
            raise LifecycleError(f"{child} is {record['state']}: {'; '.join(record['left'])}")

    def _record(self, session: str) -> dict[str, Any]:
        record = self.read(session)
        if record is None:
            raise LifecycleError(f"STEER-IT holds no record of {session}")
        return record

    def _save(self, record: dict[str, Any]) -> dict[str, Any]:
        _checked(record["session"])
        target = self.place / f"{record['session']}.json"
        partial = self.place / f".{record['session']}.partial"
        with open(partial, "w", encoding="utf-8", opener=private) as file:
            json.dump(record, file, indent=2)
            file.write("\n")
        os.replace(partial, target)
        return record


def trun_runs(worktree: Path) -> list[dict[str, Any]]:
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    inside = worktree.resolve()
    found = []
    for path in sorted((Path(base) / "terminal" / "runs").glob("*.cmd")):
        fields = _run_fields(path)
        named = Path(fields.get("folder", ""))
        if not named.is_absolute() or not named.resolve().is_relative_to(inside):
            continue
        pid = fields.get("pid", "")
        found.append(
            {
                "run": path.stem,
                "folder": str(named.resolve()),
                "pid": int(pid) if pid.isdigit() else None,
                "written": path.stat().st_mtime,
            }
        )
    return found


def process_target(pid: int) -> str:
    return f"{pid}@{time.time():.3f}"


def linked_worktree(folder: str) -> Path:
    asked = ["--path-format=absolute", "--git-dir", "--git-common-dir", "--show-toplevel"]
    try:
        result = subprocess.run(
            ["git", "-C", folder, "rev-parse", *asked],
            capture_output=True,
            text=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
        )
    except OSError as error:
        raise GitNotStarted(not_started("git", error, "git is not on PATH, so STEER-IT cannot tell a linked worktree. Install git")) from None
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) != 3:
        raise LifecycleError(f"{folder} is not in a git repository. Start in a linked worktree, or leave out --ends-worktree")
    own, common, top = (Path(line).resolve() for line in lines)
    if own == common:
        raise LifecycleError(
            f"{top} is a main checkout, not a linked worktree. STEER-IT removes only a linked worktree; leave out --ends-worktree"
        )
    return top


def ended_before(session: str, moment: float) -> bool:
    path = folder() / f"{session}.json"
    try:
        record = Book(folder()).read(session)
        return bool(record) and record["state"] == "ended" and path.stat().st_mtime < moment
    except (SourceError, OSError):
        return False


def started_by(pid: int, booked: object) -> bool:
    if isinstance(booked, bool) or not isinstance(booked, int | float) or not math.isfinite(booked):
        return False
    started = _started(pid)
    return started is not None and started <= booked + START_SLACK


def ancestors(pid: int) -> list[int]:
    found = []
    while pid > 1 and len(found) < 64:
        try:
            pid = int(Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            break
        found.append(pid)
    return found


def of_codex(process: int) -> str | None:
    with book() as kept:
        records = [kept.read(path.stem) for path in sorted(folder().glob("codex-p*.json"))]
    open_by_pid = {record["pid"]: record for record in records if record and record["state"] != "ended"}
    for pid in [process, *ancestors(process)]:
        record = open_by_pid.get(pid)
        if record is not None:
            return record["session"] if started_by(pid, record.get("booked")) else None
    return None


def end_process(target: str) -> None:
    pid, _, booked = target.partition("@")
    if not pid.isdigit() or not _is_booked(booked):
        raise LifecycleError(f"process {target} names no booked time, so STEER-IT cannot prove it is the same process")
    if int(pid) in _own():
        raise LifecycleError(f"process {pid} is STEER-IT itself or its shell")
    if not _is_process(int(pid), float(booked)):
        raise ProcessLookupError(pid)
    os.killpg(int(pid), signal.SIGTERM)


def end_worktree(target: str) -> None:
    worktree = Path(target)
    if not worktree.is_dir():
        raise FileNotFoundError(target)
    runs = list(_running(worktree))
    if others := _stays_alive(worktree, runs):
        raise LifecycleError(f"{', '.join(others)} works in it, so it stays and STEER-IT ended none of its runs. {by_hand(worktree)}")
    ended = 0
    for run in runs:
        try:
            os.killpg(run, signal.SIGTERM)
            ended += 1
        except ProcessLookupError:
            pass
    if others := _stays_alive(worktree, []):
        raise LifecycleError(f"{', '.join(others)} works in it, so it stays. STEER-IT ended {ended} of its runs. {REMOVE.format(target=shlex.quote(target))}")
    result = subprocess.run(
        ["git", "-C", target, "worktree", "remove", target],
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        reason = (result.stderr or result.stdout).strip() or f"git worktree remove {target} failed"
        raise LifecycleError(f"{reason} (the worktree stays; STEER-IT ended {ended} of its runs before git refused)")


def by_hand(worktree: Path) -> str:
    runs = ", ".join(f"{run} (end it: kill -- -{pid})" for pid, run in _running(worktree).items())
    return f"{f'Background runs that go on: {runs}. ' if runs else ''}{REMOVE.format(target=shlex.quote(str(worktree)))}"


def _running(worktree: Path) -> dict[int, str]:
    return {run["pid"]: run["run"] for run in trun_runs(worktree) if run["pid"] and _is_run(run["pid"], run["written"], worktree)}


def _stays_alive(worktree: Path, runs: list[int]) -> list[str]:
    until = time.monotonic() + LEAVES_WITHIN
    while True:
        known = processes.every()
        apart = {each.pid for run in runs for each in processes.tree(run, known)} | {pid for pid in _own() if pid == os.getpid() or not seen.vendor(pid)}
        found = [process for process in known.values() if process.pid not in apart and process.group not in runs and _works_in(process.pid, worktree)]
        if not found or time.monotonic() > until:
            return [f"{seen.clean(process.name, 40)} (process {process.pid})" for process in found]
        time.sleep(0.05)


def stop_would_end(tool: str, name: str, conversation: str) -> list[str]:
    try:
        return would_end(Book(folder()).booked(tool, name, conversation))
    except OSError as error:
        raise LifecycleError(f"STEER-IT cannot read its records: {error.strerror}") from None


def would_end(session: str) -> list[str]:
    try:
        record = Book(folder()).read(session)
    except OSError as error:
        raise LifecycleError(f"STEER-IT cannot read its record of {session}: {error.strerror}") from None
    found = []
    for effect in record["effects"] if record else []:
        kind, target = effect["kind"], effect["target"]
        if effect["undone"]:
            continue
        if kind == "child":
            found += would_end(target)
        elif kind == "worktree":
            place = Path(target)
            found += [f"the background run {run['run']} in its worktree" for run in trun_runs(place) if run["pid"] and _is_run(run["pid"], run["written"], place)]
        elif kind == "process":
            pid, _, booked = target.partition("@")
            if pid.isdigit() and _is_booked(booked) and _is_process(int(pid), float(booked)):
                found.append(f"process {pid}, which it started")
    return found


UNDO = {"worktree": end_worktree, "process": end_process}
START_SLACK = 2.0
LEAVES_WITHIN = 3.0
REMOVE = "When nothing works in it any more, remove it: git worktree remove {target}"


def _run_fields(path: Path) -> dict[str, str]:
    fields = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        name, _, value = line.partition(": ")
        if name == "command":
            break
        fields.setdefault(name, value)
    return fields


def _is_run(pid: int, written: float, worktree: Path) -> bool:
    return pid not in _own() and _is_process(pid, written) and _works_in(pid, worktree)


def _own() -> set[int]:
    return {os.getpid(), os.getpgrp(), os.getsid(0)}


def _is_process(pid: int, since: float) -> bool:
    try:
        if os.getpgid(pid) != pid:
            return False
    except OSError:
        return False
    started = _started(pid)
    return started is not None and started <= since + START_SLACK


def _is_booked(text: str) -> bool:
    try:
        value = float(text)
    except ValueError:
        return False
    return math.isfinite(value) and value <= time.time() + START_SLACK


def _started(pid: int) -> float | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        boot = next(line for line in Path("/proc/stat").read_text(encoding="utf-8").splitlines() if line.startswith("btime "))
    except (OSError, StopIteration):
        return None
    ticks = int(stat.rpartition(")")[2].split()[19])
    return int(boot.split()[1]) + ticks / os.sysconf("SC_CLK_TCK")


def _works_in(pid: int, worktree: Path) -> bool:
    try:
        return Path(os.readlink(f"/proc/{pid}/cwd")).resolve().is_relative_to(worktree.resolve())
    except OSError:
        return False


def _checked(session: str) -> str:
    tool, _, name = session.partition("-")
    try:
        if key(tool, name) == session:
            return session
    except SourceError:
        pass
    raise LifecycleError(f"{session} is not a session key; build it with lifecycle.key(tool, name)")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _path_to_ending(state: str) -> tuple[str, ...]:
    return {
        "pending": ("starting", "failed", "ending"),
        "starting": ("failed", "ending"),
        "active": ("ending",),
        "failed": ("ending",),
    }.get(state, ())
