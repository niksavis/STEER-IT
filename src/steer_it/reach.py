from pathlib import Path

from steer_it import bundle, resolver
from steer_it.session import SourceError


def tracker(start: Path, of_workspace: bool = False) -> tuple[Path, str]:
    near = bundle.home(start)
    if of_workspace:
        return _seen(resolver.workspace(start)), ""
    if _holds(near):
        return near, ""
    try:
        main = resolver.checkout(near).resolve()
        root = resolver.workspace(main)
    except (resolver.NoCheckout, resolver.NoWorkspace, resolver.OldWorkspace):
        return near, ""
    if _holds(main) or main not in [(root / path).resolve() for path in resolver.projects(root)]:
        return near, ""
    return _seen(root), main.name


def _holds(folder: Path) -> bool:
    return any((folder / name).exists() for name in (bundle.LEDGER, bundle.CONFIG))


def _seen(root: Path) -> Path:
    if _holds(root):
        return root
    raise SourceError(f"STEER-IT cannot see the tracker of the workspace {root.name} from here, so nothing was read or written. In a Codex or Copilot session the files of the workspace are closed: do it in a terminal outside that session. If the workspace has no tracker yet, make it there with: steer workspace init")
