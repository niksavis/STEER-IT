import contextlib
import os
import subprocess
from pathlib import Path

from steer_it import bundle, resolver
from steer_it.session import SourceError

MARK = "STEER_IT_TASKS_OUTSIDE"
UNSEEN = "STEER-IT cannot see the tracker of the workspace {of} from here, so nothing was read or written. In a Codex or Copilot session the files of the workspace are closed: do it in a terminal outside that session. If the workspace has no tracker yet, make it there with: steer workspace init"


def tracker(start: Path, of_workspace: bool = False) -> tuple[Path, str]:
    near = bundle.home(start)
    if of_workspace:
        return _seen(resolver.workspace(start)), ""
    if _holds(near):
        return near, ""
    listed = _listed(near)
    if not listed and os.environ.get(MARK) == str(resolver.repository(near)):
        raise SourceError(UNSEEN.format(of="of this project"))
    if not listed or _holds(listed[1]):
        return near, ""
    return _seen(listed[0]), listed[1].name


def mark(start: Path) -> str:
    try:
        outside = bool(tracker(start)[1])
    except SourceError:
        outside = True
    return str(resolver.repository(bundle.home(start))) if outside else ""


def _listed(near: Path) -> tuple[Path, Path] | None:
    repository, whole = resolver.repository(near), False
    tree, bare = _main(repository)
    for place in (repository, near, *([tree] if tree else [])):
        with contextlib.suppress(resolver.NoWorkspace, resolver.OldWorkspace):
            root = resolver.workspace(place)
            if project := _project(root, repository):
                return root, project
            whole = all((root / path / ".git").exists() for path in resolver.projects(root))
    with contextlib.suppress(SourceError, OSError):
        root = resolver.workspace(resolver.saved())
        if project := _project(root, repository):
            return root, project
    if not (whole or tree or bare):
        resolver.checkout(near)
    return None


def _project(root: Path, repository: Path) -> Path | None:
    return next((folder for path in resolver.projects(root) if resolver.repository(folder := (root / path).resolve()) == repository), None)


def _main(repository: Path) -> tuple[Path | None, bool]:
    found: dict[str, str] = {}
    for place in (repository / "config", repository / "config.worktree"):
        if place.is_file():
            asked = subprocess.run(["git", "config", "--file", str(place), "--no-includes", "--get-regexp", r"^core\.(bare|worktree)$"], capture_output=True, encoding="utf-8", errors="surrogateescape", stdin=subprocess.DEVNULL)
            found |= dict(line.split(" ", 1) for line in asked.stdout.splitlines() if " " in line)
    tree = found.get("core.worktree")
    return (repository / tree).resolve() if tree else None, found.get("core.bare") == "true"


def _holds(folder: Path) -> bool:
    return any((folder / name).exists() for name in (bundle.LEDGER, bundle.CONFIG)) or bool(bundle.sharing(folder))


def _seen(root: Path) -> Path:
    if _holds(root):
        return root
    raise SourceError(UNSEEN.format(of=root.name))
