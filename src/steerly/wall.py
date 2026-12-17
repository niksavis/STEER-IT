import os
import shutil
import stat
from collections.abc import Iterable
from fnmatch import fnmatch
from pathlib import Path

from steerly import facts, resolver, tracker
from steerly.session import SourceError, state_folder

PRIVATE_FOLDERS = (".basicly-local", ".orchestrator")
HOMES = {"claude": ("CLAUDE_CONFIG_DIR", ".claude"), "codex": ("CODEX_HOME", ".codex"), "copilot": ("COPILOT_HOME", ".copilot")}
DATA = {
    "claude": (".claude*", ".config/anthropic", ".config/claude*", ".cache/claude*", ".local/share/claude-*", ".local/state/claude*"),
    "codex": (".codex*", ".cache/.codex*", ".cache/codex*"),
    "copilot": (".copilot*", ".cache/copilot*", ".config/github-copilot"),
}
TEMPORARY = Path("/tmp")
SOCKETS = ("cc-socks", "bus", "systemd")
SECRETS = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")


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


def private_folders(start: Path | None = None) -> list[Path]:
    return [(folder / name).resolve() for folder in resolver.private_places(start or Path.cwd()) for name in PRIVATE_FOLDERS if (folder / name).is_dir()]


def other_homes(own: str) -> list[Path]:
    others = [named for tool, named in HOMES.items() if tool != own]
    places = [Path.home() / folder for _, folder in others] + [Path(os.environ[variable]) for variable, _ in others if os.environ.get(variable)]
    hidden = sorted({place.resolve() for place in places})
    variable, folder = HOMES[own]
    home = Path(os.environ.get(variable) or Path.home() / folder).resolve()
    if any(home.is_relative_to(place) for place in hidden):
        raise SourceError(f"the home of {own} is inside the home of another tool, which steerly hides. Set {variable} to another folder.")
    return hidden


def _patterns(own: str) -> list[str]:
    return [pattern for tool, patterns in DATA.items() if tool != own for pattern in patterns]


def other_data(own: str) -> list[Path]:
    home = Path.home().resolve()
    private = TEMPORARY / f"claude-{os.getuid()}"
    private.mkdir(mode=0o700, exist_ok=True)
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    inside = [place for pattern in _patterns(own) if "/" in pattern for place in home.glob(pattern)]
    found = [*inside, *TEMPORARY.glob("claude*"), *(runtime / name for name in SOCKETS if (runtime / name).exists())]
    return sorted({place.resolve() for place in found})


def without_secrets() -> None:
    for name in SECRETS:
        os.environ.pop(name, None)


def _home(own: str) -> list[str]:
    home = Path.home().resolve()
    hidden = [pattern for pattern in _patterns(own) if "/" not in pattern]
    command = ["--tmpfs", str(home)]
    for place in sorted(home.iterdir()):
        if any(fnmatch(place.name, pattern) for pattern in hidden):
            continue
        command += ["--symlink", os.readlink(place), str(place)] if place.is_symlink() else ["--bind-try", str(place), str(place)]
    return command


def _covered(place: Path) -> list[str]:
    return ["--tmpfs", str(place)] if stat.S_ISDIR(place.stat().st_mode) else ["--ro-bind", os.devnull, str(place)]


def around(program: str, package: str, own: str, folders: Iterable[Path] = ()) -> list[str]:
    check(program, package)
    without_secrets()
    tool = {facts.FROM_CODEX: "codex", facts.FROM_COPILOT: "copilot"}[own]
    state = state_folder()
    for store in facts.NOT_PRIVATE:
        (state / store).mkdir(mode=0o700, parents=True, exist_ok=True)
    state = state.resolve()
    hidden = sorted({state, closed_briefs(), *private_folders(), *other_data(tool), *(folder.resolve() for folder in (*folders, tracker.vaults()) if folder.is_dir())})
    if any(Path.cwd().is_relative_to(folder) for folder in hidden):
        raise SourceError(f"{package} cannot open this folder, because steerly hides it. Start it in another folder.")
    command = ["bwrap", "--dev-bind", "/", "/", *_home(tool)]
    for folder in hidden:
        command += _covered(folder)
    for store in facts.NOT_PRIVATE:
        place = str(state / store)
        command += ["--bind" if store == own else "--ro-bind", place, place]
    if vault := tracker.opened():
        command += ["--bind", str(vault), str(vault)]
    return [*command, "--remount-ro", str(state), "--remount-ro", str(Path.home().resolve()), "--", program]
