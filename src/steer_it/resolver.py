import contextlib
import os
import shlex
import tomllib
from collections.abc import Iterable
from pathlib import Path

from steer_it.session import SourceError, state_folder

FILE = Path(".steer-it") / "workspace.toml"
LEGACY_FILE = Path(".steerly") / "workspace.toml"
OLD_FILE = Path(".scripts") / "projects.toml"
EMPTY = "version = 1\n"
SAVED = "workspace"
PRIVATE = Path(".steer-it-private")
LESSONS, OVERSEER = "lessons", "overseer"
EARLIER = {LESSONS: Path(".orchestrator") / LESSONS, OVERSEER: Path(".basicly-local") / OVERSEER}
LESSONS_MARKER = "orch-lessons-root"
IGNORE_ALL = b"*\n"


class NoWorkspace(SourceError):
    next_step = "steer workspace init FOLDER"


class OldWorkspace(SourceError):
    pass


class NoCheckout(SourceError):
    pass


def above(start: Path) -> list[Path]:
    here = start.resolve()
    return [here, *here.parents]


def _git_folder(folder: Path) -> tuple[Path, bool]:
    marker = folder / ".git"
    if not marker.is_file():
        return marker.resolve(), False
    try:
        target = (folder / marker.read_text(encoding="utf-8").removeprefix("gitdir:").strip()).resolve()
    except (OSError, ValueError) as error:
        raise SourceError(f"STEER-IT cannot read the .git file of {folder.name} ({type(error).__name__})") from None
    linked = target.parent.name == "worktrees" and not (target / "objects").is_dir()
    return (target.parent.parent if linked else target), linked


def repository(folder: Path) -> Path:
    return _git_folder(folder)[0]


def checkout(folder: Path) -> Path:
    common, linked = _git_folder(folder)
    if not linked:
        return folder
    if common.name != ".git":
        raise NoCheckout(f"{folder} is a git worktree, and STEER-IT finds no main checkout for it. Start in the main checkout of the workspace")
    return common.parent


def saved() -> Path:
    place = state_folder() / SAVED
    if not place.is_file():
        raise FileNotFoundError(SAVED)
    return Path(os.fsdecode(place.read_bytes().removesuffix(b"\n")))


def private_places(start: Path) -> list[Path]:
    return list(dict.fromkeys([*above(workspace(start)), *above(start)]))


def workspace_file(root: Path) -> Path:
    current = root / FILE
    legacy = root / LEGACY_FILE
    return legacy if not current.exists() and legacy.is_file() else current


def private_folder(root: Path, name: str) -> Path:
    current, earlier = root / PRIVATE / name, root / EARLIER[name]
    return current if current.is_dir() or not _in_use(earlier, name) else earlier


def _in_use(earlier: Path, name: str) -> bool:
    return (earlier / LESSONS_MARKER).is_file() if name == LESSONS else earlier.is_dir()


def has_private_folder(root: Path) -> bool:
    try:
        return _ignores_all(root / PRIVATE / ".gitignore") and all(folder.is_dir() for folder in _private_folders(root))
    except OSError:
        return False


def _ignores_all(ignore: Path) -> bool:
    return ignore.is_file() and not ignore.is_symlink() and ignore.stat().st_size == len(IGNORE_ALL) and ignore.read_bytes() == IGNORE_ALL


def _private_folders(root: Path) -> list[Path]:
    top = root / PRIVATE
    return [top, *(top / name for name in EARLIER if not _in_use(root / EARLIER[name], name))]


def make_private_folder(root: Path) -> None:
    top = root / PRIVATE
    for place in (top, *(top / name for name in EARLIER)):
        if place.is_symlink() or (place.exists() and not place.is_dir()):
            raise SourceError(f"STEER-IT refuses {place}: it is not a folder of its own. Move it away, then run the command again")
    ignore = top / ".gitignore"
    try:
        for folder in _private_folders(root):
            if not folder.is_dir():
                folder.mkdir(mode=0o700, exist_ok=True)
            if folder.stat().st_mode & 0o777 != 0o700:
                folder.chmod(0o700)
        if not _ignores_all(ignore):
            whole = top / f".gitignore.{os.getpid()}"
            whole.write_bytes(IGNORE_ALL)
            os.replace(whole, ignore)
    except OSError as error:
        raise SourceError(f"STEER-IT cannot make the private folder {top}: {error.strerror or type(error).__name__}") from None


