import contextlib
from pathlib import Path

from steer_it import bundle, resolver
from steer_it.session import SourceError


def tracker(start: Path, of_workspace: bool = False) -> tuple[Path, str]:
    near = bundle.home(start)
    if of_workspace:
        return _seen(resolver.workspace(start)), ""
    if _holds(near):
        return near, ""
    listed = _listed(near)
    if not listed or _holds(listed[1]):
        return near, ""
    return _seen(listed[0]), listed[1].name


def _listed(near: Path) -> tuple[Path, Path] | None:
    repository, whole = resolver.repository(near), False
    for place in (repository, near):
        with contextlib.suppress(resolver.NoWorkspace, resolver.OldWorkspace):
            root = resolver.workspace(place)
            folders = [(root / path).resolve() for path in resolver.projects(root)]
            if project := next((folder for folder in folders if resolver.repository(folder) == repository), None):
                return root, project
            whole = all((folder / ".git").exists() for folder in folders)
    if not whole:
        resolver.checkout(near)
    return None


def _holds(folder: Path) -> bool:
    return any((folder / name).exists() for name in (bundle.LEDGER, bundle.CONFIG)) or bool(bundle.sharing(folder))


def _seen(root: Path) -> Path:
    if _holds(root):
        return root
    raise SourceError(f"STEER-IT cannot see the tracker of the workspace {root.name} from here, so nothing was read or written. In a Codex or Copilot session the files of the workspace are closed: do it in a terminal outside that session. If the workspace has no tracker yet, make it there with: steer workspace init")
