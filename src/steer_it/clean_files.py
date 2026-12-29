import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from steer_it import clean_git, clean_mounts
from steer_it.clean_git import Tree

CACHES = frozenset({".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"})
TAG, SIGNATURE = "CACHEDIR.TAG", b"Signature: 8a477f597d28d172789f06886806bc55"
SECRET = re.compile(r"\.env(\..*)?", re.IGNORECASE)
PATTERN = re.compile(r".*\.(example|sample|template)", re.IGNORECASE)
BARE = frozenset({"HEAD", "objects", "refs"})
LINK, SKIPPED = b"160000", b"S"
MOST_SAVED = 100_000_000
BLOCK = 512


class Unproved(Exception):
    pass


@dataclass
class Files:
    size: int = 0
    saved: list[str] = field(default_factory=list)
    saved_size: int = 0


def check(tree: Tree, main: Path) -> Files:
    named, ignored = tracked(tree.path)
    if mounted := clean_mounts.inside(tree.path):
        raise Unproved(f"another folder is mounted in it at {clean_git.shown(mounted)}")
    found = Files()
    top = os.lstat(tree.path)
    committed = {str(folder) for path in named for folder in Path(path).parents}
    for path, about, cache in _walk(tree.path, "", False, top.st_dev, committed):
        found.size += about.st_blocks * BLOCK if about.st_nlink == 1 else 0
        if cache:
            _check_secret(path, PATTERN.fullmatch(path) is None)
        elif _below(path, ignored):
            _ignored(tree.path, main, path, about, found)
        elif not stat.S_ISDIR(about.st_mode) and path not in named and path != ".git":
            raise Unproved(f"it has a new file that Git does not list: {clean_git.shown(path)}")
    if changed := clean_git.compared(tree.path):
        raise Unproved(f"it has an unsaved change that git status does not show, in {clean_git.shown(changed[0])}")
    return found


def check_writable(top: Path) -> None:
    for folder, _, _ in os.walk(top):
        if not os.access(folder, os.W_OK | os.X_OK):
            raise Unproved(f"its folder {clean_git.shown(os.path.relpath(folder, top))} is read-only, so Git could not delete all of it")


def size(top: Path) -> int:
    found, folders = 0, [str(top)]
    while folders:
        for entry in os.scandir(folders.pop()):
            about = entry.stat(follow_symlinks=False)
            found += about.st_blocks * BLOCK if about.st_nlink == 1 else 0
            if entry.is_dir(follow_symlinks=False):
                folders.append(entry.path)
    return found


def tracked(place: Path) -> tuple[set[str], list[str]]:
    listed = [entry for entry in clean_git.run(place, "ls-files", "-v", "-s", "-z").stdout.split(b"\0") if entry]
    if any(entry[2:].startswith(LINK) for entry in listed):
        raise Unproved("it holds a submodule, and STEER-IT does not look into it")
    if hidden := [entry for entry in listed if entry[:1].islower() or entry[:1] == SKIPPED]:
        raise Unproved(f"Git is told not to look at {len(hidden)} of its files, so changes there would not show")
    paths = b"\0".join(entry.partition(b"\t")[2] for entry in listed) + b"\0"
    if listed and (filtered := [path for name in ("filter", "ident") for path in clean_git.attribute(place, name, paths)]):
        raise Unproved(f"a filter of Git changes {len(filtered)} of its files, such as {clean_git.shown(filtered[0])}, so a change there may not show")
    entries = _status(place)
    changed = [entry for entry in entries if entry[:2] != b"!!"]
    if changed:
        raise Unproved(f"it has {len(changed)} unsaved or new file{'s' if len(changed) > 1 else ''}, such as {clean_git.shown(os.fsdecode(changed[0][3:]))}")
    return {os.fsdecode(entry.partition(b"\t")[2]) for entry in listed}, [os.fsdecode(entry[3:]).rstrip("/") for entry in entries]


def _status(place: Path) -> list[bytes]:
    out = clean_git.run(place, "-c", "status.renames=false", "status", "--porcelain", "-z", "--untracked-files=all", "--ignored=matching", "--ignore-submodules=none").stdout
    return [entry for entry in out.split(b"\0") if entry]


def _below(path: str, ignored: list[str]) -> bool:
    return any(path == one or path.startswith(one + "/") for one in ignored)


def _walk(top: Path, below: str, cache: bool, device: int, committed: set[str]) -> Iterator[tuple[str, os.stat_result, bool]]:
    try:
        entries = sorted(os.scandir(top / below), key=lambda entry: entry.name)
    except OSError:
        raise Unproved(f"its folder {clean_git.shown(below or '.')} cannot be read") from None
    names = {entry.name for entry in entries}
    if below and (".git" in names or BARE <= names):
        raise Unproved(f"another Git repository lies in it at {clean_git.shown(below)}")
    cache = cache or (bool(below) and below not in committed and _tagged(top / below, entries))
    for entry in entries:
        path = f"{below}/{entry.name}" if below else entry.name
        about = entry.stat(follow_symlinks=False)
        if about.st_dev != device:
            raise Unproved(f"another disk is mounted in it at {clean_git.shown(path)}")
        if stat.S_ISDIR(about.st_mode):
            yield from _walk(top, path, cache or (entry.name in CACHES and path not in committed), device, committed)
        yield path, about, cache


def _tagged(folder: Path, entries: list[os.DirEntry[str]]) -> bool:
    if not any(entry.name == TAG and entry.is_file(follow_symlinks=False) for entry in entries):
        return False
    try:
        with open(folder / TAG, "rb") as file:
            return file.read(len(SIGNATURE)) == SIGNATURE
    except OSError:
        return False


def _check_secret(path: str, is_real: bool = True) -> None:
    if is_real and SECRET.fullmatch(Path(path).name):
        raise Unproved(f"it holds {clean_git.shown(path)}, which can hold secrets that exist only here")


def _ignored(top: Path, main: Path, path: str, about: os.stat_result, found: Files) -> None:
    _check_secret(path)
    if not (stat.S_ISREG(about.st_mode) or stat.S_ISLNK(about.st_mode)) or (_plain(main, path) and _same(top / path, main / path)):
        return
    found.saved.append(path)
    found.saved_size += about.st_size
    if found.saved_size > MOST_SAVED:
        raise Unproved(f"it holds more than {MOST_SAVED // 1_000_000} MB of ignored files that are no known cache, such as {clean_git.shown(path)}")


def _plain(main: Path, path: str) -> bool:
    return os.path.realpath((main / path).parent) == os.path.join(os.path.realpath(main), os.path.dirname(path)).rstrip("/")


def _same(one: Path, other: Path) -> bool:
    try:
        if one.is_symlink() or other.is_symlink():
            return one.is_symlink() and other.is_symlink() and one.readlink() == other.readlink()
        if not other.is_file() or one.stat().st_size != other.stat().st_size:
            return False
        with open(one, "rb") as left, open(other, "rb") as right:
            while part := left.read(1 << 20):
                if part != right.read(1 << 20):
                    return False
        return True
    except OSError:
        return False
