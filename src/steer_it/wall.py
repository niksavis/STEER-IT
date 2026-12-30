import contextlib
import os
import re
import shutil
import stat
import sys
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatch
from functools import cache, cached_property
from pathlib import Path

from steer_it import beside, beside_build, facts, home_view, mail, memory_place, migration, reach, repository, resolver, tracker
from steer_it.session import SourceError, state_folder

HOMES = {"claude": ("CLAUDE_CONFIG_DIR", ".claude"), "codex": ("CODEX_HOME", ".codex"), "copilot": ("COPILOT_HOME", ".copilot")}
DATA = {
    "claude": (".claude*", ".config/anthropic", ".config/claude*", ".cache/claude*", ".local/share/claude-*", ".local/state/claude*"),
    "codex": (".codex*", ".cache/.codex*", ".cache/codex*"),
    "copilot": (".copilot*", ".cache/copilot*", ".config/github-copilot"),
}
TEMPORARY = Path("/tmp")
PASSKEYS = "passkeys"
GOAL_FILES = ("confirm", "north_star")
LEDGER = Path(".basicly") / "ledger"
SYSTEM = (Path("/proc"), Path("/sys"), Path("/dev"))
SHARED_MEMORY = Path("/dev/shm")
MOST_ARGUMENTS = 8900
COPILOT_CACHES = ("COPILOT_CACHE_HOME", "COPILOT_PKG_CACHE_HOME")
LOGIN = Path("/run/user") / str(os.getuid())
OWN = ("steer-it", "steer-it-verifier", migration.LEGACY, f"{migration.LEGACY}-verifier")
VERIFIERS = ("STEER_IT_VERIFIER_DIR", "STEERLY_VERIFIER_DIR")
MOUNTS = Path("/proc/self/mountinfo")
OLD_SERVER = "an approval server of an older version, with the old name, still runs. Stop it, then start again. When none runs, remove the folder steerly-verifier in the runtime folder of your login."
MESSAGES = "cc-socks"
SERVICES = ("bus", "systemd")
OWN_FOLDERS = (".git", ".agents", ".aws", ".codex")
MAIL_PARTS = {part: part == "out" for part in mail.PARTS}
SECRETS = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
ASKING = ("GIT_ASKPASS", "SSH_ASKPASS", "VSCODE_GIT_IPC_HANDLE", "VSCODE_GIT_ASKPASS_NODE", "VSCODE_GIT_ASKPASS_MAIN", "VSCODE_GIT_ASKPASS_EXTRA_ARGS")


def check(program: str, package: str) -> None:
    for needed, source in (("bwrap", "bubblewrap"), (program, package)):
        if not shutil.which(needed):
            raise SourceError(f"{needed} is not on PATH. Install {source} or add it to PATH.")


def briefs() -> Path:
    given = os.environ.get("XDG_STATE_HOME", "")
    return (Path(given) if given and Path(given).is_absolute() else Path.home() / ".local" / "state") / "basicly-briefs"


def closed_briefs() -> Path:
    folder = briefs()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    return folder.resolve()


def closed_vaults() -> list[Path]:
    folder = tracker.vaults()
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        linked = [place for place in folder.iterdir() if place.is_symlink()]
        for place in linked:
            if not place.exists():
                raise SourceError(f"the tracker vault {place} is a link to nothing, and the tool could make a folder there. Remove the link, then start again.")
            _no_link(place, "tracker vault", folder.resolve())
        return [folder.resolve(), *(place.resolve() for place in linked)]
    except FileExistsError:
        raise SourceError(f"{folder} is not a folder that STEER-IT can hide. Remove it, then start again.") from None
    except OSError as error:
        raise SourceError(f"STEER-IT cannot hide the tracker vaults in {folder} ({type(error).__name__}). Make it readable and its parent folder writable, then start again.") from None


def _settings() -> Path:
    folder = migration.config_folder()
    if folder.name == migration.LEGACY:
        raise SourceError(OLD_SERVER)
    _no_link(folder, "settings folder of STEER-IT")
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as error:
        raise SourceError(f"STEER-IT cannot make its settings folder {folder} ({type(error).__name__}). Make its parent folder writable, then start again.") from None
    _made(folder / PASSKEYS)
    if (folder / PASSKEYS).is_symlink():
        raise SourceError(f"the passkeys folder {folder / PASSKEYS} is a link, which STEER-IT does not use. Put a folder in its place, then start again.")
    return folder.resolve()


def _replaceable(place: Path, hidden: Path | None = None) -> str:
    home = Path.home().resolve()
    return next((repository.printable(str(link)) for link in home_view.links(place) if link.parent not in (home, hidden) and home_view.changeable(link.parent)), "")


def refuse_linked_start(*places: Path) -> None:
    shell = Path(os.environ.get("PWD", ""))
    for place in (*([shell] if shell.is_absolute() and shell.resolve() == Path.cwd() else []), *places):
        if link := _replaceable(place):
            raise SourceError(f"the path {repository.printable(str(place))} goes through the link {repository.printable(str(link))}, which the tool could replace. Then the same path could lead to another place at the next start. Use the real path {repository.printable(str(place.resolve()))}, then start again.")


