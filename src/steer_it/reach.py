import contextlib
import os
import shlex
from pathlib import Path

from steer_it import bundle, resolver
from steer_it.session import SourceError

MARK = "STEER_IT_TASKS_OUTSIDE"
UNSEEN = "STEER-IT cannot see the tracker of the workspace {of} from here, so nothing was read or written. In a Codex or Copilot session the files of the workspace are closed: do it in a terminal outside that session. If the workspace has no tracker yet, make it there with: steer workspace init"
SEVERAL = "more than one workspace holds this folder, and {why}, so nothing was read or written. Go to the workspace that you mean and type the same command there without --workspace: {places}"


def tracker(start: Path, of_workspace: bool = False) -> tuple[Path, str]:
    near = bundle.home(start)
    if of_workspace:
        return _seen(_chosen(start, near)), ""
    if holds(near):
        return near, ""
    listed = _listed(near)
    if not listed and os.environ.get(MARK) == str(resolver.repository(near)):
        raise SourceError(UNSEEN.format(of="of this project"))
    if not listed or holds(listed[1]):
        return near, ""
    return _seen(listed[0]), listed[1].name


def mark(start: Path) -> str:
    try:
        outside = bool(tracker(start)[1])
    except SourceError:
        outside = True
    return str(resolver.repository(bundle.home(start))) if outside else ""


def alone(root: Path) -> bool:
    with contextlib.suppress(SourceError):
        return resolver.workspace(root) != root.resolve()
    return True


def _listed(near: Path) -> tuple[Path, Path] | None:
    repository = resolver.repository(near)
    for root in filter(_has_list, _around(repository, near)):
        if folder := _project(root, repository):
            return root, folder
    return None


def _chosen(start: Path, near: Path) -> Path:
    repository = resolver.repository(near)
    around = _around(repository, near, start)
    try:
        listing = [root for root in around if _has_list(root) and _project(root, repository)]
        why = "more than one lists this project" if listing else "none of them lists this project"
    except SourceError as error:
        listing, why = [], str(error)
    if len(listing) == 1:
        return listing[0]
    if len(around) < 2:
        return resolver.workspace(start)
    raise SourceError(SEVERAL.format(why=why, places=" or ".join(f"cd {shlex.quote(str(root))}" for root in around)))


def _around(*places: Path) -> list[Path]:
    found = []
    for place in places:
        with contextlib.suppress(resolver.NoCheckout):
            found += resolver.workspaces(place)
    return list(dict.fromkeys(found))


def _project(root: Path, repository: Path) -> Path | None:
    folders = ((root / path).resolve() for path in resolver.projects(root))
    return next((folder for folder in folders if resolver.repository(folder) == repository), None)


def _has_list(root: Path) -> bool:
    return resolver.workspace_file(root).is_file()


def holds(folder: Path) -> bool:
    return any((folder / name).exists() for name in (bundle.LEDGER, bundle.CONFIG)) or bool(bundle.sharing(folder))


def _seen(root: Path) -> Path:
    if holds(root):
        return root
    raise SourceError(UNSEEN.format(of=root.name))
