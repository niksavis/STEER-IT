import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

from steerly import resolver, verifier, watch
from steerly.session import SourceError, state_folder

FILE = "workspace"
NONE_SAVED = "no workspace is known yet. Run steerly once inside your workspace, or make one with: steerly workspace init FOLDER"


def opens() -> bool:
    return len(sys.argv) == 1 and sys.stdin.isatty() and sys.stdout.isatty()


def run() -> int:
    told = [_enter_workspace(), _start_server()]
    return watch.run("\n".join(line for line in told if line))


def _enter_workspace() -> str:
    try:
        _save(resolver.workspace(Path.cwd()))
        return ""
    except resolver.NoWorkspace:
        pass
    except (SourceError, OSError) as error:
        return str(error)
    try:
        saved = (state_folder() / FILE).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return NONE_SAVED
    try:
        os.chdir(resolver.workspace(Path(saved)))
        return ""
    except (SourceError, OSError, ValueError):
        return "the saved workspace is gone. Run steerly once inside your workspace"


def _save(root: Path) -> None:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=folder, prefix=".workspace-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as part:
            part.write(f"{root}\n")
        os.replace(name, folder / FILE)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(name)
        raise


def _start_server() -> str:
    if verifier._alive():
        return ""
    said = io.StringIO()
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        verifier.start()
    return (said.getvalue().strip().splitlines() or [""])[-1]
