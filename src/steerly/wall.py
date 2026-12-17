import os
import shutil
from collections.abc import Iterable
from pathlib import Path

from steerly import facts, resolver, tracker
from steerly.session import SourceError, state_folder

PRIVATE_FOLDERS = (".basicly-local", ".orchestrator")
HOMES = {"claude": ("CLAUDE_CONFIG_DIR", ".claude"), "codex": ("CODEX_HOME", ".codex"), "copilot": ("COPILOT_HOME", ".copilot")}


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


def around(program: str, package: str, own: str, folders: Iterable[Path] = ()) -> list[str]:
    check(program, package)
    state = state_folder()
    for store in facts.NOT_PRIVATE:
        (state / store).mkdir(mode=0o700, parents=True, exist_ok=True)
    state = state.resolve()
    hidden = sorted({state, closed_briefs(), *private_folders(), *(folder.resolve() for folder in (*folders, tracker.vaults()) if folder.is_dir())})
    if any(Path.cwd().is_relative_to(folder) for folder in hidden):
        raise SourceError(f"{package} cannot open this folder, because steerly hides it. Start it in another folder.")
    command = ["bwrap", "--dev-bind", "/", "/"]
    for folder in hidden:
        command += ["--tmpfs", str(folder)]
    for store in facts.NOT_PRIVATE:
        place = str(state / store)
        command += ["--bind" if store == own else "--ro-bind", place, place]
    if vault := tracker.opened():
        command += ["--bind", str(vault), str(vault)]
    return [*command, "--remount-ro", str(state), "--", program]
