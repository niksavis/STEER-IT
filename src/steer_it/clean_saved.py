import contextlib
import fcntl
import json
import os
import re
import shutil
import tarfile
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from steer_it import clean_git
from steer_it.clean_files import Unproved
from steer_it.clean_git import GitError
from steer_it.clean_judge import Repository, Verdict
from steer_it.session import SourceError, private, state_folder

DAYS = 30
DAY = 86400
BUNDLE, ARCHIVE, ABOUT = "commits.bundle", "ignored-files.tar", "about.json"
KEY = re.compile(r"[0-9a-f]{16}")
CHUNK = 1 << 20
BUSY = "another clean-up of STEER-IT runs now. Wait until it ends"


@dataclass(frozen=True)
class Move:
    key: str
    repository: str
    old: str
    new: str
    branch: str
    tip: str
    locked: str | None
    saved: bool = False


def folder() -> Path:
    return state_folder() / "clean"


def place(key: str) -> Path:
    return folder() / "saved" / key


@contextlib.contextmanager
def alone() -> Iterator[None]:
    for name in ("saved", "moves"):
        (folder() / name).mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(folder() / ".lock", "a", opener=private) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SourceError(BUSY) from None
        yield


def note(move: Move) -> None:
    _write(folder() / "moves" / f"{move.key}.json", asdict(move))


def forget(key: str) -> None:
    (folder() / "moves" / f"{key}.json").unlink(missing_ok=True)


def moves() -> list[Move]:
    found = []
    for path in sorted((folder() / "moves").glob("*.json")):
        try:
            found.append(Move(**json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, TypeError):
            raise SourceError(f"STEER-IT cannot read {path}, the note of a removal that did not end") from None
    return found


def save(key: str, repository: Repository, tree: Path | None, branch: str, tip: str, name: str, verdict: Verdict) -> float:
    target = place(key)
    target.mkdir(mode=0o700)
    if verdict.commits:
        _bundle(target / BUNDLE, repository, verdict.commits)
    if verdict.files.saved and tree is not None:
        _archive(target / ARCHIVE, tree, verdict.files.saved)
    until = time.time() + DAYS * DAY
    _write(target / ABOUT, {"version": 1, "repository": str(repository.place), "name": name, "branch": branch, "tip": tip, "reason": verdict.reason, "commits": len(verdict.commits), "ignored_files": len(verdict.files.saved), "until": until})
    _settle(target)
    _settle(target.parent)
    return until


def until(key: str) -> float:
    try:
        return float(json.loads((place(key) / ABOUT).read_text(encoding="utf-8"))["until"])
    except (OSError, ValueError, KeyError, TypeError):
        return time.time() + DAYS * DAY


def renew(key: str) -> None:
    about = place(key) / ABOUT
    with contextlib.suppress(OSError, ValueError, TypeError):
        _write(about, json.loads(about.read_text(encoding="utf-8")) | {"until": time.time() + DAYS * DAY})


def drop(key: str) -> None:
    if KEY.fullmatch(key) and place(key).is_dir():
        shutil.rmtree(place(key))


def expire(now: float) -> int:
    gone = 0
    for path in sorted((folder() / "saved").iterdir()):
        try:
            until = json.loads((path / ABOUT).read_text(encoding="utf-8"))["until"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(until, (int, float)) and until < now:
            drop(path.name)
            gone += 1
    return gone


def day(until: float) -> str:
    return datetime.fromtimestamp(until, UTC).date().isoformat()


def _bundle(target: Path, repository: Repository, commits: tuple[str, ...]) -> None:
    shape = clean_git.text(repository.place, "rev-parse", "--show-object-format")
    with clean_git.objects_aside(repository.place) as aside:
        borrowed = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": aside["GIT_ALTERNATE_OBJECT_DIRECTORIES"]}
        home = Path(aside["GIT_OBJECT_DIRECTORY"]) / "borrow"
        clean_git.run(repository.place, "init", "--quiet", "--bare", f"--object-format={shape}", "--template=", str(home))
        ends = _ends(repository.place, commits)
        orders = "".join(f"create refs/steer-it/{number} {commit}\n" for number, commit in enumerate(ends, 1))
        clean_git.run(home, "update-ref", "--stdin", given=orders.encode(), extra=borrowed)
        clean_git.run(home, "bundle", "create", "--quiet", str(target), "--glob=refs/steer-it/*", "--not", repository.known, extra=borrowed)
        told = clean_git.run(home, "bundle", "unbundle", str(target), extra=borrowed).stdout.split()
    target.chmod(0o600)
    if {word.decode() for word in told[::2]} != set(ends):
        raise GitError("the bundle does not hold every commit that must be saved")
    _settle(target)


def _ends(place: Path, commits: tuple[str, ...]) -> list[str]:
    lines = clean_git.run(place, "rev-list", "--no-walk=unsorted", "--parents", "--stdin", given="\n".join([*commits, ""]).encode()).stdout.decode().split("\n")
    parents = {parent for line in lines for parent in line.split()[1:]}
    return [commit for commit in commits if commit not in parents]


def _archive(target: Path, tree: Path, paths: list[str]) -> None:
    with open(target, "xb", opener=private) as file, tarfile.open(fileobj=file, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for path in paths:
            archive.add(tree / path, arcname=path, recursive=False)
    _settle(target)
    check_archive(target, tree, paths)


def check_archive(target: Path, tree: Path, paths: list[str]) -> None:
    left = set(paths)
    with tarfile.open(target, mode="r:") as archive:
        for member in archive:
            left.discard(member.name)
            if not _equal(archive, member, tree / member.name):
                raise Unproved(f"its file {clean_git.shown(member.name)} changed while it was saved")
    if left:
        raise Unproved(f"its file {clean_git.shown(min(left))} could not be saved")


def _equal(archive: tarfile.TarFile, member: tarfile.TarInfo, path: Path) -> bool:
    if member.issym():
        return path.is_symlink() and os.readlink(path) == member.linkname
    source = archive.extractfile(member)
    if source is None or path.is_symlink():
        return False
    with source, open(path, "rb") as file:
        while part := source.read(CHUNK):
            if file.read(len(part)) != part:
                return False
        return not file.read(1)


def _write(path: Path, content: dict[str, object]) -> None:
    part = path.with_name(f".{path.name}.part")
    with open(part, "w", encoding="utf-8", opener=private) as file:
        json.dump(content, file, indent=2)
        file.flush()
        os.fsync(file.fileno())
    os.replace(part, path)
    _settle(path.parent)


def _settle(path: Path) -> None:
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)