def _refuse_linked_git(folders: Iterable[Path]) -> None:
    for folder in folders:
        marker = repository.printable(str(folder / ".git"))
        try:
            named = repository.named(folder)
        except (OSError, ValueError) as error:
            raise SourceError(f"STEER-IT cannot read {marker} ({type(error).__name__}), so it cannot tell which Git folder it names. Repair it, then start again.") from None
        if named and (link := _replaceable(named)):
            raise SourceError(f"{marker} names its Git folder through the link {repository.printable(str(link))}, which the tool could replace. Write the real path {repository.printable(str(named.resolve()))} in this file, after you made sure that this is the Git folder of the project. Then start again.")


def _no_link(place: Path, name: str, hidden: Path | None = None) -> None:
    if link := _replaceable(place, hidden):
        raise SourceError(f"the {name} {repository.printable(str(place))} goes through the link {repository.printable(str(link))}, which the tool could replace. Put a folder in the place of the link, then start again.")


def _own_paths(tool: str) -> None:
    _no_link(state_folder(), "state folder of STEER-IT")
    _no_link(_runtime(), "runtime folder")
    _no_link(Path(tempfile.gettempdir()), "temporary folder")
    _no_link(briefs(), "folder of the saved session prompts")
    _no_link(tracker.vaults(), "folder of the tracker vaults")
    _no_link(_own_home(tool), f"home folder of {tool}")
    for name in COPILOT_CACHES if tool == "copilot" else ():
        if given := os.environ.get(name):
            _no_link(Path(given), f"folder of {name}")
    for name in VERIFIERS:
        if os.environ.get(name, "").startswith("/"):
            _no_link(Path(os.environ[name]), f"folder of {name}")


def _above(places: Iterable[Path], hidden: Iterable[Path], own: str) -> list[Path]:
    home = Path.home().resolve()
    found = {above for place in places for above in place.parents if above != above.parent and home not in (above, above.parent) and home_view.changeable(above.parent)}
    return sorted(above for above in found if not _hidden_by_name(above, own) and not any(above.is_relative_to(other) for other in hidden))


def private_folders(start: Path | None = None) -> list[Path]:
    return repository.private_folders(start or Path.cwd())


def other_homes(own: str) -> list[Path]:
    others = [named for tool, named in HOMES.items() if tool != own]
    places = [Path.home() / folder for _, folder in others] + [Path(os.environ[variable]) for variable, _ in others if os.environ.get(variable)]
    hidden = sorted({place.resolve() for place in places})
    variable, folder = HOMES[own]
    home = Path(os.environ.get(variable) or Path.home() / folder).resolve()
    if any(home.is_relative_to(place) for place in hidden):
        raise SourceError(f"the home of {own} is inside the home of another tool, which STEER-IT hides. Set {variable} to another folder.")
    return hidden


def _first_start(tool: str) -> None:
    for cache in (Path.home() / ".cache", _own_cache()):
        if not _lost(cache):
            _no_link(cache, "cache folder")
    variable, folder = HOMES[tool]
    given = os.environ.get(variable)
    places = [] if given and tool == "codex" else [Path(given or Path.home() / folder)]
    if tool == "copilot":
        places += [Path(os.environ[name]) for name in COPILOT_CACHES if os.environ.get(name)]
        if not os.environ.get(COPILOT_CACHES[0]):
            places.append(_own_cache() / "copilot")
    with contextlib.suppress(OSError):
        _own_cache().mkdir(mode=0o700, parents=True, exist_ok=True)
    for place in places:
        try:
            place.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as error:
            blocked = next((step for step in (place, *place.parents) if os.path.lexists(step)), place)
            advice = "Make this folder yourself" if blocked.is_dir() else f"{blocked} is not a folder. Remove it"
            raise SourceError(f"STEER-IT cannot make the folder {place}, which {tool} needs for its first start ({type(error).__name__}). {advice}, then start again.") from None
    for cache in (Path.home() / ".cache", _own_cache()):
        if link := _lost(cache):
            raise SourceError(f"{link} is a link to a folder that does not exist, so STEER-IT cannot hide the data of other tools in the cache folder {cache}. Make that folder or remove the link, then start again.")


def _lost(place: Path) -> Path | None:
    return next((step for step in (place, *place.parents) if step.is_symlink() and not step.exists()), None)


def _patterns(own: str) -> list[str]:
    return [pattern for tool, patterns in DATA.items() if tool != own for pattern in patterns]


