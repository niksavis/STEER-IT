import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from steer_it import claude, clean_git, clean_mounts, codex, copilot, goal, half_way, lifecycle, needs, processes
from steer_it.clean_files import Unproved
from steer_it.clean_git import Tree
from steer_it.session import SourceError, visible

AT_REST = ("done", "stopped")
LANE = re.compile(r"basicly lane: (?P<record>[A-Za-z][\w.-]*-[\w.]+)")
AT_THE_TOP = ("ssh-agent", "gpg-agent")
MANAGER = "/init.scope"
CLOSED = "closed"
LONGEST = 60


QUOTES = re.compile(r"""["'\\]""")
SLASHES = re.compile(r"/(?:\.?/)+")


@dataclass(frozen=True)
class Worker:
    pid: int
    name: str
    places: tuple[str, ...]
    words: tuple[str, ...] = ()


@dataclass(frozen=True)
class Holder:
    name: str
    place: str
    why: str


@dataclass(frozen=True)
class Users:
    workers: tuple[Worker, ...]
    unread: tuple[Worker, ...]
    holders: tuple[Holder, ...]
    resting: frozenset[str]
    unlisted: tuple[str, ...]

    def check(self, *places: Path) -> None:
        roots = [Path(os.path.realpath(place)) for place in places]
        named = re.compile("|".join(rf"{re.escape(form)}(?![\w-])" for place in {*places, *roots} for form in _forms(place)))
        for worker in self.workers:
            if any(_inside(place, roots) for place in worker.places) or any(named.search(word) for word in worker.words):
                raise Unproved(f"{worker.name} (process {worker.pid}) works in it")
        for holder in self.holders:
            if _inside(holder.place, roots):
                raise Unproved(f"{holder.name} {holder.why}")
        if self.unread:
            raise Unproved(f"STEER-IT cannot see where {self.unread[0].name} (process {self.unread[0].pid}) works")
        if self.unlisted:
            raise Unproved(f"STEER-IT cannot see every session: {self.unlisted[0]}")


def _forms(place: Path) -> list[str]:
    homes = [home for home in {Path.home(), Path.home().resolve()} if place.is_relative_to(home)]
    return [str(place), f"{place.parent.name}/{place.name}", *(f"{start}/{place.relative_to(home)}" for home in homes for start in ("~", "$HOME", "${HOME}"))]


def _inside(place: str, roots: Iterable[Path]) -> bool:
    return bool(place) and any(Path(place).is_relative_to(root) for root in roots)


def users() -> Users:
    workers, unread = _workers()
    holders, resting, unlisted = _sessions()
    return Users(tuple(workers), tuple(unread), (*holders, *_booked()), frozenset(resting), tuple(unlisted))


def _workers() -> tuple[list[Worker], list[Worker]]:
    seen, unread = [], []
    here = clean_mounts.world("self")
    for process in processes.every().values():
        at = _living(process)
        if not at or not _is_mine(process.pid):
            continue
        name = visible(process.name)[:LONGEST]
        try:
            words = _words(at)
            seen.append(Worker(process.pid, name, clean_mounts.seen_from(here, at, _places(at, words)), tuple({form for word in words for form in (word, SLASHES.sub("/", QUOTES.sub("", word)), unquote(word))})))
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            if not _at_the_top(process):
                unread.append(Worker(process.pid, name, ()))
    return seen, unread