def refuse_two_folders(root: Path, names: Iterable[str] = tuple(EARLIER)) -> None:
    for name in names:
        earlier, used = root / EARLIER[name], root / PRIVATE / name
        if used.is_dir() and _in_use(earlier, name):
            raise SourceError(f"{earlier} and {used} both exist, and STEER-IT uses only the second. Read both, keep the files that are yours in the second, move the first away, then run the command again")


def workspaces(start: Path) -> list[Path]:
    found = _holders(start, FILE)
    return list(dict.fromkeys([*found, *(root for main in _mains(start) for root in _holders(main, FILE))])) if found else []


def workspace(start: Path) -> Path:
    found = workspaces(start)
    if not found:
        if old := _holders(start, OLD_FILE):
            raise OldWorkspace(f"the workspace {old[0]} has no {FILE}. STEER-IT no longer reads {OLD_FILE}. Run steer workspace init {shlex.quote(str(old[0]))}, then copy the [[project]] entries into {FILE}", next_step=f"steer workspace init {shlex.quote(str(old[0]))}")
        raise NoWorkspace(f"no STEER-IT workspace at or above {start}: no folder holds {FILE}. Make one with: steer workspace init FOLDER")
    if len(found) > 1:
        raise SourceError(f"two STEER-IT workspaces hold {start}: {found[0]} and {found[1]}. Keep one {FILE} and remove the other")
    if not workspace_file(found[0]).is_file():
        raise NoWorkspace(f"the main checkout {found[0]} has no {FILE}. Make it with: steer workspace init {shlex.quote(str(found[0]))}", next_step=f"steer workspace init {shlex.quote(str(found[0]))}")
    projects(found[0])
    return found[0]


def _mains(start: Path) -> list[Path]:
    mains = [start.resolve()]
    for place in mains:
        for folder in above(place):
            with contextlib.suppress(NoCheckout):
                main = checkout(folder)
                mains += [main] if main not in mains else []
    return mains


def _holders(start: Path, name: Path) -> list[Path]:
    found = []
    for folder in above(start):
        holds = (workspace_file(folder) if name == FILE else folder / name).is_file()
        try:
            main = checkout(folder)
        except NoCheckout:
            if holds:
                raise
            continue
        if holds or (workspace_file(main) if name == FILE else main / name).is_file():
            found.append(main)
    return list(dict.fromkeys(found))


def _read(root: Path) -> dict:
    try:
        return tomllib.loads(workspace_file(root).read_text(encoding="utf-8"))
    except OSError as error:
        raise SourceError(f"STEER-IT cannot read {FILE} of the workspace {root.name}: {error.strerror or type(error).__name__}") from None
    except ValueError:
        raise SourceError(f"{FILE} of the workspace {root.name} is not a TOML file in UTF-8") from None


def setting(root: Path, table: str, key: str) -> str:
    held = _read(root).get(table)
    value = held.get(key) if isinstance(held, dict) else None
    if value and table == "goal" and workspace_file(root) != root / FILE:
        raise SourceError(f"STEER-IT does not use the section [goal] of the old file {LEGACY_FILE} in the workspace {root.name}, because a tool could have written that file. Read it first, then move it to {FILE}")
    return value.strip() if isinstance(value, str) else ""


def projects(root: Path) -> list[str]:
    listed = _read(root).get("project", [])
    paths = [entry.get("path") if isinstance(entry, dict) else None for entry in listed] if isinstance(listed, list) else [None]
    return [_inside(root, path) for path in paths]


def _inside(root: Path, path: object) -> str:
    if not isinstance(path, str) or not path or not path.isprintable():
        raise SourceError(f'{FILE} of the workspace {root.name} has a project without a path. Write each one as [[project]] with path = "FOLDER"')
    top = root.resolve()
    if Path(path).is_absolute() or top not in (top / path).resolve().parents:
        raise SourceError(f"the project {path} in {FILE} is not a folder below the workspace {root.name}. Move it there, or remove its entry")
    return path
