import hashlib
import os
import resource
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from steer_it import resolver
from steer_it.session import SourceError

PRIVATE = (".basicly-local", ".orchestrator", str(resolver.PRIVATE))
CATALOG = ("agents", "fragments", "permissions", "skills")
CATALOG_FILE = "markdownlint-generated.yaml"
HELD = [f":(glob)**/{name}{below}" for name in PRIVATE for below in ("", "/**")]
NOT_CATALOG = [*HELD, *(f":(exclude,glob)**/{PRIVATE[0]}/{name}" for name in (*(f"{folder}/**" for folder in CATALOG), CATALOG_FILE))]
NESTED = [f":(glob)**/{outer}/**/{inner}{below}" for outer in PRIVATE for inner in PRIVATE for below in ("", "/**")]
LINK, MODULE, PROGRAM = "120000", "160000", "100755"
OURS = (b"0", b"2")
BARE = {"HEAD", "objects", "refs"}
DATA = {*BARE, "index", "packed-refs", "reftable"}
SECONDS = 30
SPARE = 256
MOST = 8000
QUIET = {"GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_OPTIONAL_LOCKS": "0"}


@dataclass(frozen=True)
class Folders:
    place: Path
    own: Path
    common: Path


@dataclass(frozen=True)
class File:
    place: Path
    mode: str
    blob: str


def own(start: Path) -> Folders | None:
    return next((found for folder in resolver.above(start) if (found := _folders(folder)) and _is_repository(found)), None)


def granted(start: Path) -> Folders | None:
    mine, root = own(start), resolver.workspace(start).resolve()
    if not mine or root == Path.home().resolve():
        return mine
    place = mine.place.resolve()
    return mine if place not in (root, *root.parents) or start.resolve() == root == place else None


def trees(mine: Folders) -> list[Path]:
    main, named = mine.common.parent, _work_tree(mine)
    other = named and (mine.common / named).resolve() != main and main != mine.place.resolve()
    return [tree for tree in _trees(mine) if tree != main or not other]


def is_unnamed(mine: Folders) -> bool:
    return mine.own == mine.common and mine.own.name != ".git" and not _work_tree(mine)


def held(top: Path) -> tuple[list[Path], list[File]]:
    rows = [row for row in _git(top, "ls-files", "--stage", "-z").split(b"\0")[:-1] if row.partition(b"\t")[0].split()[2] in OURS]
    listed = {path: entry for path, entry in _entries(b"".join(row + b"\0" for row in rows), 1).items() if not {*Path(path).parts} & {*PRIVATE, ".git"}}
    same = {top / path for path, (mode, blob) in listed.items() if _is_blob(top / path, mode, blob)}
    parents = {above for place in same for above in place.parents if above != top and above.is_relative_to(top)}
    return sorted(_whole(top, same, parents)[1]), [File(top / path, mode, blob) for path, (mode, blob) in sorted(listed.items()) if top / path not in same and os.path.lexists(top / path)]


def _is_blob(place: Path, mode: str, blob: str) -> bool:
    try:
        if place.is_symlink() or not place.is_file():
            data = os.fsencode(os.readlink(place)) if mode == LINK else None
        else:
            data = place.read_bytes() if mode != LINK else None
    except OSError:
        return False
    return data is not None and blob in (_named(data, blob), _named(data.replace(b"\r\n", b"\n"), blob))