def other_data(own: str) -> list[Path]:
    home = Path.home().resolve()
    runtime = _runtime()
    temporary = {TEMPORARY, *(Path(os.environ[name]) for name in ("CLAUDE_CODE_TMPDIR", "TMPDIR", "TMP", "TEMP") if os.environ.get(name))}
    made = [place / f"steer-it-{os.getuid()}" for place in {TEMPORARY, Path(tempfile.gettempdir())}]
    verifiers = [migration.verifier_folder(place) for place in {runtime, LOGIN}]
    if any(folder.name.startswith(migration.LEGACY) for folder in verifiers):
        raise SourceError(OLD_SERVER)
    made += [*verifiers, *(place / "steer-it" for place in {runtime, LOGIN})]
    for folder in (TEMPORARY / f"claude-{os.getuid()}", runtime / MESSAGES, *made):
        if folder.parent.is_dir():
            _made(folder)
    named = [Path(os.environ[name]) for name in VERIFIERS if os.environ.get(name, "").startswith("/")]
    used = os.environ.get(VERIFIERS[0], os.environ.get(VERIFIERS[1], ""))
    if used.startswith("/"):
        _made(Path(used))
    found = [place for pattern in _patterns(own) for place in home.glob(pattern) if "/" in pattern or place.is_symlink()]
    found += [place for folder in temporary for place in folder.glob("claude*")]
    found += [place for folder in temporary for place in folder.glob("steer-it-[0-9]*")]
    found += [place / name for place in {runtime, LOGIN} for name in (MESSAGES, *SERVICES, *OWN)]
    found += [*named, *made]
    return sorted({place.resolve() for place in found if place.exists()})


def _runtime() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or LOGIN)


def _made(folder: Path) -> None:
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
    except OSError as error:
        if os.path.lexists(folder):
            raise SourceError(f"{folder} is not a folder that STEER-IT can hide. Remove it, then start again.") from None
        raise SourceError(f"STEER-IT cannot make {folder} to hide it ({type(error).__name__}). Make sure that its parent folder exists and that you can write there, then start again.") from None


@dataclass(frozen=True)
class Mount:
    number: str
    above: str
    device: str
    inner: Path
    target: Path

    @cached_property
    def prefix(self) -> str:
        return f"{str(self.target).rstrip('/')}/"

    def holds(self, place: str) -> bool:
        return f"{place}/".startswith(self.prefix)


def _mounts() -> list[Mount]:
    found = []
    for line in MOUNTS.read_text().splitlines():
        number, above, device, inner, target = map(unescaped, line.split()[:5])
        found.append(Mount(number, above, device, Path(inner), Path(target)))
    return [mount for mount in found if _on_top(str(mount.target), found) is mount]


def unescaped(part: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), part)


def _on_top(place: str, table: list[Mount]) -> Mount:
    numbers = {mount.number for mount in table}
    current = next((mount for mount in table if mount.prefix == "/" and (mount.above not in numbers or mount.above == mount.number)), None)
    if not current:
        raise SourceError("the list of mounts of this computer names no root folder, so STEER-IT cannot tell which files the tool would see. Start outside a chroot.")
    while held := [mount for mount in table if mount.above == current.number != mount.number and mount.holds(place)]:
        current = min(held, key=lambda mount: len(mount.prefix))
    return current


def _mount_of(place: Path, mounts: list[Mount]) -> Mount:
    return max((mount for mount in mounts if mount.holds(str(place))), key=lambda mount: len(mount.prefix))


def _real(place: Path, mounts: list[Mount]) -> tuple[str, Path]:
    mount = _mount_of(place, mounts)
    return mount.device, mount.inner / place.relative_to(mount.target)


def _copies(place: Path, mounts: list[Mount]) -> list[Path]:
    device, real = _real(place, mounts)
    others = [mount.target / real.relative_to(mount.inner) for mount in mounts if mount.device == device and real.is_relative_to(mount.inner)]
    return [other for other in others if other != place and other.exists() and other.samefile(place)]


def without_secrets() -> None:
    for name in (*SECRETS, *ASKING):
        os.environ.pop(name, None)
    os.environ["GIT_TERMINAL_PROMPT"] = "0"


def _temporary_outside(hidden: list[Path], own: str, opened: list[Path]) -> None:
    home = Path.home().resolve()
    for name in ("TMPDIR", "TMP", "TEMP"):
        if not (place := os.environ.get(name)):
            continue
        folder = Path(place).resolve()
        is_closed = folder.is_relative_to(home) and not any(folder.is_relative_to(place) for place in opened)
        if is_closed or _hidden_by_name(folder, own) or any(folder.is_relative_to(other) for other in hidden):
            del os.environ[name]


def _own_folder_of_herdr(folders: list[Path]) -> None:
    for name in ("HERDR_SOCKET_PATH", "HERDR_CLIENT_SOCKET_PATH"):
        folder = Path(os.environ.get(name) or "/").parent
        if folder not in folders:
            continue
        if any(place.resolve().is_relative_to(folder.resolve()) for place in (TEMPORARY, _runtime(), Path.home())):
            raise SourceError(f"the Herdr socket is directly in {folder}, which other programs use too, so STEER-IT cannot hide it. Give Herdr a socket in a folder of its own with {name}, then start again.")
        _made(folder)
    usual = Path.home() / ".config" / "herdr"
    if usual in folders and usual.parent.is_dir() and shutil.which("herdr"):
        _made(usual)


def _own_home(tool: str) -> Path:
    variable, name = HOMES[tool]
    return Path(os.environ.get(variable) or Path.home() / name)


def _own_cache() -> Path:
    given = os.environ.get("XDG_CACHE_HOME", "")
    return Path(given) if given.startswith("/") else Path.home() / ".cache"


