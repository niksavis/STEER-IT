import contextlib
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path

from steer_it import guard, resolver

MATCHER = "Edit|MultiEdit|NotebookEdit|Write"
REFUSED = (
    "steer: the Orchestrator changes no file of a project, and {name} is in the project {project}. Its worker makes the change. "
    "Write a task in the project folder with steer ledger create, then start a worker there with steer start NAME --role worker --prompt FILE, "
    "or check an order for the worker that runs with steer send --order"
)


def refusal(event: dict[str, object], workspace: Path) -> str | None:
    if event.get("tool_name") not in guard.WRITE_TOOLS:
        return None
    given = event["tool_input"]
    if not isinstance(given, dict):
        raise TypeError("tool_input")
    named = [str(given[field]) for field in ("file_path", "notebook_path") if given.get(field)]
    if not named:
        raise KeyError("file_path")
    root = resolver.workspace(workspace)
    projects = {name: _places((root / name).resolve()) for name in resolver.projects(root)}
    for written in dict.fromkeys(form for name in named for form in (name, name.strip())):
        path = (Path(str(event["cwd"])) / Path(written).expanduser()).resolve()
        homes = list(_homes(path))
        if project := next((name for name, places in projects.items() if any(home.is_relative_to(place) for home in homes for place in places)), None):
            return REFUSED.format(name=path.name if path.name.isprintable() else ascii(path.name), project=project)
    return None


def folders(workspace: Path) -> list[Path]:
    root = resolver.workspace(workspace)
    projects = [(root / name).resolve() for name in resolver.projects(root)]
    return [folder for project in projects for folder in (project, *_worktrees(project)) if folder.is_dir()]


def _worktrees(project: Path) -> Iterator[Path]:
    if (project / ".git").exists():
        for marker in sorted((_places(project)[-1] if (project / ".git").is_file() else project / ".git").glob("worktrees/*/gitdir")):
            yield (marker.parent / marker.read_text(encoding="utf-8").strip()).resolve().parent


def _places(project: Path) -> list[Path]:
    return [project, *([_git_folder(project)] if (project / ".git").is_file() else [])]


def _homes(path: Path) -> Iterator[Path]:
    yield path
    for folder in path.parents:
        if (folder / ".git").is_file():
            yield _git_folder(folder)
            with contextlib.suppress(resolver.NoCheckout):
                yield resolver.checkout(folder).resolve() / path.relative_to(folder)


def _git_folder(folder: Path) -> Path:
    found = (folder / (folder / ".git").read_text(encoding="utf-8").removeprefix("gitdir:").strip()).resolve()
    linked = found.parent.name == "worktrees" and not (found / "objects").is_dir()
    return found.parent.parent if linked else found


def _fail_closed(_kind: type[BaseException], error: BaseException, _trace: object) -> None:
    print(f"steer: the check of this edit failed ({type(error).__name__}), so the edit is refused. Tell the person", file=sys.stderr, flush=True)
    os._exit(guard.BLOCK)


def run(workspace: str) -> int:
    sys.excepthook = _fail_closed
    message = refusal(json.loads(sys.stdin.read()), Path(workspace))
    if message is None:
        return 0
    print(message, file=sys.stderr)
    return guard.BLOCK