def _named(data: bytes, blob: str) -> str:
    return hashlib.new("sha1" if len(blob) == 40 else "sha256", b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _whole(folder: Path, same: set[Path], parents: set[Path]) -> tuple[bool, list[Path]]:
    whole, found = True, []
    for entry in folder.iterdir():
        if entry in same:
            found.append(entry)
        elif entry in parents and not entry.is_symlink():
            all_of_it, below = _whole(entry, same, parents)
            whole, found = whole and all_of_it, [*found, *([entry] if all_of_it else below)]
        else:
            whole = False
    return whole, found


def not_one_project(mine: Folders, top: Path) -> str:
    todo = [top]
    while todo:
        folder = todo.pop()
        if folder in (mine.common, mine.own):
            continue
        try:
            with os.scandir(folder) as entries:
                below = {entry.name: entry.is_dir(follow_symlinks=False) for entry in entries}
            found = _folders(folder) if ".git" in below and folder != top else None
        except (OSError, SourceError):
            return f"STEER-IT cannot read {printable(str(folder.relative_to(top)))} and so cannot tell if it is another repository"
        if BARE <= {*below} or (found and not found.common.is_relative_to(mine.common)):
            return f"{printable(str(folder.relative_to(top)))} is not part of its repository"
        todo += [folder / name for name, is_folder in sorted(below.items(), reverse=True) if is_folder and name not in (*PRIVATE, ".git")]
    return ""


def broken(start: Path, mine: Folders) -> Path | None:
    below = [folder for folder in resolver.above(start) if folder != mine.place.resolve() and folder.is_relative_to(mine.place.resolve())]
    return next((folder for folder in below if os.path.lexists(folder / ".git")), None)


def belongs(mine: Folders) -> bool:
    if mine.own == mine.common == mine.place.resolve() / ".git":
        return True
    try:
        if mine.own != mine.common:
            back = (mine.own / (mine.own / "gitdir").read_text(encoding="utf-8").strip()).resolve()
            return mine.own.parent == mine.common / "worktrees" and back == mine.place.resolve() / ".git"
        return (mine.own / _work_tree(mine)).resolve() == mine.place.resolve()
    except (OSError, ValueError):
        return False


def _work_tree(mine: Folders) -> str:
    each = _setting(mine, "config", "--type=bool", "--default=false", "--get", "extensions.worktreeConfig") == "true"
    named = _setting(mine, "config.worktree", "--default=", "--get", "core.worktree") if each else ""
    return named or _setting(mine, "config", "--default=", "--get", "core.worktree")


def _setting(mine: Folders, name: str, *words: str) -> str:
    place = mine.common / name
    return _git(mine.place, "config", "--file", str(place), "--no-includes", *words, inside=Path("/")).decode().strip() if place.is_file() else ""


def hidden(start: Path, opened: Iterable[Path] = ()) -> list[Path]:
    mine = granted(start)
    return sorted({place for found in (*_all(start), *_neighbours(start, mine, [folder.resolve() for folder in opened])) if not mine or found.common != mine.common for place in (found.common, found.own)})


def _neighbours(start: Path, mine: Folders | None, opened: list[Path]) -> list[Folders]:
    here, root = start.resolve(), resolver.workspace(start).resolve()
    if root == Path.home().resolve():
        return []
    places = [(root / name).resolve() for name in resolver.projects(root)]
    closed = [place for place in places if place not in opened and (here == root or not place.is_relative_to(here))]
    ours = [root, *([mine.common] if mine else [])]
    shared = {found.common for folder in opened if (found := _folders(folder)) and belongs(found)}
    apart = [found for place in closed if (found := _folders(place)) and found.common not in shared and not any(found.common.is_relative_to(folder) for folder in ours)]
    apart = [found for found in apart if found.common.exists() or found.own.exists()]
    if other := next((found for found in apart if not belongs(found)), None):
        raise SourceError(f"the Git data of the project {printable(other.place.name)} is in {printable(str(other.common))}, which does not name this project as its own, so STEER-IT cannot tell what it has to hide from the tool. Look at {printable(str(other.place / '.git'))} first, because a tool could have changed it. Only when this is really the Git folder of the project, run git config core.worktree {printable(str(other.place))} there, or git worktree repair in its main checkout when the project is a worktree. Then start again.")
    return apart


def naming(root: Path, place: Path) -> str:
    names = [name for name in resolver.projects(root) if (found := _folders(root / name)) and place in (found.own, found.common)]
    return f"the project {printable(names[0])} in the list" if names else "a folder at or above the start folder"


def kept(start: Path, opened: Iterable[Path] = ()) -> list[Path]:
    mine = granted(start)
    closed = hidden(start, opened)
    return sorted({place for place in (mine.common, mine.own) if any(place.is_relative_to(folder) for folder in closed)}) if mine else []


def private_folders(start: Path) -> list[Path]:
    resolver.make_private_folder(resolver.workspace(start))
    places = [*resolver.private_places(start), *(tree for found in _all(start) for tree in _worktrees(found))]
    return list(dict.fromkeys((place / name).resolve() for place in places for name in PRIVATE if (place / name).is_dir()))


def check(start: Path) -> None:
    mine = own(start)
    if not mine:
        return
    _refuse_foreign_data(mine)
    for places in (NOT_CATALOG, NESTED):
        held = _git(mine.place, "rev-list", "--all", "--reflog", "--full-history", "--max-count=1", "--", *places).decode().strip()
        if not held:
            continue
        first = _first(_git(mine.place, "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-m", "-z", held, "--", *places))
        raise SourceError(f"the Git history of {printable(mine.place.name)} holds private files, first {first} in commit {held[:12]}. The tool could read them with git show. Start it in a project with a repository of its own, or use Claude Code here.")
    for kind, _, name in (row.rpartition(" ") for row in _git(mine.place, "for-each-ref", "--format=%(objecttype) %(*objecttype) %(refname)").decode(errors="replace").splitlines()):
        if kind.split()[-1] != "commit":
            raise SourceError(f"{printable(name)} in Git of {printable(mine.place.name)} names no commit, so STEER-IT cannot check it for private files. Remove it, or use Claude Code here.")
    for tree in _trees(mine):
        if staged := _git(tree, "ls-files", "-z", "--", *NOT_CATALOG) or _git(tree, "ls-files", "-z", "--", *NESTED):
            raise SourceError(f"{printable(tree.name)} has private files staged in Git, first {_first(staged)}. Take them out with git rm -r --cached PATH, then start again. Git keeps their text as an unnamed object until git gc removes it.")


def _refuse_foreign_data(mine: Folders) -> None:
    name, objects = printable(mine.place.name), mine.common / "objects"
    borrowed = objects / "info" / "alternates"
    try:
        entries = [entry for entry in (mine.common / "worktrees").iterdir() if entry.is_dir()] if (mine.common / "worktrees").is_dir() else []
        for folder in dict.fromkeys((mine.common, mine.own, *entries)):
            for place in sorted(folder.iterdir()):
                if (place.name in DATA or place.name.startswith("sharedindex.")) and (link := _link_in(place, mine.common / "refs")):
                    raise SourceError(f"{printable(str(link))} in the Git data of {name} is a link, so Git could show the tool files of another project. A tool could have made this link. Do not copy what it names. Remove the link, put the file or folder back from a backup or clone the project again from its original address, not from this folder. Then start again.")
        lines = [line for line in borrowed.read_bytes().split(b"\n") if line and not line.startswith(b"#")] if borrowed.exists() else []
        rows = _git(mine.place, "config", "--file", str(mine.common / "config"), "--list", "-z", inside=Path("/")).decode(errors="replace").split("\0") if (mine.common / "config").exists() else []
        names_refs = any(key == "extensions.refstorage" and value.lower() not in ("files", "reftable") for key, _, value in (row.partition("\n") for row in rows))
    except (OSError, ValueError) as error:
        raise SourceError(f"STEER-IT cannot read the Git data of {name} ({type(error).__name__}), so it cannot tell if they are its own. Make them readable, then start again.") from None
    if lines:
        raise SourceError(f"{printable(str(borrowed))} lets {name} use Git objects from another place, so Git could show the tool files of another project. If you made this repository with git clone --shared or --reference, clone it again from its original address, not from this folder, and without this option. If not, a tool could have made this file: remove it. Do not run git repack before that, because it can copy the other objects into {name}. Then start again.")
    if names_refs:
        raise SourceError(f"extensions.refStorage in {printable(str(mine.common / 'config'))} names another place for the branches of {name}, so Git could show the tool files of another project. A tool could have written it. Look at this file, take the setting out if you did not write it, then start again.")


def _link_in(place: Path, refs: Path) -> Path | None:
    todo = [place]
    while todo:
        one = todo.pop()
        if one.is_symlink():
            if not one.resolve().is_relative_to(refs):
                return one
        elif one.is_dir():
            with os.scandir(one) as entries:
                todo += [Path(entry.path) for entry in entries if entry.is_symlink() or entry.is_dir(follow_symlinks=False)]
    return None


def committed(start: Path, private: list[Path]) -> list[File]:
    mine = granted(start)
    if not mine:
        return []
    return [file for tree in _trees(mine) for file in _committed(tree, private)]


def _committed(top: Path, private: list[Path]) -> list[File]:
    inside = [str(folder.relative_to(top)) for folder in private if folder.is_relative_to(top)]
    if not inside:
        return []
    staged = _entries(_git(top, "ls-files", "--stage", "-z", "--", *(f":(literal){folder}" for folder in inside)), 1)
    if not staged:
        return []
    if not _git(top, "rev-list", "--all", "--max-count=1") or staged != _entries(_git(top, "ls-tree", "-r", "-z", "HEAD", "--", *inside), 2):
        raise SourceError(f"{printable(top.name)} has staged changes in {printable(' or '.join(inside))}. Commit them or take them out of the index, then start again.")
    return [File(top / path, mode, blob) for path, (mode, blob) in staged.items()]


def written(start: Path, files: list[File], is_changed: bool = False) -> list[str]:
    command, option = [], "--ro-bind-data" if is_changed else "--file"
    what, advice = ("changed files of the workspace", "commit your changes") if is_changed else ("committed files of basicly", "remove worktrees that you no longer need")
    contents = _contents(start, {file.blob for file in files if file.mode != MODULE})
    if sum(5 if file.mode == PROGRAM else 3 for file in files) > MOST:
        raise SourceError(f"there are {len(files)} {what}, more than bubblewrap can show the tool. {advice.capitalize()}, then start again.")
    _room_for(len(files), what, advice)
    for file in files:
        place = str(file.place)
        if file.mode == MODULE:
            command += ["--dir", place]
            continue
        content = contents[file.blob]
        if file.mode == LINK:
            command += ["--symlink", os.fsdecode(content), place]
            continue
        handle = os.memfd_create("steer-it", 0)
        with os.fdopen(os.dup(handle), "wb") as store:
            store.write(content)
        os.lseek(handle, 0, os.SEEK_SET)
        command += [*(["--perms", "0755"] if file.mode == PROGRAM else []), option, str(handle), place]
    return command


def _contents(start: Path, blobs: set[str]) -> dict[str, bytes]:
    listed = _git(start, "cat-file", "--batch", given="".join(f"{blob}\n" for blob in blobs).encode()) if blobs else b""
    found = {}
    while listed:
        about, _, rest = listed.partition(b"\n")
        blob, kind, *size = about.decode().split()
        if kind != "blob":
            raise SourceError(f"Git has no file text for the object {blob} ({kind}), so STEER-IT cannot show the committed files to the tool. Check the repository with git fsck.")
        found[blob], listed = rest[: int(size[0])], rest[int(size[0]) + 1 :]
    return found


def _room_for(count: int, what: str, advice: str) -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    needed = len(os.listdir("/proc/self/fd")) + count + SPARE
    if soft != resource.RLIM_INFINITY and soft < needed:
        if hard != resource.RLIM_INFINITY and hard < needed:
            raise SourceError(f"the tool needs {needed} open files for the {what}, and the limit is {hard}. Raise it with ulimit -Hn, or {advice}.")
        resource.setrlimit(resource.RLIMIT_NOFILE, (needed, hard))


def _all(start: Path) -> list[Folders]:
    return [found for folder in resolver.private_places(start) if (found := _folders(folder))]


def _folders(folder: Path) -> Folders | None:
    marker = folder / ".git"
    if not os.path.lexists(marker):
        return None
    try:
        place = (named(folder) or marker).resolve()
        shared = place / "commondir"
        return Folders(folder, place, (place / shared.read_text(encoding="utf-8").strip()).resolve() if shared.is_file() else place)
    except (OSError, ValueError) as error:
        raise SourceError(f"STEER-IT cannot read the Git folder of {printable(folder.name)} ({type(error).__name__}), so it cannot hide it.") from None


def named(folder: Path) -> Path | None:
    marker = folder / ".git"
    return folder / marker.read_text(encoding="utf-8").removeprefix("gitdir:").strip() if marker.is_file() else None


def _is_repository(found: Folders) -> bool:
    return (found.own / "HEAD").is_file() and (found.common / "objects").is_dir()


def _trees(found: Folders) -> list[Path]:
    return list(dict.fromkeys(tree.resolve() for tree in (found.place, *_worktrees(found)) if os.path.lexists(tree / ".git")))


def _worktrees(found: Folders) -> list[Path]:
    trees = [found.common.parent] if found.common.name == ".git" else []
    try:
        for named in sorted((found.common / "worktrees").glob("*/gitdir")):
            if named.parent.resolve() != named.parent:
                raise SourceError(f"the entry {printable(str(named.parent))} in the Git folder of {printable(found.place.name)} goes through a link, so STEER-IT cannot tell whose files the tool would see. Remove the link, then start again.")
            tree = (named.parent / named.read_text(encoding="utf-8").strip()).parent.resolve()
            back = _folders(tree)
            if back and back.own != named.parent.resolve():
                raise SourceError(f"Git of {printable(found.place.name)} lists the worktree {printable(str(tree))}, but that folder belongs to another worktree. In a copy of a repository, remove the entry {printable(str(named.parent))}. In a repository that was moved, run git worktree repair. Then start again.")
            trees.append(tree)
        named = _work_tree(found) if _is_repository(found) else ""
        main = (found.common / named).resolve()
        if named and (back := _folders(main)) and back.own == found.common:
            trees.append(main)
    except (OSError, ValueError) as error:
        raise SourceError(f"STEER-IT cannot read the list of worktrees of {printable(found.place.name)} ({type(error).__name__}), so it cannot hide their private folders.") from None
    return trees


def _first(listed: bytes) -> str:
    return printable(listed.split(b"\0")[0].decode(errors="replace"))


def printable(name: str) -> str:
    return "".join(letter if letter.isprintable() else "?" for letter in name)


def _entries(listed: bytes, blob: int) -> dict[str, tuple[str, str]]:
    found = {}
    for row in listed.split(b"\0")[:-1]:
        about, _, path = row.partition(b"\t")
        words = about.decode().split()
        found[os.fsdecode(path)] = (words[0], words[blob])
    return found


def _git(place: Path, *words: str, given: bytes = b"", inside: Path | None = None) -> bytes:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")} | QUIET
    try:
        return subprocess.run(["git", "-c", "core.fsmonitor=false", *words], cwd=inside or place, env=clean, input=given, capture_output=True, check=True, timeout=SECONDS).stdout
    except subprocess.TimeoutExpired:
        raise SourceError(f"the check of the Git history of {printable(place.name)} for private files did not end within {SECONDS} seconds, so STEER-IT does not start the tool. It found nothing until then. Start again when the computer has less work.") from None
    except (OSError, subprocess.SubprocessError) as error:
        raise SourceError(f"STEER-IT cannot check the Git history of {printable(place.name)} for private files (git {words[0]}: {type(error).__name__}), so it does not start the tool here.") from None