def _cache_folders(own: str) -> list[Path]:
    home = Path.home().resolve()
    shared = {TEMPORARY.resolve(), Path(tempfile.gettempdir()).resolve(), _runtime().resolve()}
    folders = sorted({place.resolve() for place in (home / ".cache", _own_cache())})
    return [folder for folder in folders if folder.is_dir() and folder not in shared and not home.is_relative_to(folder) and not _hidden_by_name(folder, own)]


def _caches(own: str) -> list[str]:
    mine = [pattern.partition("/")[2] for pattern in DATA[own] if pattern.startswith(".cache/")]
    command = []
    for folder in _cache_folders(own):
        if Path.cwd() == folder:
            raise SourceError(f"{folder} is a cache folder, and what a session makes directly in it is lost at its end. Start it in another folder.")
        try:
            command += ["--perms", "0700", "--tmpfs", str(folder), *_shown(folder, mine)]
        except OSError as error:
            raise SourceError(f"STEER-IT cannot read the cache folder {folder} ({type(error).__name__}), so it cannot hide the data of other tools in it. Make it readable, then start again.") from None
    named = [Path(os.environ[name]).resolve() for name in COPILOT_CACHES if own == "copilot" and os.environ.get(name)]
    command += [part for place in named if place.is_dir() and place.is_relative_to(Path.home().resolve()) for part in ("--bind", str(place), str(place))]
    return command


def _shown(folder: Path, mine: list[str]) -> list[str]:
    command = []
    for place in sorted(folder.iterdir()):
        if not any(fnmatch(place.name, pattern) for pattern in mine):
            continue
        command += ["--symlink", os.readlink(place), str(place)] if place.is_symlink() else ["--bind-try", str(place), str(place)]
    return command


def _covered(place: Path) -> list[str]:
    try:
        return ["--tmpfs", str(place)] if stat.S_ISDIR(place.stat().st_mode) else ["--ro-bind", os.devnull, str(place)]
    except FileNotFoundError:
        return []


def _hidden_by_name(place: Path, own: str) -> bool:
    home = Path.home().resolve()
    first = place.relative_to(home).parts[:1] if place.is_relative_to(home) else ()
    return any(fnmatch(name, pattern) for name in first for pattern in _patterns(own))


def _hidden_in_cache(place: Path, own: str) -> bool:
    patterns = [pattern.partition("/")[2] for pattern in _patterns(own) if pattern.startswith(".cache/")]
    return any(fnmatch(name, pattern) for folder in _cache_folders(own) if place.is_relative_to(folder) for name in place.relative_to(folder).parts[:1] for pattern in patterns)


def _own_view(here: Path, tool: str) -> tuple[Path, list[Path], list[str]] | None:
    root, mine = resolver.workspace(here).resolve(), repository.own(here)
    project = mine if mine and mine.place.resolve() not in (root, *root.parents) else None
    own_root = mine if mine and here == root == mine.place.resolve() else None
    if project or own_root:
        _own_git(here, project or own_root)
    around = repository.own(root) if project else None
    of_same = project and around and (project.common == around.common or not resolver.projects(root) and project.common.is_relative_to(around.common))
    if not here.is_relative_to(root) and not of_same:
        raise SourceError(f"{repository.printable((project.place if project else here).name)} lies in a worktree of the workspace, outside the workspace folder {root}, and a session there would see the other projects beside it. Start it in a project below the workspace folder.")
    of_workspace = own_root or (project if project and around and around.place.resolve() == root and around.common == project.common else None)
    if of_workspace:
        reason = "it has a list of projects" if resolver.projects(root) else repository.not_one_project(of_workspace, root)
        if not reason:
            if around and not around.common.is_relative_to(root):
                _own_git(root, around)
            return None
        if project:
            raise SourceError(f"this folder is a worktree of the workspace repository {root.name}, and Codex and Copilot do not start there, because {reason}. The session would see the main checkout as an empty folder and could still move its branch, so work could be lost. Start it in a project, or in a worktree of a project.")
        _say(f"in this workspace folder the session can read Git, but it cannot commit, switch or merge, because {reason}. Do that outside the session.")
    if cache := next((folder for folder in _cache_folders(tool) if root.is_relative_to(folder)), None):
        raise SourceError(f"the workspace {root} is in the cache folder {cache}, which STEER-IT replaces with an empty one. Move the workspace to another folder, then start again.")
    places, command, links, changed = _files_of(root, own_root) if here == root else ({here}, [], [], [])
    if project:
        trees = repository.trees(project)
        places |= {project.place.resolve(), project.common, *trees, *_markers(trees)}
    if root != Path.home().resolve():
        places |= _needed(tool)
    shown = sorted(place for place in places if place != root and place.is_relative_to(root))
    changed = [file for file in changed if not any(file.place.is_relative_to(place) for place in shown)]
    own_links = [part for link in links if not any(link.is_relative_to(place) for place in shown) for part in ("--symlink", os.readlink(link), str(link))]
    if named := [file for file in changed if file.mode != repository.MODULE]:
        names = ", ".join(repository.printable(str(file.place.relative_to(root))) for file in named[:3])
        _say(f"this session sees these files as Git holds them, not as they are on the disk, and cannot change them: {names}{f' and {len(named) - 3} more' if len(named) > 3 else ''}. To show your changes, commit them outside the session, then start it again.")
    return root, shown, [*own_links, *repository.written(root, changed, is_changed=True), *command]