def _living(process: processes.Process) -> str:
    if process.state not in processes.GONE:
        return str(process.pid)
    for place in (processes.PROCESSES / str(process.pid) / "task").glob("[0-9]*"):
        try:
            state = (place / "stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()[0]
        except (OSError, IndexError):
            continue
        if state not in processes.GONE:
            return f"{process.pid}/task/{place.name}"
    return ""


def _is_mine(pid: int) -> bool:
    try:
        lines = clean_git.rows((processes.PROCESSES / str(pid) / "status").read_bytes())
    except OSError:
        return False
    return any(line.startswith("Uid:") and str(os.getuid()) in line.split()[1:] for line in lines)


def _words(at: str) -> list[str]:
    return [os.fsdecode(word) for word in (processes.PROCESSES / at / "cmdline").read_bytes().split(b"\0") if word]


def _places(at: str, words: list[str]) -> tuple[str, ...]:
    home = processes.PROCESSES / at
    here = os.readlink(home / "cwd")
    found = {here}
    for link in ("exe", *(f"fd/{name}" for name in os.listdir(home / "fd"))):
        try:
            found.add(os.readlink(home / link))
        except FileNotFoundError:
            continue
    for word in words:
        for part in {word, word.partition("=")[2], word.rpartition("=")[2], word.rpartition("file://")[2]} - {""}:
            path = os.path.join(here, part)
            found |= {os.path.normpath(path), os.path.realpath(path)}
    for line in clean_git.rows((home / "maps").read_bytes()):
        if (at := line.find("/")) > 0:
            found.add(line[at:])
    return tuple(place for place in found if place.startswith("/"))


def _at_the_top(process: processes.Process) -> bool:
    if process.name in AT_THE_TOP:
        return True
    try:
        return (processes.PROCESSES / str(process.pid) / "cgroup").read_text(encoding="utf-8").strip().endswith(MANAGER)
    except OSError:
        return False


def _sessions() -> tuple[list[Holder], set[str], list[str]]:
    holders, resting, working, unlisted = [], set(), set(), []
    try:
        for entry in claude._entries(every=True):
            name = visible(str(entry.get("name") or entry.get("sessionId") or "a session"))[:LONGEST]
            if not entry.get("pid") and entry.get("state") in AT_REST:
                resting.add(name)
                continue
            working.add(name)
            why = "works in it" if entry.get("pid") else "has no process now, but it can go on in it"
            place = _real(entry.get("cwd"))
            if place or entry.get("pid"):
                holders.append(Holder(f"the session {name}", place, why))
            else:
                unlisted.append(f"Claude Code names no folder for {name}")
    except claude.NotInstalled:
        if claude._config().is_dir():
            unlisted.append("Claude Code was used here, but its program is not on PATH")
    except SourceError as error:
        unlisted.append(visible(str(error)))
    for note_place, note in half_way.notes():
        holders.append(Holder(f"a restart of {visible(str(note.get('name') or note_place.stem))[:LONGEST]}", _real(note.get("place")), "stopped half way or still goes on"))
    for tool, source in (("Codex", codex), ("Copilot", copilot)):
        if not source._home().is_dir():
            continue
        try:
            for each in source.read():
                name, place = visible(each.name)[:LONGEST], _real(each.place)
                working.add(name)
                if place:
                    holders.append(Holder(f"the {tool} session {name}", place, "works in it"))
                else:
                    unlisted.append(f"{tool} names no folder for {name}")
        except (SourceError, OSError) as error:
            unlisted.append(visible(str(error)))
    return holders, resting - working, unlisted


def _booked() -> list[Holder]:
    found = []
    for path in sorted(lifecycle.folder().glob("*.json")):
        record = lifecycle.Book(lifecycle.folder()).read(path.stem)
        if record and record["state"] != "ended":
            found += [Holder(f"the STEER-IT record of {visible(lifecycle.typed(path.stem))[:LONGEST]}", _real(effect["target"]), f"is {record['state']} and names it") for effect in record["effects"] if effect["kind"] == "worktree" and not effect["undone"]]
    return found


def _real(place: object) -> str:
    return os.path.realpath(place) if isinstance(place, str) and place.startswith("/") else ""


def check_lock(tree: Tree) -> None:
    if tree.locked is None or LANE.fullmatch(tree.locked):
        return
    said = visible(tree.locked)[:LONGEST]
    raise Unproved(f"it is locked: {said}" if said else "it is locked, and the lock gives no reason")


def check_lane(tree: Tree, repository: Path, resting: frozenset[str]) -> None:
    if tree.locked and (lane := LANE.fullmatch(tree.locked)):
        _check_record(lane["record"], repository, resting)


def _check_record(record: str, repository: Path, resting: frozenset[str]) -> None:
    ledger = goal.Ledger(repository)
    try:
        shown = ledger.show(record)
        status = shown.get("status") or (shown.get("fields") or {}).get("status")
        if status == CLOSED:
            return
        held = next((needs._holder(entry) for entry in ledger.held() if entry.get("id") == record), None)
    except (SourceError, OSError, ValueError):
        raise Unproved(f"it is locked for the record {record}, and STEER-IT cannot read that record") from None
    if held in resting:
        return
    raise Unproved(f"it is locked for the record {record}, which is not closed" + (f" and is held by {visible(held)[:LONGEST]}" if held else ""))
