import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

from steerly import resolver, verifier, watch
from steerly.session import SourceError, state_folder

FILE = "workspace"
NONE_SAVED = "no workspace is known yet. Run steer-it once inside your workspace,\nor make one with: steer-it workspace init FOLDER"
GONE = "the saved workspace is gone. Run steer-it once inside your workspace"


def opens() -> bool:
    return len(sys.argv) == 1 and all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout))


def run() -> int:
    told = [_enter_workspace(), _start_server()]
    return watch.run("\n".join(line for line in told if line))


def _enter_workspace() -> str:
    try:
        here = Path.cwd()
    except OSError:
        os.chdir(Path.home())
        return _enter_saved()
    try:
        _save(resolver.workspace(here))
    except resolver.NoWorkspace:
        return _enter_saved()
    except (SourceError, OSError) as error:
        return str(error)
    return ""


def _enter_saved() -> str:
    try:
        saved = _saved()
    except OSError:
        return NONE_SAVED
    try:
        os.chdir(resolver.workspace(saved))
    except (resolver.NoWorkspace, OSError, ValueError):
        return GONE
    except SourceError as error:
        return str(error)
    return ""


def _saved() -> Path:
    place = state_folder() / FILE
    if not place.is_file():
        raise FileNotFoundError(FILE)
    return Path(os.fsdecode(place.read_bytes().removesuffix(b"\n")))


def _save(root: Path) -> None:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=folder, prefix=".workspace-", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as part:
            part.write(os.fsencode(root) + b"\n")
        os.replace(name, folder / FILE)
    finally:
        Path(name).unlink(missing_ok=True)


def _start_server() -> str:
    if verifier._alive():
        return ""
    said = io.StringIO()
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        verifier.start()
    return (said.getvalue().strip().splitlines() or [""])[-1]