def _lists(root: Path) -> list[Path]:
    names = (resolver.FILE,) if resolver.workspace_file(root) == root / resolver.FILE else (resolver.FILE, resolver.LEGACY_FILE)
    folders = [root / name.parent for name in names]
    if link := next((place for folder in folders for place in (folder, folder / resolver.FILE.name) if place.is_symlink()), None):
        raise SourceError(f"{link} is a link, so another place decides which projects this workspace has. Put the file itself there, then start again.")
    return [folder for folder in folders if folder.is_dir()]


def _closed_lists(root: Path, shown: list[Path] | None) -> list[str]:
    folders = _lists(root)
    if shown is None and not (root / resolver.FILE).is_file():
        raise SourceError(f"this workspace keeps its list of projects in an old place, and a session here could put another list before it. Read {resolver.LEGACY_FILE} first, because a tool could have written it. Then move it to {resolver.FILE} and start again.")
    places = folders if shown is None else [part for folder in folders for place in shown for part in ([place] if place.is_relative_to(folder) else [folder] if folder.is_relative_to(place) else [])]
    return [part for place in places for part in ("--ro-bind", str(place), str(place))]


def _goal_files(root: Path, shown: list[Path] | None, hidden: list[Path], tool: str) -> list[Path]:
    seen = []
    for name in GOAL_FILES:
        if not (given := resolver.setting(root, "goal", name)):
            continue
        place = root / given
        if ".." in place.parts or place.resolve() != place or root not in place.parents:
            raise SourceError(f"{name} under [goal] in {resolver.FILE} names {repository.printable(given)}, which is outside the workspace, has .. in it, is a link or goes through one, so STEER-IT cannot keep it closed to the tool. Name the file itself, below the workspace folder, then start again.")
        if place.is_file() and place.stat().st_nlink > 1:
            raise SourceError(f"{name} under [goal] in {resolver.FILE} names {repository.printable(given)}, which has a second name on the disk (a hard link), so the tool could change it there. Replace it with a copy, then start again.")
        if shown is not None and not any(place.is_relative_to(each) for each in shown) or any(place.is_relative_to(folder) for folder in hidden) or _hidden_by_name(place, tool) or _hidden_in_cache(place, tool):
            continue
        if not place.is_file():
            raise SourceError(f"{name} under [goal] in {resolver.FILE} names {repository.printable(given)}, which is no file, so the tool could make it. Make the file or remove the setting, then start again.")
        seen.append(place)
    return seen


def _own_in_home(here: Path, root: Path | None, home: Path) -> list[Path]:
    mine = repository.granted(here)
    trees = repository.trees(mine) if mine and here != root else []
    places = {here, *trees, *_markers(trees), *([mine.common, mine.own] if mine else []), *([mine.place.resolve()] if mine and here != root else [])}
    inside = sorted(place for place in places if place != home and place.is_relative_to(home))
    return [place for place in inside if not root or not (root.is_relative_to(home) and place.is_relative_to(root) or root.is_relative_to(place))]


def _private_homes(tool: str, home: Path) -> None:
    variable, usual = HOMES[tool]
    home_view.refuse_private(variable, _own_home(tool), home / usual, home)
    for name in COPILOT_CACHES if tool == "copilot" else ():
        if given := os.environ.get(name):
            place = Path(given).resolve()
            is_part = any(place != folder and place.is_relative_to(folder) for folder in _cache_folders(tool)) and not _hidden_in_cache(place, tool)
            home_view.refuse_private(name, place, place if is_part else home / usual, home)


def _closed_git(here: Path, root: Path) -> list[str]:
    mine = repository.own(here)
    if not mine or here != root or mine.place.resolve() != root:
        return []
    return [part for place in (*sorted({mine.common, mine.own}), *_markers(repository.trees(mine))) for part in ("--ro-bind", str(place), str(place))]


def _files_of(root: Path, mine: repository.Folders | None) -> tuple[set[Path], list[str], list[Path], list[repository.File]]:
    shown, changed = repository.held(root) if mine else ([], [])
    if not mine:
        _say("this workspace is no Git repository, so this session sees only the list of projects and the tracker ledger. Start it in a project.")
    ledger = root / LEDGER
    links = [place for place in shown if place.is_symlink()]
    places = {place for place in shown if not place.is_symlink() and not place.is_relative_to(ledger)}
    if ledger.is_dir() and ledger.resolve() == ledger:
        places.add(ledger)
    if mine:
        places |= {mine.common, *_markers(repository.trees(mine))}
    there = {*places, *links, *(file.place for file in changed)}
    command = [part for name in OWN_FOLDERS if root / name not in there for part in ("--dir", str(root / name))]
    listed = resolver.workspace_file(root)
    if not any(listed.is_relative_to(place) for place in places) and listed.resolve() == listed:
        command += ["--ro-bind", str(listed), str(listed)]
    return places, command, links, changed


