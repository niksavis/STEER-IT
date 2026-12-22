import json
import os
import sys
from pathlib import Path

from steer_it import guard, resolver

MATCHER = "Edit|MultiEdit|NotebookEdit|Write"
REFUSED = (
    "steer: the Orchestrator changes no file of a project, and {name} is in the project {project}. Its worker makes the change. "
    "Write a task in the project folder with steer ledger create, then start a worker there with steer start NAME --role worker --prompt FILE, "
    "or check an order for the worker that runs with steer send --order"
)


def refusal(event: dict[str, object]) -> str | None:
    if event.get("tool_name") not in guard.WRITE_TOOLS:
        return None
    given = event["tool_input"]
    if not isinstance(given, dict):
        raise TypeError("tool_input")
    path = (Path(str(event["cwd"])) / Path(str(given.get("file_path") or given["notebook_path"])).expanduser()).resolve()
    project = _project_of(path)
    return REFUSED.format(name=path.name, project=project) if project else None


def _project_of(path: Path) -> str | None:
    start = next(folder for folder in path.parents if folder.is_dir())
    try:
        root = resolver.workspace(start)
    except resolver.NoWorkspace:
        return None
    top = next((folder for folder in (start, *start.parents) if (folder / ".git").exists()), start)
    homes = (path, resolver.checkout(top).resolve())
    return next((name for name in resolver.projects(root) if any(home.is_relative_to((root / name).resolve()) for home in homes)), None)


def _fail_closed(_kind: type[BaseException], error: BaseException, _trace: object) -> None:
    print(f"steer: the check of this edit failed ({type(error).__name__}), so the edit is refused. Tell the person", file=sys.stderr, flush=True)
    os._exit(guard.BLOCK)


def run() -> int:
    sys.excepthook = _fail_closed
    message = refusal(json.loads(sys.stdin.read()))
    if message is None:
        return 0
    print(message, file=sys.stderr)
    return guard.BLOCK