def _markers(trees: list[Path]) -> list[Path]:
    return [marker for tree in trees if (marker := tree / ".git").is_file() and not marker.is_symlink()]


@cache
def _say(text: str) -> None:
    print(f"steer: {text}", file=sys.stderr, flush=True)


def _needed(tool: str) -> set[Path]:
    places = [Path.home(), TEMPORARY, LOGIN, Path(tempfile.gettempdir()), _runtime(), state_folder().parent, _settings().parent, _settings(), tracker.vaults().parent, _own_home(tool), *_cache_folders(tool)]
    return {place.resolve() for place in places if place.is_dir()}


def _own_git(here: Path, mine: repository.Folders) -> None:
    if lost := repository.broken(here, mine):
        raise SourceError(f"the Git data of {repository.printable(str(lost))} is no repository, so the tool would see the project {repository.printable(str(mine.place))} around it. Repair {repository.printable(str(lost / '.git'))}, or remove it when this folder belongs to that project, then start again.")
    if (mine.place / ".git").is_symlink():
        raise SourceError(f"{repository.printable(str(mine.place / '.git'))} is a link to {repository.printable(str(mine.own))}, which the tool could replace. Put the Git folder of this project in the place of the link, then start again.")
    if not repository.belongs(mine):
        marker = repository.printable(str(mine.place / ".git"))
        advice = f"Look at {marker}: a tool could have changed it. It has to name the Git folder of this project"
        if mine.own != mine.common:
            advice = "Run git worktree repair in the main checkout"
        elif repository.is_unnamed(mine):
            advice = f"Look at {marker} first, because a tool could have changed it. Only when {repository.printable(str(mine.own))} is really the Git folder of this project, run git config core.worktree {repository.printable(str(mine.place))} there"
        raise SourceError(f"the Git data of {repository.printable(mine.place.name)} is in {repository.printable(str(mine.own))}, which does not name this folder as its own, so STEER-IT cannot tell whose files the tool would see. {advice}, or start in another folder.")


def _second_parts(root: Path, shown: list[Path], mounts: list[Mount]) -> list[Path]:
    device, real = _real(root, mounts)
    kept = [_real(place, mounts) for place in shown]
    return [mount.target for mount in mounts if _in((mount.device, mount.inner), [(device, real)]) and not mount.target.is_relative_to(root) and not _in((mount.device, mount.inner), kept)]


def _fixed(folders: Iterable[Path], own: str) -> list[Path]:
    named = [folder for folder in folders if folder.is_dir()]
    for folder in named:
        _no_link(folder, "project folder")
    found = {folder.resolve() for folder in named}
    found |= {place.resolve() for folder in found if (folder / ".git").exists() and (git := repository.own(folder)) and git.place == folder for place in (git.own, git.common)}
    for folder in sorted(found):
        for place in (folder / LEDGER.parent, folder / LEDGER):
            if place.is_symlink():
                raise SourceError(f"{place} is a link, and the tool could write where it leads. Put a folder in its place, then start again.")
        if (folder / LEDGER).exists() and not (folder / LEDGER).is_dir():
            raise SourceError(f"{folder / LEDGER} is not a folder, so the tool could not write in the tracker. Put a folder in its place, then start again.")
    return sorted(folder for folder in found if not _hidden_by_name(folder, own) and not _hidden_in_cache(folder, own))


def ledgers(folders: Iterable[Path], own: str) -> list[Path]:
    fixed = _fixed(folders, own)
    return [folder / LEDGER for folder in fixed if (folder / LEDGER).is_dir() and folder / LEDGER not in fixed]


def _in(place: tuple[str, Path], others: Iterable[tuple[str, Path]]) -> bool:
    return any(place[0] == device and place[1].is_relative_to(real) for device, real in others)


def _of_the_system(place: Path) -> bool:
    return any(place.is_relative_to(folder) for folder in SYSTEM) and not place.is_relative_to(SHARED_MEMORY)


def _reached(folder: Path, writable: list[Path], mounts: list[Mount]) -> set[Path]:
    here = _real(folder, mounts)
    trackers = {_real(ledger, mounts) for ledger in writable}
    trackers = {tracker for tracker in trackers if not _in(here, [tracker])}
    found, left = set(), [folder]
    while left:
        place = left.pop()
        if place in found or _of_the_system(place):
            continue
        found.add(place)
        device, real = _real(place, mounts)
        parts = [mount for mount in mounts if mount.device == device and mount.inner.is_relative_to(real)]
        inside = [mount for mount in mounts if mount.target.is_relative_to(place) and not any(mount.target.is_relative_to(ledger) for ledger in writable if not folder.is_relative_to(ledger))]
        left += [*_copies(place, mounts), *(mount.target for mount in (*parts, *inside) if not _in((mount.device, mount.inner), trackers))]
    return found


def _read_only(folders: list[Path], own: str, mounts: list[Mount]) -> list[str]:
    variable, name = HOMES[own]
    needed = [Path.home(), *_cache_folders(own), Path(os.environ.get(variable) or Path.home() / name), Path(tempfile.gettempdir()), SHARED_MEMORY]
    writable, places = ledgers(folders, own), {}
    held = {folder: _real(folder, mounts) for folder in folders}
    usual = [(device, real / LEDGER) for device, real in held.values()]
    for ledger in writable:
        real = _real(ledger, mounts)
        if other := next((folder for folder, place in held.items() if _in(real, [place]) and not _in(real, [tracker for tracker in usual if _in(tracker, [place])])), None):
            raise SourceError(f"the tracker folder {ledger} is a mount of a part of {other}, which the tool must not change. Remove this mount or take one of the two folders off the list, then start again.")
    for folder in folders:
        for place in _reached(folder, writable, mounts):
            if inside := next((each for each in needed if each.resolve().is_relative_to(place)), None):
                raise SourceError(f"STEER-IT cannot hold {folder} read-only, because the tool must write in {inside}, which is in it. Take this folder off the list or move {inside}, then start again.")
            if not _hidden_by_name(place, own) and not _hidden_in_cache(place, own):
                places[place] = "--ro-bind"
    places |= dict.fromkeys(writable, "--bind")
    needless = {place for place, option in places.items() if option == "--ro-bind" == next((places[above] for above in place.parents if above in places), "")}
    return [part for place in sorted(places.keys() - needless) for part in (places[place], str(place), str(place))]


def with_box(command: list[str], place: Path, parts: Mapping[str, bool] = MAIL_PARTS) -> list[str]:
    if "--remount-ro" not in command:
        return command
    place, at = place.resolve(), command.index("--remount-ro")
    binds = [part for each, is_open in parts.items() for part in ("--bind" if is_open else "--ro-bind", str(place / each), str(place / each))]
    if len(command) + len(binds) > MOST_ARGUMENTS:
        raise SourceError(f"bubblewrap takes {MOST_ARGUMENTS} arguments, and the wall uses {len(command)} already")
    return [*command[:at], *binds, *command[at:]]


def around(program: str, package: str, own: str, folders: Iterable[Path] = (), fixed: Iterable[Path] = ()) -> list[str]:
    check(program, package)
    refuse_linked_start()
    without_secrets()
    fixed = list(fixed)
    tool = {facts.FROM_CODEX: "codex", facts.FROM_COPILOT: "copilot"}[own]
    state = state_folder()
    _own_paths(tool)
    first = state.parents[1] if beside.name() else state
    folders = (*folders, first, first.parent / migration.LEGACY)
    for store in facts.NOT_PRIVATE:
        (state / store).mkdir(mode=0o700, parents=True, exist_ok=True)
    state = state.resolve()
    folders = list(folders)
    _own_folder_of_herdr(folders)
    here = Path.cwd()
    private = private_folders()
    settings = _settings()
    of_others = settings.parents[1] / PASSKEYS if beside.name() else settings / beside.FOLDER
    own_places = {state, settings / PASSKEYS, *([of_others] if of_others.is_dir() else []), closed_briefs(), *closed_vaults(), *other_data(tool), *(folder.resolve() for folder in folders if folder.is_dir())}
    gits = {*repository.hidden(here, fixed)}
    needed, own_home = _needed(tool), _own_home(tool).resolve()
    if wrong := next((place for place in sorted(gits) if place.is_relative_to(own_home) or any(each.is_relative_to(place) for each in needed)), None):
        raise SourceError(f"{repository.naming(resolver.workspace(here), wrong)} names {repository.printable(str(wrong))} as its Git folder, and {package} needs this folder or a folder in it. A tool could have changed the .git file there. Correct it, then start again.")
    hidden = sorted({*own_places, *private, *gits})
    if _hidden_by_name(Path.cwd(), tool) or any(Path.cwd().is_relative_to(folder) for folder in hidden):
        raise SourceError(f"{package} cannot open this folder, because STEER-IT hides it. Start it in another folder.")
    home = Path.home().resolve()
    if here.is_relative_to(home) and here not in _cache_folders(tool) and not home_view.may_open(here, home):
        raise SourceError(f"{package} cannot open {here}, because this folder is your home folder, or it holds or belongs to private data in it. Start it in the folder of a project.")
    _private_homes(tool, home)
    workspace, around_here = resolver.workspace(here).resolve(), repository.own(here)
    _refuse_linked_git(dict.fromkeys([*([around_here.place] if around_here else []), workspace, *(workspace / name for name in resolver.projects(workspace))]))
    repository.check(here)
    _first_start(tool)
    fixed = _fixed(fixed, tool)
    view = _own_view(here, tool)
    root, shown, own_files = view or (None, [], [])
    mine = repository.granted(here) if here == root else None
    gits |= {mine.common, mine.own} if mine else set()
    goal = _goal_files(workspace, shown if root else None, hidden, tool)
    above = _above({*own_places, settings, *fixed, *gits, *goal, workspace if root else workspace / resolver.FILE.parent}, hidden, tool)
    outside, later = [], []
    for place in above:
        if not root or not place.is_relative_to(root):
            outside += [] if place.is_relative_to(home) else ["--bind", str(place), str(place)]
        elif any(place.is_relative_to(each) for each in shown):
            later += ["--bind", str(place), str(place)]
    room = [*([] if root == home else ["--perms", "0700", "--tmpfs", str(root)]), *(part for place in shown for part in ("--bind", str(place), str(place))), *own_files, *later] if root else []
    empty = ["--perms", "0700", "--tmpfs", str(home)]
    parts = [*outside, *room, *empty] if root and root != home and home.is_relative_to(root) else [*outside, *empty, *room]
    for place in home_view.closed_files():
        _say(f"this session cannot read {place}, because it can hold a password or a token.")
    opened = _own_in_home(here, root, home)
    vault = tracker.opened()
    named = [Path(os.environ[name]).resolve() for name in COPILOT_CACHES if tool == "copilot" and os.environ.get(name)]
    home_view.refuse_shared(package, [here, *opened, *shown, own_home, *named, *([vault.resolve()] if vault else [])], home)
    cache_folder = _own_cache().resolve()
    cached, seen = home_view.caches(tool, home, cache_folder)
    visible = [here, *opened, *(shown if root == home else [root] if root and root.is_relative_to(home) else [])]
    inside = home_view.shown(program, tool, _own_home(tool), visible, cached, cache_folder)
    if home_view.loses_itself(home, cache_folder, [*inside.programs, *visible]):
        _say("the command steer does not work in this session, because STEER-IT runs from a folder that the session does not see, such as a cache folder. Install STEER-IT with uv tool install, then start the session again.")
    for place, link in inside.left_out:
        _say(f"this session does not see the programs in {repository.printable(str(place))}, because the way there goes through the link {repository.printable(str(link))}, which a tool could change. If the link is yours, name the real folder on PATH.")
    known = [*inside.command, *(part for place in opened for part in ("--bind", str(place), str(place)))]
    tasks_outside = reach.mark(here)
    command = ["bwrap", "--dev-bind", "/", "/", *(["--setenv", reach.MARK, tasks_outside] if tasks_outside else ["--unsetenv", reach.MARK]), *parts, *_caches(tool), *known, "--ro-bind", str(settings), str(settings)]
    mounts = _mounts()
    caches = _cache_folders(tool)
    doubles = _second_parts(root, shown, mounts) if root else []
    if double := next((double for double in doubles if any(place.is_relative_to(double) for place in _needed(tool))), None):
        raise SourceError(f"{double} is a second mount of a folder in the workspace, which STEER-IT hides, and {package} needs a folder in it. Remove this mount, or put the folder outside the workspace, then start again.")
    copies = sorted({copy for place in (home, *caches, *([root] if root else []), *hidden) for copy in _copies(place, mounts) if place not in caches or copy not in caches} | {*doubles})
    if second := next((copy for copy in copies if here.is_relative_to(copy)), None):
        raise SourceError(f"{package} cannot open this folder, because {second} is a second mount of a folder that STEER-IT hides or replaces. Start it in the first place of this folder.")
    covers = [part for folder in sorted({*hidden, *(copy for copy in copies if not any(copy != other and copy.is_relative_to(other) for other in copies))}) for part in _covered(folder)]
    command += [*_read_only(fixed, tool, mounts), *covers]
    command += [part for place in repository.kept(here, fixed) for part in ("--ro-bind" if any(place.is_relative_to(folder) for folder in fixed) else "--bind", str(place), str(place))]
    command += _closed_git(here, root) if root else []
    command += _closed_lists(workspace, shown if root else None)
    command += [part for place in goal for part in ("--ro-bind", str(place), str(place))]
    command += repository.written(here, repository.committed(here, private))
    _temporary_outside(hidden, tool, [here, *shown])
    for store in facts.NOT_PRIVATE:
        place = str(state / store)
        command += ["--bind" if store == own else "--ro-bind", place, place]
    if memory := memory_place.opened():
        command += ["--ro-bind", str(memory.resolve()), str(memory.resolve())]
    if beside.name() and beside_build.place().is_dir():
        command += ["--ro-bind", str(state / beside.PROGRAM), str(state / beside.PROGRAM)]
    if vault:
        command += ["--bind", str(vault.resolve()), str(vault.parent.resolve() / vault.name)]
    closed = [place for option, place in zip(covers, covers[1:]) if option == "--tmpfs" and place != str(state)]
    command += [part for place in (*closed, str(state), str(home), *([str(root)] if root else [])) for part in ("--remount-ro", place)]
    if len(command) > MOST_ARGUMENTS:
        raise SourceError(f"bubblewrap cannot show the tool all your folders: {len(command)} arguments, and it takes {MOST_ARGUMENTS}. Remove old entries directly in {' and '.join(map(str, caches)) or 'your home folder'}, or worktrees that you no longer need{', or move the files that Git does not hold out of the folders that it holds' if root == here else ''}, then start again.")
    if changed := next((place for place, mark in (inside.programs | seen).items() if home_view.identity(place) != mark), None):
        raise SourceError(f"{repository.printable(str(changed))} changed while STEER-IT prepared the session. Start it again.")
    return [*command, "--", program]
